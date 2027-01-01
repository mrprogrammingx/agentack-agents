"""No section left with only a title, only a photo or an empty column, and no label with nothing under it.

Words taken out in code (invented claims, requests nobody can answer, repeats) can leave a hole: a live barber's page
had a photo beside nothing, and its name beside a photo. A photo left alone joins the words next to it; what has
nothing to join goes, with the menu links to it."""

import html as html_lib
import re

from agent import quality, structure
from agent.checks import extension, resolve

_TEXT = ("p", "li", "dd", "td", "blockquote", "figcaption", "address", "summary", "label")
_LONE = re.compile(r"^[^.!?]{1,40}:$")


def _pictures(n) -> list:
    return [c for c in n.walk() if c.tag in ("img", "video", "iframe", "picture") and not (c.parent and c.parent.tag == "picture")]


def _said(html: str, n) -> int:
    """Words that say something: not headings, small labels or empty rows."""
    total = 0
    for c in n.walk():
        if c.tag in _TEXT and "eyebrow" not in c.classes and not any(p.tag in _TEXT for p in _up_to(c, n)):
            total += len(structure.text_of(html, c).split())
    return total


def _up_to(c, n):
    for p in structure._ancestors(c):
        if p is n:
            return
        yield p


def _theirs(n) -> bool:
    """A picture the person sent, never one of our stock photos."""
    return n.tag != "img" or "images/stock-" not in (n.attrs.get("src") or "")


def _wanted(html: str, section, photos: list) -> bool:
    """The person's own picture with a title, or several of them, is a section they asked for."""
    own = [p for p in photos if _theirs(p)]
    return bool(own) and (len(own) > 1 or any(c.tag in ("h2", "h3") and structure.text_of(html, c) for c in section.walk()))


def thin(html: str, section) -> bool:
    """Nothing but a title or a photo or two: no words, list, button or gallery."""
    return ("hero" not in section.classes and not _wanted(html, section, _pictures(section)) and _said(html, section) < 2 and len(_pictures(section)) < 3
            and not any(c.tag in ("a", "button", "form", "table", "details") or "big-words" in c.classes and structure.text_of(html, c)
                        for c in section.walk())
            and len(re.sub(r"<(script|style|svg)\b.*?</\1>|<[^>]+>|\s+", "", _without_heads(html, section), flags=re.S)) < 12)


def _without_heads(html: str, section) -> str:
    part = structure.tree(html[section.start:section.end])
    return structure.splice(html[section.start:section.end], [(n.start, n.end, "") for n in part.walk() if n.tag in ("h2", "h3", "h4") or "eyebrow" in n.classes])


def count(html: str) -> int:
    root = structure.tree(html)
    return sum(thin(html, s) for s in structure.top_sections(root)) + len(_empty_columns(html, root))


def _empty_columns(html: str, root) -> list:
    return [c for n in root.walk() if "split" in n.classes and len(n.children) == 2 for c in n.children
            if c.attrs.get("aria-hidden") != "true" and not structure.text_of(html, c)
            and c.tag not in ("img", "video", "iframe", "picture") and not _pictures(c) and "icon" not in html[c.start:c.end]]


def notes(html: str) -> str:
    """The page without "photo here" and the like. (A live build spent both its rounds on one such note.)"""
    edits = []
    for n in structure.tree(html).walk():
        if n.tag in ("p", "span", "div", "figcaption", "small", "em", "li") and not n.children and quality.is_placeholder(structure.text_of(html, n)):
            edits.append((n.start, n.end, ""))
    return structure.splice(html, edits)


_NOTHING = re.compile(
    r"[\s\-–—−_.…·•:/|?*]*|n/?a|n\.a\.|tb[dac]|none|null|undefined|(?:to be|not yet) (?:confirmed|announced|added|decided|provided)|not (?:given|provided|specified|available)|coming soon|"
    r"уточняется|уточнюється|не указан[оаы]?|не вказан[оаі]?|нет данных|նշված չէ|կճշտվի|غير محدد|غير متوفر|لم يحدد|نامشخص|تعیین نشده|"
    r"por confirmar|sin especificar|a confirmar|não informado|à confirmer|non précisé|da confermare|non specificato|wird noch bekannt gegeben|nicht angegeben|belirtilmemiş", re.I)
