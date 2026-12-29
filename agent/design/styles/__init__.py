"""The design styles of a site we build: one shared core (base.css) and a small layer per style.

A site's published base.css is the core, then styles/shared.css, then styles/<style>.css, with the style named
on its first line. A site without that line was built before styles ("classic"): it keeps the core alone,
which is how it looked. styles/<style>.md tells the Builder the page structure the layer is written for.
"""

import re
from pathlib import Path

from agent.schemas import SiteFile

_DESIGN = Path(__file__).parent.parent
_HERE = Path(__file__).parent

STYLES = ("clinic", "shop", "local", "portfolio", "event")
DEFAULT = "clinic"
# What the Reviewer is told, so it doesn't ask one style for another's pieces.
REVIEWER_NOTES = {
    "clinic": "Calm and light: text with the photo beside it, numbered steps and plain service rows rather than icon cards.",
    "shop": "Image-led: with products, a short coloured intro and then the product grid; a card without a price, button or picture is right when the person gave none, and no product grid at all is right when the person named no products (fail a grid of products they never named). With none: a large photo first screen, a grid of stock photos (.tiles, captioned with kinds the person named, or with no captions at all when they named none: that is right, not missing words), number cards for the steps and a strong order band; they are not products.",
    "local": "Menu-style lists, not cards; dotted price lines only where there are prices; the photo beside or under the words is right; a plain colour first screen is right without a photo.",
    "portfolio": "Editorial: very large type, numbered work entries with thin rules, few boxes and much space on purpose; no icons needed.",
    "event": "A poster: a very large headline, then the date and place; few, short sections in different shapes; no cards or icons; a drawn pattern (data-motif) instead of a photo is right.",
}
_CORE = (_DESIGN / "base.css").read_text(encoding="utf-8")
_SHARED = (_HERE / "shared.css").read_text(encoding="utf-8")
_NEWEST = (_HERE / "look2.css").read_text(encoding="utf-8")
_LOOK3 = (_HERE / "look3.css").read_text(encoding="utf-8")
# look3's buttons: a pill, or soft corners where the style is more sober.
BUTTON_SHAPE = {"local": "999px", "shop": "999px", "event": "999px", "clinic": "12px", "portfolio": "8px"}
_LAYERS = {s: (_HERE / f"{s}.css").read_text(encoding="utf-8") for s in STYLES}
_PROMPTS = {s: (_HERE / f"{s}.md").read_text(encoding="utf-8") for s in STYLES}
# The shop style's three palettes, by the shop's mood (the Planner picks one; shop.md and the Planner's prompt list them).
# Each passes AA (4.5:1) for text, muted text and links on bg, surface, tint and the hero's two tints, for on-accent on
# accent, on-accent-2 on accent-2, and on-dark and on-dark-muted on dark (tests/test_shop_redesign.py).
SHOP_PALETTES: dict[str, dict[str, str]] = {
    "warm": {"bg": "#fbf6ef", "surface": "#ffffff", "tint": "#f5e8d8", "ink": "#2a1c14", "muted": "#66503f",
             "accent": "#a63d17", "on-accent": "#ffffff", "accent-2": "#f0b445", "on-accent-2": "#2a1c14",
             "dark": "#2a1c14", "on-dark": "#fbf6ef", "on-dark-muted": "#dccbbb"},
    "fresh": {"bg": "#f4faf6", "surface": "#ffffff", "tint": "#e1f0e7", "ink": "#0f241c", "muted": "#45594f",
              "accent": "#0a6a4d", "on-accent": "#ffffff", "accent-2": "#ff9f80", "on-accent-2": "#0f241c",
              "dark": "#0f2a21", "on-dark": "#f1f8f4", "on-dark-muted": "#b8cec4"},
    "bold": {"bg": "#f7f6fc", "surface": "#ffffff", "tint": "#eae8fb", "ink": "#16142c", "muted": "#514f6b",
             "accent": "#4a2bd1", "on-accent": "#ffffff", "accent-2": "#ff5f8f", "on-accent-2": "#16142c",
             "dark": "#16142c", "on-dark": "#f7f6fc", "on-dark-muted": "#c6c3de"},
}
SHOP_MOODS = {"warm": "handmade, home, food gifts, candles, ceramics: earthy and cosy",
              "fresh": "plants, beauty, kids, everyday goods: light and clean",
              "bold": "fashion, gadgets, accessories, young buyers: strong and playful"}


