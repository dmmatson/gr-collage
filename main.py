from __future__ import annotations

import argparse
import csv
import io
import re
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode

import requests
from olclient.openlibrary import OpenLibrary
from PIL import Image, ImageOps

USER_AGENT = "gr-collage/0.1.0 (+https://github.com/dmmatson/gr-collage)"
COVERS_URL = "https://covers.openlibrary.org/b"
DEFAULT_DELAY = 1.0
DEFAULT_RETRIES = 3
DEFAULT_TIMEOUT = 30.0
DEFAULT_CACHE_DIR = Path(".cache/gr-collage")
TILE_SIZE = (300, 450)


@dataclass(frozen=True)
class Book:
    title: str
    author: str
    isbn13: str | None
    isbn10: str | None
    read_date: date | None
    added_date: date | None

    def date_for(self, date_field: str) -> date | None:
        return self.read_date if date_field == "date_read" else self.added_date


@dataclass(frozen=True)
class CoverResult:
    image: bytes | None
    source: str


def parse_goodreads_date(value: str | None) -> date | None:
    if not value:
        return None
    value = value.strip()
    if not value:
        return None
    for fmt in ("%Y/%m/%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def clean_isbn(value: str | None) -> str | None:
    if not value:
        return None
    isbn = re.sub(r"[^0-9X]", "", value.upper())
    return isbn if len(isbn) in (10, 13) else None


def load_read_books(csv_path: Path) -> list[Book]:
    books: list[Book] = []
    with csv_path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = {
            "Title",
            "Author",
            "ISBN",
            "ISBN13",
            "Date Read",
            "Date Added",
            "Exclusive Shelf",
        }
        missing = required - set(reader.fieldnames or ())
        if missing:
            names = ", ".join(sorted(missing))
            raise ValueError(f"missing expected Goodreads column(s): {names}")

        for row in reader:
            if row["Exclusive Shelf"].strip().casefold() != "read":
                continue
            title = row["Title"].strip()
            if not title:
                continue
            books.append(
                Book(
                    title=title,
                    author=row["Author"].strip(),
                    isbn13=clean_isbn(row["ISBN13"]),
                    isbn10=clean_isbn(row["ISBN"]),
                    read_date=parse_goodreads_date(row["Date Read"]),
                    added_date=parse_goodreads_date(row["Date Added"]),
                )
            )
    return books


def filter_books_by_year(books: list[Book], year: int, date_field: str) -> list[Book]:
    selected = [
        book
        for book in books
        if (book_date := book.date_for(date_field)) is not None
        and book_date.year == year
    ]
    selected.sort(
        key=lambda book: (
            book.date_for(date_field) or date.min,
            book.title.casefold(),
        ),
        reverse=True,
    )
    return selected


def find_largest_factors(number: int) -> tuple[int, int]:
    if number < 1:
        return 0, 0
    for factor in range(int(number**0.5), 1, -1):
        if number % factor == 0:
            return factor, number // factor
    return 1, number


def choose_layout(
    image_count: int,
    *,
    min_width: int,
    min_height: int,
    swap_width_height: bool,
) -> tuple[int, int, int]:
    count = image_count
    while count > 0:
        if not swap_width_height:
            width, height = find_largest_factors(count)
            if width >= min_width:
                return count, width, height
        else:
            height, width = find_largest_factors(count)
            if height >= min_height:
                return count, width, height
        print(f"Adjust for rectangle, pruning image {count}")
        count -= 1
    return 0, 0, 0


def create_collage(images: list[Image.Image], width: int, height: int) -> Image.Image:
    tile_width, tile_height = TILE_SIZE
    collage = Image.new(
        "RGB", (width * tile_width, height * tile_height), color="white"
    )
    for index, image in enumerate(images):
        column = index // height
        row = index % height
        tile = ImageOps.fit(
            image.convert("RGB"),
            TILE_SIZE,
            method=Image.Resampling.LANCZOS,
        )
        collage.paste(tile, (column * tile_width, row * tile_height))
    return collage


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=UTC)
        return max(0.0, (retry_at - datetime.now(UTC)).total_seconds())


