"""The owner's logo: what code measures on it (its empty margins, the colours at its edge), whether it reads on a
ground, and the small calm plate it stands on when it doesn't. Its colours and proportions are never changed."""

import base64
import colorsys
import io
import logging
import re
from collections import Counter

from PIL import Image, ImageChops, ImageFilter
from pydantic import BaseModel, Field

from agent.contrast_fix import ratio
from agent.food.content import Logo
from agent.images import ImageNote
from agent.llm import LimitReached, image_block
from agent.schemas import SiteFile

log = logging.getLogger(__name__)
LIGHT, DARK = "#ffffff", "#1d1916"  # the two plates
LOST = .15  # the share of the outline that may be lost in the ground
SYSTEM = ("You read a logo. Return the words written in it, exactly as they are spelled, in reading order, and nothing else: no "
          "description, no guess. Empty when there are no words or you can't read them with certainty.")


class LogoWords(BaseModel):
    """What is written in a logo (agent/food/logo.py)."""

    words: str = Field(default="", description="The words in the logo as they are spelled; empty when none or unsure")


def _hex(p) -> str:
    return "#%02x%02x%02x" % tuple(p[:3])


def _pixels(im: Image.Image):
    return zip(*[iter(im.tobytes())] * len(im.getbands()))


def _ground(im: Image.Image) -> str:
    """The one colour an opaque logo stands on, or "" when its border has several."""
    small = im.convert("RGB").resize((100, 100))
    px = small.load()
    edge = [px[x, y] for x in range(100) for y in range(100) if x < 2 or x > 97 or y < 2 or y > 97]
    middle = tuple(sorted(c[n] for c in edge)[len(edge) // 2] for n in range(3))
    same = sum(max(abs(a - b) for a, b in zip(c, middle)) <= 14 for c in edge)
    return _hex(middle) if same >= .94 * len(edge) else ""


def _edges(im: Image.Image) -> list[tuple[str, float]]:
    """The colours along the outline of a logo without a background, each with its share."""
    small = im.copy()
    small.thumbnail((320, 320))
    alpha = small.getchannel("A")
    solid = alpha.point(lambda v: 255 if v >= 200 else 0)
    outside = alpha.point(lambda v: 255 if v < 60 else 0).filter(ImageFilter.MaxFilter(5))
    rim = ImageChops.multiply(solid, outside)
    if not rim.getbbox():  # thin strokes, all of them soft
        rim = solid if solid.getbbox() else alpha.point(lambda v: 255 if v >= 60 else 0)
    found = Counter(tuple(v & 0xF0 | 8 for v in p) for p, on in zip(_pixels(small.convert("RGB")), rim.tobytes()) if on)
    total = sum(found.values())
    return [(_hex(c), round(n / total, 3)) for c, n in found.most_common(12)] if total else []


def _colour(im: Image.Image) -> str:
    """The logo's strong colour, or "" for a black, white or grey one."""
    small = im.convert("RGBA")
    small.thumbnail((120, 120))
    found: Counter = Counter()
    for r, g, b, a in _pixels(small):
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if a >= 200 and s >= .4 and v >= .25:
            found[round(h * 24) % 24] += 1
    if not found or sum(found.values()) < .04 * small.width * small.height:
        return ""
    return _hex(tuple(round(c * 255) for c in colorsys.hsv_to_rgb(found.most_common(1)[0][0] / 24, .7, .6)))


def _trimmed(im: Image.Image, ground: str) -> Image.Image:
    """Without the empty margin many logo files have, which would make the logo tiny."""
    if im.mode == "RGBA" and not ground:
        box = im.getchannel("A").point(lambda v: 255 if v > 12 else 0).getbbox()
    elif ground:
        rgb = im.convert("RGB")
        box = ImageChops.difference(rgb, Image.new("RGB", rgb.size, ground)).convert("L").point(lambda v: 255 if v > 22 else 0).getbbox()
    else:
        box = None
    if not box or (box[2] - box[0]) * (box[3] - box[1]) > .9 * im.width * im.height or min(box[2] - box[0], box[3] - box[1]) < 12:
        return im
    return im.crop(box)


def prepare(f: SiteFile, note: ImageNote) -> tuple[SiteFile, ImageNote, Logo]:
    """The logo's file without its empty margin, and what the pages need to know of it."""
    data = base64.b64decode(f.content)
    with Image.open(io.BytesIO(data)) as opened:
        im = opened.convert("RGBA" if opened.mode in ("RGBA", "LA", "P") else "RGB")
    if im.mode == "RGBA" and im.getchannel("A").getextrema()[0] >= 250:
        im = im.convert("RGB")
    ground = "" if im.mode == "RGBA" else _ground(im)
    cut = _trimmed(im, ground)
    if cut is not im:
        out = io.BytesIO()
        cut.save(out, "WEBP", lossless=True, method=4)
        if out.tell() > max(len(data), 60_000):
            out = io.BytesIO()
            cut.save(out, "WEBP", quality=90, method=4)
        f = f.model_copy(update={"content": base64.b64encode(out.getvalue()).decode()})
        note = ImageNote(**{**note.as_dict(), "width": cut.width, "height": cut.height, "bytes": out.tell()})
        im = cut
    return f, note, Logo(path=f.path, width=im.width, height=im.height, ground=ground, edges=_edges(im) if im.mode == "RGBA" else [], colour=_colour(im))


def _lost(logo: Logo, ground: str) -> float:
    """The share of the outline nobody would see there. Black on a deep colour needs more contrast than orange on cream."""
    least = 1.9 if ratio(ground, DARK) > ratio(ground, LIGHT) else 3
    return sum(share for colour, share in logo.edges if ratio(colour, ground) < least)


def reads_on(logo: Logo, ground: str) -> bool:
    return _lost(logo, ground) <= LOST


def plate(logo: Logo, ground: str) -> str:
    """The plate the logo needs on a page colour, or "" when it stands well without one. A logo with a background of its
    own gets more of that same colour around it, so it never looks like a pasted box."""
    if not logo.edges:  # not see-through
        return "" if not logo.ground or _near(logo.ground, ground) else logo.ground
    if reads_on(logo, ground):
        return ""
    return min((LIGHT, DARK), key=lambda p: _lost(logo, p))


def _near(a: str, b: str) -> bool:
    return all(abs(int(a[n:n + 2], 16) - int(b[n:n + 2], 16)) <= 6 for n in (1, 3, 5))


def size(logo: Logo, area: float, tallest: int, widest: int) -> tuple[int, int]:
    """Width and height in px: a wide logo and a square one look equally large, and both keep their proportions."""
    shape = logo.width / logo.height
    h = min(tallest, (area / shape) ** .5, widest / shape)
    return max(1, round(h * shape)), max(1, round(h))


def _letters(text: str) -> str:
    return re.sub(r"[\W_]+|\b(?:and|und|et|y|и|և)\b", "", (text or "").casefold().replace("&", " "))


def says(name: str, words: str) -> bool:
    """Whether the whole business name is written in the logo."""
    return len(_letters(name)) >= 2 and _letters(name) in _letters(words)


def read(llm, model: str, f: SiteFile, logo: Logo, name: str) -> bool:
    """Does the logo contain the business name? One look by the vision model; no clear answer is a no, and the name stays as text."""
    try:
        with Image.open(io.BytesIO(base64.b64decode(f.content))) as opened:
            im = opened.convert("RGBA")
        im.thumbnail((768, 768))
        sheet = Image.new("RGBA", (im.width + 48, im.height + 48), logo.ground or plate(logo, LIGHT) or LIGHT)
        sheet.alpha_composite(im, (24, 24))
        out = io.BytesIO()
        sheet.convert("RGB").save(out, "JPEG", quality=88)
        content = [{"text": "Which words are written in this logo?"}, image_block(out.getvalue(), "jpeg")]
        words = str(llm.chat(model, SYSTEM, [{"role": "user", "content": content}], LogoWords).get("words") or "")
    except LimitReached:
        raise
    except Exception as exc:  # the name as text is always right
        log.warning("food.logo_unread error=%s", type(exc).__name__)
        return False
    found = says(name, words)
    log.info("food.logo says_name=%s", found)
    return found
