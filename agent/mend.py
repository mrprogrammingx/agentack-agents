"""What a check complains of and code can put right, put right in code: a paid fix round is only for what needs writing.

`mend` runs on the pages the checks found something on: dead links, missing files, empty picture slots, unknown icons, a
logo nobody uploaded, an old copyright year, "tonight", a phone number, email or price the person never gave, leftover
notes, a section about something they never mentioned, a first screen without its photo, tags AgenTack refuses on a guest
or Free site. Taking a small wrong thing out is always right; whatever still needs new words goes to the Builder.
`fit_phone` answers the drawn-page complaints that a line of CSS settles."""

import html as html_lib
import json
import re
from datetime import date

from agent import bare, checks, quality, structure
from agent.checks import FONT_HOSTS, extension, resolve
from agent.design.icons import ICONS
from agent.schemas import Issue, SiteFile

_LEAF = ("p", "li", "dd", "dt", "td", "span", "small", "strong", "em", "figcaption", "blockquote", "h2", "h3", "h4", "address", "div", "bdi")
_SENTENCE = re.compile(r"(?<=[.!?։؟…])\s+")
_TRIAL_TAGS = ("form", "iframe", "object", "embed", "frame", "frameset", "applet")
_HEADING = re.compile(r'^the section "(.*)" (?:is about|lists work)', re.S)


def _is_page(f: SiteFile) -> bool:
    return f.encoding == "utf8" and extension(f.path) == "html"


def _words(html: str) -> int:
    root = structure.tree(html)
    main = root.find("main") or root.find("body") or root
    return len(re.sub(r"<(script|style|svg)\b.*?</\1>|<[^>]+>", " ", html[main.inner:main.close] or html, flags=re.S).split())


def _item(html: str, n):
    """`n`, or the box that holds nothing else: an emptied <li> or <figure> goes with it."""
    while n.parent is not None and n.parent.tag in ("li", "figure", "picture", "p", "span", "div") and len(n.parent.children) == 1 \
            and "container" not in n.parent.classes and not re.sub(r"<[^>]+>|\s", "", html[n.parent.inner:n.start] + html[n.end:n.parent.close]):
        n = n.parent
    return n


def _cut(html: str, nodes: list) -> str:
    spans, end = [], -1
    for n in sorted((_item(html, n) for n in nodes), key=lambda n: (n.start, -n.end)):
        if n.start >= end:
            spans.append((n.start, n.end, ""))
            end = n.end
    return structure.splice(html, spans)


def _without(html: str, words: str) -> str:
    """The page without the links and sentences that hold `words`."""
    digits = re.sub(r"\D", "", words)
    root = structure.tree(html)
    links = [n for n in root.walk() if n.tag == "a" and (
        words.casefold() in f'{n.attrs.get("href", "")} {structure.text_of(html, n)}'.casefold()
        or len(digits) >= 7 and digits in re.sub(r"\D", "", n.attrs.get("href", "")))]
    html = _cut(html, links)
    edits = []
    for n in structure.tree(html).walk():
        if n.tag not in _LEAF or any(c.tag in _LEAF or c.tag in ("ul", "ol", "dl", "a", "img") for c in n.walk()):
            continue
        text = " ".join(structure.text_of(html, n).split())
        if words not in text:
            continue
        kept = " ".join(s for s in _SENTENCE.split(text) if words not in s).strip()
        target = n if kept else _item(html, n)
        edits.append((n.inner, n.close, kept.replace("<", "&lt;")) if kept else (target.start, target.end, ""))
        if not kept and "menu__price" in n.classes:
            edits += [(s.start, s.end, "") for s in n.parent.children if "menu__dots" in s.classes]
    return bare.labels(structure.splice(html, edits))


