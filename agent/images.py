"""The person's own images: checked by their bytes, stripped of metadata, resized, saved as WebP.

Never logs or returns image data in anything but the SiteFile itself.
"""

import base64
import binascii
import io
import re
import unicodedata
from dataclasses import asdict, dataclass

from PIL import Image, ImageOps

from agent.checks import Limits, extension, file_bytes
from agent.schemas import SiteFile

MAX_IMAGES = 10
MAX_PIXELS = 40_000_000
MAX_SIDE = 1600
MAX_LOGO_SIDE = 800
MIN_SIDE = 64
QUALITIES = (82, 72, 62, 52, 42)
_FORMATS = {"png": "PNG", "jpeg": "JPEG", "webp": "WEBP"}
_DATA_URL = re.compile(r"^data:[\w.+/-]*;base64,", re.I)


class ImageError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class ImageNote:
    """What the Builder and Reviewer learn about an image (never the image itself)."""

    path: str
    width: int
    height: int
    bytes: int
    role: str
    small: bool = False  # cut out of a screenshot (agent/screenshots.py) and too small to be shown large
    alt: str = ""  # a stock photo's alt text: what the vision model saw in it, or ""
    strong: bool | None = None  # a stock photo good enough to fill a screen (agent/stock.photo_checker); None: nobody judged it

    def line(self) -> str:
        kind = "the logo" if self.role.strip().lower() == "logo" else (
            "a photo" if self.role.strip().lower() == "photo" else f'"{self.role}"'
        )
        return f"- {self.path}: {self.width}×{self.height} px, {max(1, self.bytes // 1000)} KB, role: {kind}" + (
            "; small: show it no larger than its size, never as a large banner or background" if self.small else ""
        )

    def as_dict(self) -> dict:
        return asdict(self)


def text_heavy(data: bytes) -> bool:
    """A title card, poster or screenshot rather than a photo: a few colours cover most of it and it is
    full of hard edges. Simple on purpose: a poster whose text sits on a photograph is not caught."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            small = img.convert("RGB")
            small.thumbnail((256, 256))
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False
    pixels = small.width * small.height
    colours = small.point(lambda v: v & 0xE0).getcolors(pixels) or []
    flat = sum(sorted((n for n, _ in colours), reverse=True)[:4]) / pixels
    grey = small.convert("L").tobytes()
    edges = sum(abs(grey[i] - grey[i - 1]) > 60 for i in range(1, pixels) if i % small.width) / pixels
    return flat >= 0.65 and edges >= 0.015


def too_dark(data: bytes) -> bool:
    """Too dark for a first photo: at a glance nobody can tell what it shows (a live invitation opened on a candle)."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            grey = img.convert("L").resize((64, 64)).tobytes()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False
    mean, dark = sum(grey) / len(grey), sum(v < 50 for v in grey) / len(grey)
    return mean < 75 or dark > 0.5


def sniff(data: bytes) -> str | None:
    """The real type from the first bytes: png, jpeg, webp, or None."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def prepare_images(images: list[dict], limits: Limits, existing: list[SiteFile] | None = None) -> list[tuple[SiteFile, ImageNote]]:
    """Turn uploaded images into site files (images/<name>.webp) that fit the account's limits.

    `images` are {"name", "role", "data"} dicts. `existing` is the site's current files: images
    with the same path are replaced, the other binary files use up part of the budget.
    """
    if len(images) > MAX_IMAGES:
        raise ImageError("validation_error", f"at most {MAX_IMAGES} images")
    paths: list[str] = []
    for image in images:
        path = _unique_path(_safe_name(image["name"]), set(paths), len(paths) + 1)
        paths.append(path)
    if len([f for f in existing or [] if f.path not in paths]) + len(paths) > limits.max_files:
        raise ImageError("image_too_large", "the site has no room left for more files")
    kept_binary = sum(file_bytes(f) for f in existing or [] if f.encoding == "base64" and f.path not in paths)
    budget = limits.max_images_bytes - kept_binary
    out: list[tuple[SiteFile, ImageNote]] = []
    for i, (image, path) in enumerate(zip(images, paths)):
        share = min(limits.max_image_bytes, budget // (len(images) - i)) if budget > 0 else 0
        if share < 10_000:
            raise ImageError("image_too_large", "the site has no room left for more images")
        data, (width, height) = _encode(_decode(image["data"]), image["role"], share)
        budget -= len(data)
        out.append(
            (
                SiteFile(path=path, content=base64.b64encode(data).decode(), encoding="base64"),
                ImageNote(path=path, width=width, height=height, bytes=len(data), role=image["role"].strip()),
            )
        )
    return out


def _decode(text: str) -> bytes:
    text = _DATA_URL.sub("", text.strip(), count=1)
    try:
        return base64.b64decode("".join(text.split()), validate=True)
    except (binascii.Error, ValueError):
        raise ImageError("image_invalid", "an image is not valid base64") from None


def _encode(data: bytes, role: str, max_bytes: int) -> tuple[bytes, tuple[int, int]]:
    kind = sniff(data)
    if kind is None:
        raise ImageError("image_invalid", "an image is not a PNG, JPEG or WebP file")
    try:
        with Image.open(io.BytesIO(data), formats=[_FORMATS[kind]]) as img:
            if img.width * img.height > MAX_PIXELS:
                raise ImageError("image_invalid", f"an image is larger than {MAX_PIXELS // 1_000_000} megapixels")
            img.seek(0)  # the first frame of an animation
            img.load()
            upright = ImageOps.exif_transpose(img) or img
            mode = "RGBA" if _has_alpha(upright) else "RGB"
            converted = upright.convert(mode)
    except ImageError:
        raise
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise ImageError("image_invalid", "an image could not be read") from None
    # A fresh image from the raw pixels: no EXIF, GPS, ICC, XMP or comments can come along.
    clean = Image.frombytes(mode, converted.size, converted.tobytes())
    side = MAX_LOGO_SIDE if role.strip().lower() == "logo" else MAX_SIDE
    clean.thumbnail((side, side), Image.Resampling.LANCZOS)
    while True:
        for quality in QUALITIES:
            buffer = io.BytesIO()
            clean.save(buffer, "WEBP", quality=quality, method=4)
            if buffer.tell() <= max_bytes:
                return buffer.getvalue(), clean.size
        width, height = int(clean.width * 0.75), int(clean.height * 0.75)
        if min(width, height) < MIN_SIDE:
            raise ImageError("image_too_large", "an image can't be made small enough for this account's limits")
        clean = clean.resize((width, height), Image.Resampling.LANCZOS)


def _has_alpha(img: Image.Image) -> bool:
    return img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)


def _safe_name(name: str) -> str:
    stem = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    if "." in stem and extension(stem):
        stem = stem.rsplit(".", 1)[0]
    ascii_text = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")[:40].strip("-")


def _unique_path(stem: str, taken: set[str], number: int) -> str:
    stem = stem or f"image-{number}"
    path, n = f"images/{stem}.webp", 2
    while path in taken:
        path, n = f"images/{stem}-{n}.webp", n + 1
    return path
