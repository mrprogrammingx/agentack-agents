"""Right-to-left fixes made in code: the Builder's own CSS (not base.css) on a right-to-left page (Persian,
Arabic, Urdu) is made to follow the text direction, so a section, a FAQ row or a contact box is never
drawn left to right. Sites with base.css only: the person's own uploaded sites are theirs.

In every stylesheet but base.css, and in the <style> blocks of the pages:
- `direction` and `unicode-bidi` are removed, except in rules that only target <bdi>, <code>, <pre>,
  <kbd>, <samp>, input[type=tel|email|url|number], [dir="ltr"], or elements that hold only a number,
  an email or a URL (looked up in the pages). Phone numbers are already kept left to right by <bdi>.
- `flex-direction: row-reverse` is removed on .split--reverse (base.css's order rule reverses it the
  right way in both directions) and in rules written for right to left ([dir="rtl"] ..., :dir(rtl)):
  the row already runs right to left there, so reversing it again puts it back left to right. This is
  how the FAQ "+" ended up after the question's right edge on a live Persian site.
- physical sides become logical ones, in rules not written for right to left (those already mean the
  physical side): margin/padding/border-left|right → -inline-start|end, float: left|right →
  inline-start|end, left:|right: → inset-inline-start|end (in a :focus rule the other side is also set to
  auto, so a skip link shown on focus lets go of its off-screen place). Kept: left: 50% with translateX(-50%) (it
  centres) and an off-screen value of -999px or beyond (a skip link's hiding place).
- text-align: left → start. text-align: right → start too: on a page in a right-to-left language,
  right is where the text starts, and the Builder writes it to mean that (end would push it left).
"""

import re
from html.parser import HTMLParser

from agent.checks import extension
from agent.quality import BASE_CSS
from agent.schemas import SiteFile

__all__ = ["fix_css", "fix_files"]

_NESTING_AT = ("@media", "@supports", "@layer", "@container", "@document")
_RTL_SCOPED = re.compile(r"""dir\s*=\s*["']?rtl|:dir\(\s*rtl""", re.I)
_LTR_SCOPED = re.compile(r"""dir\s*=\s*["']?ltr""", re.I)
_EXEMPT_TAG = re.compile(r"^(bdi|code|pre|kbd|samp)\b", re.I)
_EXEMPT_INPUT = re.compile(r"""^input\[type\s*=\s*["']?(tel|email|url|number)["']?\]""", re.I)
_SIMPLE = re.compile(r"^([a-z][a-z0-9-]*)?((?:[.#][\w-]+)+)?$", re.I)
_ONLY_NUMBER = re.compile(r"^\+?[\d\s().\-/]*\d[\d\s().\-/]*$")
_ONLY_EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_ONLY_URL = re.compile(r"^(https?://|www\.)\S+$", re.I)
_SIDES = {"left": "start", "right": "end"}
_BOX = re.compile(r"^(margin|padding|border)-(left|right)(-(?:width|style|color))?$", re.I)
_OFFSCREEN = re.compile(r"^-\s*(\d+)")


def fix_files(files: list[SiteFile]) -> tuple[list[SiteFile], list[str]]:
    """The files with the Builder's stylesheets fixed for a right-to-left site, and a note if any changed.
    The caller decides the site is ours (has base.css) and right to left."""
    texts = _HtmlTexts()
    for f in files:
        if f.encoding == "utf8" and extension(f.path) == "html":
            texts.feed(f.content)
    out: list[SiteFile] = []
    total = 0
    for f in files:
        kind = extension(f.path) if f.encoding == "utf8" else ""
        if kind == "css" and f.path != BASE_CSS:
            content, n = fix_css(f.content, texts.only_value)
        elif kind == "html":
            content, n = _fix_style_blocks(f.content, texts.only_value)
        else:
            out.append(f)
            continue
        total += n
        out.append(f.model_copy(update={"content": content}) if content != f.content else f)
    notes = [f"fixed {total} left-to-right rules for a right-to-left page"] if total else []
    return out, notes