def normalize_text(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


class PoliteSession(requests.Session):
    """Throttle requests and wait out Open Library rate limits."""

    def __init__(
        self,
        *,
        delay: float,
        retries: int,
        timeout: float,
    ) -> None:
        super().__init__()
        self.headers["User-Agent"] = USER_AGENT
        self.delay = delay
        self.retries = retries
        self.timeout = timeout
        self._last_request_at = 0.0

    def _throttle(self) -> None:
        if self.delay <= 0:
            return
        wait = self.delay - (time.monotonic() - self._last_request_at)
        if wait > 0:
            time.sleep(wait)

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        kwargs.setdefault("timeout", self.timeout)
        response: requests.Response | None = None
        for attempt in range(self.retries + 1):
            self._throttle()
            try:
                response = super().request(method, url, **kwargs)
            finally:
                self._last_request_at = time.monotonic()

            if response.status_code != 429 or attempt >= self.retries:
                return response

            wait = parse_retry_after(response.headers.get("Retry-After"))
            if wait is None:
                wait = max(self.delay, 1.0) * (2**attempt)
            print(
                f"Open Library rate limit (HTTP 429); retrying in {wait:.1f}s",
                flush=True,
            )
            response.close()
            time.sleep(wait)

        assert response is not None
        return response


class OpenLibraryCovers:
    """Fetch covers with the official client's session, caching locally."""

    def __init__(
        self,
        *,
        delay: float = DEFAULT_DELAY,
        retries: int = DEFAULT_RETRIES,
        timeout: float = DEFAULT_TIMEOUT,
        cache_dir: Path = DEFAULT_CACHE_DIR,
    ) -> None:
        self.ol = OpenLibrary()
        self.ol.session = PoliteSession(
            delay=delay,
            retries=retries,
            timeout=timeout,
        )
        self.session = self.ol.session
        self.retries = retries
        self.cache_dir = cache_dir

    def _cache_path(self, key: str) -> Path:
        safe_key = re.sub(r"[^A-Za-z0-9._-]+", "_", key)
        return self.cache_dir / f"{safe_key}.img"

    def _download_cover(
        self,
        key: str,
        url: str,
        params: dict[str, str] | None = None,
    ) -> bytes | None:
        cache_path = self._cache_path(key)
        if cache_path.is_file():
            cached = cache_path.read_bytes()
            if cached:
                return cached

        data: bytes | None = None
        for attempt in range(self.retries + 1):
            try:
                response = self.session.get(url, params=params)
            except requests.RequestException as exc:
                if attempt >= self.retries:
                    print(f"cover request failed: {exc}", flush=True)
                    return None
                wait = max(1.0, 2.0**attempt)
                print(f"cover request failed; retrying in {wait:.1f}s", flush=True)
                time.sleep(wait)
                continue

            if response.status_code == 200:
                content_type = response.headers.get("Content-Type", "").split(";")[0]
                if content_type.startswith("image/") and response.content:
                    data = response.content
                break

            if response.status_code == 404:
                break

            if attempt >= self.retries:
                print(
                    f"cover request failed with HTTP {response.status_code}",
                    flush=True,
                )
                return None
            wait = parse_retry_after(response.headers.get("Retry-After"))
            if wait is None:
                wait = max(1.0, 2.0**attempt)
            print(
                f"cover request failed with HTTP {response.status_code}; "
                f"retrying in {wait:.1f}s",
                flush=True,
            )
            time.sleep(wait)

        if not data:
            return None
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_bytes(data)
        return data

    def cover_by_isbn(self, isbn: str) -> bytes | None:
        return self._download_cover(
            f"isbn-{isbn}",
            f"{COVERS_URL}/isbn/{isbn}-L.jpg",
            params={"default": "false"},
        )

    def cover_by_id(self, cover_id: str) -> bytes | None:
        return self._download_cover(
            f"cover-{cover_id}",
            f"{COVERS_URL}/id/{cover_id}-L.jpg",
            params={"default": "false"},
        )

    def cover_by_olid(self, olid: str) -> bytes | None:
        return self._download_cover(
            f"olid-{olid}",
            f"{COVERS_URL}/olid/{olid}-L.jpg",
            params={"default": "false"},
        )

    def search(self, title: str, author: str) -> list[dict]:
        escaped_title = title.replace("\\", "\\\\").replace('"', '\\"')
        params = {
            "q": f'title:"{escaped_title}"',
            "limit": "5",
            "fields": "key,title,author_name,cover_i,cover_edition_key",
        }
        if author:
            params["author"] = author

        try:
            response = self.ol.get_ol_response(f"/search.json?{urlencode(params)}")
        except requests.RequestException as exc:
            print(f"search failed: {exc}", flush=True)
            return []
        if response is None:
            return []
        try:
            docs = response.json().get("docs", [])
        except ValueError:
            return []
        if not isinstance(docs, list):
            return []

        title_norm = normalize_text(title)
        author_norm = normalize_text(author)

        def score(doc: dict) -> tuple[int, int]:
            doc_title = normalize_text(str(doc.get("title", "")))
            if doc_title == title_norm:
                title_rank = 0
            elif title_norm and (title_norm in doc_title or doc_title in title_norm):
                title_rank = 1
            else:
                title_rank = 2
            author_names = [
                normalize_text(str(name)) for name in doc.get("author_name", [])
            ]
            if not author_norm or any(
                author_norm == name or author_norm in name or name in author_norm
                for name in author_names
            ):
                author_rank = 0
            else:
                author_rank = 1
            return title_rank, author_rank

        docs.sort(key=score)
        return [
            doc for doc in docs if doc.get("cover_i") or doc.get("cover_edition_key")
        ]

    def fetch_cover(self, book: Book) -> CoverResult:
        isbn = book.isbn13 or book.isbn10
        if isbn:
            data = self.cover_by_isbn(isbn)
            if data:
                return CoverResult(data, f"ISBN {isbn}")

        for doc in self.search(book.title, book.author):
            cover_id = doc.get("cover_i")
            if cover_id:
                data = self.cover_by_id(str(cover_id))
                if data:
                    return CoverResult(data, f"cover ID {cover_id}")
            edition_key = doc.get("cover_edition_key")
            if edition_key:
                data = self.cover_by_olid(str(edition_key))
                if data:
                    return CoverResult(data, f"edition {edition_key}")

        return CoverResult(None, "no cover found")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Create an annual collage of read book covers from a Goodreads "
            "library export using the Open Library API."
        )
    )
    parser.add_argument(
        "csv_file",
        nargs="?",
        type=Path,
        default=Path("goodreads_library_export.csv"),
        help=(
            "Path to the Goodreads library export CSV "
            "(default: goodreads_library_export.csv)"
        ),
    )
    parser.add_argument(
        "-y",
        "--year",
        type=int,
        default=datetime.now().year,
        help="Calendar year of books to include (default: current year)",
    )
    parser.add_argument(
        "-d",
        "--date",
        choices=["date_read", "date_added"],
        default="date_read",
        help="Which date to use for the year filter (default: date_read)",
    )
    parser.add_argument(
        "--min-width",
        type=int,
        default=6,
        help="Minimum width of collage (default: 6)",
    )
    parser.add_argument(
        "--min-height",
        type=int,
        default=6,
        help="Minimum height of collage (default: 6)",
    )
    parser.add_argument(
        "-s",
        "--swap-width-height",
        action="store_true",
        help=(
            "Prefer height over width in the rectangular layout algorithm; "
            "useful for a wide image"
        ),
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("collage.jpg"),
        help="Output image path (default: collage.jpg)",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE_DIR,
        help=f"Directory for cached cover images (default: {DEFAULT_CACHE_DIR})",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=DEFAULT_DELAY,
        help=(
            "Minimum seconds between Open Library requests; increase for a "
            f"lighter touch (default: {DEFAULT_DELAY})"
        ),
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=DEFAULT_RETRIES,
        help=(
            "Retries for failed or rate-limited cover requests "
            f"(default: {DEFAULT_RETRIES})"
        ),
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"HTTP timeout in seconds (default: {DEFAULT_TIMEOUT})",
    )
    args = parser.parse_args(argv)
    if args.min_width < 1 or args.min_height < 1:
        parser.error("--min-width and --min-height must be positive")
    if args.delay < 0:
        parser.error("--delay must be non-negative")
    if args.retries < 0:
        parser.error("--retries must be non-negative")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    try:
        all_read_books = load_read_books(args.csv_file)
    except (OSError, ValueError) as exc:
        print(f"Could not read {args.csv_file}: {exc}")
        return 1

    books = filter_books_by_year(all_read_books, args.year, args.date)
    print(f"Found {len(books)} read book(s) from {args.year} in {args.csv_file}")
    if not books:
        print("Nothing to collage.")
        return 1

    client = OpenLibraryCovers(
        delay=args.delay,
        retries=args.retries,
        timeout=args.timeout,
        cache_dir=args.cache_dir,
    )
    images: list[Image.Image] = []
    missing = 0
    for index, book in enumerate(books, start=1):
        print(
            f"[{index}/{len(books)}] {book.title} ... ",
            end="",
            flush=True,
        )
        result = client.fetch_cover(book)
        if result.image is None:
            print("skipped (no cover found)")
            missing += 1
            continue
        try:
            image = Image.open(io.BytesIO(result.image))
            image.load()
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            print(f"skipped (invalid image: {exc})")
            missing += 1
            continue
        images.append(image.convert("RGB"))
        print(f"ok ({result.source})")

    if not images:
        print("No cover images were available for this year.")
        return 1

    count, width, height = choose_layout(
        len(images),
        min_width=args.min_width,
        min_height=args.min_height,
        swap_width_height=args.swap_width_height,
    )
    if count == 0:
        print("Could not find a layout. Try reducing --min-width or --min-height.")
        return 1

    print(
        f"Creating collage from {count} image(s), {width} columns x {height} rows"
        + (f" ({missing} book(s) without covers)" if missing else "")
    )
    collage = create_collage(images[:count], width, height)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    suffix = args.output.suffix.lower()
    if suffix in {".jpg", ".jpeg"}:
        collage.save(args.output, quality=95)
    else:
        collage.save(args.output)
    print(f"Wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