def _no_relative_dates(html: str, said: str = "", headline: str = "", name: str = "") -> str:
    """The page without "tonight" and the like. Words the person put in quotes stay. A headline is never cut in half: the
    first one is said anew (the plan's `headline`, else the site's `name`), another one goes whole."""
    root, edits, kept = structure.tree(html), [], []
    for n in root.walk():
        if n.tag not in (*_LEAF, "h1", "a", "button", "summary") or any(p in kept or p.tag in ("title", "head") for p in structure._ancestors(n)):
            continue
        heading = n.tag in ("h1", "h2", "h3", "h4")
        if not heading and any(c.tag not in _INSIDE for c in n.walk() if c is not n):
            continue
        text = html_lib.unescape(structure.text_of(html, n))
        if quality.relative_dates(text) and not quality.relative_dates(text, said):
            kept.append(n)  # the person's own quoted words
        elif heading and quality.relative_dates(text, said):
            kept.append(n)
            new = next((w for w in (headline, name) if w.strip() and not quality.relative_dates(w, said)), "") if n.tag == "h1" else ""
            if new:
                edits.append((n.inner, n.close, html_lib.escape(new, quote=False)))
            elif n.tag != "h1":  # an <h1> with nothing to say instead is for the Builder
                edits.append((n.start, n.end, ""))
        elif n.tag == "p" and not n.children and quality.relative_dates(text, said):
            kept.append(n)
            left = []
            for s in _SENTENCE.split(text):
                cut = _cut_dates(s, said)
                if cut == s or len(re.findall(r"\w+", cut)) > 2:  # "Baked." is no sentence
                    left.append(cut)
            edits.append((n.inner, n.close, html_lib.escape(" ".join(left), quote=False)) if left else (n.start, n.end, ""))
    spans = [(n.start, n.end) for n in kept]
    at = m.end() if (m := re.search(r"<body[^>]*>", html, re.I)) else 0
    for m in re.finditer(r"(?<=>)[^<]+(?=<)", html):
        if m.start() >= at and not any(a <= m.start() < b for a, b in spans) and (new := _cut_dates(m[0], said)) != m[0]:
            edits.append((m.start(), m.end(), new))
    return structure.splice(html, sorted(edits)) if edits else html


_INSIDE = ("br", "span", "strong", "em", "b", "i", "small", "bdi", "time")


def _cut_dates(text: str, said: str) -> str:
    out = text
    for word in quality.relative_dates(text, said):
        out = re.sub(rf"\s*,?\s*{re.escape(word)}(?:['’]s)?(?!\w)", "", out, flags=re.I)
    return text if out == text else re.sub(r"^(\s*)\W*(\w)", lambda k: k[1] + k[2].upper(), out)


def _refs(html: str, page: str, paths: set[str], allowed: frozenset[str], planned: frozenset[str]) -> str:
    """Links and files that lead nowhere: pointed at the page they mean, or taken out. A page of the plan the Builder forgot
    is still to be written: the link to it stays."""
    stems = {re.sub(r"(?:/index)?\.html$", "", p): p for p in paths if p.endswith(".html")}
    gone, edits = [], []
    for n in structure.tree(html).walk():
        for attr in ("href", "src"):
            ref = n.attrs.get(attr)
            if not ref or re.match(r"(?:#|[a-z][a-z0-9+.-]*:(?!//))", ref, re.I):
                continue
            outside = re.match(r"(?:https?:)?//", ref, re.I)
            if outside:
                if n.tag == "a" or ref in allowed or n.tag == "link" and (any(f"//{h}" in ref for h in (*FONT_HOSTS, "fonts.gstatic.com"))
                                                                          or "stylesheet" not in n.attrs.get("rel", "")):
                    continue
                gone.append(n)
                continue
            target = resolve(page, ref.lstrip("/") if ref.startswith("/") else ref)
            rooted = ref.startswith("/")
            if target is None or target in paths and not rooted:
                continue
            found = target if target in paths else stems.get(re.sub(r"(?:/index)?\.html$", "", target).strip("/"))
            if ref == "/":
                found = "index.html"
            if found in paths:
                tag = html[n.start:n.inner]
                new = "../" * page.count("/") + found + ("#" + ref.split("#", 1)[1] if "#" in ref else "")
                edits.append((n.start, n.inner, tag.replace(f'"{ref}"', f'"{new}"', 1).replace(f"'{ref}'", f"'{new}'", 1)))
            elif target in planned:
                continue
            elif n.tag == "a" and "button" not in n.classes and n.parent.tag in ("p", "dd", "h2", "h3", "strong", "em"):
                edits += [(n.start, n.inner, ""), (n.close, n.end, "")]  # the words stay
            else:
                gone.append(n)
    if edits:
        html = structure.splice(html, edits)
        return _refs(html, page, paths, allowed, planned) if gone else html
    return _cut(html, gone)


def _photo_in_hero(html: str, page: str, files: list[SiteFile], photos: list[str]) -> str:
    root = structure.tree(html)
    hero = next((n for n in root.walk() if n.tag == "section" and "hero" in n.classes), None)
    box = next((c for c in hero.children if "container" in c.classes), None) if hero is not None else None
    used = {resolve(page, structure._src(n)) for n in root.walk() if n.tag == "img"}
    pick = next((p for p in photos if p not in used), None)
    if box is None or pick is None:
        return html
    start = re.sub(r"\shero--(?!split)[\w-]+|\scenter(?=[\s\"'])|\sdata-motif=(?:\"[^\"]*\"|'[^']*')", "", html[hero.start:hero.inner])
    if "hero--split" not in start:
        start = re.sub(r"""(class=["'][^"']*?\bhero\b)""", r"\1 hero--split", start, count=1)
    ready = any("hero__content" in c.classes for c in box.children)
    media = f'<div class="hero__media"><img src="{"../" * page.count("/")}{pick}" alt=""></div>'
    return structure.splice(html, [(hero.start, hero.inner, start), (box.inner, box.inner, "" if ready else '<div class="hero__content">'),
                                   (box.close, box.close, ("" if ready else "</div>") + media)])


