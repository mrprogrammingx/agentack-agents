"""What makes one new site look unlike the next, settled in code (agent/design/styles/look2.css draws it):

- choose_first_screen: how the page opens, from the plan, the kind of business and how good its photo is. A photo fills the
  screen only when it can carry it; a trade people call opens on a bold field; without a good photo the words are the picture.
- fit_headlines: the size a headline takes from its length, and the width of its longest word, so that a long German,
  Armenian or Russian word is never cut or broken on a phone.
- vary_splits: words beside a photo, two or three times on a page, each time in another shape and on the other side.
- no_echoes: a line under an item that only says the item's name again ("Dogs welcome" / "Dogs welcome.").
Only for sites with look 2 (styles.look_of); free, no model."""

import html as html_lib
import re

from agent import action_bar, quality, structure

FIRST_SCREENS = ("photo", "beside", "bold", "wide", "words")
_FALLBACK = {"local": "beside", "clinic": "beside", "portfolio": "wide", "event": "photo"}
MIN_FULL = 1100  # px: a photo narrower than this is blurred across a whole screen
SHAPES = ("split--bleed", "split--tall", "split--over")
_SHAPED = re.compile(r"split--(?:bleed|tall|over)")


def choose_first_screen(planned: str, style: str, photos: list) -> str:
    """`photos`: the notes (agent/images.ImageNote) of the pictures that may open the page, best first; `strong` is what the
    photo check said (None: nobody judged it, the person's own)."""
    if style == "shop":  # its own first screens (shop.md)
        return planned
    planned = planned if planned in FIRST_SCREENS else _FALLBACK.get(style, "beside")
    if not photos:
        return "bold" if planned == "bold" and style != "event" else "words"
    first = photos[0]
    if planned == "photo" and (style == "clinic" or first.strong is False or first.width < MIN_FULL or first.width < 1.2 * first.height):
        planned = "beside"
    if planned == "wide" and first.width < 1.2 * first.height:
        planned = "beside"
    if planned == "bold" and style == "event":
        planned = "words"
    if style == "portfolio" and planned in ("beside", "bold"):
        planned = "wide"  # its layout has the words above the picture
    return planned


# ---- headlines ---------------------------------------------------------------------------------------------------------

def _em(ch: str) -> float:
    """About how wide a letter of a bold heading face is, in em. On the wide side: too small a headline is better than a cut one."""
    if "\u0531" <= ch <= "\u058f":
        return .9 if ch.isupper() else 0.43 if ch in "լյչւ" else 0.99 if ch in "ագդթխպտփֆ" else .7
    if "\u0400" <= ch <= "\u04ff":
        return .84 if ch.isupper() or ch in "жмшщюыф" else .64
    if "\u0590" <= ch <= "\u06ff" or "\ufb50" <= ch <= "\ufeff":
        return .58
    if ch in "ijlt.,:;'’!|()":
        return .36
    if ch in "mwMW":
        return .92
    return .74 if ch.isupper() else .58


def word_width(text: str) -> float:
    """The width of the longest word, in em. A word may break after its own hyphen or dash."""
    words = re.split(r"[\s\u200b]+|(?<=[-–—/])", quality.plain(text) or "")
    return max((sum(map(_em, w)) for w in words if w), default=1.0)


def fit_headlines(html: str) -> str:
    edits = []
    root = structure.tree(html)
    for n in root.walk():
        if n.tag not in ("h1", "h2") or n.end <= n.inner:
            continue
        text = " ".join(html_lib.unescape(structure.text_of(html, n)).split())
        if not text:
            continue
        long = f"{max(4.0, word_width(text)):.1f}"
        tag = html[n.start:n.inner]
        style = re.sub(r"\s*--long\s*:[^;]*;?", "", n.attrs.get("style") or "").strip().rstrip(";")
        new = _attr(tag, "style", f"{style}; --long:{long}" if style else f"--long:{long}")
        if n.tag == "h1" and any("hero" in p.classes for p in structure._ancestors(n)):
            size = "fit--short" if len(text) <= 26 else "fit--full" if len(text) > 46 else ""
            names = [c for c in n.classes if not c.startswith("fit")] + ["fit", size]
            new = structure._with_class(new, " ".join(filter(None, names)))
        if new != tag:
            edits.append((n.start, n.inner, new))
    return structure.splice(html, edits)