_LABELLED = re.compile(r"[^.!?:]{1,40}(?:\s*:\s*|\s+(?=[-–—]+$))(.*)", re.S)
_SHOWS = ("img", "svg", "video", "picture", "iframe", "input", "a", "button", "form")


def nothing(text: str) -> bool:
    """No value at all: a dash, "TBD", "not given"."""
    return bool(_NOTHING.fullmatch(" ".join(html_lib.unescape(text or "").split())))


def _hollow(html: str, n) -> bool:
    """A box that should hold a value and holds a dash or nothing. An icon alone ("Parking ✓") is a value."""
    text = structure.text_of(html, n)
    if text:
        return nothing(text) and n.find("img", "picture", "video") is None
    return n.find(*_SHOWS) is None and not any("icon" in c.classes for c in n.walk())


def whole(html: str, n):
    """`n`, or the box that holds nothing but it and its own heading."""
    while (up := n.parent) is not None and up.tag in ("li", "div", "article", "figure", "td", "tr") and not {"container", "hero__content", "split", "hero"} & set(up.classes):
        others = [c for c in up.children if c is not n]
        if any(c.tag not in ("h3", "h4", "h5", "strong", "dt", "br") for c in others) or [c for c in others if c.start > n.start] \
                or re.sub(r"<[^>]+>|\s", "", html[up.inner:n.start] if not others else "") or re.sub(r"<[^>]+>|\s", "", html[n.end:up.close]):
            break
        n = up
    return n


def empty_values(html: str) -> str:
    """The page with no label that has only a dash after it ("Opening hours —"): the label goes too."""
    for _ in range(4):
        edits = []
        for n in structure.tree(html).walk():
            if n.end <= n.inner:
                continue
            if n.tag == "dl":
                for box in [c for c in n.children if c.tag == "div"] or [n]:
                    group: list = []  # dt+ dd+: one label (or a few) with its values
                    groups = [group]
                    for c in box.children:
                        if c.tag == "dt" and group and group[-1].tag == "dd":
                            group = []
                            groups.append(group)
                        if c.tag in ("dt", "dd"):
                            group.append(c)
                    for g in groups:
                        values = [c for c in g if c.tag == "dd"]
                        if values and all(_hollow(html, v) for v in values):
                            edits.append((box.start, box.end, "") if len(groups) == 1 else (g[0].start, g[-1].end, ""))
            elif n.tag == "tr":
                cells = [c for c in n.children if c.tag == "td"]
                named = any(c.tag == "th" for c in n.children)
                values = cells if named else cells[1:]
                if values and all(_hollow(html, v) and structure.text_of(html, v) for v in values):
                    edits.append((n.start, n.end, ""))
            elif n.tag in ("p", "li", "address", "h3", "h4") and n.find("ul", "ol", "dl", "p", "div", *_SHOWS) is None and (text := structure.text_of(html, n)):
                m = _LABELLED.fullmatch(html_lib.unescape(text))
                last = n.children[-1] if len(n.children) > 1 else None
                if nothing(text) and len(text) < 40 and "icon" not in html[n.start:n.end] or m and m[1] and nothing(m[1]) or last is not None and n.tag == "li" and structure.text_of(html, last) \
                        and _hollow(html, last) and not re.search(r"\S", re.sub(r"<[^>]+>", "", html[last.end:n.close])):
                    box = whole(html, n)
                    edits.append((box.start, box.end, ""))
            elif "menu__price" in n.classes and structure.text_of(html, n) and _hollow(html, n):
                edits += [(c.start, c.end, "") for c in n.parent.children if c is n or "menu__dots" in c.classes]
        apart = []
        for e in sorted(set(edits), key=lambda e: (e[0], -e[1])):
            if not apart or e[0] >= apart[-1][1]:
                apart.append(e)
        if not apart:
            return html
        html = structure.splice(html, apart)
    return html


