"""The final check before publishing (no LLM): things that make a site look unfinished or wrong.

- empty boxes where a picture should be (an <img> without a source, an empty "photo" box);
- a logo the person did not upload (any logo file, <img> or inline SVG marked as a logo);
- a copyright year other than the current one;
- a page without a real typeface (a web-font stylesheet, or @font-face with the site's own font files);
- on a new site, a phone number, email address or price that is not in the person's request (made up);
- a page that uses base.css's class names or unsized icons without loading base.css (category "broken":
  drawn without those styles, icons fill the screen; see BROKEN).

Problems come back as Issues (category "quality", or "broken") that go to the Builder in a fix round, like
the code checks. A site that still has a "broken" issue after the last round is not published.
"""

import base64
import binascii
import html as html_lib
import re
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

from agent import structure
from agent.checks import FONT_HOSTS, extension, resolve
from agent.design.icons import ICONS
from agent.images import text_heavy
from agent.schemas import Issue, SiteFile

BASE_CSS = "base.css"
# The Issue category that blocks publishing: the page would be drawn broken (also agent/render.py).
BROKEN = "broken"
FONT_FILE_EXTENSIONS = {"woff2", "woff", "ttf", "otf"}
_PICTURE_WORD = re.compile(r"(?:^|[-_\s])(img|image|photo|picture|pic|thumb|thumbnail|placeholder|media)(?:$|[-_\s])", re.I)
_LOGO_WORD = re.compile(r"logo", re.I)
_PLACEHOLDER_TEXT = re.compile(r"\b(?:image|photo|picture)\s+(?:placeholder|coming soon|here)\b", re.I)


def is_placeholder(text: str) -> bool:
    """A note where a picture should be ("Photo here"), not a sentence that happens to say it ("Send your photo here")."""
    return len(text.split()) <= 6 and bool(_PLACEHOLDER_TEXT.search(text)) and not re.match(
        r"\s*(?:send|share|upload|add|post|leave|see|find)\b", text, re.I)


_COPYRIGHT_YEAR = re.compile(r"(?:©|&copy;|\(c\)|copyright)\s*(?:\d{4}\s*[-–]\s*)?(\d{4})", re.I)
# A phone number: digits with single separators between them. A space, dot or dash only counts when a
# digit follows, so "+374 77114223. 03:00" stops at the full stop instead of swallowing the hours.
_PHONE = re.compile(r"(?<![\w.])\+?\(?\d(?:\d|[()]|[ .\-/](?=[\d(]))+\d(?![\w])")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_SUM = r"(?:\d{1,3}(?:[.,]\d{3})+(?!\d)|\d+(?:[.,]\d{1,2})?)"
_PRICE = re.compile(rf"(?:[$€£¥]\s?{_SUM}|{_SUM}\s?(?:€|(?:EUR|USD|GBP)\b))")
# Messaging links that open the app with nobody to write to.
_DEAD_MESSAGING = re.compile(
    r"^https?://(?:wa\.me/?(?:\?.*)?$|(?:api|web)\.whatsapp\.com/?(?:send/?)?(?:\?(?!.*phone=\d).*)?$"
    r"|(?:www\.)?whatsapp\.com/?$|t\.me/?$|m\.me/?$)",
    re.I,
)
_FONT_FACE = re.compile(r"@font-face\s*{[^}]*}", re.I | re.S)
_IMPORT_FONT = re.compile(r"@import\s+(?:url\()?\s*['\"]?https://(?:%s)/" % "|".join(map(re.escape, FONT_HOSTS)), re.I)
# Elements that may hold nothing and still be fine.
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_CONTENT_TAGS = {"img", "picture", "video", "canvas", "iframe", "object"}
_SHAPES = {"path", "circle", "ellipse", "rect", "polygon", "polyline", "line", "image", "text"}
# A picture slot holding an SVG with this few shapes shows a blob, not a picture (icons are smaller).
MIN_ILLUSTRATION_SHAPES = 6
ICON_MAX_SIDE = 64


# ---- a messaging button must open its service -----------------------------------------------------------
# A link whose words (text, aria-label or title) name Telegram or WhatsApp must lead to that service, never to a
# phone call (a live build linked every "Order on Telegram" to tel:). Fixed in code where the link holds a
# number (autofix.fix_messaging_links); without one the button is removed and the details line asks for it.
SERVICE_WORDS = {
    "telegram": re.compile(r"(?<![^\W\d_])(?:telegram|تلگرام|تيليجرام|تلغرام|تیلیگرام|телеграм|թելեգրամ)", re.I),
    "whatsapp": re.compile(r"(?<![^\W\d_])(?:whats\s?app|واتس\s?[اآ]?[پب]|واتساب|ватс\s?ап|вотс\s?ап|վոթսափ|վատսափ)", re.I),
}
SERVICE_HREF = {
    "telegram": re.compile(r"^(?:https?://(?:www\.)?(?:t|telegram)\.me/[^/?#\s]+|tg:)", re.I),
    "whatsapp": re.compile(r"^(?:https?://(?:wa\.me/\d|api\.whatsapp\.com/send\?(?:.*&)?phone=\d|"
                           r"web\.whatsapp\.com/send\?(?:.*&)?phone=\d|(?:www\.)?whatsapp\.com/send\?(?:.*&)?phone=\d)|whatsapp:)", re.I),
}
# Words that also name a call: "Call or WhatsApp" on a tel: link is not wrong.
_CALL_WORD = re.compile(r"(?<![^\W\d_])(?:call|phone|ring|تماس|زنگ|اتصال|звон|позвон|զանգ)", re.I)


def link_service(words: str, href: str) -> str | None:
    """The service ("telegram", "whatsapp") a link's `words` name when its `href` leads elsewhere, else None.
    A link that names both services, or also a call, is left alone."""
    named = [s for s, p in SERVICE_WORDS.items() if p.search(words)]
    if len(named) != 1 or _CALL_WORD.search(words):
        return None
    service = named[0]
    return None if SERVICE_HREF[service].match(href.strip()) else service


def brand_or_home(n, text: str, site_name: str = "") -> bool:
    """A link that is the site's name or leads home (class "brand", its words the site's name, or an href of
    index.html, "./" or "/"): "Telegram Trading" in the header names Telegram and is still the logo, never a button."""
    href = (n.attrs.get("href") or "").strip().split("#")[0].split("?")[0]
    name = " ".join((site_name or "").split()).casefold()
    return ("brand" in (n.attrs.get("class") or "").split()
            or bool(name) and " ".join(text.split()).casefold() == name
            or href in ("/", "./", ".") or href.rsplit("/", 1)[-1] == "index.html")


def messaging_mismatches(html: str, site_name: str = "") -> list[tuple[str, str, str]]:
    """(service, href, words) for each link on the page that names Telegram or WhatsApp but leads elsewhere; the
    site's name and links home are never counted (brand_or_home)."""
    out = []
    for n in structure.tree(html).walk():
        if n.tag != "a" or brand_or_home(n, structure.text_of(html, n), site_name):
            continue
        href = n.attrs.get("href") or ""
        words = " ".join([structure.text_of(html, n), n.attrs.get("aria-label") or "", n.attrs.get("title") or ""])
        if (service := link_service(words, href)) is not None:
            out.append((service, href, " ".join(words.split())[:60]))
    return out


def logo_paths(images: list) -> set[str]:
    """Paths of the images the person uploaded as their logo (ImageNote objects)."""
    return {n.path for n in images or [] if n.role.strip().lower() == "logo"}


def is_logo_path(path: str) -> bool:
    """An uploaded file kept from an earlier build whose name says it is a logo."""
    return bool(_LOGO_WORD.search(path.rsplit("/", 1)[-1]))


NO_FONT = "uses no real typeface"