def fix_css(css: str, only_value=lambda compound: False) -> tuple[str, int]:
    """The CSS with its rules fixed for a right-to-left page, and how many rules changed.
    `only_value(compound)` says whether the elements a simple selector (tag, .class, #id) names hold
    only a number, an email or a URL."""
    edits: list[tuple[int, int, str]] = []
    for selector, start, end in _rules(css, 0, len(css)):
        body = css[start:end]
        new = _fix_body(selector, body, only_value)
        if new != body:
            edits.append((start, end, new))
    for start, end, new in reversed(edits):
        css = css[:start] + new + css[end:]
    return css, len(edits)


_STYLE_BLOCK = re.compile(r"(<style\b[^>]*>)(.*?)(</style\s*>)", re.I | re.S)


def _fix_style_blocks(html: str, only_value) -> tuple[str, int]:
    """A page's <style> blocks fixed like a stylesheet, and how many rules changed."""
    count = 0

    def one(m: re.Match) -> str:
        nonlocal count
        css, n = fix_css(m.group(2), only_value)
        count += n
        return m.group(1) + css + m.group(3)

    return _STYLE_BLOCK.sub(one, html), count


# ---- one rule ---------------------------------------------------------------------------------------

def _fix_body(selector: str, body: str, only_value) -> str:
    rtl = bool(_RTL_SCOPED.search(selector))
    reverse_split = re.search(r"\.split--reverse(?![\w-])(?!\s*[>+~ ]\s*\S)", selector) is not None
    keep_direction = _keeps_direction(selector, only_value)
    focus = ":focus" in selector
    decls = _split_decls(body)
    props = {d.split(":", 1)[0].strip().lower(): d.split(":", 1)[1] for d in decls if ":" in d}
    centred = "translatex(-50%)" in props.get("transform", "").replace(" ", "").lower() or "translate(-50%" in props.get("transform", "").replace(" ", "").lower()
    out: list[str] = []
    for d in decls:
        if ":" not in d:
            out.append(d)
            continue
        raw_prop, value = d.split(":", 1)
        prop = raw_prop.strip().lower()
        val = value.strip().lower().replace("!important", "").strip()
        lead = raw_prop[: len(raw_prop) - len(raw_prop.lstrip())]
        if prop in ("direction", "unicode-bidi") and not keep_direction:
            continue
        if prop == "flex-direction" and val == "row-reverse" and (reverse_split or rtl):
            continue
        if not rtl:
            m = _BOX.match(prop)
            if m:
                new_prop = f"{m.group(1).lower()}-inline-{_SIDES[m.group(2).lower()]}{(m.group(3) or '').lower()}"
                out.append(f"{lead}{new_prop}:{value}")
                continue
            if prop == "float" and val in _SIDES:
                out.append(f"{lead}float:{value.lower().replace(val, 'inline-' + _SIDES[val])}")
                continue
            if prop in _SIDES and not _keeps_physical(prop, val, centred):
                out.append(f"{lead}inset-inline-{_SIDES[prop]}:{value}")
                if focus:  # a skip link shown on focus: let go of the off-screen side its own rule keeps
                    out.append(f"{lead}inset-inline-{'end' if prop == 'left' else 'start'}: auto")
                continue
        if prop == "text-align" and val in _SIDES:
            out.append(f"{lead}text-align:{value.lower().replace(val, 'start')}")
            continue
        out.append(d)
    return ";".join(out)


def _keeps_physical(prop: str, val: str, centred: bool) -> bool:
    if prop == "left" and val.replace(" ", "") == "50%" and centred:
        return True
    off = _OFFSCREEN.match(val.replace(" ", ""))
    return bool(off and int(off.group(1)) >= 999)