def labels(html: str) -> str:
    """No dt, footer heading or "Hours:" with nothing after it; no empty list or row."""
    for _ in range(4):
        edits = []
        root = structure.tree(html)
        for n in root.walk():
            up = list(structure._ancestors(n))
            if n.tag == "dl":
                groups = [c for c in n.children if c.tag == "div"] or [n]
                edits += [(g.start, g.end, "") for g in groups
                          if not any(c.tag == "dd" and (structure.text_of(html, c) or c.children) for c in g.walk())]
            elif n.tag in ("ul", "ol") and n.end > n.inner and not n.children and not structure.text_of(html, n):
                edits.append((n.start, n.end, ""))
            elif n.tag == "li" and n.end > n.inner and not structure.text_of(html, n) and not n.children:
                edits.append((n.start, n.end, ""))
            elif n.parent is not None and (n.tag in ("h2", "h3", "h4") and any("site-footer" in p.classes or p.tag == "footer" for p in up)
                                           or n.tag in ("p", "strong", "h3", "h4") and _LONE.match(structure.text_of(html, n))):
                rest = [c for c in n.parent.children if c.start > n.start]
                follows = rest and rest[0].tag not in ("h2", "h3", "h4")
                if not follows and not re.sub(r"<[^>]+>|\s+", "", html[n.end:rest[0].start if rest else n.parent.close]):
                    alone = len(n.parent.children) == 1 and n.parent.tag in ("div", "section", "nav", "li")
                    edits.append((n.parent.start, n.parent.end, "") if alone else (n.start, n.end, ""))
        if not edits:
            return re.sub(r"([.!?։۔…])(?:\s+\.)+(?=\s*<)", r"\1", html)  # a full stop left of a sentence that went
        html = structure.splice(html, edits)
    return html


def _can_join(html: str, s) -> bool:
    return ("hero" not in s.classes and not thin(html, s) and not _pictures(s) and _said(html, s) >= 3
            and not {"section--dark", "section--accent"} & set(s.classes)
            and not any({"split", "grid", "fact-row", "tiles", "products", "steps", "gallery"} & set(c.classes) for c in s.walk()))


def _box(s):
    return next((c for c in s.children if "container" in c.classes), None)


def settle(html: str) -> str:
    """The page with no bare section and no empty column."""
    for _ in range(12):
        root = structure.tree(html)
        columns = _empty_columns(html, root)
        if columns:
            c = columns[0]
            row = c.parent
            left = next(x for x in row.children if x is not c)
            words = structure.text_of(html, left)
            if words:  # words alone need no columns
                inner = html[left.inner:left.close] if left.tag == "div" else html[left.start:left.end]
                html = html[:row.start] + inner + html[row.end:]
            else:
                html = html[:c.start] + html[c.end:]
            continue
        sections = structure.top_sections(root)
        def near(i: int) -> list:
            return [sections[j] for j in (i - 1, i + 1) if 0 <= j < len(sections) and _can_join(html, sections[j]) and _box(sections[j])]

        # A picture of the person's own with nothing to join stays where it is: it is never dropped.
        bare = next((i for i, s in enumerate(sections) if thin(html, s) and (near(i) or not any(map(_theirs, _pictures(s))))), None)
        if bare is None or sum("hero" not in s.classes for s in sections) < 2:
            return labels(html)
        s = sections[bare]
        photos = _pictures(s)
        gone, sid = (s.start, s.end, ""), s.attrs.get("id")
        if photos and near(bare):
            box = _box(near(bare)[0])
            photo = html[photos[0].start:photos[0].end]
            photo = re.sub(r"""\sclass=(["']).*?\1""", "", photo, count=1)
            joined = f'<div class="split"><div>{html[box.inner:box.close]}</div>{photo}</div>'
            html = structure.splice(html, [gone, (box.inner, box.close, joined)])
        else:
            html = structure.splice(html, [gone])
        if sid and f'id="{sid}"' not in html:
            html = _unlink(html, sid)
    return labels(html)


def _unlink(html: str, sid: str) -> str:
    edits = []
    for a in structure.tree(html).walk():
        if a.tag == "a" and (a.attrs.get("href") or "").rsplit("#", 1)[-1] == sid and "#" in (a.attrs.get("href") or ""):
            n = a.parent if a.parent is not None and a.parent.tag == "li" and len(a.parent.children) == 1 else a
            edits.append((n.start, n.end, ""))
    return structure.splice(html, edits)


_MAP_HREF = re.compile(r"^https?://(?:[\w.-]*google\.[a-z.]+/maps|maps\.|goo\.gl/maps|(?:www\.)?openstreetmap|(?:www\.)?waze|yandex\.[a-z]+/maps|[\w.]*2gis)", re.I)
_WHERE_ID = re.compile(r"find|visit|where|locat|contact|address", re.I)


