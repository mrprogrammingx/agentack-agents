"""Share cards and the site icon, written in code (the Builder only supplies the title, the description and the
pictures). Used by agent/autofix.py, on sites we built (the ones with base.css) only.

Per page, before </head>:
- Open Graph and Twitter tags: og:title and og:description from the page's own <title> and meta description,
  og:type website, og:locale, og:image (the first large local picture on the page) and twitter:card. A tag
  with nothing to say is left out (no title: no og:title; no picture: no og:image, and the card is "summary").
- <link rel="icon" type="image/svg+xml"> to favicon.svg, drawn here from the site's accent colour and the first
  letter of its name (only where the account may upload .svg files).
Everything written here carries data-auto="share" or data-auto="icon". On the next run those tags are taken out and
written again from the page as it is then (so a follow-up that changes the title changes the card, and a second run
changes nothing). A page that has its own og:/twitter: tags, or its own icon link, is left alone for that part.

The picture's address: a crawler needs an absolute og:image, and the site's address is only known to AgenTack once
the site is published (the API answers with it). Without `site_url` the path is written as the page links it
(relative); with `site_url` it is made absolute. The pipeline passes none today (AgenTack must resolve it: see the
report of this change), so this is the one switch: autofix(site_url=...).
"""

import html as htmllib
import io
import re
from html.parser import HTMLParser

from agent import contrast_fix
from agent.checks import extension, resolve
from agent.schemas import SiteFile

FAVICON = "favicon.svg"
FAVICON_MARK = "<!-- agentack:favicon -->"
# Our icon after AgenTack cleaned it for a guest or Free site: the drawing is ours, the comment is gone.
_CLEANED_ICON = re.compile(
    r"""<svg xmlns="http://www\.w3\.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#[0-9a-f]{6}"/>"""
    r"""<text x="32" y="32" dy="\.35em" text-anchor="middle" font-family="system-ui,sans-serif" font-size="38" font-weight="700" """
    r"""fill="#(?:ffffff|111111)">[^<]{1,6}</text></svg>\s*""")
MIN_SHARE_W, MIN_SHARE_H = 600, 315  # the least size (px) of a picture used as the share image
SHARE_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "avif", "gif"}
DEFAULT_ACCENT = "#a4581f"  # base.css's own
_LOCALES = {
    "en": "en_US", "fa": "fa_IR", "ar": "ar_AR", "ru": "ru_RU", "uk": "uk_UA", "hy": "hy_AM", "es": "es_ES",
    "fr": "fr_FR", "de": "de_DE", "pt": "pt_PT", "it": "it_IT", "tr": "tr_TR",
}
_OURS = re.compile(r"""\s*<(?:meta|link)\b[^>]*\bdata-auto\s*=\s*["']?(?:share|icon)["']?[^>]*>""", re.I)
_LOGO = re.compile(r"logo|\bbrand__mark\b", re.I)
_ACCENT = re.compile(r"--accent\s*:\s*(#[0-9a-fA-F]{3,8}|rgb\(\s*\d+\s*[, ]\s*\d+\s*[, ]\s*\d+\s*\))", re.I)


def locale(lang: str, fallback: str = "") -> str | None:
    """og:locale for a language tag ("fa" -> fa_IR, "pt-BR" -> pt_BR); None when unknown."""
    for tag in (lang, fallback):
        parts = (tag or "").strip().replace("_", "-").split("-")
        code = parts[0].lower()
        if not re.fullmatch(r"[a-z]{2,3}", code):
            continue
        if len(parts) > 1 and re.fullmatch(r"[A-Za-z]{2}", parts[1]):
            return f"{code}_{parts[1].upper()}"
        if code in _LOCALES:
            return _LOCALES[code]
    return None


class _Head(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lang = ""
        self.title = ""
        self.description = ""
        self.own_card = False
        self.own_icon = False
        self.images: list[dict] = []
        self._in_title = False
        self._seen_title = False

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "").strip() for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang", "")
        elif tag == "title" and not self._seen_title:
            self._in_title = self._seen_title = True
        elif tag == "meta":
            name = (a.get("name") or "").lower()
            if name == "description" and not self.description:
                self.description = a.get("content", "")
            if a.get("property", "").lower().startswith("og:") or name.startswith("twitter:"):
                self.own_card = True
        elif tag == "link" and "icon" in a.get("rel", "").lower().split():  # icon, shortcut icon
            self.own_icon = True
        elif tag == "img" and a.get("src"):
            self.images.append(a)

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def _clean(text: str) -> str:
    return " ".join(text.split())