def check_quality(
    files: list[SiteFile], *, logos: set[str] = frozenset(), uploaded: set[str] = frozenset(),
    today: date | None = None, request: str | None = None, before: dict[str, str] | None = None,
    not_hero: set[str] = frozenset(),
) -> list[Issue]:
    """`logos`: paths the person uploaded as their logo; `uploaded`: all their uploaded image paths.
    `request`: everything the person wrote, for a new site; facts the site states must come from it.
    `before`: on a follow-up, each page's HTML before this build; on a site without base.css, only
    class names and unsized icons this build added are reported (the person's own pages are theirs).
    `not_hero`: pictures that must stay out of the hero (text_heroes); they never make a hero without a picture wrong.
    """
    year = (today or date.today()).year
    issues: list[Issue] = []

    def add(path: str, detail: str, category: str = "quality") -> None:
        issue = Issue(category=category, path=path, detail=detail)
        if issue not in issues:
            issues.append(issue)

    css = {f.path: f.content for f in files if f.encoding == "utf8" and extension(f.path) == "css"}
    paths = {f.path for f in files}
    has_font_files = any(extension(p) in FONT_FILE_EXTENSIONS for p in paths)
    photos = {p for p in uploaded if extension(p) in _PHOTO_EXTENSIONS and p not in logos and p in paths} - not_hero

    for f in files:
        name = f.path.rsplit("/", 1)[-1]
        if _LOGO_WORD.search(name) and f.path not in logos and f.path not in uploaded:
            add(f.path, "a logo file the person did not upload; remove it and set the site's name in type instead")
        if f.encoding != "utf8" or extension(f.path) != "html":
            continue
        scan = _Scan()
        scan.feed(f.content)
        scan.close()
        for kind in sorted(set(scan.empty_contact)):
            add(f.path, f'has a "{kind}:" link with no address, a button that does nothing; remove it (the person gave none)')
        for href in sorted(set(scan.dead_messaging)):
            add(f.path, f'links to "{href}" with no number, which opens the app with nobody to write to; '
                "remove it (the person gave no number)")
        for service, href, words in messaging_mismatches(f.content) if BASE_CSS in paths else ():
            name = "Telegram" if service == "telegram" else "WhatsApp"
            target = "https://t.me/USERNAME or https://t.me/+NUMBER" if service == "telegram" else "https://wa.me/NUMBER"
            add(f.path, f'the link "{words}" names {name} but leads to "{href or "(nothing)"}"; link it to {target} '
                f"with the person's own username or number, or remove it if they gave none")
        missing = sorted({name for name in scan.icons if name not in ICONS})
        if missing:
            shown = ", ".join(n or "(no name: drawn by hand)" for n in missing)
            add(f.path, f"icons not from the icon set: {shown}; use <span class=\"icon\" data-icon=\"NAME\"></span> "
                f"with one of: {', '.join(sorted(ICONS))}")
        for src in scan.empty_imgs:
            add(f.path, f'an <img> has no picture ({src or "no src"}); use a real picture or remove the slot')
        for what in scan.empty_boxes:
            add(f.path, f"{what} is an empty box where a picture should be; put a real picture or icon in it, or remove it")
        if any(map(is_placeholder, scan.texts)):
            add(f.path, 'says "image placeholder" or similar; use a real picture or remove the slot')
        for ref in scan.logo_imgs:
            target = resolve(f.path, ref)
            if target not in logos:
                add(f.path, f'shows "{ref}" as a logo, but the person uploaded no such logo; set the name in type')
        twice = sorted({s for s in scan.img_srcs if scan.img_srcs.count(s) > 1 and resolve(f.path, s) not in logos})
        for src in twice:
            add(f.path, f'shows the picture "{src}" more than once; show each picture once (use fewer slots if needed)')
        if f.path == "index.html" and photos and not _hero_has_picture(f.content):
            add(
                f.path,
                "the first screen (section.hero) has no picture although the site has photos "
                f"({', '.join(sorted(photos)[:3])}); use one there with .hero--split and .hero__media, "
                "or .hero--photo with <img class=\"hero__bg\">",
            )
        if scan.logo_svgs:
            add(f.path, "draws a logo with inline SVG; show only the person's own uploaded logo, or the name in type")
        for found in {int(m.group(1)) for m in _COPYRIGHT_YEAR.finditer(scan.text)}:
            if found != year:
                add(f.path, f"the copyright line says {found}; use {year} or leave the year out")
        if request is not None:
            for word in relative_dates(scan.text, request):
                add(f.path, f'says "{word}", which is wrong the day after; write the real date ("Friday 26 December") '
                    "from the person's words, or leave the time out")
            for kind, found in _made_up_facts(scan.text + " " + " ".join(scan.hrefs), request):
                add(f.path, f'shows the {kind} "{found}", which the person did not give; remove it (do not invent it)')
        linked_css = [css.get(resolve(f.path, ref) or "", "") for ref in scan.stylesheets]
        all_css = "\n".join([*scan.styles, *linked_css])
        for detail in _unstyled(f.path, scan, all_css, BASE_CSS in paths, before):
            add(f.path, detail, BROKEN)
        if BASE_CSS in paths and (brand := find_brand(f.content, f.path)) and not brand.linked_home:
            add(f.path, f'the site name in the header (.brand) does not link to the home page; make it '
                f'<a class="brand" href="{home_href(f.path)}">')
        web_font = scan.font_link or _IMPORT_FONT.search(all_css)
        own_font = has_font_files and _FONT_FACE.search(all_css)
        if not (web_font or own_font):
            add(
                f.path,
                f"{NO_FONT}; add a <link> to Google Fonts or Bunny Fonts (one font for headings, "
                "one for text) and use them in the CSS",
            )
    return issues


# Words that are only true on the day they are written. Not "today" ("Visit us today", "today's bread"), nor a figure of
# speech ("a better tomorrow").
_RELATIVE_DATE = re.compile(
    r"\btonight\b|(?<!better )(?<!brighter )(?<!for )(?<!of )\btomorrow\b|\bthis (?:evening|afternoon|morning)\b|"
    r"այս երեկո|(?<!\w)վաղը(?!\w)|هذه الليلة|هذا المساء|(?<!\w)غد[اًا]{1,2}(?!\w)|(?<!\w)امشب(?!\w)|فردا ?شب|"
    r"сегодня (?:вечером|ночью)|(?<!\w)завтра(?!\w)|сьогодні ввечері", re.I)


def relative_dates(text: str, said: str = "") -> list[str]:
    """The words of a page that name a day by when they were written, but for those the person asked for in quotes."""
    from agent import orders

    text = " ".join((text or "").split())
    for words in orders.quoted(said):
        text = re.sub(re.escape(words), " ", text, flags=re.I)
    return sorted({m.group(0).lower() for m in _RELATIVE_DATE.finditer(text)})


def home_href(page: str) -> str:
    """The link from `page` to the home page."""
    return "../" * page.count("/") + "index.html"


def links_home(page: str, href: str | None) -> bool:
    """True if `href`, on `page`, leads to the site's home page."""
    if href is None or not href.strip() or href.strip().startswith(("#", "mailto:", "tel:", "http:", "https:", "//")):
        return False
    ref = href.strip().split("#")[0].split("?")[0]
    if ref in ("", "/"):
        return ref == "/"
    if ref.endswith("/"):
        ref += "index.html"
    return resolve(page, ref) == "index.html"


@dataclass
class Brand:
    """Where the header's .brand is in a page, and whether it is a link."""

    tag: str
    start: int  # offset of its start tag
    start_end: int  # offset just after its start tag
    end: int | None  # offset of its end tag (None: not found or void)
    href: str | None  # its own href, if it is an <a>
    linked_home: bool  # it is, sits in or holds a link to the home page