def _attr(tag: str, name: str, value: str) -> str:
    value = html_lib.escape(value, quote=True)
    pattern = re.compile(rf"""(\s{name}\s*=\s*)(?:"[^"]*"|'[^']*')""", re.I)
    return pattern.sub(lambda m: f'{m[1]}"{value}"', tag, count=1) if pattern.search(tag) else f'{tag[:-1].rstrip("/ ")} {name}="{value}">'


# ---- first screen ------------------------------------------------------------------------------------------------------

def open_page(html: str, first_screen: str) -> str:
    """The home page's first screen with the class of the choice, where the Builder's structure can take it."""
    hero = next((n for n in structure.tree(html).walk() if "hero" in n.classes), None)
    if hero is None:
        return html
    html = main_button(_way_on(html))
    hero = next(n for n in structure.tree(html).walk() if "hero" in n.classes)
    names = [c for c in hero.classes if c not in ("hero--bold", "hero--boxed")]
    if first_screen == "bold" and {"hero--split", "hero--band"} & set(names):
        names.append("hero--bold")
    if names == list(hero.classes):
        return html
    tag = html[hero.start:hero.inner]
    return structure.splice(html, [(hero.start, hero.inner, structure._with_class(tag, " ".join(names)))])


_THERE = re.compile(r"find|visit|where|locat|contact|book|order|reserv|hour", re.I)


def main_button(html: str) -> str:
    """One button of the first screen is the main one, never two quiet ones side by side."""
    hero = next((n for n in structure.tree(html).walk() if "hero" in n.classes), None)
    if hero is None:
        return html
    buttons = [n for n in hero.walk() if n.tag == "a" and "button" in n.classes]
    if not buttons or any("button--ghost" not in n.classes for n in buttons):
        return html
    n = next((b for b in buttons if _THERE.search(b.attrs.get("href") or "")), buttons[0])
    return structure.splice(html, [(n.start, n.inner, structure._with_class(html[n.start:n.inner], " ".join(c for c in n.classes if c != "button--ghost")))])


def _way_on(html: str) -> str:
    """A first screen without a button gets the menu's own entries for it: the last one (find us, visit, contact), and the first."""
    root = structure.tree(html)
    hero = next(n for n in root.walk() if "hero" in n.classes)
    if hero.find("a", "button", "form") is not None or (head := hero.find("h1")) is None:
        return html
    nav = next((n for n in root.walk() if "site-nav" in n.classes), None)
    ids = {n.attrs.get("id") for n in root.walk()} - {None, "", "main", hero.attrs.get("id")}
    ways = [(a.attrs["href"], " ".join(structure.text_of(html, a).split())) for a in (nav.walk() if nav is not None else ())
            if a.tag == "a" and (a.attrs.get("href") or "").startswith("#") and a.attrs["href"][1:] in ids and 0 < len(structure.text_of(html, a)) <= 28]
    if not ways:
        return html
    there = next((w for w in reversed(ways) if _THERE.search(w[0])), None)  # find us, visit, contact; else the first section comes first
    chosen = [w for w in (there or ways[0], next((w for w in ways if w not in (there, ways[0] if there is None else None)), None)) if w]
    buttons = "".join(f'<a class="button{" button--ghost" if i else ""}" href="{html_lib.escape(h, quote=True)}">{t}</a>' for i, (h, t) in enumerate(chosen))
    last = [c for c in head.parent.children if c.tag in ("p", "h1", "dl") and c.start >= head.start][-1]
    return structure.splice(html, [(last.end, last.end, f'<div class="actions">{buttons}</div>')])


# ---- words beside a photo ----------------------------------------------------------------------------------------------

def _is_photo(html: str, n) -> bool:
    return (n.tag in ("img", "picture") or n.find("img") is not None) and not structure.text_of(html, n)


def vary_splits(html: str) -> str:
    root = structure.tree(html)
    edits, turn, last_side = [], 0, ""
    for n in root.walk():
        if "split" not in n.classes or len(n.children) != 2 or any({"hero", "card", "visit", "split"} & set(p.classes) for p in structure._ancestors(n)):
            continue
        a, b = n.children
        if _is_photo(html, a) == _is_photo(html, b) or len([x for x in n.walk() if x.tag == "img"]) != 1:
            continue
        own = next((c for c in n.classes if _SHAPED.fullmatch(c)), "")
        words = b if _is_photo(html, a) else a
        if own:
            shape = own
        else:
            shape = SHAPES[turn % len(SHAPES)]
            if shape == "split--over" and (len(structure.text_of(html, words)) > 420 or words.find("ul", "ol", "dl") is not None):
                shape = "split--tall"  # a panel holds a few lines, not a list
        turn += 1
        first_seen = _is_photo(html, a) != ("split--reverse" in n.classes)  # the photo stands at the start side
        first = True if shape == "split--over" else last_side != "start" if last_side else first_seen
        last_side = "start" if first else "end"
        names = [c for c in n.classes if c != "split--reverse" and not _SHAPED.fullmatch(c)] + [shape]
        one, two = html[a.start:a.end], html[b.start:b.end]
        if first != _is_photo(html, a):
            one, two = two, one
        tag = structure._with_class(html[n.start:n.inner], " ".join(names))
        edits.append((n.start, n.end, tag + html[n.inner:a.start] + one + html[a.end:b.start] + two + html[b.end:n.end]))
    return structure.splice(html, edits) if edits else html


