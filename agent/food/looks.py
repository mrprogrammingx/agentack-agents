"""The three looks: their colours and fonts, the owner's own colour, and which look a place may have."""

import colorsys
import hashlib
import re

from agent.contrast_fix import _hex, _rgb, ratio
from agent.design.fonts import script_for

# accent: the fill of buttons and bands; accent-ink: the accent as small text on the page; on-*: text on a fill.
PALETTES = {
    "morning": {"bg": "#fbf4e8", "surface": "#fffcf6", "tint": "#f3e2c6", "ink": "#2b190f", "muted": "#69503e",
                "accent": "#ab3f1a", "on-accent": "#fff8ee", "accent-ink": "#a23a16", "pop": "#f2b544",
                "deep": "#2f1b0f", "on-deep": "#fbf0dc", "on-deep-muted": "#d9c2a3", "line": "#e2cfae"},
    "garden": {"bg": "#f4f6ea", "surface": "#ffffff", "tint": "#e0e9d0", "ink": "#122a1d", "muted": "#48604f",
               "accent": "#24603d", "on-accent": "#f6faf0", "accent-ink": "#24603d", "pop": "#f6ab8b",
               "deep": "#15382a", "on-deep": "#eef5e6", "on-deep-muted": "#b3cbb9", "line": "#cbd9bd"},
    "evening": {"bg": "#15100d", "surface": "#1f1815", "tint": "#261d18", "ink": "#fbf3e6", "muted": "#e0d3c0",
                "accent": "#e0a95f", "on-accent": "#1c1208", "accent-ink": "#f0c084", "pop": "#6e2130",
                "deep": "#0c0908", "on-deep": "#fbf3e6", "on-deep-muted": "#e0d3c0", "line": "#54443a"},
}

# Each look in several strong colours, so two places side by side don't look alike. The first is the look's own. The
# poster is the accent in the light looks and `pop` in the dark one. The morning look's page is warm cream, so its tints are warm
# too, also beside a blue or green accent: a cool blue disc on cream looked like a mistake.
TONES: dict[str, dict[str, dict[str, str]]] = {
    "morning": {
        "terracotta": {},
        "saffron": {"accent": "#f0ae2e", "on-accent": "#2b190f", "pop": "#c4431f", "tint": "#fae5b4", "deep": "#3a210a", "line": "#e8cf96"},
        "cobalt": {"accent": "#2447a3", "on-accent": "#fff8ee", "pop": "#f6b93f", "tint": "#f5e4c3", "deep": "#14234d", "line": "#e3d0a9", "on-deep-muted": "#b9c4e0"},
        "petrol": {"accent": "#0e5d64", "on-accent": "#fff8ee", "pop": "#f79a68", "tint": "#f6dfcb", "deep": "#0a3237", "line": "#e5cdb6", "on-deep-muted": "#a9c9c8"},
        "berry": {"accent": "#8b2150", "on-accent": "#fff8ee", "pop": "#f5a9a8", "tint": "#f6dddb", "deep": "#3b0f25", "line": "#e6c3c3", "on-deep-muted": "#dfb9c6"},
        "olive": {"accent": "#5a6120", "on-accent": "#fffaea", "pop": "#f4c552", "tint": "#e9e7c6", "deep": "#2a2d10", "line": "#d2d1a6", "on-deep-muted": "#cfcfa4"},
    },
    "garden": {
        "forest": {},
        "lemon": {"accent": "#f4d03f", "on-accent": "#122a1d", "pop": "#2c7a4b", "tint": "#f7edb8", "deep": "#15382a", "line": "#e2d893"},
        "lagoon": {"accent": "#106a8c", "on-accent": "#f6fbfd", "pop": "#f8d557", "tint": "#d4e7ec", "deep": "#0c3446", "line": "#b5d2da", "on-deep-muted": "#a9cad8"},
        "lilac": {"accent": "#5d4198", "on-accent": "#fbf8ff", "pop": "#cbde6c", "tint": "#e5def2", "deep": "#291b4b", "line": "#cfc4e4", "on-deep-muted": "#c6b9e2"},
        "rose": {"accent": "#f49bab", "on-accent": "#3a0f1e", "pop": "#2c6b4a", "tint": "#fbe0e3", "deep": "#45162a", "line": "#efc6cc", "on-deep-muted": "#e5b9c5"},
    },
    "evening": {  # the field is a deep colour; the accent, a light metal or stone, draws on it
        "burgundy": {},
        "emerald": {"pop": "#0f4b3d", "accent": "#e7c57f", "accent-ink": "#eed199"},
        "midnight": {"pop": "#1f3168", "accent": "#f1b78d", "accent-ink": "#f4c5a3"},
        "aubergine": {"pop": "#4d235c", "accent": "#f2a892", "accent-ink": "#f5bba9"},
        "bronze": {"pop": "#74400f", "accent": "#f5cd8f", "accent-ink": "#f7d8a8"},
    },
}

