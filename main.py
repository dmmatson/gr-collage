from __future__ import annotations

import argparse
import csv
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from PIL import Image, ImageOps

from openlibrary import (
    DEFAULT_CACHE_DIR,
    DEFAULT_DELAY,
    DEFAULT_RETRIES,
    DEFAULT_TIMEOUT,
    OpenLibraryClient,
)

TILE_SIZE = (300, 450)
MAX_IMAGE_PIXELS = 40_000_000


@dataclass(frozen=True)
class Book:
    book_id: str
    title: str
    author: str
    isbn13: str | None
    isbn10: str | None
    read_date: date | None
    added_date: date | None

    def date_for(self, date_field: str) -> date | None:
        return self.read_date if date_field == "date_read" else self.added_date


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
            "Book Id",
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
                    book_id=row["Book Id"].strip(),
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


def load_tile(path: Path) -> Image.Image:
    with Image.open(path) as image:
        if image.width * image.height > MAX_IMAGE_PIXELS:
            raise ValueError("cover image is too large")
        image.load()
        return ImageOps.fit(
            image.convert("RGB"),
            TILE_SIZE,
            method=Image.Resampling.LANCZOS,
        )


def create_collage(tiles: list[Image.Image], width: int, height: int) -> Image.Image:
    tile_width, tile_height = TILE_SIZE
    collage = Image.new(
        "RGB", (width * tile_width, height * tile_height), color="white"
    )
    for index, tile in enumerate(tiles):
        column = index // height
        row = index % height
        collage.paste(tile, (column * tile_width, row * tile_height))
    return collage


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
        default=None,
        help="Output image path (default: read-<year>.jpg)",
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
    if args.output is None:
        args.output = Path(f"read-{args.year}.jpg")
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

    client = OpenLibraryClient(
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
        result = client.get_cover(
            book_id=book.book_id,
            title=book.title,
            author=book.author,
            isbn13=book.isbn13,
            isbn10=book.isbn10,
        )
        if result.path is None:
            print("skipped (no cover found)")
            missing += 1
            continue
        try:
            tile = load_tile(result.path)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            print(f"skipped (invalid image: {exc})")
            missing += 1
            continue
        images.append(tile)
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