# ---- a line that says its name again -----------------------------------------------------------------------------------

def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[^\W_]{2,}", quality.plain(text).casefold())}


def no_echoes(html: str) -> str:
    edits = []
    for n in structure.tree(html).walk():
        if n.tag != "li" or n.parent is None or not {"menu", "rows", "work", "feature-list", "products"} & set(n.parent.classes):
            continue
        name = next((x for x in n.walk() if "menu__name" in x.classes or x.tag == "h3"), None)
        note = next((x for x in n.walk() if x.tag == "p" and (name is None or x.start > name.start) and "price" not in " ".join(x.classes)), None)
        if name is None or note is None or note.find("a", "img") is not None:
            continue
        said = _stems(structure.text_of(html, note))
        if said and said <= _stems(structure.text_of(html, name)):
            edits.append((note.start, note.end, ""))
    return structure.splice(html, edits) if edits else html


# ---- look 3 ------------------------------------------------------------------------------------------------------------

def one_sentence_large(html: str) -> str:
    """One sentence alone beside a photo is said large, like a quote: small text in a big empty half looked unfinished."""
    edits = []
    for n in structure.tree(html).walk():
        if "split" not in n.classes or len(n.children) != 2:
            continue
        for side in n.children:
            if _is_photo(html, side) or len(side.children) != 1 or (p := side.children[0]).tag != "p" or "big-words" in p.classes:
                continue
            text = " ".join(html_lib.unescape(structure.text_of(html, p)).split())
            outside = re.sub(r"<[^>]*>|<!--.*?-->", "", html[side.inner:p.start] + html[p.end:side.close], flags=re.S).strip()
            if 0 < len(text) <= 200 and not outside:
                edits.append((p.start, p.inner, structure._with_class(html[p.start:p.inner], " ".join([*p.classes, "big-words"]))))
                edits.append((p.inner, p.close, re.sub(r" ([—–]) ", "\u00a0\\1 ", html[p.inner:p.close])))  # no line starts with a dash
    return structure.splice(html, edits) if edits else html


_WHATSAPP = re.compile(r"(?:wa\.me/|whatsapp\.com/send\?phone=)\+?(\d{7,15})")


def one_number(html: str) -> str:
    """The same number twice in the footer, once to write and once to call, stands once with both ways beside it."""
    footer = next((n for n in structure.tree(html).walk() if "site-footer" in n.classes), None)
    if footer is None:
        return html
    rows = [(li, a) for li in footer.walk() if li.tag == "li" for a in li.walk() if a.tag == "a"]
    edits = []
    for li, a in rows:
        if not (m := _WHATSAPP.search(a.attrs.get("href") or "")) or len(re.sub(r"\D", "", structure.text_of(html, a))) < 7:
            continue
        call = next((o for o, b in rows if o is not li and (b.attrs.get("href") or "").startswith("tel:") and re.sub(r"\D", "", b.attrs["href"]) == m[1]), None)
        if call is None:
            continue
        icon = li.find("svg")
        svg = html[icon.start:icon.end] if icon is not None else ""
        also = f'<a class="contact-also" href="{html_lib.escape(a.attrs["href"], quote=True)}" target="_blank" rel="noopener">{svg}<span>WhatsApp</span></a>'
        edits += [(li.start, li.end, ""), (call.close, call.close, also)]
        break
    return structure.splice(html, sorted(edits)) if edits else html


_ACTIONS = (("WhatsApp", _WHATSAPP), ("call", re.compile(r"^tel:")), ("book", re.compile(r"book|reserv", re.I)),
            ("map", re.compile(r"google\.[a-z.]+/maps|maps\.google|maps\.app\.goo|maps\.apple|yandex\.[a-z]+/maps|openstreetmap")))


def _text(html: str, n) -> str:
    return " ".join(html_lib.unescape(re.sub(r"<[^>]*>", " ", html[n.inner:n.close])).split())


