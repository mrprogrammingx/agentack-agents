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

from agent import quality, structure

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


def header_button(html: str) -> str:
    """A header without a button gets the first screen's main one, shown on computers only (phones keep their header)."""
    nodes = list(structure.tree(html).walk())
    header = next((n for n in nodes if "site-header" in n.classes), None)
    hero = next((n for n in nodes if "hero" in n.classes), None)
    if header is None or hero is None or header.find("button") is not None or any("button" in n.classes for n in header.walk()):
        return html
    main = next((n for n in hero.walk() if n.tag == "a" and "button" in n.classes and "button--ghost" not in n.classes), None)
    box = next((c for c in header.children if "container" in c.classes), None)
    if main is None or box is None:
        return html
    label, href = " ".join(html_lib.unescape(structure.text_of(html, main)).split()), main.attrs.get("href") or ""
    if not href or not 0 < len(label) <= 24:
        return html
    button = f'<a class="button button--header" href="{html_lib.escape(href, quote=True)}">{html_lib.escape(label, quote=False)}</a>'
    edits = [(box.close, box.close, button)]
    for li in (n for n in header.walk() if n.tag == "li"):  # not the same way twice on one row
        if (a := li.find("a")) is not None and a.attrs.get("href") == href:
            edits.append((li.start, li.inner, structure._with_class(html[li.start:li.inner], " ".join([*li.classes, "in-button"]))))
    return structure.splice(html, sorted(edits))
