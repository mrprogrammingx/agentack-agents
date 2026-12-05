"""Stock photos from Pixabay (or Pexels), for a new site whose person sent no photos of their own.

Both licences allow free use, commercial included, without attribution (not selling the photos
unaltered, not implying endorsement). Pixabay's API terms ask apps to download images rather than
hotlink them, which is what happens here: the code picks real photos from the API (the model never
guesses an address); each is downloaded, stripped of metadata, resized and saved as WebP in the site
like the person's own images, so nothing loads from the stock site at visit time.
Off when no key is set. Any failure means fewer photos, never a failed build.
"""

import base64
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
    """Base: `_find(query)` returns (photo URL, alt text) or None; the rest is shared."""

    PHOTO_HOSTS: tuple[str, ...] = ()

    def __init__(self, api_key: str, *, timeout: float = 10.0, transport: httpx.BaseTransport | None = None):
        self._http = httpx.Client(timeout=timeout, transport=transport, follow_redirects=False)
        self._key = api_key

    def _find(self, query: str) -> tuple[str, str] | None:
        raise NotImplementedError

    def photos(
        self, queries: list[str], limits: Limits, existing: list[SiteFile] | None = None
    ) -> list[tuple[SiteFile, ImageNote]]:
        """Up to MAX_STOCK photos, one per query, as images/stock-<query>.webp within the images budget."""
        queries = [q.strip()[:60] for q in queries if q.strip() and not _BLOCKED.search(q)][:MAX_STOCK]
        budget = limits.max_images_bytes - sum(file_bytes(f) for f in existing or [] if f.encoding == "base64")
        out: list[tuple[SiteFile, ImageNote]] = []
        taken: set[str] = {f.path for f in existing or []}
        for i, query in enumerate(queries):
            share = min(limits.max_image_bytes, budget // (len(queries) - i)) if budget > 0 else 0
            if share < 10_000:
                break
            try:
                found = self._one(query, share)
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

    def _one(self, query: str, max_bytes: int):
        found = self._find(query)
        if found is None:
            return None
        url, alt = found
        if urlparse(url).scheme != "https" or urlparse(url).hostname not in self.PHOTO_HOSTS:
            return None
        with self._http.stream("GET", url) as img:
            img.raise_for_status()
            chunks, size = [], 0
            for chunk in img.iter_bytes():
                size += len(chunk)
                if size > MAX_DOWNLOAD_BYTES:
                    return None
                chunks.append(chunk)
        data, dims = _encode(b"".join(chunks), "photo", max_bytes)
        return data, dims, re.sub(r"\s+", " ", alt).strip()[:60]


class Pixabay(Stock):
    """pixabay.com/api/docs: key as a query parameter; largeImageURL is at most 1280 px."""

    PHOTO_HOSTS = ("pixabay.com", "cdn.pixabay.com")

    def _find(self, query: str):
        resp = self._http.get(
            "https://pixabay.com/api/",
            params={
                "key": self._key, "q": query[:100], "image_type": "photo", "orientation": "horizontal",
                "safesearch": "true", "per_page": 3,
            },
        )
        resp.raise_for_status()
        hits = resp.json().get("hits") or []
        if not hits:
            return None
        return hits[0]["largeImageURL"], str(hits[0].get("tags") or query)


class Pexels(Stock):
    """pexels.com/api/documentation (new keys were paused in December 2026; existing keys work)."""

    PHOTO_HOSTS = ("images.pexels.com",)

    def _find(self, query: str):
        resp = self._http.get(
            "https://api.pexels.com/v1/search",
            params={"query": query, "per_page": 1, "orientation": "landscape"},
            headers={"Authorization": self._key},
        )
        resp.raise_for_status()
        photos = resp.json().get("photos") or []
        if not photos:
            return None
        return photos[0]["src"]["large2x"], str(photos[0].get("alt") or query)


def from_settings(settings) -> Stock | None:
    """Pixabay if its key is set, else Pexels if its key is set, else None (no stock photos)."""
    if key := settings.pixabay_api_key.get_secret_value().strip():
        return Pixabay(key)
    if key := settings.pexels_api_key.get_secret_value().strip():
        return Pexels(key)
    return None
