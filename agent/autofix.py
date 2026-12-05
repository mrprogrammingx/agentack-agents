"""Fixes made in code, before the checks, so a simple mistake doesn't cost a whole Builder round.

- a copyright year that isn't this year becomes this year;
- a logo the person did not upload: the file is removed, an <img> showing it becomes the name in type;
- a page without a web font gets a Google Fonts <link> for the fonts its CSS already names
  (the base.css defaults if it names none);
- <span class="icon" data-icon="NAME"> gets that icon from our set (agent/design/icons.py).
Anything not fixed here is still caught by quality.check_quality and goes back to the Builder.
"""

import re
from datetime import date
from urllib.parse import quote_plus

from agent.checks import FONT_HOSTS, extension, resolve
from agent.design.icons import svg as icon_svg
from agent.quality import _LOGO_WORD
from agent.schemas import SiteFile

BASE_CSS = "base.css"
DEFAULT_FONTS = ("Fraunces", "Inter")
_GENERIC = {
    "serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-sans-serif", "ui-serif",
    "ui-monospace", "-apple-system", "blinkmacsystemfont", "segoe ui", "roboto", "helvetica", "helvetica neue",
    "arial", "georgia", "times new roman", "times", "inherit", "initial", "var", "apple color emoji",
}
_YEAR = re.compile(r"((?:©|&copy;|\(c\)|copyright)\s*(?:\d{4}\s*(?:-|–|&ndash;)\s*)?)(\d{4})", re.I)
_IMG = re.compile(r"<img\b[^>]*>", re.I)
_ATTR = re.compile(r"""\b(src|alt|class|id)\s*=\s*(["'])(.*?)\2""", re.I | re.S)
_FONT_VAR = re.compile(r"--font-(?:heading|body)\s*:\s*([^;}{]+)", re.I)
_FONT_FAMILY = re.compile(r"font-family\s*:\s*([^;}{]+)", re.I)
# An element carrying data-icon="NAME", with whatever the model put inside it (no nested span/div/i).
_ICON_EL = re.compile(
    r"""<(span|div|i)\b([^>]*\bdata-icon\s*=\s*["']([a-z0-9-]+)["'][^>]*)>(.*?)</\1>""", re.I | re.S
)
_HAS_FONT_LINK = re.compile(r"<link\b[^>]*https://(?:%s)/" % "|".join(map(re.escape, FONT_HOSTS)), re.I)


def autofix(
    files: list[SiteFile], *, site_name: str, logos: set[str], uploaded: set[str], today: date | None = None
) -> tuple[list[SiteFile], list[str]]:
    """The fixed files and one line per kind of fix made (for the log)."""
    year = (today or date.today()).year
    notes: list[str] = []
    removed = {
        f.path for f in files
        if _LOGO_WORD.search(f.path.rsplit("/", 1)[-1]) and f.path not in logos and f.path not in uploaded
    }
    if removed:
        notes.append("removed logo files the person did not upload")
    kept = [f for f in files if f.path not in removed]
    css_text = "\n".join(f.content for f in kept if f.encoding == "utf8" and extension(f.path) == "css")
    fonts = _named_fonts(css_text)
    out: list[SiteFile] = []
    for f in kept:
        if f.encoding != "utf8" or extension(f.path) != "html":
            out.append(f)
            continue
        html = _YEAR.sub(lambda m: m.group(1) + str(year), f.content)
        if html != f.content:
            notes.append("set the copyright year")
        before = html
        html = _IMG.sub(lambda m: _logo_img(m.group(0), f.path, logos, site_name), html)
        if html != before:
            notes.append("replaced a logo the person did not upload with the name")
        before = html
        html = _ICON_EL.sub(_fill_icon, html)
        if html != before:
            notes.append("drew the icons from our set")
        if not _HAS_FONT_LINK.search(html) and "</head>" in html.lower():
            link = f'<link rel="stylesheet" href="{font_link(fonts)}">'
            html = re.sub(r"</head>", link + "</head>", html, count=1, flags=re.I)
            notes.append("added the web-font link")
        out.append(f.model_copy(update={"content": html}) if html != f.content else f)
    if not fonts and any(n == "added the web-font link" for n in notes):
        out = _use_default_fonts(out)
    return out, list(dict.fromkeys(notes))


def font_link(families: list[str]) -> str:
    families = families or list(DEFAULT_FONTS)
    parts = "&".join(f"family={quote_plus(name)}:wght@400;600;700" for name in families[:2])
    return f"https://fonts.googleapis.com/css2?{parts}&display=swap"


def _named_fonts(css: str) -> list[str]:
    """Web-font names the CSS uses: from --font-heading/--font-body first, then font-family rules."""
    names: list[str] = []
    for pattern in (_FONT_VAR, _FONT_FAMILY):
        for m in pattern.finditer(css):
            first = m.group(1).split(",")[0].strip().strip("'\"")
            if first and first.lower() not in _GENERIC and not first.lower().startswith("var("):
                names.append(first)
        if names:
            break
    return list(dict.fromkeys(names))[:2]


def _use_default_fonts(files: list[SiteFile]) -> list[SiteFile]:
    """The CSS named no web font: point base.css's font tokens at the default pair it now loads."""
    rule = f"\n:root {{ --font-heading: \"{DEFAULT_FONTS[0]}\", Georgia, serif; --font-body: \"{DEFAULT_FONTS[1]}\", system-ui, sans-serif; }}\n"
    out = []
    for f in files:
        if f.path == "styles.css" and f.encoding == "utf8":
            f = f.model_copy(update={"content": f.content + rule})
        out.append(f)
    return out


def _fill_icon(m: re.Match) -> str:
    tag, attrs, name = m.group(1), m.group(2), m.group(3).lower()
    drawn = icon_svg(name)
    if drawn is None:
        return m.group(0)  # an unknown name: quality.check_quality reports it
    classes = re.search(r"""\bclass\s*=\s*(["'])(.*?)\1""", attrs, re.I | re.S)
    if classes is None:
        attrs += ' class="icon"'
    elif "icon" not in classes.group(2).split():
        attrs = attrs[: classes.start(2)] + "icon " + attrs[classes.start(2):]
    return f"<{tag}{attrs}>{drawn}</{tag}>"


def _logo_img(tag: str, page: str, logos: set[str], site_name: str) -> str:
    attrs = {m.group(1).lower(): m.group(3) for m in _ATTR.finditer(tag)}
    src = attrs.get("src", "")
    if not _LOGO_WORD.search(" ".join(attrs.values())) or resolve(page, src) in logos:
        return tag
    name = re.sub(r"[<>&\"]", "", site_name).strip()
    return f'<span class="brand-name">{name}</span>' if name else ""