def header_button(html: str, add: bool = True) -> str:
    """The header's one button never repeats a link beside it: it offers the most useful other way (write, call, book,
    find us), or there is none. `add`: a header without a button gets one (the first screen's, if it repeats nothing)."""
    nodes = list(structure.tree(html).walk())
    header = next((n for n in nodes if "site-header" in n.classes), None)
    box = next((c for c in header.children if "container" in c.classes), None) if header is not None else None
    if box is None:
        return html
    own = [n for n in header.walk() if "button" in n.classes and n.tag == "a"]
    if not own and (not add or header.find("button") is not None):
        return html
    links = [a for li in header.walk() if li.tag == "li" for a in li.walk() if a.tag == "a"]
    hrefs, labels = {a.attrs.get("href") for a in links}, {_text(html, a).lower() for a in links}
    repeats = lambda href, text: href in hrefs or text.lower() in labels or not href  # noqa: E731
    if own and not any(repeats(b.attrs.get("href") or "", _text(html, b)) for b in own):
        return html
    hero = next((n for n in nodes if "hero" in n.classes), None)
    main = next((n for n in hero.walk() if n.tag == "a" and "button" in n.classes and "button--ghost" not in n.classes), None) if hero is not None else None
    found = None
    if main is not None and not repeats(main.attrs.get("href") or "", _text(html, main)) and 0 < len(_text(html, main)) <= 24:
        found = (main.attrs["href"], _text(html, main))
    lang = m[1] if (m := re.search(r'<html[^>]*\blang="([^"]*)"', html)) else "en"
    for kind, pattern in _ACTIONS if found is None else ():
        for a in (n for n in nodes if n.tag == "a" and pattern.search(n.attrs.get("href") or "") and n.attrs.get("href") not in hrefs):
            if kind == "book":
                text = _text(html, a)
            elif kind == "map":
                text = "Find us" if lang.lower().startswith("en") else action_bar.label("map", lang)
            else:
                text = action_bar.label(kind, lang)
            if 0 < len(text) <= 24 and text.lower() not in labels:
                found = (a.attrs["href"], text)
                break
        if found:
            break
    button = f'<a class="button button--header" href="{html_lib.escape(found[0], quote=True)}">{html_lib.escape(found[1], quote=False)}</a>' if found else ""
    if own:
        return structure.splice(html, sorted([(own[0].start, own[0].end, button), *((b.start, b.end, "") for b in own[1:])]))
    return structure.splice(html, [(box.close, box.close, button)]) if button else html


# ---- times and prices stay on one line ---------------------------------------------------------------------------------

_TIME = r"\d{1,2}(?:[:.]\d{2})?(?: ?(?:am|pm|a\.m\.|p\.m\.))?"
_MONEY = r"(?:[$€£]\s?\d[\d.,]*\d|[$€£]\s?\d|\d[\d.,]* ?(?:[€£֏₽]|(?:euros?|AMD|USD|EUR|դրամ|руб\.?)(?!\w)))"
_WHOLE = re.compile(rf"(?<![\w.,:])(?:(?=\d{{1,2}}(?:[:.]\d{{2}}| ?[ap]\.?m)){_TIME} ?[–—-] ?{_TIME}|(?:(?:from|ab|від|от) )?{_MONEY})", re.I)
_SKIP = ("head", "script", "style", "textarea", "svg", "title", "option")


def unbroken(html: str) -> str:
    """"7:00–18:00" and "from €70" never break in the middle: each in a span that keeps to one line."""
    out, inside = [], []  # the open tags whose words stay as they are
    for part in re.split(r"(<!--.*?-->|<[^>]*>)", html, flags=re.S):
        if part.startswith("<"):
            m = re.match(r"<(/?)([a-zA-Z0-9]+)", part)
            if m:
                name, kept = m[2].lower(), 'class="nowrap"' in part
                if not m[1] and not part.endswith("/>") and (name in _SKIP or kept or name == "span" and "span" in inside):
                    inside.append(name)
                elif m[1] and inside and inside[-1] == name:
                    inside.pop()
        elif not inside:
            part = _WHOLE.sub(lambda m: f'<span class="nowrap">{m[0]}</span>', part)
        out.append(part)
    return "".join(out)


# ---- a large photo with big words on it --------------------------------------------------------------------------------

_LAID_OUT = re.compile(r"split|menu-show|photo-pair|gallery|grid|card|tiles|products|rows|menu\b|feature|photo-words|hero")