# A colour in the place's own name: "Lemon Tree", "Harbour Café", "Նուռ". Checked before anything else.
_IN_A_NAME = [(colour, re.compile(words, re.I)) for colour, words in (
    ("yellow", r"\blemon|\bhoney|\bsun|\bgold|\bsaffron|\bmustard|\bcitr|\bcorn\b|лимон|мёд|мед\b|солн|золот|մեղր|արև|ոսկ|لیمو|عسل|آفتاب|خورشید|زعفران|شمس|ذهب|\bsol\b|\bmiel|\blimón"),
    ("blue", r"\bsea|\bharbou?r|\bocean|\bblue|\bmarina|\bbay\b|\briver|\blake|\bwave|\bsky\b|\bmar\b|\bazul|\bbleu|море|морс|голуб|син|ծով|կապույտ|գետ|دریا|آبی|بحر|أزرق|\bdeniz|\bmavi"),
    ("green", r"\bgarden|\bolive|\bmint|\bgreen|\bforest|\bherb|\bleaf|\bfern|\bjuniper|\blinden|\bbasil|\bmatcha|сад|зел[её]н|мят|олив|այգի|կանաչ|باغ|سبز|زیتون|نعنا|حديقة|أخضر|زيتون|\bverde|\bjard"),
    ("red", r"\bberr|\bcherr|\bplum|\bros[ea]|\bgrape|\bvine|\bwine|\bpomegranate|\bruby|\bvelvet|вин|вишн|роз|гранат|նուռ|նռն|վարդ|գինի|انار|گل سرخ|انگور|رمان|ورد|عنب"),
    ("earth", r"\borange|\bapricot|\bpumpkin|նարնջ|نارنج|\bember|\bfire|\bbrick|\bclay|\bcinder|\bsmoke|\boven|\bcopper|огон|огн|печ|թոնիր|կրակ|تنور|آتش|نار\b|فرن|\bfuego|\bhorno"),
    ("violet", r"\blavender|\blilac|\bviolet|\bfig|\biris|лаванд|сирен|նարդոս|بنفش|یاس|خزامى"),
)]
_BY_COLOUR = {
    "morning": {"yellow": "saffron", "blue": "cobalt", "green": "olive", "red": "berry", "earth": "terracotta", "violet": "berry"},
    "garden": {"yellow": "lemon", "blue": "lagoon", "green": "forest", "red": "rose", "violet": "lilac"},
    "evening": {"yellow": "bronze", "blue": "midnight", "green": "emerald", "red": "burgundy", "earth": "bronze", "violet": "aubergine"},
}
# What suits a kind of place (its drawn shape, shapes.pick), at least four each; the others suit any.
_BY_KIND = {
    "wheat": ("terracotta", "saffron", "cobalt", "petrol", "olive"), "cup": ("petrol", "cobalt", "saffron", "berry", "olive"),
    "flame": ("terracotta", "petrol", "berry", "olive", "burgundy", "bronze", "emerald", "midnight"), "glass": ("berry", "petrol", "cobalt", "olive", "burgundy", "aubergine", "midnight", "emerald"),
}


def pick_tone(look: str, shape: str = "", name: str = "", said: str = "", logo: str = "") -> str:
    """The look's colour set for a place: the logo's own colour, else one its name tells of, else one that suits its
    kind, chosen by all its words, so that two cafés rarely get the same."""
    tones = TONES[look]
    if logo and (near := _nearest(look, logo)):
        return near
    told = [(m.start(), c) for c, words in _IN_A_NAME if (m := words.search(name or "")) and c in _BY_COLOUR[look]]
    if told:
        return _BY_COLOUR[look][min(told)[1]]
    fits = [x for x in _BY_KIND.get(shape, ()) if x in tones]
    fits = fits if len(fits) >= 4 else list(tones)
    return fits[int(hashlib.sha256(f"{name}|{said}".casefold().encode()).hexdigest(), 16) % len(fits)]


def _nearest(look: str, colour: str) -> str:
    hue = lambda c: colorsys.rgb_to_hsv(*(v / 255 for v in _rgb(c)))[0]  # noqa: E731
    far = {name: min(d := abs(hue({**PALETTES[look], **t}["pop" if look == "evening" else "accent"]) - hue(colour)), 1 - d)
           for name, t in TONES[look].items()}
    best = min(far, key=far.get)
    return best if far[best] <= .09 else ""