class _BrandScan(HTMLParser):
    def __init__(self, page: str, html: str) -> None:
        super().__init__(convert_charrefs=True)
        self.page = page
        self._lines = [0]
        for line in html.splitlines(keepends=True):
            self._lines.append(self._lines[-1] + len(line))
        self.found: Brand | None = None
        self._header = 0
        self._anchors: list[str | None] = []  # hrefs of the <a> elements open around this point
        self._depth = 0  # open elements of the brand's own tag, inside it

    def _offset(self) -> int:
        line, col = self.getpos()
        return self._lines[line - 1] + col

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.found is not None and self.found.end is None:
            if tag == self.found.tag:
                self._depth += 1
            if tag == "a" and links_home(self.page, a.get("href")):
                self.found.linked_home = True
            return
        if tag == "header":
            self._header += 1
        if tag == "a":
            self._anchors.append(a.get("href"))
        if self.found is None and self._header and "brand" in (a.get("class") or "").split():
            start = self._offset()
            href = a.get("href") if tag == "a" else None
            home = links_home(self.page, href) or any(links_home(self.page, h) for h in self._anchors)
            self.found = Brand(tag, start, start + len(self.get_starttag_text() or ""), None, href, home)
            if tag in ("img", "br", "hr", "input"):
                self.found.end = self.found.start_end

    def handle_endtag(self, tag):
        if self.found is not None and self.found.end is None and tag == self.found.tag:
            if self._depth:
                self._depth -= 1
            else:
                self.found.end = self._offset()
            return
        if tag == "header" and self._header:
            self._header -= 1
        if tag == "a" and self._anchors:
            self._anchors.pop()


def find_brand(html: str, page: str) -> Brand | None:
    """The first .brand inside a <header>, if any."""
    scan = _BrandScan(page, html)
    try:
        scan.feed(html)
        scan.close()
    except Exception:  # a page HTMLParser can't read: nothing found
        return None
    return scan.found


def _css_classes(css: str) -> set[str]:
    """Class names a stylesheet defines (in selectors; numbers like 1.5rem don't count)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return set(re.findall(r"\.(-?[A-Za-z_][\w-]*)", css))


BASE_CLASSES = frozenset(_css_classes((Path(__file__).parent / "design" / BASE_CSS).read_text(encoding="utf-8")))
_SVG_SIZED_BY_CSS = re.compile(r"(?:^|[\s,>{}])svg\b[^{]*{[^}]*\b(?:width|height)\s*:", re.I)


def _unstyled(page: str, scan: "_Scan", css: str, site_has_base: bool, before: dict[str, str] | None) -> list[str]:
    """Why the page would be drawn without the styles it relies on: base.css not loaded although the site
    has it, or (on a site without base.css) unsized icons or base.css's class names with nothing to style
    them. Class names are judged only in a build (`before` given) and only if this build added them: a
    class with no style is plain text, while base.css's names mean the Builder expected base.css."""
    if any(resolve(page, ref) == BASE_CSS for ref in scan.stylesheets):
        return []
    up = "../" * page.count("/")
    if site_has_base:
        return [
            f'does not load base.css, so its header, menu, sections and icons are drawn without styles '
            f'(icons fill the screen); add <link rel="stylesheet" href="{up}base.css"> before styles.css'
        ]
    old = _Scan()
    if before and before.get(page):
        old.feed(before[page])
        old.close()
    defined = _css_classes(css)
    names = sorted(c for c in scan.classes if c in BASE_CLASSES and c not in defined and c not in old.classes)
    out = []
    if names and before is not None:
        out.append(
            "uses class names that nothing on this page styles: "
            + ", ".join("." + n for n in names[:8])
            + "; this site has no base.css, so style them in the site's own CSS or use its existing classes"
        )
    if scan.unsized_svgs > old.unsized_svgs and not _SVG_SIZED_BY_CSS.search(css):
        out.append(
            "has icons (<svg>) with no width or height and no CSS that sizes them, so they fill the screen; "
            'give each <svg> width="24" height="24" or size them in the site\'s CSS'
        )
    return out


_PHOTO_EXTENSIONS = {"webp", "jpg", "jpeg", "png", "avif", "gif"}
_HERO_OPEN = re.compile(r"""<(?:section|header|div)\b[^>]*\bclass\s*=\s*["'][^"']*\bhero\b[^"']*["'][^>]*>""", re.I)
_URL = re.compile(r"""url\(\s*["']?([^"')]+)""", re.I)
_SECTION_EDGE = re.compile(r"</section>|<section\b", re.I)


def heavy_images(files: list[SiteFile]) -> set[str]:
    """The pictures that are mostly text (a title card, poster or screenshot; agent/images.text_heavy): the
    person's own, never a logo or a stock photo. Cropping one cuts its words, so it is shown whole."""
    out = set()
    for f in files:
        if f.encoding != "base64" or is_logo_path(f.path) or f.path.startswith(("images/stock-", "images/design-")):
            continue
        try:
            data = base64.b64decode(f.content)
        except (ValueError, binascii.Error):
            continue
        if text_heavy(data):
            out.add(f.path)
    return out


_PIC_TAG = re.compile(r"<(?:img|source)\b[^>]*>", re.I)
_SRC = re.compile(r"""\bsrc\s*=\s*["']([^"']+)""", re.I)
_SRCSET = re.compile(r"""\bsrcset\s*=\s*["']([^"']+)""", re.I)


def hero_pictures(html: str) -> list[str]:
    """Every picture a hero section shows: an <img>, a <picture>'s <source>s, a srcset, or a CSS url() on the
    hero or in its style block. The hero runs from its opening tag to the next section boundary."""
    refs: list[str] = []
    for m in _HERO_OPEN.finditer(html):
        refs += _URL.findall(m.group(0))
        end = _SECTION_EDGE.search(html, m.end())
        region = html[m.start(): end.start() if end else len(html)]
        refs += _URL.findall(region)
        for tag in _PIC_TAG.findall(region):
            refs += _SRC.findall(tag)
            for srcset in _SRCSET.findall(tag):
                refs += [part.split()[0] for part in srcset.split(",") if part.split()]
    return refs


def text_heroes(files: list[SiteFile], heavy: set[str]) -> list[Issue]:
    """A picture that must not be in the hero: one with large text in it (a title card, poster or screenshot),
    or one that does not fit the business. Any way of showing it counts: <img>, <picture>, srcset or background."""
    out = []
    for f in files:
        ext = extension(f.path)
        if not heavy or f.encoding != "utf8" or ext not in ("html", "css"):
            continue
        refs: list[str] = hero_pictures(f.content) if ext == "html" else []
        for selector, body in re.findall(r"([^{}<>]*)\{([^{}]*)\}", f.content):
            if "hero" in selector and "hero__media" not in selector:
                refs += _URL.findall(body)
        for path in sorted({resolve(f.path, ref) for ref in refs} & heavy):
            out.append(Issue(category="broken", path=f.path, detail=(
                f"{path} is in the hero (the first screen) but has large text in it (a title card, poster or "
                "screenshot) or does not fit the business: never in the hero, as a picture or a background; "
                "move it into a later section, whole (style=\"object-fit: contain\"), or use a stock photo there")))
    return out


def _hero_has_picture(html: str) -> bool:
    """True if there is no hero at all (nothing to judge) or the hero holds an <img> or a CSS photo.
    The hero runs from its opening tag to the next section boundary, so nested <div>s don't cut it short."""
    m = _HERO_OPEN.search(html)
    if m is None:
        return True
    end = _SECTION_EDGE.search(html, m.end())
    inner = html[m.start(): end.start() if end else len(html)]
    return bool(re.search(r"<img\b|url\(|<svg class=\"motif", inner, re.I))  # a drawn poster is the picture (agent/food/shapes.py)


