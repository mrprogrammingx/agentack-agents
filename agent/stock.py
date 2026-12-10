"""Stock photos from Pixabay (or Pexels), for a new site whose person sent no photos of their own.

Both licences allow free use, commercial included, without attribution (not selling the photos
unaltered, not implying endorsement). Pixabay's API terms ask apps to download images rather than
hotlink them, which is what happens here: the code picks real photos from the API (the model never
guesses an address); each is downloaded, stripped of metadata, resized and saved as WebP in the site
like the person's own images, so nothing loads from the stock site at visit time.
Off when no key is set. Any failure means fewer photos, never a failed build.
"""

import base64
import hashlib
import logging
import re
from urllib.parse import urlparse

import httpx

from agent.checks import Limits, file_bytes
from agent.images import ImageError, ImageNote, _encode, _safe_name
from agent.schemas import SiteFile

log = logging.getLogger(__name__)

MAX_STOCK = 3
MAX_DOWNLOAD_BYTES = 8 * 1024 * 1024
# Never a stock logo, a brand or a person's likeness standing in for the business's own.
_BLOCKED = re.compile(r"\b(logo|brand|trademark|selfie|portrait of)\b", re.I)


class Stock:
    """Base: `_find(query)` returns candidate (photo URL, alt text) pairs, best first; the rest is shared.
    A photo already used for another query is skipped, so a site never shows the same picture twice."""

    PHOTO_HOSTS: tuple[str, ...] = ()

    def __init__(self, api_key: str, *, timeout: float = 10.0, transport: httpx.BaseTransport | None = None):
        self._http = httpx.Client(timeout=timeout, transport=transport, follow_redirects=False)
        self._key = api_key

    def _find(self, query: str) -> list[tuple[str, str]]:
        raise NotImplementedError

    def photos(
        self, queries: list[str], limits: Limits, existing: list[SiteFile] | None = None
    ) -> list[tuple[SiteFile, ImageNote]]:
        """Up to MAX_STOCK photos, one per query, as images/stock-<query>.webp within the images budget."""
        queries = [q.strip()[:60] for q in queries if q.strip() and not _BLOCKED.search(q)][:MAX_STOCK]
        budget = limits.max_images_bytes - sum(file_bytes(f) for f in existing or [] if f.encoding == "base64")
        out: list[tuple[SiteFile, ImageNote]] = []
        taken: set[str] = {f.path for f in existing or []}
        used_urls: set[str] = set()
        used_data: set[str] = set()  # the same picture can sit at two addresses
        for i, query in enumerate(queries):
            share = min(limits.max_image_bytes, budget // (len(queries) - i)) if budget > 0 else 0
            if share < 10_000:
                break
            try:
                found = self._one(query, share, used_urls, used_data)
            except (httpx.HTTPError, ImageError, ValueError, KeyError, TypeError) as exc:
                log.info("stock.skip reason=%s", type(exc).__name__)
                continue
            if found is None:
                continue
            data, (width, height), alt = found
            path, n = f"images/stock-{_safe_name(query) or i + 1}.webp", 2
            while path in taken:
                path, n = f"images/stock-{_safe_name(query)}-{n}.webp", n + 1
            taken.add(path)
            budget -= len(data)
            role = f"stock photo of {alt or query}"[:80]
            out.append(
                (
                    SiteFile(path=path, content=base64.b64encode(data).decode(), encoding="base64"),
                    ImageNote(path=path, width=width, height=height, bytes=len(data), role=role),
                )
            )
        return out

    def _one(self, query: str, max_bytes: int, used_urls: set[str], used_data: set[str]):
        for url, alt in self._find(query):
            if url in used_urls:
                continue
            if urlparse(url).scheme != "https" or urlparse(url).hostname not in self.PHOTO_HOSTS:
                continue
            used_urls.add(url)
            with self._http.stream("GET", url) as img:
                img.raise_for_status()
                chunks, size = [], 0
                for chunk in img.iter_bytes():
                    size += len(chunk)
                    if size > MAX_DOWNLOAD_BYTES:
                        break
                    chunks.append(chunk)
                else:
                    raw = b"".join(chunks)
                    digest = hashlib.sha256(raw).hexdigest()
                    if digest in used_data:
                        continue
                    used_data.add(digest)
                    data, dims = _encode(raw, "photo", max_bytes)
                    return data, dims, re.sub(r"\s+", " ", alt).strip()[:60]
        return None


class Pixabay(Stock):
    """pixabay.com/api/docs: key as a query parameter; largeImageURL is at most 1280 px."""

    PHOTO_HOSTS = ("pixabay.com", "cdn.pixabay.com")

    def _find(self, query: str):
        resp = self._http.get(
            "https://pixabay.com/api/",
            params={
                "key": self._key, "q": query[:100], "image_type": "photo", "orientation": "horizontal",
                "safesearch": "true", "per_page": 5,
            },
        )
        resp.raise_for_status()
        hits = resp.json().get("hits") or []
        return [(h["largeImageURL"], str(h.get("tags") or query)) for h in hits]


class Pexels(Stock):
    """pexels.com/api/documentation (new keys were paused in December 2026; existing keys work)."""

    PHOTO_HOSTS = ("images.pexels.com",)

    def _find(self, query: str):
        resp = self._http.get(
            "https://api.pexels.com/v1/search",
            params={"query": query, "per_page": 5, "orientation": "landscape"},
            headers={"Authorization": self._key},
        )
        resp.raise_for_status()
        photos = resp.json().get("photos") or []
        return [(p["src"]["large2x"], str(p.get("alt") or query)) for p in photos]


def from_settings(settings) -> Stock | None:
    """Pixabay if its key is set, else Pexels if its key is set, else None (no stock photos)."""
    if key := settings.pixabay_api_key.get_secret_value().strip():
        return Pixabay(key)
    if key := settings.pexels_api_key.get_secret_value().strip():
        return Pexels(key)
    return None