def no_made_up_map(files: list, given: str, addressed: bool) -> list:
    """A new site without a map link when the person gave no address: a search for the shop's name finds somebody else's shop.
    The button leads to the page's own section instead. `addressed`: they gave one."""
    if addressed or _MAP_HREF.search(given) or re.search(r"https?://[^\s]*maps", given):
        return files
    numbers = set(re.findall(r"\d+", quality.plain(given)))
    out = []
    for f in files:
        if f.encoding != "utf8" or extension(f.path) != "html" or "http" not in f.content:
            out.append(f)
            continue
        html, edits = f.content, []
        root = structure.tree(html)
        for a in root.walk():
            href = html_lib.unescape(a.attrs.get("href") or "")
            if a.tag != "a" or not _MAP_HREF.match(href) or set(re.findall(r"\d+", href)) & numbers:
                continue
            bar = next((p for p in structure._ancestors(a) if "action-bar" in p.classes), None)
            if bar is not None:
                box = bar if len([x for x in bar.walk() if x.tag == "a"]) == 1 else a
                edits.append((box.start, box.end, ""))
                continue
            own = next((p.attrs["id"] for p in structure._ancestors(a) if p.tag == "section" and p.attrs.get("id")), "")
            sid = own or next((n.attrs["id"] for n in root.walk() if n.tag == "section" and _WHERE_ID.search(n.attrs.get("id") or "")), "")
            if sid:
                name = structure.text_of(html, next(n for n in root.walk() if n.attrs.get("id") == sid).find("h1", "h2", "h3") or a) or structure.text_of(html, a)
                classes = f' class="{" ".join(a.classes)}"' if a.classes else ""
                edits.append((a.start, a.end, f'<a{classes} href="#{sid}">{" ".join(name.split())}</a>'))
            else:
                edits.append((a.start, a.end, ""))
        out.append(f.model_copy(update={"content": structure.splice(html, sorted(set(edits)))}) if edits else f)
    return out


def working_links(files: list, before: dict[str, str] | None = None) -> list:
    """No link to a section that isn't there, and no button that leads to where it stands already ("Find us" inside
    #find-us): that one goes to the first screen. A menu entry goes whole, words in a sentence stay as words.
    `before`: a live site's pages; a page is only looked at when it changed."""
    pages = {f.path: f.content for f in files if f.encoding == "utf8" and extension(f.path) == "html"}
    ids = {path: set(re.findall(r"""\sid\s*=\s*["']([^"']+)""", html)) for path, html in pages.items()}
    out = []
    for f in files:
        if f.path not in pages or (before or {}).get(f.path) == f.content:
            out.append(f)
            continue
        html = f.content
        root = structure.tree(html)
        hero = next((n for n in root.walk() if "hero" in n.classes), None)
        actions = next((n for n in hero.walk() if "actions" in n.classes and n.find("a") is not None), None) if hero is not None else None
        moved, edits = [], []
        for a in root.walk():
            page, _, sid = (a.attrs.get("href") or "").partition("#")
            if a.tag != "a" or not sid or sid == "top" or "skip-link" in a.classes or "://" in page:
                continue
            target = resolve(f.path, page) if page else f.path
            if target not in pages:
                continue
            up = list(structure._ancestors(a))
            if sid not in ids[target]:
                row = a.parent if a.parent is not None and a.parent.tag == "li" and len(a.parent.children) == 1 else a
                alone = row is not a or "button" in a.classes or any(p.tag == "nav" for p in up)
                edits.append((row.start, row.end, "") if alone else (a.start, a.end, html[a.inner:a.close]))
            elif target == f.path and "button" in a.classes and any(p.attrs.get("id") == sid for p in up) and "hero" not in {c for p in up for c in p.classes}:
                box = a
                while box.parent is not None and box.parent.tag == "div" and len(box.parent.children) == 1 \
                        and not structure.text_of(html, box.parent).replace(structure.text_of(html, a), "", 1).strip():
                    box = box.parent
                edits.append((box.start, box.end, ""))
                if actions is not None and not moved and not any((x.attrs.get("href") or "") == f"#{sid}" for x in actions.walk()) \
                        and sum(x.tag == "a" for x in actions.walk()) < 2:
                    moved.append(f' <a class="button button--ghost" href="#{sid}">{html[a.inner:a.close]}</a>')
        if moved:
            edits.append((actions.close, actions.close, moved[0]))
        html = structure.splice(html, sorted(edits))
        out.append(f if html == f.content else f.model_copy(update={"content": html}))
    return out