def _size(f: SiteFile, attrs: dict) -> tuple[int, int] | None:
    """The picture's pixel size: from its file, else from its width and height attributes."""
    try:
        import base64

        from PIL import Image

        with Image.open(io.BytesIO(base64.b64decode(f.content))) as im:
            return im.size
    except Exception:  # noqa: BLE001 - a format Pillow can't open (avif): use the page's own numbers
        w, h = attrs.get("width", ""), attrs.get("height", "")
        return (int(w), int(h)) if w.isdigit() and h.isdigit() else None


def share_image(head: _Head, page: str, by_path: dict[str, SiteFile]) -> tuple[str, str] | None:
    """(src as the page writes it, site path) of the first large local picture, or None."""
    for a in head.images:
        src = a["src"]
        if re.match(r"^(?:[a-z][a-z0-9+.-]*:|//)", src, re.I) or _LOGO.search(" ".join([src, a.get("alt", ""), a.get("class", "")])):
            continue
        path = resolve(page, src)
        f = by_path.get(path or "")
        if f is None or f.encoding != "base64" or extension(path) not in SHARE_EXTENSIONS:
            continue
        size = _size(f, a)
        if size and size[0] >= MIN_SHARE_W and size[1] >= MIN_SHARE_H:
            return src.split("#")[0].split("?")[0], path
    return None


def share_tags(html: str, page: str, by_path: dict[str, SiteFile], language: str, site_url: str | None) -> str:
    """The page with its share tags written (or rewritten, if ours); the page unchanged if it has its own."""
    html = _OURS.sub("", html)
    if not re.search(r"</head>", html, re.I):
        return html
    head = _Head()
    try:
        head.feed(html)
        head.close()
    except Exception:  # noqa: BLE001 - a page HTMLParser can't read is left alone
        return html
    if head.own_card:
        return html
    esc = lambda s: htmllib.escape(s, quote=True)  # noqa: E731
    tags: list[tuple[str, str]] = []
    if title := _clean(head.title):
        tags.append(("og:title", title))
    if description := _clean(head.description):
        tags.append(("og:description", description))
    tags.append(("og:type", "website"))
    if loc := locale(head.lang, language):
        tags.append(("og:locale", loc))
    image = share_image(head, page, by_path)
    if image:
        src, path = image
        tags.append(("og:image", f"{site_url.rstrip('/')}/{path}" if site_url else src))
    lines = [f'<meta property="{k}" content="{esc(v)}" data-auto="share">' for k, v in tags]
    lines.append(f'<meta name="twitter:card" content="{"summary_large_image" if image else "summary"}" data-auto="share">')
    block = "".join(f"\n{line}" for line in lines)  # each tag starts a line; none ends one, so a rewrite is exact
    return re.sub(r"</head>", lambda m: block + m.group(0), html, count=1, flags=re.I)


# ---- the icon ---------------------------------------------------------------------------------------

def accent_colour(files: list[SiteFile]) -> str:
    """The site's --accent as #rrggbb: the last one in its own stylesheets, else base.css's, else the default."""
    own = [f.content for f in files if f.encoding == "utf8" and extension(f.path) == "css" and f.path != "base.css"]
    base = [f.content for f in files if f.path == "base.css" and f.encoding == "utf8"]
    for css in (*reversed(own), *base):
        for m in reversed(_ACCENT.findall(css)):
            if (value := _hex(m)) is not None:
                return value
    return DEFAULT_ACCENT


def _hex(value: str) -> str | None:
    value = value.strip().lower()
    if value.startswith("#"):
        h = value[1:]
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h[:3])
        return f"#{h[:6]}" if len(h) in (6, 8) else None
    nums = re.findall(r"\d+", value)
    if len(nums) == 3 and all(int(n) <= 255 for n in nums):
        return "#%02x%02x%02x" % tuple(int(n) for n in nums)
    return None


