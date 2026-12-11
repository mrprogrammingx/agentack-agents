"""Web fonts by writing system: only Google Fonts families that contain that script's letters.

A site's language decides its script; a font without those letters makes the browser fall back to
a system font, so autofix swaps such a font for the script's default pair.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Script:
    name: str
    fonts: tuple[str, ...]  # families on Google Fonts that cover this script, headings and text
    heading: str  # default heading font
    body: str  # default text font
    rtl: bool = False


SCRIPTS: dict[str, Script] = {
    "latin": Script("latin", (), "Fraunces", "Inter"),
    # Persian and Arabic. Vazirmatn is made for Persian; Lalezar is a Persian display face.
    "arabic": Script(
        "arabic",
        ("Vazirmatn", "Lalezar", "Noto Naskh Arabic", "Noto Sans Arabic", "Markazi Text", "IBM Plex Sans Arabic"),
        "Vazirmatn",
        "Vazirmatn",
        rtl=True,
    ),
    "armenian": Script("armenian", ("Noto Serif Armenian", "Noto Sans Armenian"), "Noto Serif Armenian", "Noto Sans Armenian"),
    # Russian, Ukrainian and other Cyrillic languages.
    "cyrillic": Script(
        "cyrillic",
        ("Playfair Display", "Lora", "PT Serif", "Montserrat", "Inter", "Manrope", "Rubik", "Roboto",
         "Open Sans", "PT Sans", "Fira Sans", "Raleway", "Unbounded", "Nunito"),
        "Playfair Display",
        "Inter",
    ),
}

# Families known to carry the zero-width non-joiner (U+200C), which Persian uses inside words
# ("تجربه‌ای"): the browser's shaper stops the join at it in any font, but a font made for Persian also
# spaces it correctly. The Persian defaults must be on this list (tests/test_fonts.py).
ZWNJ_FONTS = frozenset({"Vazirmatn", "Noto Naskh Arabic", "Noto Sans Arabic", "IBM Plex Sans Arabic"})

_LANGUAGES = {
    "arabic": {"fa", "ar", "ur", "ps", "ckb", "persian", "farsi", "arabic", "urdu", "pashto"},
    "armenian": {"hy", "armenian"},
    "cyrillic": {"ru", "uk", "be", "bg", "sr", "mk", "kk", "ky", "tg", "mn",
                 "russian", "ukrainian", "belarusian", "bulgarian", "serbian", "macedonian", "kazakh"},
}


def script_for(language: str) -> Script:
    """The script of a language given as a code ("fa", "ru-RU") or a name ("Persian")."""
    key = (language or "").strip().lower().replace("_", "-")
    for name, codes in _LANGUAGES.items():
        if key in codes or key.split("-")[0] in codes:
            return SCRIPTS[name]
    return SCRIPTS["latin"]


def covers(script: Script, family: str) -> bool:
    """True if `family` has the script's letters (any web font will do for Latin)."""
    return script.name == "latin" or family.strip().strip("'\"").lower() in {f.lower() for f in script.fonts}


def describe() -> str:
    """The font choices per script, for the prompts."""
    lines = []
    for s in SCRIPTS.values():
        if s.name == "latin":
            continue
        lines.append(f"- {s.name.capitalize()}{' (right to left)' if s.rtl else ''}: {', '.join(s.fonts)}.")
    return "\n".join(lines)