def palette_css(mood: str) -> str:
    """The `:root` tokens of one shop palette, as a site's styles.css writes them."""
    return ":root { " + " ".join(f"--{k}: {v};" for k, v in SHOP_PALETTES[mood].items()) + " }"


def shop_palettes_text() -> str:
    """The three palettes as the Planner and the Builder read them."""
    lines = [f"- `{mood}` ({SHOP_MOODS[mood]}): " + ", ".join(f"{k} {v}" for k, v in p.items())
             for mood, p in SHOP_PALETTES.items()]
    return ("\n## Shop palettes (style `shop`)\nPick the one that fits the shop's mood and use exactly its colours: "
            "one strong accent (buttons, links, numbers) and one secondary colour (accent-2: the eyebrow chip and "
            "the hero's tint), with the text colours that pass contrast on them.\n" + "\n".join(lines) + "\n")


_PROMPTS["shop"] += shop_palettes_text()
_MARK = re.compile(r"\A/\* agentack-style: ([a-z]+) \*/")
_LOOK2 = "/* agentack-look: 2 */"
_LOOK_3 = "/* agentack-look: 3 */"


def css(style: str = "", look: int = 1) -> str:
    """The base.css of a site in `style`; the core alone for "" (or anything unknown). `look` 3 is what new sites get
    (look2.css and look3.css on top); a site built before keeps its own, so a small change never redraws it."""
    if style not in STYLES:
        return _CORE
    if look < 2:
        return f"/* agentack-style: {style} */\n{_CORE}\n{_SHARED}\n{_LAYERS[style]}"
    newest = f"/* agentack-style: {style} */\n{_LOOK2}\n{_CORE}\n{_SHARED}\n{_LAYERS[style]}\n{_NEWEST}"
    if look < 3:
        return newest
    return f"{newest.replace(_LOOK2, _LOOK_3, 1)}\n{_LOOK3}\n:root {{ --button-shape: {BUTTON_SHAPE[style]}; }}\n"


def look_of(files: list[SiteFile]) -> int:
    """3 for a site with the header and buttons of look3.css, 2 for one with look2.css, else 1."""
    head = next((f.content[:200] for f in files if f.path == "base.css" and f.encoding == "utf8"), "")
    return 3 if _LOOK_3 in head else 2 if _LOOK2 in head else 1


def prompt(style: str) -> str:
    return _PROMPTS.get(style, "")


def of_site(files: list[SiteFile]) -> str:
    """The style a site was built in, "" for one from before styles."""
    for f in files:
        if f.path == "base.css" and f.encoding == "utf8" and (m := _MARK.match(f.content)):
            return m.group(1) if m.group(1) in STYLES else ""
    return ""


def choose(planned: str, request: str, current: str | None = None) -> str:
    """The style to build in. New site (`current` is None): the Planner's, else the default. Follow-up: the
    site's own `current` style, unless the Planner names another AND the person's words ask for another look."""
    planned = (planned or "").strip().lower()
    if current is None:
        if sells_goods(request):
            return "shop"
        return planned if planned in STYLES else DEFAULT
    if planned in STYLES and planned != current and asks_new_look(request):
        return planned
    return current


# ---- goods with prices are a shop, whatever the Planner says ------------------------------------------------

_PRICED = re.compile(
    r"[$€£֏₽]\s?\d|[\d۰-۹][\d۰-۹.,٬]*\s?(?:[$€£֏₽]|AMD|USD|EUR|درام|تومان|دلار|руб|драм|դրամ)", re.IGNORECASE)
_SELLS = re.compile(r"\b(?:shop|store|we sell|selling|boutique)\b|فروشگاه|فروش|می ?فروشیم|магазин|продаём|продаем|متجر|خانوت|խանութ|tienda|boutique|laden|mağaza", re.IGNORECASE)
_FOOD_OR_SERVICE = re.compile(
    r"\b(?:bakery|bakeries|cafe|café|coffee shop|restaurant|bar|pizzeria|bistro|bread|salon|barber|clinic|menu)\b|"
    r"نانوایی|رستوران|کافه|قنادی|شیرینی|سالن|آرایشگاه|منو|пекарн|ресторан|кафе|салон|مخبز|مطعم|مقهى|հացատուն|ռեստորան|սրճարան", re.IGNORECASE)