def brand_letter(site_name: str) -> str | None:
    for ch in site_name or "":
        if ch.isalpha():
            return ch.upper()
    return None


def favicon_svg(letter: str, accent: str) -> str:
    ink = "#ffffff" if contrast_fix.ratio("#ffffff", accent) >= contrast_fix.ratio("#111111", accent) else "#111111"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">{FAVICON_MARK}'
        f'<rect width="64" height="64" rx="14" fill="{accent}"/>'
        f'<text x="32" y="32" dy=".35em" text-anchor="middle" font-family="system-ui,sans-serif" font-size="38" '
        f'font-weight="700" fill="{ink}">{htmllib.escape(letter)}</text></svg>\n'
    )


def apply(
    files: list[SiteFile], *, site_name: str, language: str, uploaded: set[str], allow_svg: bool, site_url: str | None = None,
) -> tuple[list[SiteFile], list[str]]:
    """The files with share tags on every page and, where .svg is allowed, a favicon. (files, notes)."""
    by_path = {f.path: f for f in files}
    out: list[SiteFile] = []
    for f in files:
        if f.encoding != "utf8" or extension(f.path) != "html":
            out.append(f)
            continue
        text = share_tags(_strip_icon(f.content), f.path, by_path, language, site_url)
        out.append(f.model_copy(update={"content": text}) if text != f.content else f)
    letter = brand_letter(site_name)
    if allow_svg and letter:
        out = _add_icon(out, letter, uploaded)
    # What changed, judged by the tags themselves (a rewrite that gives the same tags is no change).
    notes = []
    for kind, note in (("share", "wrote the share-card tags"), ("icon", "linked the site icon")):
        if any(_ours(a.content, kind) != _ours(b.content, kind) for a, b in zip(files, out) if a.path == b.path and a.encoding == "utf8"):
            notes.append(note)
    old_icon = by_path.get(FAVICON)
    new_icon = next((f for f in out if f.path == FAVICON), None)
    if new_icon is not None and (old_icon is None or old_icon.content != new_icon.content):
        notes.append("drew the site icon")
    return out, notes


def _ours(html: str, kind: str) -> list[str]:
    return re.findall(r"""<(?:meta|link)\b[^>]*\bdata-auto\s*=\s*["']?%s["']?[^>]*>""" % kind, html, re.I)


_ICON_LINK = re.compile(r"""\s*<link\b[^>]*\bdata-auto\s*=\s*["']?icon["']?[^>]*>""", re.I)


def _strip_icon(html: str) -> str:
    return _ICON_LINK.sub("", html)


def _add_icon(files: list[SiteFile], letter: str, uploaded: set[str]) -> list[SiteFile]:
    """Link favicon.svg from every page without an icon link of its own, and write the file if we draw it."""
    pages = [f for f in files if f.encoding == "utf8" and extension(f.path) == "html"]
    needy = []
    for f in pages:
        head = _Head()
        try:
            head.feed(f.content)
            head.close()
        except Exception:  # noqa: BLE001
            continue
        if not head.own_icon and re.search(r"</head>", f.content, re.I):
            needy.append(f.path)
    if not needy:
        return files
    existing = next((f for f in files if f.path == FAVICON), None)
    ours = existing is None or (existing.path not in uploaded and existing.encoding == "utf8"
                                and (FAVICON_MARK in existing.content or bool(_CLEANED_ICON.fullmatch(existing.content))))
    out = list(files)
    if ours:
        svg = favicon_svg(letter, accent_colour(files))
        if existing is None:
            out.append(SiteFile(path=FAVICON, content=svg, encoding="utf8"))
        elif existing.content != svg:
            out = [f.model_copy(update={"content": svg}) if f.path == FAVICON else f for f in out]
    for i, f in enumerate(out):
        if f.path in needy:
            href = "../" * f.path.count("/") + FAVICON
            link = f'\n<link rel="icon" type="image/svg+xml" href="{href}" data-auto="icon">'
            new = re.sub(r"</head>", lambda m: link + m.group(0), f.content, count=1, flags=re.I)
            out[i] = f.model_copy(update={"content": new})
    return out