class _Scan(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.empty_imgs: list[str] = []
        self.img_srcs: list[str] = []
        self.empty_boxes: list[str] = []
        self.logo_imgs: list[str] = []
        self.logo_svgs = False
        self.font_link = False
        self.stylesheets: list[str] = []
        self.hrefs: list[str] = []  # mailto: and tel: targets
        self.empty_contact: list[str] = []  # mailto:/tel: links with no address: dead buttons
        self.dead_messaging: list[str] = []  # WhatsApp/Telegram links with no number or name
        self.icons: list[str] = []  # data-icon names of .icon elements ("" = the model drew its own)
        self.classes: set[str] = set()  # every class name used on the page
        self.unsized_svgs = 0  # outermost <svg>s with neither width nor height
        self.styles: list[str] = []
        self.text = ""
        self.texts: list[str] = []  # each piece on its own: "…a photo" and "Here…" side by side are no placeholder
        self._stack: list[dict] = []  # open elements: {"tag", "label", "filled"}
        self._in_style = False
        self._skip = 0  # inside <script>/<style>/<svg>: no text counted
        self._svg: dict | None = None  # the outermost open <svg>: its size and shape count

    def handle_starttag(self, tag: str, attrs) -> None:
        a = {k.lower(): (v or "").strip() for k, v in attrs}
        if a.get("style"):
            self.styles.append(a["style"])
        marks = " ".join([a.get("class", ""), a.get("id", "")])
        self.classes.update(a.get("class", "").split())
        if tag == "svg" and self._svg is None and not (a.get("width") or a.get("height")):
            self.unsized_svgs += 1
        if tag == "link" and "stylesheet" in a.get("rel", "").lower():
            href = a.get("href", "")
            if any(href.lower().startswith(f"https://{h}/") for h in FONT_HOSTS):
                self.font_link = True
            elif href:
                self.stylesheets.append(href)
        if tag == "a" and a.get("href", "").lower().startswith(("mailto:", "tel:")):
            target = a["href"].split(":", 1)[1].split("?", 1)[0].strip()
            self.hrefs.append(target)
            if not target:
                self.empty_contact.append(a["href"].split(":", 1)[0].lower())
        if tag == "a" and _DEAD_MESSAGING.match(a.get("href", "")):
            self.dead_messaging.append(a["href"])
        if tag in ("span", "div", "i") and "icon" in a.get("class", "").split():
            self.icons.append(a.get("data-icon", "").strip().lower())
        if tag == "img":
            src = a.get("src", "")
            if src:
                self.img_srcs.append(src)
            if (not src or src == "#" or src.lower().startswith("data:,")) and not any(el["viewer"] for el in self._stack):
                self.empty_imgs.append(src)
            if _LOGO_WORD.search(" ".join([src, a.get("alt", ""), marks])):
                self.logo_imgs.append(src)
        if tag == "svg" and _LOGO_WORD.search(" ".join([marks, a.get("aria-label", "")])):
            self.logo_svgs = True
        if tag == "svg" and self._svg is None:
            self._svg = {"shapes": 0, "icon": _is_icon(a), "depth": len(self._stack)}
        elif self._svg is not None and tag in _SHAPES:
            self._svg["shapes"] += 1
        if tag in _CONTENT_TAGS:
            for el in self._stack:
                el["filled"] = True
        if tag == "style":
            self._in_style = True
        if tag in ("script", "style", "svg"):
            self._skip += 1
        if tag not in _VOID:
            label = f'<{tag} class="{a.get("class", "")}">' if _PICTURE_WORD.search(marks) else ""
            # A box whose picture is a CSS background (inline style) is not empty.
            filled = "url(" in a.get("style", "").lower()
            # A photo viewer (lightbox): hidden until a click, when the page's script puts the photo in.
            viewer = tag == "dialog" or a.get("role", "").lower() == "dialog" or "lightbox" in marks.lower()
            self._stack.append({"tag": tag, "label": "" if viewer else label, "filled": filled, "viewer": viewer})

    def handle_endtag(self, tag: str) -> None:
        if tag == "style":
            self._in_style = False
        if tag in ("script", "style", "svg") and self._skip:
            self._skip -= 1
        if tag == "svg" and self._svg is not None and len(self._stack) - 1 == self._svg["depth"]:
            svg, self._svg = self._svg, None
            if svg["icon"] or svg["shapes"] >= MIN_ILLUSTRATION_SHAPES:
                for el in self._stack:
                    el["filled"] = True
        while self._stack:
            el = self._stack.pop()
            if el["label"] and not el["filled"]:
                self.empty_boxes.append(el["label"])
            if el["filled"] and el["tag"] != "svg":
                for parent in self._stack:
                    parent["filled"] = True
            if el["tag"] == tag:
                break

    def handle_data(self, data: str) -> None:
        if self._in_style:
            self.styles.append(data)
            return
        if self._skip:
            return
        self.text += data + " "
        self.texts.append(data)
        if data.strip():
            for el in self._stack:
                el["filled"] = True


# Claims a page may make only if the person made them: kind -> wordings (en, fa, ar, ru, hy). Deliberately
# phrases, not bare words ("feel free", "gluten-free"); the Reviewer covers other wordings and languages.
# A wording is bounded as its script needs: a stem alone is inside ordinary words (بی درد in بی دردسر).
_L = r"(?<![^\W\d_])"  # no letter before (a digit may touch: ۱۰سال)
_E = r"(?!\w)"  # the word ends here
_AR = _L + r"و?ب?(?:ال)?"  # Arabic writes "and", "with" and "the" onto the word
_CLAIMS = {
    "benefits": (  # checkable promises only: warm words ("fresher", "at their best") stay
        r"\b(?:less|zero|no) waste\b", r"\beco[- ]friendly\b", r"\bsustainabl\w+", r"\borganic(?:ally)?\b",
        r"\blocally[- ](?:grown|made)\b", r"\bsince (?:19|20)\d\d\b"),
    "years of experience": (
        r"\byears?(?:'|’)? (?:of )?experience|\bdecades of experience|\byears in (?:business|practice)\b",
        _L + r"سال(?: ?ها(?:ی)?)? ?(?:تجربه|سابقه)", r"تجربه چندین ساله", r"سنوات (?:من )?(?:الخبرة|خبرة)",
        _L + r"лет опыта", r"многолетн\w+ опыт", r"(?:տարվա|տարիների) փորձ(?:ը|ն|ով|ի|առությ\w+)?" + _E),
    "certificates": (
        r"\bcertified\b|\bcertificat(?:e[sd]?|ions?)\b|\baccredit(?:ed|ation)\b|\blicensed\b",
        _L + r"گواهینامه", _L + r"دارای مجوز",
        # مرخص and معتمد alone are Persian for "on leave / discharged" and "trusted": the Arabic forms only.
        _L + r"(?:ال(?:مرخص|معتمد)(?:ة|ون|ین)?|(?:مرخص|معتمد)(?:ة|ون)|(?:مرخص|معتمد)(?= (?:من|لدى)))" + _E,
        r"(?<=طبیب )(?:مرخص|معتمد)" + _E,
        _L + r"(?:сертифи|лицензи)\w+", _L + r"(?:սերտիֆ|լիցենզ)\w+"),
    "standards": (
        r"\binternational(?:ly)? (?:recognized )?standards?\b|\bworld[- ]class\b",
        _L + r"استاندارد(?:های)? ?(?:بین ?المللی|جهانی|روز دنیا)", r"المعایی?ر (?:الدولیة|العالمیة)",
        _L + r"международн\w+ стандарт\w*", r"միջազգային (?:չափանիշ|ստանդարտ)\w*"),
    "something free": (
        # "free" beside what a business gives, never "feel free", "gluten-free", "runs freely" or "keep an evening free"
        r"(?<![\w-])free (?:of charge|for (?:all|every|our|guests|members|children|kids|new)|to (?:use|join|borrow|hire|enter|attend|try)|with (?:every|each|any|your))\b",
        r"(?<![\w-])(?<!feel )(?<!feels )(?<!be )(?<!are )free (?:\w+[- ]){0,2}?(?:consultation|check-?up|estimate|quote|visit|delivery|shipping|trial|assessment|parking|wi-?fi|entry|"
        r"admission|breakfast|coffee|tea|drinks?|boats?|bikes?|bicycles?|canoes?|kayaks?|trim|cuts?|class(?:es)?|lessons?|sessions?|samples?|gifts?|returns|refills?|call-?outs?|"
        r"advice|pick-?up|transfers?|towels?|tasting|tour|cancellation|inspection|survey|use|access|gallery|album|prints?)(?:e?s)?\b",
        r"\b(?:is|are|comes?|stays?|always|completely|totally|absolutely) free(?! (?:of|from)\b(?! charge))(?=[\s.,!;)]*$|[.,!;)]| (?:for|to|with|on)\b)",
        r"\bfor free\b|\bfree of charge\b|\bcomplimentary\b|\bon the house\b|\bat no (?:extra |additional )?(?:cost|charge)\b|\bno (?:call-?out|extra|booking|hidden) (?:charges?|fees?|costs?)\b|"
        r"\bincluded in (?:the|your) (?:price|stay|room rate)\b",
        _L + r"رایگان(?:ی)?" + _E,
        _AR + r"مجان(?:ا|ی|یة|یه)" + _E,  # not مجانین
        _L + r"бесплатн\w+|" + _L + r"в подарок" + _E + "|" + _L + r"безкоштовн\w+", _L + r"անվճար(?!ունակ)"),  # անվճարունակ is "insolvent"
    "painless": (
        r"\bpainless(?:ly)?\b|\bpain[- ]free\b",
        _L + r"(?:بدون|بی) ?درد(?:ی|انه)?(?! ?سر)" + _E,  # دردسر is "trouble", not pain
        r"بدون [أا]لم(?:ا)?" + _E,
        _L + r"безболезненн?\w*", _L + r"без боли" + _E,
        # անցավ alone is also "passed": only before a treatment, or in words that mean nothing else.
        r"(?<!\w)անցավ (?:կերպով|բուժ|միջամտ|հեռաց|պրոցեդուր|ընթացակարգ|սպիտակեց|ներարկ|անզգայաց)",
        r"(?<!\w)(?:առանց ցավի|ցավազուրկ)" + _E),
    "a guarantee": (
        r"\bguarantee[ds]?\b", _L + r"(?:تضمین|ضمانت)", r"\bضمان\b", _L + r"гаранти\w+", _L + r"երաշխ\w+"),
    # Promises about the service a shop never made ("We read and answer messages quickly", "fast delivery").
    "speed": (
        r"\b(?:answer|reply|respond|get back)\w*\b[^.!?\n]{0,40}?\b(?:quickly|fast|promptly|right away|straight away|"
        r"immediately|within (?:minutes|the hour|an hour|a day|24 hours|\d+ (?:minutes?|hours?)))\b",
        r"\b(?:quick|fast|prompt|speedy|rapid|same[- ]day|next[- ]day|express|lightning[- ]fast)\s+"
        r"(?:repl(?:y|ies)|respons\w+|answers?|delivery|shipping|dispatch|service|turnaround)\b",
        r"\bin no time\b|\bships? (?:fast|quickly|the same day)\b",
        _L + r"(?:پاسخ(?: ?گویی)?|جواب(?:گویی)?|ارسال|تحویل|پاسخ ?دهی) ?(?:سریع|فوری)", _L + r"سریع(?:ا)? پاسخ",
        _AR + r"(?:رد|توصيل|شحن) سريع" + _E,
        _L + r"быстр\w+ (?:ответ|доставк|отправк)\w*", _L + r"(?:отвечаем|ответим) (?:быстро|сразу)",
        _L + r"արագ (?:պատասխան|առաքում)\w*"),
    "security": (
        r"\bsecure(?:ly)?\b|\bsafe and secure\b|\bsafe(?:ly)? (?:payment|checkout|ordering|shopping)\b",
        _L + r"(?:امن|ایمن)" + _E, _AR + r"آمن(?:ة)?" + _E,
        _L + r"безопасн\w+", _L + r"անվտանգ\w*"),
    "privacy": (
        r"\bstays? private\b|\bkept private\b|\bprivacy\b|\bconfidential(?:ity)?\b|\byour (?:data|details|information) "
        r"(?:is|are|stays?) (?:safe|protected)\b|\bnever (?:shared|share your)\b",
        _L + r"(?:حریم خصوصی|محرمانه)", _AR + r"(?:خصوصية|سرية)" + _E,
        _L + r"конфиденциальн\w+", _L + r"(?:գաղտնի|գաղտնիություն)\w*"),
    "encryption": (
        r"\bencrypt\w*|\bend[- ]to[- ]end\b", _L + r"رمز ?(?:گذاری|نگاری)", _AR + r"(?:مشفر|تشفير)\w*",
        _L + r"шифр\w*", _L + r"գաղտնագր\w*"),
    "handmade goods": (
        r"\bhand[- ]?(?:made|crafted|built|sewn|painted|poured|thrown)\b|\bmass[- ]produced\b|\bby hand\b|\bmade to order\b",
        r"\bhand[- ](?:shaped|dipped|tied|finished|woven|knitted|cut|rolled)\b|\bwheel[- ]?thrown\b",
        r"\bnot (?:by|in|on|from) (?:an? |the )?(?:machines?|factor(?:y|ies)|production lines?)\b",
        r"\bno two (?:\w+ )?(?:are |is )?(?:\w+ )?(?:alike|the same)\b|\bmark of the (?:person|maker|hands?)\b",
        _L + r"دست ?(?:ساز|دوز)", _AR + r"(?:مصنوع|صنع) يدوي\w*", _L + r"ручн\w+ работ\w*", _L + r"ձեռագործ\w*"),
    # Two live shops said "small batches", "natural wax", "locally sourced and foraged": none of it was theirs.
    "small batches": (
        r"\bsmall[- ]batch(?:es)?\b|\b(?:small|limited) (?:runs|batches)\b", _L + r"небольши\w+ парти\w+"),
    "where materials come from": (
        r"\blocal(?:ly)?[- ](?:sourced|grown|foraged|picked|materials|ingredients|produce|suppliers?|farms?|farmers)\b",
        r"\blocal (?:and \w+ )(?:\w+ )?(?:materials|ingredients|produce)\b|\bforaged\b|\ball[- ]natural\b",
        r"\b(?:natural|organic|sustainable|recycled|ethical|eco[- ]friendly) (?:\w+ )?(?:wax|ingredients?|materials?|dyes?|"
        r"fib(?:er|re)s?|cotton|clay|produce|oils?)\b",
        r"\b(?:ethically|sustainably|responsibly|organically) (?:sourced|made|grown|produced)\b|\beco[- ]friendly\b",
        _L + r"مواد (?:اولیه )?(?:طبیعی|محلی|ارگانیک)", _AR + r"(?:مواد|مكونات) (?:طبيعية|محلية|عضوية)" + _E,
        _L + r"(?:натуральн|местн|экологичн)\w+ (?:материал|ингредиент|воск|продукт)\w*",
        _L + r"(?:բնական|տեղական) (?:նյութ|մոմ|բաղադրիչ|մթերք)\w*"),
    # How the business runs, which only its owner can say. Live pages promised "Walk-ins welcome when space allows" and
    # "Everything made here, daily" for owners who had said neither.
    "a visiting or booking policy": (
        r"\bwalk[- ]?ins?\b|\bjust walk in\b|\bno (?:need to (?:book|reserve)|(?:reservations?|bookings?|appointments?)(?: (?:needed|necessary|required))?)\b",
        r"\b(?:by appointment only|appointments? (?:only|required)|limited (?:availability|places|spaces|seats)|availability is limited|spaces are limited)\b",
        r"\b(?:cancellation (?:policy|fee)|cancel (?:any ?time|free|up to)|money[- ]back|refunds?|loyalty (?:card|scheme|program\w*)|gift (?:cards?|vouchers?) available)\b",
        _L + r"без (?:предварительной )?записи", _L + r"առանց (?:նախնական )?(?:ամրագրման|գրանցման)",
        _L + r"(?:بدون|دون) (?:رزرو|نوبت|حجز|موعد)(?: مسبق| قبلی)?"),
    "how or when it is made": (
        r"\b(?:made|baked|roasted|brewed|cooked|prepared|ground|produced)\b(?: \w+){0,2},? (?:here|in[- ]house|on site|on the premises|daily|every (?:day|morning)|each (?:day|morning)|"
        r"this morning|to order|from scratch|fresh)\b",
        r"\bfresh(?:ly)?[- ](?:made|baked|roasted|brewed|ground|prepared|cooked)\b|\b(?:baked|made|roasted) fresh\b|\bhome[- ]?made\b|\bhouse[- ]made\b|\bfrom scratch\b",
        r"\bfresh (?:every|each) (?:day|morning)\b|\bfresh daily\b",
        _L + r"домашн\w+ (?:выпечк|хлеб|торт|кухн)\w*", _L + r"свежеиспеч\w+", _L + r"տնական", _L + r"թարմ թխված",
        _L + r"(?:تازه پخت|پخت روز|خانگی)", _AR + r"(?:طازج يوميا|مصنوع هنا|خبز اليوم)"),
    "a rule for visitors": (
        r"\b(?:book(?:ed|ings?)?|appointments?|reservations?)(?: \w+){0,3} in advance\b|\b(?:booking|bookings|appointments?|reservations?) (?:is |are )?(?:required|essential|recommended|a must|necessary)\b",
        r"\bconsultation (?:is )?(?:the )?(?:first|required|always welcome|before)\b|\bwithout a consultation\b|\bpatch test\b|\barrive \d+ minutes\b|\bshoes (?:off|will come off)\b",
        _L + r"обязательна запись", _L + r"только по записи"),
    "how long it takes": (
        r"\b(?:around|about|approximately|roughly|allow|takes?|up to) (?:an? |\d+ ?(?:[-–] ?\d+ ?)?)(?:min(?:ute)?s?|hours?)\b|\bno rush between\b",
        _L + r"(?:около|примерно) \d+ (?:минут|час)\w*", _L + r"մոտ \d+ (?:րոպե|ժամ)\w*"),
    "a service or drink": (
        r"\bbalayage\b|\blowlights\b|\bcolou?rs? or highlights\b|\bhighlights (?:or|and) colou?rs?\b|\bhighlights,? (?:and|or|balayage|toner)\b|\b(?:colou?r|cuts?),? (?:and )?highlights\b|\btoner\b|\btonal change\b|"
        r"\bmulled wine\b|\bgood wine\b|\bprosecco\b|\bchampagne\b|\bcanap[eé]s\b|\bfestive drinks\b|\bwelcome drinks?\b|\bdrinks (?:&|and) (?:arriv\w+|welcome)\b",),
    # What a place has, each a kind of its own: "parking" said by the owner never allows "Wi-Fi".
    "wi-fi": (r"\bwi-?fi\b", _L + r"вай-?фай", _L + r"վայֆայ", _L + r"(?:وای ?فای|واي فاي)"),
    "parking": (r"\bparking\b|\bcar park\b|\bpark (?:at|by|outside|behind) the (?:door|house|shop|building)\b", _L + r"(?:парковк|автостоянк)\w*", _L + r"(?:ավտո)?կայանատեղ\w*", r"پارکینگ|موقف سیارات|مواقف"),
    "air conditioning": (r"\bair[- ]?condition\w*", _L + r"кондиционер\w*", _L + r"(?:օդորակիչ|կոնդիցիոներ)\w*", r"کولر|تهویه مطبوع|مکیف"),
    "private bathrooms": (r"\bprivate (?:\w+ )?(?:bath\w*|shower\w*|balcon\w+|terraces?|beach|jett(?:y|ies)|garden)\b|\ben[- ]?suites?\b", _L + r"собственн\w+ (?:ванн|душ|балкон|пляж)\w*", _L + r"(?:առանձին|սեփական) (?:լոգարան|լողասենյակ|պատշգամբ)\w*",
        r"حمام خاص|(?:حمام|سرویس) (?:اختصاصی|خصوصی)"),
    "a view": (r"\b(?:sea|lake|lakeside|mountain|garden|river|forest|city|water|tree)[- ](?:views?|facing|front)\b|\b(?:overlook\w*|look\w* (?:straight )?(?:out )?(?:on ?to|over)|views? (?:of|over|across)) (?:the|our) (?:\w+ )?(?:lake|sea|mountains?|garden|river|forest|water|lawn)\b",
        _L + r"вид(?:ом|ы|ами)? на \w+", _L + r"(?:լճի|ծովի|լեռների|սարերի|այգու) տեսարան\w*", _L + r"(?:مطل(?:ة)? على|بإطلالة على|رو به (?:دریاچه|دریا|کوه|باغ)|چشم ?انداز (?:دریاچه|دریا|کوه))"),
    "kinds of rooms": (
        r"\b(?:family|double|twin|single|triple|deluxe|superior|standard|luxury|garden|lakeside|lake|tree|tree-side|sea|attic|loft|ground[- ]floor|upstairs|corner|courtyard|terrace) (?:bed)?rooms?\b|"
        r"\b(?:\w+-(?:side|facing)) (?:bed)?rooms?\b|\b(?:junior|family|honeymoon|bridal) suites?\b|\bking-?size\b|\bfour-poster\b",
        _L + r"(?:семейн|двухместн|одноместн|трехместн)\w+ (?:номер|комнат)\w*|номер\w* (?:люкс|делюкс)", _L + r"(?:ընտանեկան|երկտեղանոց|միատեղանոց) (?:սենյակ|համար)\w*",
        r"غرف(?:ة)? (?:عائلیة|مزدوجة|مفردة|فردیة)|اتاق(?:‌| )?(?:های)? ?(?:خانوادگی|دو ?تخته|یک ?تخته)"),
    "wheelchair access": (r"\bwheelchair\w*|\bstep-free\b|\bdisabled access\b", _L + r"(?:инвалидн\w+ коляс|пандус)\w*", _L + r"անվասայլակ\w*", r"کرسی متحرك|کرسی متحرک|ویلچر|صندلی چرخدار"),
    "special diets": (r"\b(?:vegan|vegetarian|halal|kosher)\b", _L + r"(?:веган|вегетариан|халял|кошер)\w*", _L + r"(?:վեգան|բուսակեր|հալալ)\w*", r"نباتی|وگان|گیاهخوار"),
    "a jetty": (r"\b(?:jett(?:y|ies)|piers?|pontoons?|boat ?houses?|docks?)\b", _L + r"(?:причал|пирс|пристан)\w*", _L + r"(?:նավամատույց|կառանամատույց)\w*", r"اسکله|رصيف"),
    "a spa or pool": (r"\b(?:sauna|jacuzzi|hot tub|swimming pool|spa)\b", _L + r"(?:саун|джакузи|бассейн)\w*", _L + r"(?:սաունա|լողավազան|ջակուզի)\w*", r"سونا|ساونا|جکوزی|جاکوزی|استخر|مسبح"),
    # How it is there, who may come and what lies around: a live guest house promised "a quiet place", "One table at a time",
    # a restaurant for "guests and visitors alike" and "the surrounding monasteries". Its owner had said rooms, restaurant, town.
    "how quiet or private it is": (
        r"\b(?:quiet(?:er|est|ly)?|tranquil(?:lity)?|peaceful(?:ly)?|serene|unhurried|secluded)\b|\bcalm (?:\w+ )?(?:place|spot|corner|room|rooms|setting|atmosphere|surroundings|space)\b",
        r"\bone (?:table|guest|client|customer|patient|person|party|family|group|couple) at a time\b",
        _L + r"(?:тих(?:ий|ая|ое|ие|ого|ом|ой)|уединенн\w+|уединённ\w+)" + _E + "|" + _L + r"спокойн\w+ (?:мест|атмосфер|обстановк|угол)\w*",
        _L + r"(?:խաղաղ|անդորր)\w*|" + _L + r"հանգիստ (?:վայր|անկյուն|միջավայր|մթնոլորտ|սենյակ)\w*",
        _AR + r"هادئ(?:ة|ه)?" + _E, _L + r"(?:دنج|ساکت|بی ?سر ?و ?صدا)" + _E + "|(?:فضا|محیط|جا|مکان|اتاق)(?:ی|یی|های)? ?آرام"),
    "who may come": (
        r"\b(?:guests|locals|residents|travell?ers|visitors)(?: \w+)? and (?:\w+ )?(?:guests|locals|residents|travell?ers|visitors|passers-by|non-?guests)\b|\b(?:guests|locals|visitors|travell?ers) alike\b",
        r"\bopen to (?:everyone|everybody|all|anyone|the public|visitors|guests|non-?(?:guests|residents)|outside guests)\b|\bnon-?(?:guests|residents)\b|\bvisitors who (?:come|drop|stop)\b|\bwhether (?:or not )?you(?:'|’)?(?: are|re) staying\b",
        _L + r"не только (?:для )?(?:гостей|постояльцев)", _L + r"открыт\w* для всех"),
    "what lies around": (
        r"\b(?:surrounding|nearby|neighbou?ring) (?:\w+ )?(?:monaster(?:y|ies)|trails?|forests?|woods|hills?|mountains?|villages?|beach(?:es)?|parks?|lakes?|attractions?|sights?|caf[eé]s?|restaurants?|shops?|"
        r"museums?|church(?:es)?|vineyards?|countryside|nature|streets?)\b|\bmonaster(?:y|ies)\b|\b(?:hiking|walking|forest|mountain) trails?\b",
        r"\b(?:within|in) (?:easy )?walking distance\b|\b(?:steps|a stone(?:'|’)s throw) (?:away )?from\b|\b(?:short|quick|easy|\d+[- ]minutes?(?:'|’)?) (?:walk|drive|stroll|ride) (?:from|to|away)\b|\b(?:in|from|at) the (?:very )?(?:heart|centre|center) of\b",
        r"\bneighbou?rhood\b", _L + r"монастыр\w*", _L + r"в (?:самом )?(?:сердце|центре) \w+|в шаговой доступности", _L + r"(?:վանք|վանական)\w*|(?:սրտում|կենտրոնում)" + _E, r"في قلب|على بعد خطوات|در قلب|در مرکز"),
    # "Eight rooms in the Armenian hills, with dinner downstairs": its owner had said eight rooms and a small restaurant.
    "where things are in the house": (
        r"\b(?:down|up)stairs\b|\bunder (?:one|the same) roof\b|\b(?:on|from) the (?:ground|first|second|top|upper|lower) floor\b|\b(?:ground|top)-floor\b",
        _L + r"(?:внизу|наверху|этажом (?:выше|ниже))" + _E + "|под одной крышей|на (?:первом|втором|верхнем) этаже", _L + r"(?:ներքևում|վերևում|առաջին հարկում|երկրորդ հարկում|մեկ հարկի տակ)" + _E,
        r"طبقه ?(?:ی)? ?(?:پایین|بالا|همکف|اول|دوم)|زیر یک سقف", r"الطابق (?:السفلي|العلوي|الأرضي|الأول|الثاني)|تحت سقف واحد"),
    "what it offers": (
        r"\b(?:something|anything|flowers?|gifts?|an? \w+|the right \w+)(?: (?:&|and) \w+)? for (?:every|any|each) (?:\w+ )?(?:occasion|mood|room|taste|budget|need|season|home|one|moment)\b|\bsomething for everyone\b|\bfor every (?:occasion|mood|taste|budget)\b",
        r"\bfrom [\w'’ -]{3,40} to [\w'’ -]{3,40}, [\w'’ -]{3,40} (?:to|and) \w+", r"\byear[- ]round\b",
        _L + r"на любой (?:вкус|случай|бюджет)", _L + r"(?:ցանկացած|ամեն) (?:առիթի|ճաշակի)\w*", r"برای هر (?:مناسبت|سلیقه|بودجه)", r"لكل (?:مناسبة|ذوق|ميزانية)"),
    "which meals it serves": (
        r"\b(?:breakfasts?|lunch(?:es)?|dinners?|brunch(?:es)?|suppers?)\b", _L + r"(?:завтрак|обед|ужин|бранч)\w*", _L + r"(?:նախաճաշ|ընթրիք|ճաշ)(?:ը|ի|եր|ով|ին)?" + _E,
        _L + r"(?:صبحانه|ناهار|نهار|شام)" + _E, _AR + r"(?:فطور|إفطار|غداء|عشاء)" + _E),
    "its history": (
        r"\bfamily[- ](?:run|owned)\b|\bfor generations\b|\bsince (?:19|20)\d\d\b|\bestablished in\b|\bour regulars have\b",
        _L + r"семейн\w+ (?:бизнес|дел|кафе|салон)\w*", _L + r"ընտանեկան (?:բիզնես|գործ)\w*"),
    "awards": (
        r"\bawards\b|\baward[- ]winning\b|\ban award\b",
        _L + r"برنده (?:ی )?جایزه", _L + r"جایزه", _AR + r"جائزة" + _E,
        _L + r"(?:наград|лауреат)\w*", _L + r"մրցանակ\w*"),
}
# Words that hold a claim's wording and claim nothing about the business.
_NOT_CLAIMS = (
    r"\b(?:gift|ssl(?:/tls)?|tls|security|birth|death|marriage) certificat\w+", r"\blicensed under\b",
    r"گواهینامه(?:ی)? (?:رانندگی|ssl)", r"(?:подарочн\w+ |ssl[- ])сертификат\w*", r"сертификат\w* ssl",
    r"(?:նվեր(?:ի)?|ssl)[- ]սերտիֆիկատ\w*",
    r"\bprivacy (?:policy|notice)\b", r"\bsecure (?:your|a|my) (?:spot|place|seat|table|booking|appointment)\b",
    r"\bsecurity (?:guards?|services?|systems?|cameras?|company)\b",
    r"\b(?:wash|wip|rins|clean|dry|dri|deliver)\w*(?: \w+){0,2} by hand\b",  # care or delivery, not how it was made
    r"\bmade (?:here|every day) (?:better|brighter|easier)\b",
)
# The person saying they make it themselves, in other words than "handmade".
_MAKES_IT = (
    r"\b(?:i|we) (?:\w+ ){0,2}(?:make|sew|knit|paint|craft|build|pour|throw|carve|weave|crochet|bake)\b[^.!?\n]{0,60}"
    r"\b(?:myself|ourselves|(?:my|our) (?:own )?hands)\b",
    r"\b(?:делаю|шью|вяжу|варю|леплю|делаем|шьем|шьём)\b(?: \w+){0,3} сам[аи]?\b",
    r"\bсам[аи]? (?:\w+ ){0,2}(?:делаю|шью|вяжу|варю|леплю|делаем|шьем|шьём)\b", r"\bсвоими руками\b",
    r"با دست ?(?:های)? خود", r"خودم (?:\w+ ){0,3}(?:می ?سازم|می ?دوزم|می ?بافم|درست می ?کنم)",
    r"(?:أصنع|اصنع|أخيط|اخيط)\w*(?: \w+){0,3} بنفسي",
)

# The person saying so in other words: "we bake our bread every morning", "my family has run it for 30 years".
_BAKES = re.compile(r"\b(?:make|bake|roast|brew|cook|prepare|grind)\w*\b[^.!?\n]{0,40}\b(?:here|ourselves|myself|daily|every|each|fresh|own)\b|"
                    r"\b(?:own|fresh) (?:bread|pastries|cakes|coffee|roast\w*)\b", re.I)
_FAMILY = re.compile(r"\bfamily\b|\bsince\b|\byears\b|\bgeneration", re.I)


def _arabic(pattern: str) -> str:
    return pattern.replace("ي", "ی").replace("ك", "ک")


_CLAIMS = {kind: re.compile(_arabic("|".join(f"(?:{p})" for p in ps)), re.I) for kind, ps in _CLAIMS.items()}
CLAIM_KINDS = tuple(_CLAIMS)
_NOT_CLAIMS = re.compile(_arabic("|".join(_NOT_CLAIMS)), re.I)
_MAKES_IT = re.compile(_arabic("|".join(_MAKES_IT)), re.I)
_MARKS = re.compile("[ً-ْٰ]")  # Arabic vowel marks: مرخّص, مجاناً
_META = re.compile(r"""<meta\b[^>]*\bname\s*=\s*["']description["'][^>]*>""", re.I)
_CONTENT = re.compile(r"""\bcontent\s*=\s*(["'])(.*?)\1""", re.I | re.S)


def plain(text: str) -> str:
    """Text for matching words: no half-spaces or vowel marks, Arabic ي/ك as Persian ی/ک, single spaces."""
    return " ".join(_arabic(_MARKS.sub("", text).replace("\u200c", " ")).split())


def page_text(html: str) -> str:
    """What a page says: its text, title, alt texts and description."""
    scan = _Scan()
    scan.feed(html)
    scan.close()
    meta = [m.group(2) for tag in _META.findall(html) for m in _CONTENT.finditer(tag)]
    return plain(" ".join([scan.text, *meta]))


_BLOCK_TAG = re.compile(r"</?(?!(?:a|b|i|em|strong|span|small|mark|time|bdi|u|sup|sub|abbr)\b)[a-z][^>]*>|<br\b[^>]*>", re.I)
# Kinds whose words are ordinary ones: "by the lake" above "Rooms" is no lake room.
_IN_ONE_PIECE = {"something free", "wi-fi", "parking", "air conditioning", "private bathrooms", "a view", "kinds of rooms", "wheelchair access", "special diets", "a jetty", "a spa or pool",
                 "how quiet or private it is", "who may come", "what lies around", "where things are in the house", "which meals it serves", "what it offers"}


def _in_one_piece(kind: str, html: str) -> str | None:
    """The claim when one element makes it, or a text attribute; never words of two that only stand side by side."""
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.I | re.S)
    parts = [re.sub(r"<[^>]+>", " ", x) for x in _BLOCK_TAG.split(body)] + [m[2] for m in re.finditer(r"""\b(?:content|alt|title)\s*=\s*(["'])(.*?)\1""", body, re.I | re.S)]
    return next((c for x in parts if x.strip() and (c := claim(kind, plain(html_lib.unescape(x))))), None)