def _page(html: str, f: SiteFile, files: list[SiteFile], issues: list[Issue], *, logos: set[str], photos: list[str],
          given: str | None, allowed: frozenset[str], trial: bool, planned: frozenset[str], headline: str = "", name: str = "") -> str:
    paths = {x.path for x in files}
    told = " ".join(i.detail for i in issues)
    root = structure.tree(html)
    out = []
    for n in root.walk():
        href, src = n.attrs.get("href", "").strip(), n.attrs.get("src", "").strip()
        if n.tag == "a" and (re.fullmatch(r"(?:tel|mailto):\s*(?:\?.*)?", href, re.I) or quality._DEAD_MESSAGING.match(href)):
            out.append(n)
        elif n.tag == "a" and not quality.brand_or_home(n, structure.text_of(html, n)) and "leads to" in told and quality.link_service(
                " ".join([structure.text_of(html, n), n.attrs.get("aria-label", ""), n.attrs.get("title", "")]), href):
            out.append(n)
        elif n.tag in ("span", "div", "i") and "icon" in n.classes and n.attrs.get("data-icon", "").strip().lower() not in ICONS:
            out.append(n)
        elif n.tag == "img" and "has no picture" in told and (not src or src == "#" or src.lower().startswith("data:,")):
            out.append(n)
        elif n.tag in ("img", "svg") and quality._LOGO_WORD.search(" ".join([src, n.attrs.get("alt", ""), n.attrs.get("aria-label", ""),
                                                                           *n.classes, n.attrs.get("id", "")])) \
                and "logo" in told and resolve(f.path, src or "x") not in logos:
            out.append(n)
        elif n.tag in _TRIAL_TAGS and trial and not re.search(r"password|cc-number|one-time-code", html[n.start:n.end], re.I):
            out.append(n)  # one that asks for a password stays for the Reviewer's safety look
        elif n.tag == "script" and n.attrs.get("type", "").lower() == "application/ld+json":
            try:
                json.loads(html[n.inner:n.close])
            except ValueError:
                out.append(n)
    if "is an empty box where a picture should be" in told:
        out += [n for n in root.walk() if n.tag in ("div", "figure", "span") and not n.children and not structure.text_of(html, n)
                and quality._PICTURE_WORD.search(" ".join([*n.classes, n.attrs.get("id", "")])) and "url(" not in n.attrs.get("style", "")]
    brand = next((n for n in root.walk() if "brand" in n.classes), None)
    if brand is not None and brand in {p for n in out for p in structure._ancestors(n)} and not structure.text_of(html, brand):
        site, brand_name = name, next((n.attrs.get("alt", "") for n in out if n.tag == "img"), "")
        out = [n for n in out if brand not in list(structure._ancestors(n))]
        html = html[:brand.inner] + re.sub(r"\s*logo\s*$", "", brand_name, flags=re.I).replace("<", "") + html[brand.close:]
        return _page(html, f, files, issues, logos=logos, photos=photos, given=given, allowed=allowed, trial=trial,
                     planned=planned, headline=headline, name=site) if brand_name else html
    html = _cut(html, out)
    if "more than once" in told:
        seen, twice = set(), []
        for n in structure.tree(html).walk():
            if n.tag == "img" and (key := resolve(f.path, n.attrs.get("src", "") or "x")) not in logos:
                twice += [n] if key in seen else []
                seen.add(key)
        html = _cut(html, twice)
    html = _refs(html, f.path, paths, allowed, planned)
    html = html.replace(' type="module"', "") if "module" in told else html
    if "viewport" in told:
        html = re.sub(r"(<head[^>]*>)", r'\1<meta name="viewport" content="width=device-width, initial-scale=1">', html, count=1, flags=re.I)
    if "copyright line" in told:
        html = quality._COPYRIGHT_YEAR.sub(lambda m: m[0].replace(m[1], str(date.today().year)), html)
    html = bare.notes(html)
    for m in list(checks._PLACEHOLDER.finditer(quality.page_text(html))) if "placeholder text" in told else ():
        html = _without(html, m[0])
    if given is not None:
        if "wrong the day after" in told:
            html = _no_relative_dates(html, given, headline, name)
        scan = quality._Scan()
        scan.feed(html)
        for _kind, found in quality._made_up_facts(f'{scan.text} {" ".join(scan.hrefs)}', given):
            html = _without(html, found)
    for i in issues:
        if (m := _HEADING.match(i.detail)) and len(sections := structure.top_sections(structure.tree(html))) > 2:
            heading = m[1].split(" / ")[0]
            s = next((s for s in sections if "hero" not in s.classes and any(
                c.tag in ("h2", "h3") and structure.text_of(html, c) == heading for c in s.walk())), None)
            if s is not None:
                sid = s.attrs.get("id")
                html = structure.splice(html, [(s.start, s.end, "")])
                html = bare._unlink(html, sid) if sid else html
    if "the first screen (section.hero) has no picture" in told:
        html = _photo_in_hero(html, f.path, files, photos)
    return html