def _keeps_direction(selector: str, only_value) -> bool:
    """Whether every selector in the list targets only something that should stay left to right."""
    for part in _split_top(selector, ","):
        last = re.split(r"\s*[>+~]\s*|\s+", part.strip())[-1]
        if _LTR_SCOPED.search(part) or _EXEMPT_TAG.match(last) or _EXEMPT_INPUT.match(last):
            continue
        bare = re.sub(r"::?[\w-]+(\([^)]*\))?", "", last)
        if _SIMPLE.match(bare) and bare and only_value(bare):
            continue
        return False
    return True


# ---- reading CSS ------------------------------------------------------------------------------------

def _skip(css: str, i: int) -> int:
    """The index after a comment or string starting at i (i itself if neither)."""
    if css.startswith("/*", i):
        j = css.find("*/", i + 2)
        return len(css) if j < 0 else j + 2
    if css[i] in "\"'":
        q, j = css[i], i + 1
        while j < len(css) and css[j] != q:
            j += 2 if css[j] == "\\" else 1
        return j + 1
    return i


def _find(css: str, i: int, end: int, chars: str) -> int:
    while i < end:
        j = _skip(css, i)
        if j != i:
            i = j
            continue
        if css[i] in chars:
            return i
        i += 1
    return end


def _close(css: str, i: int, end: int) -> int:
    """The index of the } that closes the { at i."""
    depth, i = 0, i
    while i < end:
        j = _skip(css, i)
        if j != i:
            i = j
            continue
        if css[i] == "{":
            depth += 1
        elif css[i] == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return end


def _rules(css: str, start: int, end: int):
    """(selector, body start, body end) for every style rule, inside @media and the like too."""
    i = start
    while i < end:
        brace = _find(css, i, end, "{;}")
        if brace >= end:
            return
        if css[brace] != "{":
            i = brace + 1
            continue
        prelude = re.sub(r"/\*.*?\*/", "", css[i:brace], flags=re.S).strip()
        close = _close(css, brace, end)
        if prelude.lower().startswith(_NESTING_AT):
            yield from _rules(css, brace + 1, close)
        elif not prelude.startswith("@"):
            yield prelude, brace + 1, close
        i = close + 1


def _split_top(text: str, sep: str) -> list[str]:
    """`text` split at `sep` outside brackets, strings and comments."""
    parts, depth, last, i = [], 0, 0, 0
    while i < len(text):
        j = _skip(text, i)
        if j != i:
            i = j
            continue
        c = text[i]
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif c == sep and depth == 0:
            parts.append(text[last:i])
            last = i + 1
        i += 1
    parts.append(text[last:])
    return parts


def _split_decls(body: str) -> list[str]:
    return _split_top(body, ";")


# ---- what elements hold -----------------------------------------------------------------------------

class _HtmlTexts(HTMLParser):
    """Each element's tag, id, classes and full text, across all pages."""

    _VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.elements: list[tuple[str, str, set[str], list[str]]] = []
        self._open: list[tuple[str, str, set[str], list[str]]] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        el = (tag, a.get("id") or "", set((a.get("class") or "").split()), [])
        self.elements.append(el)
        if tag not in self._VOID:
            self._open.append(el)

    def handle_endtag(self, tag):
        for k in range(len(self._open) - 1, -1, -1):
            if self._open[k][0] == tag:
                del self._open[k:]
                return

    def handle_data(self, data):
        for el in self._open:
            el[3].append(data)

    def only_value(self, compound: str) -> bool:
        tag = re.match(r"^[a-z][a-z0-9-]*", compound, re.I)
        ids = re.findall(r"#([\w-]+)", compound)
        classes = set(re.findall(r"\.([\w-]+)", compound))
        found = [
            " ".join("".join(e[3]).split()) for e in self.elements
            if (not tag or e[0] == tag.group(0).lower()) and all(i == e[1] for i in ids) and classes <= e[2]
        ]
        return bool(found) and all(
            t and (_ONLY_NUMBER.match(t) or _ONLY_EMAIL.match(t) or _ONLY_URL.match(t)) for t in found
        )