def sells_goods(text: str) -> bool:
    """True for a shop's request: it says it sells, names at least two prices, and is no food place or salon."""
    text = (text or "").replace("\u200c", " ")
    return bool(_SELLS.search(text)) and len(_PRICED.findall(text)) >= 2 and not _FOOD_OR_SERVICE.search(text)


# ---- does the person ask for a different look? -----------------------------------------------------------
# Deliberately narrow: a miss keeps the site as it is (they can say it again), a false hit rebuilds it.
# A change word and a design word close together, in one sentence, with no "don't" and no colour or font
# between them. "Make it nicer" has no design word to change; "change the colour" none either.

_DESIGN_WORD = (
    r"(?<![^\W\d_])(?:design|layout|style|look|template|theme|appearance|"
    r"(?:طرح|طراحی|ظاهر|قالب|استایل|سبک|دیزاین|چیدمان)(?:ش|شو|ی)?|"
    r"(?:ال)?(?:تصميم|مظهر|شكل|قالب|نمط)(?:ه|ها)?|"
    r"дизайн\w*|стил[ьяюе]\w*|макет\w*|шаблон\w*|вид|оформлени\w*|вигляд\w*|"
    r"դիզայն\w*|ոճ\w*|տեսք\w*|ձևավորում\w*|"
    r"diseño|estilo|apariencia|plantilla|apparence|mise en page|modèle|aussehen|stil|vorlage|gestaltung|"
    r"visual|aparência|modelo|aspetto|stile|grafica|tasarım\w*|görünüm\w*|stil\w*|şablon\w*)(?![^\W\d_])"
)
_CHANGE_WORD = (
    r"(?<![^\W\d_])(?:change|different|another|new|switch|replace|redo|"
    r"عوض|تغییر|تغيير|متفاوت|دیگه|دیگر|جدید|"
    r"(?:ال)?(?:مختلف|جديد)(?:ة)?|غير|غيّر|بدل|اخر|آخر|أخرى|اخرى|"
    r"измени\w*|поменя\w*|смени\w*|друг\w*|нов(?:ый|ую|ое|ая)|зміни\w*|інш\w*|"
    r"փոխ\w*|ուրիշ|այլ|նոր|"
    r"cambi\w*|otro|otra|distint[oa]|diferente|nuevo|nueva|chang\w*|autre|différent\w*|nouveau|nouvelle|"
    r"änder\w*|ander\w*|neue\w*|mud[ae]\w*|outr[oa]|nov[oa]|divers[oa]|nuov[oa]|altr[oa]|"
    r"değiştir\w*|farklı|başka|yeni)(?![^\W\d_])"
)
_REDO = r"(?<![^\W\d_])(?:redesign|restyle|rediseñ\w*|redessin\w*|reformul\w* le design|بازطراحی|переделай\w* дизайн)"
_NOT = re.compile(
    r"(?<![^\W\d_])(?:don'?t|do not|dont|not|keep|without|never|no|نکن|نده|نشه|نشود|بدون|لا|دون|не|без|մի|առանց|"
    r"sin|pas|sans|nicht|ohne|não|sem|non|senza)(?![^\W\d_])|değiştirme(?!\w)",
    re.IGNORECASE,
)
_OTHER = re.compile(r"colou?r|font|text|photo|picture|image|logo|رنگ|فونت|متن|عکس|لون|خط|صور|цвет|шрифт|текст|фото|"
                    r"գույն|color|couleur|farbe|cor\b|colore|renk|yazı", re.IGNORECASE)
_PAIR = re.compile(rf"{_CHANGE_WORD}.{{0,30}}?{_DESIGN_WORD}|{_DESIGN_WORD}.{{0,30}}?{_CHANGE_WORD}|{_REDO}", re.IGNORECASE)


def asks_new_look(text: str) -> bool:
    text = re.sub("[ً-ْ]", "", text or "").replace("‌", " ").replace("’", "'")
    for sentence in re.split(r"[.!?؟\n;؛։]+", text):
        for m in _PAIR.finditer(sentence):
            around = sentence[max(0, m.start() - 16): m.end() + 8]
            words = sentence[: m.start()].split()[-1:]  # "رنگ طراحی", "the design colour": the colour, not the design
            after = re.match(r"\s+(\S+)", sentence[m.end():])
            beside = " ".join(words + ([after.group(1)] if after else []))
            if not _NOT.search(around) and not _OTHER.search(m.group(0) + " | " + beside):
                return True
    return False