# look -> script -> (heading family, its weights, text family, its weights, heading weight, heading letter-spacing)
_FONTS = {
    "latin": {"morning": ("Fraunces", "opsz,wght@9..144,500;9..144,600", "Figtree", "wght@400;500;700", 550, "-.022em"),
              "garden": ("Bricolage Grotesque", "opsz,wght@12..96,600;12..96,700", "DM Sans", "wght@400;500;700", 650, "-.032em"),
              "evening": ("Cormorant Garamond", "ital,wght@0,400;0,500;1,400", "Jost", "wght@300;400;500", 500, "-.01em")},
    "cyrillic": {"morning": ("Lora", "wght@500;600", "Nunito", "wght@400;600;700", 550, "-.015em"),
                 "garden": ("Manrope", "wght@600;800", "Inter", "wght@400;500;700", 800, "-.03em"),
                 "evening": ("Playfair Display", "ital,wght@0,400;0,500;1,400", "Raleway", "wght@400;500;600", 400, "-.005em")},
    "armenian": {"morning": ("Noto Serif Armenian", "wght@500;600", "Noto Sans Armenian", "wght@400;500;700", 600, "-.01em"),
                 "garden": ("Noto Sans Armenian", "wght@400;500;700;800", "Noto Sans Armenian", "wght@400;500;700;800", 800, "-.02em"),
                 "evening": ("Noto Serif Armenian", "wght@300;400", "Noto Sans Armenian", "wght@300;400;500", 350, "0")},
    "arabic": {"morning": ("Lalezar", "", "Vazirmatn", "wght@400;500;700", 400, "0"),
               "garden": ("Vazirmatn", "wght@400;500;700;800", "Vazirmatn", "wght@400;500;700;800", 800, "0"),
               "evening": ("Markazi Text", "wght@500;600", "Vazirmatn", "wght@300;400;500", 500, "0")},
}


def fonts(look: str, language: str) -> tuple[str, str, int, str, str]:
    """(heading family, text family, heading weight, heading letter-spacing, the stylesheet's address)."""
    head, head_w, body, body_w, weight, spacing = _FONTS[script_for(language).name][look]
    wanted = {head: head_w, body: body_w}
    parts = "&".join(f"family={name.replace(' ', '+')}{':' + w if w else ''}" for name, w in wanted.items())
    return head, body, weight, spacing, f"https://fonts.googleapis.com/css2?{parts}&display=swap"


def _readable(colour: str, on: list[str]) -> str:
    """`colour`, darkened or lightened just until it reads at 4.5:1 on every colour of `on`."""
    worst = lambda c: min(ratio(c, b) for b in on)  # noqa: E731
    if worst(colour) >= 4.5:
        return colour
    target = max(("#000000", "#ffffff"), key=worst)
    for step in range(1, 21):
        mixed = _hex(tuple(a + (b - a) * step / 20 for a, b in zip(_rgb(colour), _rgb(target))))
        if worst(mixed) >= 4.5:
            return mixed
    return target


def palette(look: str, colour: str = "", tone: str = "") -> dict[str, str]:
    """The look's colours in one of its tones; with the owner's `colour` as the accent instead, its text colours chosen
    to stay readable. `field` and `on-field` are the poster's."""
    p = dict(PALETTES[look])
    if not colour:
        p.update(TONES[look].get(tone, {}))
        if look != "evening" and TONES[look].get(tone):
            p["accent-ink"] = _readable(p["accent"], [p["bg"], p["surface"], p["tint"]])
        return _with_field(p, look)
    colour = colour.lower()
    on = max(("#ffffff", "#17100b"), key=lambda c: ratio(c, colour))
    if ratio(on, colour) < 4.5:  # a middle tone neither reads on: deepen it until white does
        colour, on = _readable(colour, ["#ffffff"]), "#ffffff"
    p.update({"accent": colour, "on-accent": on, "accent-ink": _readable(colour, [p["bg"], p["surface"], p["tint"]]),
              "pop": _hex(tuple(a + (b - a) * .55 for a, b in zip(_rgb(colour), _rgb(p["bg"]))))})
    return _with_field(p, look)


def _with_field(p: dict[str, str], look: str) -> dict[str, str]:
    return {**p, "field": p["pop"], "on-field": p["ink"]} if look == "evening" else {**p, "field": p["accent"], "on-field": p["on-accent"]}


# Dark asked for in words. Narrower than agent/mood.py on purpose: there any "bar" counts, and black tea isn't a colour.
_DARK = re.compile(r"\bdark\b(?!\s+(?:chocolate|roast|rum|beer))|\bblack (?:background|page|site|theme)\b|\bmoody\b|\bnoir\b|"
                   r"темн\w+|тёмн\w+|մութ|داكن|تیره|تاریک", re.I)
# An evening place: a bar, a grill, a steakhouse or fine dining. A plain restaurant, a pizzeria or a family place is
# not, and neither is a juice, coffee or salad bar.
_DAY_BARS = re.compile(r"\b(?:salad|juice|coffee|espresso|snack|milk|sushi|chocolate|breakfast)[ -]bars?\b", re.I)
_EVENING_PLACE = re.compile(
    r"\b(?:bar|cocktails?|grill(?:house|room)?|steak[ -]?house|chophouse|fine[ -]dining)\b|\bбар\b|гриль|стейк-?хаус|"
    r"գինու բար|գրիլ|սթեյք|(?<!\w)بار(?!\w)|استیک|گریل|مشاوي|ستيك", re.I)


def pick_look(planned: str, said: str) -> str:
    """The planned look, but a dark one only where the owner asked for it or the place is an evening place."""
    planned = planned if planned in PALETTES else "morning"
    said = _DAY_BARS.sub(" ", said or "")
    if planned == "evening" and not (_DARK.search(said) or _EVENING_PLACE.search(said)):
        return "morning"
    return planned