def claim(kind: str, text: str) -> str | None:
    """The words in `text` (already plain()) that make this claim, or None."""
    m = _CLAIMS[kind].search(_NOT_CLAIMS.sub(" ", text))
    return m.group(0) if m else None


def gave(kind: str, said: str) -> bool:
    """Whether the person's words (plain()) make this claim, also as "I sew them all myself"."""
    return bool(claim(kind, said) or (kind == "handmade goods" and _MAKES_IT.search(said))
                or (kind == "how or when it is made" and (_MAKES_IT.search(said) or _BAKES.search(said)))
                or (kind == "what lies around" and re.search(r"\bcent(?:re|er|ral)\b|\bheart\b|\bwalk|\bminutes?\b|\bnear|центр|рядом|կենտրոն|մոտ|مرکز|وسط|قرب|نزدیک", said, re.I))
                or (kind == "how quiet or private it is" and re.search(r"\bcalm|\bquiet|\brelax|спокой|тиш|հանգիստ|آرام|هدوء", said, re.I))
                or (kind == "where things are in the house" and re.search(r"\bfloors?\b|\bstor(?:e?y|ies)\b|этаж|հարկ|طبقه|طابق", said, re.I))
                or (kind == "which meals it serves" and re.search(r"\bmeals?\b|\bfood truck\b|\bcatering\b|\bevening|питани|սնունդ|وعده|وجبات", said, re.I))
                or (kind == "its history" and _FAMILY.search(said))
                or (kind == "a rule for visitors" and re.search(r"in advance|appointment|required|consultation|must book", said, re.I))
                or (kind == "how long it takes" and re.search(r"\d ?min|\d ?hours?|recipe|blog|course|article|guide|рецепт|блог", said, re.I))
                or (kind == "a service or drink" and re.search(r"\bdrinks?\b|wine|champagne|prosecco|highlights|balayage|toner", said, re.I)))


