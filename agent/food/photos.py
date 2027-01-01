"""What code measures on a picture's own pixels for the food design: how light it is, and whether its subject
stands on plain white. Such a picture is cleaned (`cut_out`) and then laid on the page with `multiply`, which makes
the white disappear into the page's colour."""

import io

from PIL import Image, ImageChops, ImageStat

_WHITE, _GREY = 222, 20  # a background pixel: at least this light in every channel, and this close to neutral
_PLAIN_SHARE = 0.96      # of the border's pixels


def _open(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data)).convert("RGB")


def _border(im: Image.Image) -> list[tuple[int, int, int]]:
    small = im.resize((120, 120))
    px = small.load()
    return [px[x, y] for x in range(120) for y in range(120) if x < 4 or x >= 116 or y < 4 or y >= 116]


def facts(data: bytes) -> dict:
    """{"light": 0 to 1, how light the middle of the picture is; "plain": its subject stands on plain white}."""
    im = _open(data)
    w, h = im.size
    middle = im.crop((w // 6, h // 6, w - w // 6, h - h // 6)).convert("L")
    edge = _border(im)
    white = sum(min(p) >= _WHITE and max(p) - min(p) <= _GREY for p in edge)
    return {"light": round(ImageStat.Stat(middle).mean[0] / 255, 2), "plain": white >= _PLAIN_SHARE * len(edge)}


def cut_out(data: bytes) -> Image.Image:
    """A plain-background picture with that background made pure white and cut close to its subject."""
    im = _open(data)
    edge = _border(im)
    bands = []
    for channel, band in enumerate(im.split()):
        low = sorted(p[channel] for p in edge)[len(edge) // 20]  # nearly the darkest of the background
        top = max(200, low - 3)
        bands.append(band.point([min(255, round(v * 255 / top)) for v in range(256)]))
    clean = Image.merge("RGB", bands)
    ink = ImageChops.difference(clean, Image.new("RGB", clean.size, "white")).convert("L").point([255 if v > 14 else 0 for v in range(256)])
    box = ink.getbbox()
    if not box:
        return clean
    pad = round(max(clean.size) * .012)
    return clean.crop((max(0, box[0] - pad), max(0, box[1] - pad), min(clean.width, box[2] + pad), min(clean.height, box[3] + pad)))
