"""Stock photos from Pixabay (or Pexels), for a new site whose person sent no photos of their own.

Both licences allow free use, commercial included, without attribution (not selling the photos
unaltered, not implying endorsement). Pixabay's API terms ask apps to download images rather than
hotlink them, which is what happens here: the code picks real photos from the API (the model never
guesses an address); each is downloaded, stripped of metadata, resized and saved as WebP in the site
like the person's own images, so nothing loads from the stock site at visit time.
Before a photo is used, a vision model (the Reviewer's) is asked whether it fits the business and the
search (a dentist site once got a photo of makeup brushes): one that doesn't is skipped for the next
candidate, and with none that fit the site gets fewer photos, never a wrong one. If the model errors, the
check is off for the rest of the build (photos are used as before); at most MAX_FIT_CHECKS per build.
Off when no key is set. Any failure means fewer photos, never a failed build.
"""

import base64
import hashlib
import logging
import io
import re
from collections.abc import Callable
from urllib.parse import urlparse

import httpx

from agent.checks import Limits, file_bytes
from agent.images import ImageError, ImageNote, _encode, _safe_name
from agent.llm import image_block
from agent.schemas import PhotoFit, SiteFile

log = logging.getLogger(__name__)

MAX_STOCK = 6  # a shop with no products named: the store, then one photo tile per kind of thing sold
MAX_DOWNLOAD_BYTES = 8 * 1024 * 1024
MAX_FIT_CHECKS = 8  # photos shown to the vision model per build; after that, photos count as fitting
CHECK_PX = 512  # the photo is shown to the vision model this large (longest side)
Fits = Callable[[bytes, str], bool]  # (encoded photo, search) -> does it fit the site?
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
        self, queries: list[str], limits: Limits, existing: list[SiteFile] | None = None, fits: Fits | None = None
    ) -> list[tuple[SiteFile, ImageNote]]:
        """Up to MAX_STOCK photos, one per query, as images/stock-<query>.webp within the images budget.
        With `fits`, a photo it turns down is skipped for the query's next candidate."""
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
                found = self._one(query, share, used_urls, used_data, fits)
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

    def _one(self, query: str, max_bytes: int, used_urls: set[str], used_data: set[str], fits: Fits | None = None):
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
                    if fits is not None and not fits(data, query):
                        log.info("stock.unfit")
                        continue
                    return data, dims, re.sub(r"\s+", " ", alt).strip()[:60]
        return None


def photo_checker(llm, model: str, summary: str) -> Fits:
    """A `fits` for Stock.photos, made once per build: asks `llm` (a vision model) one yes/no question per
    photo, at most MAX_FIT_CHECKS times. A "no" skips the photo. After the first error (the model can't
    see images, a timeout, a bad answer) the check is off for the rest of the build and photos count as
    fitting, as before the check existed: an outage never costs the site its photos."""
    system = (
        "You check stock photos for a small business's website. Answer whether the photo fits: it must "
        "plainly show something this business and the search are about. A photo of an unrelated trade or "
        "product (makeup brushes on a dentist's site, a pizza on a bakery's) does not fit; nor does a "
        "logo, a brand or text."
    )
    state = {"asked": 0, "off": False}

    def fits(data: bytes, query: str) -> bool:
        if state["off"] or state["asked"] >= MAX_FIT_CHECKS:
            return True
        state["asked"] += 1
        try:
            from PIL import Image

            with Image.open(io.BytesIO(data)) as img:
                small = img.convert("RGB")
                small.thumbnail((CHECK_PX, CHECK_PX))
                buffer = io.BytesIO()
                small.save(buffer, "JPEG", quality=80)
            question = (
                f"The business: {summary.strip()[:400] or 'a small business'}\n"
                f"The photo was found by searching: {query}\n"
                "Does this photo fit this business's website and this topic?"
            )
            content = [{"text": question}, image_block(buffer.getvalue(), "jpeg")]
            answer = llm.chat(model, system, [{"role": "user", "content": content}], PhotoFit)
            return bool(answer.get("fits"))
        except Exception as exc:  # never a failed build, never a site without photos
            state["off"] = True
            log.warning("stock.fit_error error=%s", type(exc).__name__)
            log.warning("stock.fit_off")
            return True

    return fits


def picture_checker(llm, model: str, summary: str) -> Callable[[bytes], bool]:
    """photo_checker's question for the person's own pictures: is this picture about this business at all (a
    software advert sent for a grocery shop is not)? A "no" never removes the picture: the pipeline keeps the
    file, keeps it out of the hero and tells the person (agent/details.picture_line). Same failure rule: after
    the first error every picture counts as fitting."""
    system = (
        "You check a picture the owner of a small business sent for its website. Answer whether it fits: it must "
        "be about this business, such as its shop, its products, its work, its place or its people. A picture of "
        "something else does not fit: an advert for another product or service (a software advert sent for a "
        "grocery shop), another trade, or an unrelated poster. A logo or sign of this business fits."
    )
    state = {"asked": 0, "off": False}

    def fits(data: bytes) -> bool:
        if state["off"] or state["asked"] >= MAX_FIT_CHECKS:
            return True
        state["asked"] += 1
        try:
            question = (
                f"The business: {summary.strip()[:400] or 'a small business'}\n"
                "Is this picture about this business, so that it fits its website?"
            )
            content = [{"text": question}, image_block(_small_jpeg(data), "jpeg")]
            answer = llm.chat(model, system, [{"role": "user", "content": content}], PhotoFit)
            return bool(answer.get("fits"))
        except Exception as exc:  # never a failed build
            state["off"] = True
            log.warning("upload.fit_error error=%s", type(exc).__name__)
            return True

    return fits


def _small_jpeg(data: bytes) -> bytes:
    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        small = img.convert("RGB")
        small.thumbnail((CHECK_PX, CHECK_PX))
        buffer = io.BytesIO()
        small.save(buffer, "JPEG", quality=80)
    return buffer.getvalue()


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