def unprovided_claims(files: list[SiteFile], given: str, before: dict[str, str] | None = None) -> list[Issue]:
    """Claims on a page that the person never made. `given`: their words; `before`: the pages as they were
    (what a page already said on a follow-up is left alone)."""
    said = plain(" ".join([given, *(page_text(h) for p, h in (before or {}).items() if extension(p) == "html")]))
    out = []
    for f in files:
        if f.encoding != "utf8" or extension(f.path) != "html":
            continue
        text = page_text(f.content)
        for kind in _CLAIMS:
            if (found := claim(kind, text)) and not gave(kind, said) and (kind not in _IN_ONE_PIECE or (found := _in_one_piece(kind, f.content))):
                out.append(Issue(category="quality", path=f.path, detail=(
                    f'claims {kind} ("{found}"), which the person did not say; remove it or reword it '
                    "without the claim")))
    return out


def said_by(words: str, known: str) -> bool:
    """The person's own sentence, whatever the Reviewer thinks of it."""
    def bare(s: str) -> str:
        return " ".join(re.findall(r"\w+", s.casefold()))

    return bool(bare(words)) and bare(words) in bare(known)


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


_AMOUNT = re.compile(r"\d+(?:[.,\u00a0 ]\d{3})+(?!\d)|\d+(?:[.,]\d{1,2})?")


