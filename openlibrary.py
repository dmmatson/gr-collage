from __future__ import annotations

import http.client
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

USER_AGENT = "gr-collage/0.1.0 (+https://github.com/dmmatson/gr-collage)"
SEARCH_URL = "https://openlibrary.org/search.json"
COVERS_URL = "https://covers.openlibrary.org/b"
DEFAULT_DELAY = 1.0
DEFAULT_RETRIES = 3
DEFAULT_TIMEOUT = 30.0
DEFAULT_CACHE_DIR = Path(".cache/gr-collage")
DEFAULT_MAX_COVER_BYTES = 5 * 1024 * 1024
# Medium is slightly larger than our 300x450 tiles, so it avoids upscaling
# without downloading or caching large covers we would only shrink.
COVER_SIZE = "M"
CHUNK_SIZE = 64 * 1024
MAX_JSON_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class CoverResult:
    path: Path | None
    source: str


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


class OpenLibraryClient:
    """Small, polite stdlib client for the Open Library endpoints we use."""

    def __init__(
        self,
        *,
        delay: float = DEFAULT_DELAY,
        retries: int = DEFAULT_RETRIES,
        timeout: float = DEFAULT_TIMEOUT,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        max_cover_bytes: int = DEFAULT_MAX_COVER_BYTES,
    ) -> None:
        self.delay = delay
        self.retries = retries
        self.timeout = timeout
        self.cache_dir = cache_dir
        self.max_cover_bytes = max_cover_bytes
        self._last_request_at = 0.0

    def _throttle(self) -> None:
        if self.delay <= 0:
            return
        wait = self.delay - (time.monotonic() - self._last_request_at)
        if wait > 0:
            time.sleep(wait)

    def _backoff(self, attempt: int, retry_after: str | None = None) -> float:
        wait = parse_retry_after(retry_after)
        if wait is None:
            wait = max(self.delay, 1.0) * (2**attempt)
        return wait

    def _request(
        self,
        url: str,
        params: dict[str, str] | None = None,
    ):
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"
        for attempt in range(self.retries + 1):
            self._throttle()
            self._last_request_at = time.monotonic()
            request = urllib.request.Request(
                url,
                headers={"User-Agent": USER_AGENT},
            )
            try:
                return urllib.request.urlopen(request, timeout=self.timeout)
            except urllib.error.HTTPError as exc:
                status = exc.code
                headers = exc.headers
                exc.close()
                if status == 404:
                    return None
                if status in (403, 429) or 500 <= status < 600:
                    if attempt >= self.retries:
                        print(
                            f"Open Library request failed with HTTP {status}",
                            flush=True,
                        )
                        return None
                    wait = self._backoff(attempt, headers.get("Retry-After"))
                    print(
                        f"Open Library request failed with HTTP {status}; "
                        f"retrying in {wait:.1f}s",
                        flush=True,
                    )
                    time.sleep(wait)
                    continue
                print(f"Open Library request failed with HTTP {status}", flush=True)
                return None
            except OSError as exc:
                if attempt >= self.retries:
                    print(f"Open Library request failed: {exc}", flush=True)
                    return None
                wait = self._backoff(attempt)
                print(
                    f"Open Library request failed ({exc}); retrying in {wait:.1f}s",
                    flush=True,
                )
                time.sleep(wait)
        return None

    def _cache_path(self, key: str) -> Path:
        safe_key = re.sub(r"[^A-Za-z0-9._-]+", "_", key)
        return self.cache_dir / f"{safe_key}.img"

    def _cached_path(self, key: str) -> Path | None:
        cache_path = self._cache_path(key)
        if cache_path.is_file() and cache_path.stat().st_size > 0:
            return cache_path
        return None

    def _download_cover(
        self,
        key: str,
        url: str,
        params: dict[str, str] | None = None,
    ) -> Path | None:
        cached = self._cached_path(key)
        if cached is not None:
            return cached

        response = self._request(url, params)
        if response is None:
            return None

        tmp_path: Path | None = None
        with response:
            content_type = response.headers.get_content_type()
            if not content_type.startswith("image/"):
                return None
            length = response.headers.get("Content-Length")
            try:
                if length is not None and int(length) > self.max_cover_bytes:
                    print("cover too large; skipping", flush=True)
                    return None
            except ValueError:
                pass

            self.cache_dir.mkdir(parents=True, exist_ok=True)
            cache_path = self._cache_path(key)
            try:
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=self.cache_dir,
                    prefix=f"{cache_path.name}.",
                    suffix=".part",
                    delete=False,
                ) as handle:
                    tmp_path = Path(handle.name)
                    total = 0
                    while True:
                        chunk = response.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > self.max_cover_bytes:
                            raise ValueError("cover exceeds maximum download size")
                        handle.write(chunk)
                if total == 0:
                    raise ValueError("empty cover")
                os.replace(tmp_path, cache_path)
                tmp_path = None
                return cache_path
            except (OSError, http.client.HTTPException, ValueError) as exc:
                print(f"cover download failed: {exc}", flush=True)
                return None
            finally:
                if tmp_path is not None:
                    tmp_path.unlink(missing_ok=True)

    def cover_by_isbn(self, isbn: str) -> Path | None:
        return self._download_cover(
            f"isbn-{isbn}-{COVER_SIZE}",
            f"{COVERS_URL}/isbn/{isbn}-{COVER_SIZE}.jpg",
            params={"default": "false"},
        )

    def cover_by_id(self, cover_id: str) -> Path | None:
        return self._download_cover(
            f"cover-{cover_id}-{COVER_SIZE}",
            f"{COVERS_URL}/id/{cover_id}-{COVER_SIZE}.jpg",
            params={"default": "false"},
        )

    def cover_by_olid(self, olid: str) -> Path | None:
        return self._download_cover(
            f"olid-{olid}-{COVER_SIZE}",
            f"{COVERS_URL}/olid/{olid}-{COVER_SIZE}.jpg",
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

        response = self._request(SEARCH_URL, params)
        if response is None:
            return []

        with response:
            try:
                data = response.read(MAX_JSON_BYTES + 1)
            except (OSError, http.client.HTTPException) as exc:
                print(f"search failed: {exc}", flush=True)
                return []
        if len(data) > MAX_JSON_BYTES:
            print("search response too large; skipping", flush=True)
            return []

        try:
            payload = json.loads(data)
        except ValueError:
            return []
        docs = payload.get("docs", [])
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

    def fetch_cover(
        self,
        *,
        title: str,
        author: str,
        isbn13: str | None = None,
        isbn10: str | None = None,
    ) -> CoverResult:
        isbn = isbn13 or isbn10
        if isbn:
            path = self.cover_by_isbn(isbn)
            if path is not None:
                return CoverResult(path, f"ISBN {isbn}")

        for doc in self.search(title, author):
            cover_id = doc.get("cover_i")
            if cover_id:
                path = self.cover_by_id(str(cover_id))
                if path is not None:
                    return CoverResult(path, f"cover ID {cover_id}")
            edition_key = doc.get("cover_edition_key")
            if edition_key:
                path = self.cover_by_olid(str(edition_key))
                if path is not None:
                    return CoverResult(path, f"edition {edition_key}")

        return CoverResult(None, "no cover found")