def _rules_without(css: str, gone: set[str]) -> str:
    names = re.compile(r"\.(?:%s)(?![\w-])" % "|".join(map(re.escape, sorted(gone))))

    def rule(m: re.Match) -> str:
        head = re.sub(r"/\*.*?\*/", "", m[1], flags=re.S).strip()
        return "" if head and not head.startswith("@") and all(names.search(s) for s in head.split(",")) else m[0]

    return re.sub(r"@media[^{]*\{\s*\}\n?", "", re.sub(r"([^{}]+)\{[^{}]*\}[ \t]*\n?", rule, css))


def ready_photo_sections(files: list, force: dict[str, frozenset[int]] | None = None) -> tuple[list, bool]:
    """ready_photo_words on every page of a site, with its styles.css."""
    sheet = next((f for f in files if f.path == "styles.css" and f.encoding == "utf8"), None)
    pages = {f.path: f.content for f in files if f.encoding == "utf8" and f.path.endswith(".html")}
    css, new = sheet.content if sheet else "", {}
    for path, html in pages.items():
        others = "".join(v for k, v in {**pages, **new}.items() if k != path)
        after, css = ready_photo_words(html, css, others, (force or {}).get(path, frozenset()))
        if after != html:
            new[path] = after
    # Its layout is base.css's: the builder's own rules for it put the photo back out of place. Code's blocks stay.
    head, mark, tail = css.partition("/* agentack:")
    if "photo-words" in head:
        css = _rules_without(head, {"photo-words"}) + mark + tail
    if not new and (not sheet or css == sheet.content):
        return files, False
    if sheet:
        new[sheet.path] = css
    return [f.model_copy(update={"content": new[f.path]}) if f.path in new else f for f in files], True


def ready_photo_words(html: str, css: str, others: str = "", force: frozenset[int] = frozenset()) -> tuple[str, str]:
    """A section the builder made itself to lay words over a photo, remade with `.photo-words`, and its rules taken out.
    Meant: one picture, a few words, and the styles place the picture or a box around it absolutely. `force`: which
    of main's sections (counted from 1) the drawn page showed broken. `others`: the other pages, whose classes stay."""
    nodes = list(structure.tree(html).walk())
    main = next((n for n in nodes if n.tag == "main"), None)
    sections = [c for c in main.children if c.tag == "section"] if main is not None else []
    absolute = [m[1] for m in re.finditer(r"([^{}]+)\{[^{}]*position\s*:\s*absolute[^{}]*\}", css)]
    edits, gone = [], set()
    for at, section in enumerate(sections, 1):
        inside = list(section.walk())
        classes = {c for n in [section, *inside] for c in n.classes}
        images = [n for n in inside if n.tag == "img"]
        if len(images) != 1 or any(_LAID_OUT.fullmatch(c.split("__")[0].split("--")[0]) for c in classes):
            continue
        words = [n for n in inside if n.tag in ("h2", "h3", "p")]
        text = " ".join(_text(html, n) for n in words)
        if not 0 < len(text) <= 200 or any(n.tag in ("a", "form", "ul", "ol", "dl", "table", "iframe", "button") for n in inside):
            continue
        image = images[0]
        chain = {c for n in inside if n.start <= image.start and n.end >= image.end for c in n.classes}
        placed = any(re.search(r"\.%s(?![\w-])" % re.escape(c), s) for s in absolute for c in chain)
        if not (placed or at in force):
            continue
        keep = "".join(f' {k}="{html_lib.escape(section.attrs[k], quote=True)}"' for k in ("id", "aria-label", "aria-labelledby") if section.attrs.get(k))
        tag = re.sub(r'\s(?:class|style)="[^"]*"', "", html[image.start:image.end])
        heading = any(n.tag != "p" for n in words)
        said = ""
        for i, n in enumerate(words):
            label = f' id="{html_lib.escape(n.attrs["id"], quote=True)}"' if n.attrs.get("id") else ""
            big = ' class="big-words"' if n.tag == "p" and not heading and i == 0 else ""
            said += f"<{n.tag}{label}{big}>{html[n.inner:n.close]}</{n.tag}>"
        edits.append((section.start, section.end, f'<section class="photo-words"{keep}>{tag}<div class="container">{said}</div></section>'))
        gone |= classes - {"section", "container"}
    if not edits:
        return html, css
    html = structure.splice(html, edits)
    used = {c for m in re.finditer(r'class="([^"]*)"', html + others) for c in m[1].split()}
    gone -= used
    return html, _rules_without(css, gone) if gone else css