def _amount(number: str) -> float:
    """"2.5", "2,50" and "2.50" are one amount, and so are "1,200" and "1200"."""
    if re.fullmatch(r"\d+(?:[.,\u00a0 ]\d{3})+", number):
        return float(re.sub(r"\D", "", number))
    return float(number.replace(",", "."))


def _made_up_facts(text: str, request: str) -> list[tuple[str, str]]:
    """Phone numbers, emails and prices on the page that the request does not contain."""
    out: list[tuple[str, str]] = []
    request_low, request_digits = request.lower(), _digits(request)
    for m in _EMAIL.finditer(text):
        if m.group(0).lower() not in request_low:
            out.append(("email address", m.group(0)))
    for m in _PHONE.finditer(text):
        digits = _digits(m.group(0))
        # 7+ digits and not a year range like 2020-2026; the request may format it differently or
        # leave out the country code (the last 10 digits are compared).
        if len(digits) >= 7 and not re.fullmatch(r"(19|20)\d{2}(19|20)\d{2}", digits) and digits[-10:] not in request_digits:
            out.append(("phone number", m.group(0).strip()))
    amounts = {_amount(m.group(0)) for m in _AMOUNT.finditer(request)}
    for m in _PRICE.finditer(text):
        # As amounts, not digits: "2.5 euro" is "€2.50". (Digits alone sent three live cafes back twice each.)
        if not {_amount(n.group(0)) for n in _AMOUNT.finditer(m.group(0))} <= amounts:
            out.append(("price", m.group(0).strip()))
    return list(dict.fromkeys(out))


def _is_icon(a: dict) -> bool:
    """A small SVG (width or height at most ICON_MAX_SIDE px) is an icon, not a stand-in picture."""
    for key in ("width", "height"):
        m = re.fullmatch(r"(\d+(?:\.\d+)?)(?:px)?", a.get(key, ""))
        if m and float(m.group(1)) <= ICON_MAX_SIDE:
            return True
    return False