def mend(files: list[SiteFile], issues: list[Issue], *, logos: set[str] = frozenset(), uploaded: set[str] = frozenset(),
         not_hero: set[str] = frozenset(), given: str | None = None, allowed: frozenset[str] = frozenset(),
         trial: bool = False, planned: frozenset[str] = frozenset(), headline: str = "", name: str = "") -> tuple[list[SiteFile], bool]:
    """The files with what these issues are about put right where code can, and whether a form or embed was left out."""
    named = {i.path for i in issues}
    files = [f for f in files if not any(i.path == f.path and i.detail.startswith("a logo file") for i in issues)]
    photos = sorted(f.path for f in files if f.encoding == "base64" and f.path in uploaded and f.path not in logos | not_hero
                    and extension(f.path) in ("jpg", "jpeg", "png", "webp", "avif"))
    photos.sort(key=lambda p: not p.startswith("images/stock-"))
    out, left_out = [], False
    for f in files:
        if _is_page(f) and f.path in named:
            html = _page(f.content, f, files, [i for i in issues if i.path == f.path], logos=logos, photos=photos, given=given,
                         allowed=allowed, trial=trial, planned=planned, headline=headline, name=name)
            if html != f.content and 0 < _words(f.content) and _words(html) <= _words(f.content) / 2:
                html = f.content  # most of the page went with it: that is a page to write, not to mend
            left_out = left_out or trial and any(f"<{t}" in f.content and f"<{t}" not in html for t in _TRIAL_TAGS)
            f = f.model_copy(update={"content": html}) if html != f.content else f
        elif f.encoding == "utf8" and extension(f.path) == "css" and f.path in named:
            paths = {x.path for x in files}

            def keep(m: re.Match, f=f, paths=paths) -> str:
                return "none" if checks._ref_problems(f.path, m[2].strip(), paths, navigation=False, where="", stylesheet=True,
                                                      allowed_urls=allowed) else m[0]

            f = f.model_copy(update={"content": checks._CSS_URL.sub(keep, f.content)})
        out.append(f)
    return out, left_out


# ---- drawn on a phone -------------------------------------------------------------------------------------------------

_DRAWN = (
    (re.compile(r"the first screen is too tall"),
     "@media (max-width: 640px) { html .hero { min-height: 0 !important; padding-block: 1.25rem !important; } "
     "html .hero h1 { font-size: clamp(1.8rem, 8vw, 2.3rem) !important; } html .hero .hero__media img { max-height: 11rem; object-fit: cover; } "
     "html .hero.hero--photo > .container { padding-block-start: 9rem !important; } }"),
    (re.compile(r"the header takes|the header and the bar"),
     "@media (max-width: 860px) { html header, html .site-header { position: static !important; } }"),
    (re.compile(r"stays fixed on screen and covers"), "html main [style*='fixed'], html main .fixed { position: static !important; }"),
    (re.compile(r"is cut off at .* size|sticks out past the side"),
     "html main :is(img, svg, video, table, pre) { max-width: 100%; } html main :is(p, li, dd, td, h1, h2, h3, a) { overflow-wrap: anywhere; } "
     "html .site-nav { flex-wrap: wrap; overflow: visible; }"),
)
_MARK = "/* fitted in code (agent/mend.py) */"


def fit_phone(files: list[SiteFile], issues: list[Issue]) -> list[SiteFile]:
    """The files with a few lines at the end of styles.css for the drawn problems CSS settles; `files` when there are none."""
    rules = [css for pattern, css in _DRAWN if any(pattern.search(i.detail) for i in issues)]
    if not rules:
        return files
    return [f.model_copy(update={"content": f.content.split(_MARK)[0].rstrip() + f"\n{_MARK}\n" + "\n".join(rules) + "\n"})
            if f.path == "styles.css" and f.encoding == "utf8" else f for f in files]


__all__ = ["fit_phone", "mend"]
