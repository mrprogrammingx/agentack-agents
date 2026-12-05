"""Fixes made in code, before the checks, so a simple mistake doesn't cost a whole Builder round.

- a copyright year that isn't this year becomes this year;
- a logo the person did not upload: the file is removed, an <img> showing it becomes the name in type;
- a page without a web font gets a Google Fonts <link> for the fonts its CSS already names
  (the base.css defaults if it names none);
- <span class="icon" data-icon="NAME"> gets that icon from our set (agent/design/icons.py);
- fonts follow the site's language: a font without its letters (Fraunces on a Persian site) is
  swapped for the script's pair from agent/design/fonts.py, and right-to-left pages get dir="rtl".
Anything not fixed here is still caught by quality.check_quality and goes back to the Builder.
"""

import re
from datetime import date
from urllib.parse import quote_plus

from agent.checks import FONT_HOSTS, extension, resolve
from agent.design.fonts import covers, script_for
from agent.design.icons import svg as icon_svg
from agent.quality import _LOGO_WORD
from agent.schemas import SiteFile

BASE_CSS = "base.css"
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
_FONT_LINK_TAG = re.compile(r"<link\b[^>]*https://(?:%s)/[^>]*>" % "|".join(map(re.escape, FONT_HOSTS)), re.I)
_HAS_FONT_LINK = re.compile(r"<link\b[^>]*https://(?:%s)/" % "|".join(map(re.escape, FONT_HOSTS)), re.I)


def autofix(
    files: list[SiteFile], *, site_name: str, logos: set[str], uploaded: set[str], today: date | None = None,
    language: str = "en",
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
    script = script_for(language)
    fonts = _named_fonts(css_text)
    # No web font named, or one without this language's letters: use the script's own pair.
    swap = not fonts or not all(covers(script, f) for f in fonts)
    if swap:
        fonts = list(dict.fromkeys([script.heading, script.body]))
        if any(_named_fonts(css_text)):
            notes.append(f"swapped fonts without {script.name} letters")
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
        link = f'<link rel="stylesheet" href="{font_link(fonts)}">'
        if swap and _HAS_FONT_LINK.search(html):
            html = _FONT_LINK_TAG.sub(link, html, count=1)
        elif not _HAS_FONT_LINK.search(html) and "</head>" in html.lower():
            html = re.sub(r"</head>", link + "</head>", html, count=1, flags=re.I)
            notes.append("added the web-font link")
        if script.rtl and not re.search(r"<html\b[^>]*\bdir\s*=", html, re.I):
            html = re.sub(r"<html\b", '<html dir="rtl"', html, count=1, flags=re.I)
            notes.append("set right-to-left")
        out.append(f.model_copy(update={"content": html}) if html != f.content else f)
    if swap:
        out = _use_fonts(out, fonts)
    return out, list(dict.fromkeys(notes))


def font_link(families: list[str]) -> str:
    families = families or [script_for("en").heading, script_for("en").body]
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


def _use_fonts(files: list[SiteFile], fonts: list[str]) -> list[SiteFile]:
    """Point base.css's font tokens at `fonts` (heading, body), after everything else in styles.css."""
    heading, body = fonts[0], fonts[-1]
    rule = (f'\n:root {{ --font-heading: "{heading}", Georgia, serif; --font-body: "{body}", system-ui, sans-serif; }}\n'
            "body { font-family: var(--font-body); } h1, h2, h3, h4, .brand { font-family: var(--font-heading); }\n")
    if not any(f.path == "styles.css" and f.encoding == "utf8" for f in files):
        files = [*files, SiteFile(path="styles.css", content="", encoding="utf8")]
    return [f.model_copy(update={"content": f.content + rule}) if f.path == "styles.css" else f for f in files]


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
