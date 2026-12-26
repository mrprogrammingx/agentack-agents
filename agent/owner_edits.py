"""What the owner changed on the live site outside the chat (by hand, or by uploading files) is never undone by a change here.

- compare: the live files against the ones we last published give `Edits`: the texts the owner wrote ("owner's words"),
  the texts they deleted, and the files they added, changed or removed. Moved text and an SVG that AgenTack cleaned are
  not changes. They are kept with the chat (store.py, owner_edits), so later changes respect them too.
- note: what the Planner, the Builder and the Reviewer are told.
- Guard: after the AI, and after every clean-up step in code, `restore` puts the owner's words back, takes deleted text
  out again and keeps their files; `missing` lists what code could not put back. A text the request asks to change, or
  to bring back, is not guarded.
"""

import base64
import html as html_lib
import re
from array import array
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache
from xml.etree import ElementTree

from agent import structure
from agent.checks import TEXT_EXTENSIONS, extension
from agent.keep import _KIND, _LANG, _SHORTER, _WORDING, Asked, _meet, _stems
from agent.schemas import Issue, SiteFile

BASE_CSS = "base.css"
MAX_TOLD = 40  # texts listed for the models; code checks them all
_INLINE = {"a", "abbr", "b", "bdi", "bdo", "br", "button", "cite", "code", "data", "dfn", "em", "i", "img", "kbd", "label", "mark",
           "picture", "q", "s", "small", "source", "span", "strong", "sub", "sup", "time", "u", "var", "wbr"}
_SILENT = {"script", "style", "svg", "template", "noscript", "head", "iframe", "textarea", "title"}
_HUSH = re.compile(r"<!--.*?-->|<(script|style|svg|template|noscript|iframe|textarea|title)\b.*?</\1\s*>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
_TITLE = re.compile(r"(<title\b[^>]*>)(.*?)(</title\s*>)", re.S | re.I)
_DESCRIPTION = re.compile(r"""(<meta\b(?=[^>]*\bname\s*=\s*["']description["'])[^>]*?\bcontent\s*=\s*)("[^"]*"|'[^']*')""", re.I)
_BACK = re.compile(r"\b(?:undo|restore|revert|bring (?:\w+ ){0,6}back|put (?:\w+ ){0,6}back|(?:was|were) before|old|previous)\b", re.I)
_ADD = re.compile(r"\b(?:add(?:ing)?|include|insert|show|mention|write|new)\b", re.I)
_GO = re.compile(r"\b(?:remov\w*|delet\w*|drop|replac\w*|take (?:\w+ ){0,4}(?:out|off|away)|get rid)\b", re.I)
_LOOKS = re.compile(r"\b(?:colou?rs?|bold|italic|bigger|larger|smaller|fonts?|background|align\w*|cent(?:er|re)\w*|spacing|border|shadow|blue|red|green|"
                    r"black|white|dark\w*|light\w*|size)\b", re.I)
_VALUE = {
    "price": re.compile(r"[$€£¥֏₽﷼₴₺]\s?\d|\d\s?(?:[$€£¥֏₽﷼₴₺]|(?:eur|euros?|usd|gbp|amd|dollars?|pounds?|drams?|rub)\b)", re.I),
    "hours": re.compile(r"\d[:.]\d\d|\d\s?(?:am|pm)\b|\b(?:mon|tues|wednes|thurs|fri|satur|sun)day", re.I),
    "contact": re.compile(r"@|\d(?:[\s().-]*\d){5,}"),
}
_SMALL = _stems("change update edit correct raise lower increase reduce make please set want need new now price prices cost costs euro euros eur usd "
                "dollar dollars the our all every each site website page text texts words hours open opening times phone number email contact "
                "from into with that this there here should would could have has instead replace remove delete")


# ---- the words of a page ---------------------------------------------------------------------------------------------

@lru_cache(maxsize=256)
def said(html: str) -> str:
    """The visible words of a piece of a page, one space between them."""
    return " ".join(html_lib.unescape(_TAG.sub(" ", _HUSH.sub(" ", html))).split())


def _key(text: str) -> str:
    return "".join(text.split())  # "€<b>30</b>" and "€30" are the same words


def _pattern(text: str) -> re.Pattern:
    """`text` letter for letter, never as a part of a longer word or number; spaces may differ where tags stand."""
    body = r"\s*".join(map(re.escape, re.findall(r"\w+|[^\w\s]", text)))
    left = r"(?<!\w)(?<!\d[.,])" if re.match(r"\w", text) else ""
    return re.compile(left + body + (r"(?!\w)(?![.,]\d)" if re.search(r"\w$", text) else ""))


@lru_cache(maxsize=64)
def _packed(words: str) -> tuple[str, array]:
    """`words` without its spaces, and where each letter stands in it."""
    at = array("I", [m.start() for m in re.finditer(r"\S", words)])
    return "".join(words[i] for i in at), at


def _times(text: str, words: str) -> int:
    """How often `text` stands in `words`. A plain search finds the places (a site has thousands of texts), the pattern judges them."""
    if not (key := "".join(re.findall(r"\S", text))):
        return 0
    packed, at = _packed(words)
    pattern, count, i = None, 0, packed.find(key)
    while i >= 0:
        pattern = pattern or _pattern(text)
        hit = bool(pattern.match(words, at[i]))
        count, i = count + hit, packed.find(key, i + (len(key) if hit else 1))
    return count


@dataclass
class Run:
    """A paragraph, a list row, a heading, a link of a menu: the words a reader takes as one."""
    start: int
    end: int
    text: str
    node: structure.Node
    heading: str = ""


def _parsed(html: str) -> structure.Node:
    """The page's tree, with a <p> or <li> whose end tag is left out ending where its parent does."""
    root = structure.tree(html)
    root.close = root.end = len(html)
    for n in root.walk():
        if n.end <= n.inner and n.tag not in structure._VOID and not html[n.start:n.inner].endswith("/>"):
            n.close = n.end = n.parent.close
    return root


def runs(html: str) -> list[Run]:
    root, out = _parsed(html), []

    def flat(n) -> bool:
        return n.tag in _INLINE and all(flat(c) for c in n.children) or n.tag == "svg"

    def add(start: int, end: int, n) -> None:
        if text := said(html[start:end]):
            out.append(Run(start, end, text, n))

    def visit(n) -> None:
        start, close, own, loose = n.inner, n.close, n.inner, ""
        for c in n.children:
            loose += html[own:c.start]
            own = c.end
        apart = not said(loose + html[own:close])  # no words of its own: links side by side are each their own
        for c in n.children:
            if flat(c) and not (apart and c.tag in ("a", "button") and len(n.children) > 1):
                continue
            add(start, c.start, n)
            start = c.end
            if c.tag not in _SILENT:
                visit(c)
        add(start, close, n)

    visit(root)
    heading = ""
    for r in out:
        if r.node.tag in ("h1", "h2", "h3"):
            heading = r.text
        r.heading = heading
    return out


def _pages(files: list[SiteFile]) -> list[SiteFile]:
    return [f for f in files if f.encoding == "utf8" and extension(f.path) == "html"]


def _attributes(html: str) -> dict[tuple[str, str], str]:
    """What is written outside the running text: the title, the description, a picture's alt text, where a link leads."""
    out = {}
    if m := _TITLE.search(html):
        out["title", ""] = " ".join(html_lib.unescape(m[2]).split())
    if m := _DESCRIPTION.search(html):
        out["description", ""] = " ".join(html_lib.unescape(m[2][1:-1]).split())
    for n in _parsed(html).walk():
        if n.tag == "img" and n.attrs.get("src"):
            out["alt", n.attrs["src"]] = " ".join(n.attrs.get("alt", "").split())
        elif n.tag == "a" and re.match(r"(?:tel:|mailto:|https?:)", n.attrs.get("href", "")) and (text := said(html[n.inner:n.close])):
            out.setdefault(("link", text), n.attrs["href"].strip())
    return out


# ---- the files as AgenTack returns them --------------------------------------------------------------------------------

def as_ours(f: SiteFile) -> SiteFile:
    """AgenTack picks the shorter encoding; here text files are text and all others base64."""
    if extension(f.path) in TEXT_EXTENSIONS:
        if f.encoding == "base64":
            try:
                return f.model_copy(update={"content": base64.b64decode(f.content).decode("utf-8"), "encoding": "utf8"})
            except ValueError:  # not UTF-8: carried as it is
                return f
    elif f.encoding == "utf8":
        return f.model_copy(update={"content": base64.b64encode(f.content.encode()).decode(), "encoding": "base64"})
    return f


def only_cleaned(ours: str, live: str) -> bool:
    """`live` is our SVG after AgenTack's cleaner: the same drawing, with some parts and attributes left out."""
    def read(text: str):
        if re.search(r"<!(?:DOCTYPE|ENTITY)", text, re.I):
            raise ElementTree.ParseError
        return list(ElementTree.fromstring(text).iter())

    def plain(value: str | None) -> str:
        return re.sub(r"\s", "", value or "").casefold()

    def kept(new, old) -> bool:
        if new.tag != old.tag or not all(part in plain(old.text) for part in re.split(r"[{};]" if new.tag.endswith("style") else r"\s", plain(new.text))):
            return False
        return all(name in old.attrib and (plain(v) == plain(old.attrib[name]) or name == "style" and all(
            d in plain(old.attrib[name]) for d in plain(v).split(";"))) for name, v in new.attrib.items())

    try:
        before, after = read(ours), read(live)
    except ElementTree.ParseError:
        return False
    rest = iter(before)
    drawn = ("path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "use")

    def shapes(nodes) -> int:
        return sum(n.tag.rsplit("}", 1)[-1] in drawn for n in nodes)

    return shapes(before) == shapes(after) and all(any(kept(n, o) for o in rest) for n in after)


def _same(ours: SiteFile, live: SiteFile) -> bool:
    if ours.content == live.content and ours.encoding == live.encoding:
        return True
    return extension(ours.path) == "svg" and ours.encoding == live.encoding == "utf8" and only_cleaned(ours.content, live.content)


# ---- what changed -------------------------------------------------------------------------------------------------------

@dataclass
class Words:
    page: str
    text: str  # what the owner wrote; "" when they only deleted
    was: str = ""  # what stood there; "" when they only added
    kind: str = "text"  # text, title, description, alt, link
    key: str = ""  # the picture of an alt text, the words of a link
    heading: str = ""  # the heading it stands under


@dataclass
class Edits:
    words: list[Words] = field(default_factory=list)
    added: set[str] = field(default_factory=set)  # files that are the owner's own
    changed: set[str] = field(default_factory=set)  # files of ours they changed
    gone: set[str] = field(default_factory=set)  # files of ours they removed

    def __bool__(self) -> bool:
        return bool(self.words or self.added or self.changed or self.gone)

    @property
    def files(self) -> set[str]:
        return self.added | self.changed

    def as_dict(self) -> dict:
        return {"words": [asdict(w) for w in self.words], **{k: sorted(getattr(self, k)) for k in ("added", "changed", "gone")}}

    @classmethod
    def from_dict(cls, data: dict | None) -> "Edits":
        data = data or {}
        return cls([Words(**w) for w in data.get("words", [])], *(set(data.get(k, [])) for k in ("added", "changed", "gone")))

    def after(self, files: list[SiteFile]) -> "Edits":
        """What still holds for `files`: a text that is no longer there was changed since, one that is back is not deleted."""
        words = {f.path: said(f.content) for f in _pages(files)}
        attributes = {f.path: _attributes(f.content) for f in _pages(files)}
        out: dict[tuple, Words] = {}
        for w in self.words:
            if w.kind != "text":
                if w.page in attributes and attributes[w.page].get((w.kind, w.key)) == w.text:
                    out[w.page, w.kind, w.key] = w
                continue
            on = [p for p in dict.fromkeys([w.page, *words]) if _times(w.text, words.get(p, ""))]  # maybe moved to another page
            text, was = w.text if on else "", w.was if not _times(w.was, words.get(w.page, "")) else ""
            if text or was:
                page = on[0] if on else w.page
                out[page, text, was] = Words(page, text, was, heading=w.heading)
        there = {f.path for f in files}
        return Edits(list(out.values()), self.added & there, self.changed & there, self.gone - there)


def _text_changes(path: str, ours: str, live: str) -> list[Words]:
    before, after = runs(ours), runs(live)
    out = []
    matcher = SequenceMatcher(None, [_key(r.text) for r in before], [_key(r.text) for r in after], autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            continue
        old, new = before[i1:i2], after[j1:j2]
        for at, r in enumerate(new):
            best = old[at] if len(old) == len(new) else max(old, key=lambda o: _alike(o.text, r.text), default=None)
            if best is not None and (len(old) == len(new) or _alike(best.text, r.text) >= 0.4):
                old = old if len(old) == len(new) else [o for o in old if o is not best]
                out.append(Words(path, r.text, best.text, heading=r.heading))
            else:
                out.append(Words(path, r.text, heading=r.heading))
        if len(before[i1:i2]) != len(new):
            out += [Words(path, "", o.text, heading=o.heading) for o in old]
    return out


def _alike(a: str, b: str) -> float:
    m = SequenceMatcher(None, a.casefold(), b.casefold(), autojunk=False)
    return m.ratio() if m.quick_ratio() >= 0.4 else 0.0


def compare(ours: list[SiteFile], live: list[SiteFile], earlier: Edits | None = None) -> Edits:
    """The owner's changes: from `ours` (as we last published them) to `live`, with the `earlier` ones that still hold."""
    old, now = {f.path: f for f in ours}, {f.path: f for f in live}
    earlier = earlier or Edits()
    changed = {p for p in old.keys() & now.keys() if not _same(old[p], now[p])}
    found: list[Words] = []
    for path in sorted(changed):
        a, b = old[path], now[path]
        if extension(path) != "html" or a.encoding != "utf8" or b.encoding != "utf8":
            continue
        found += _text_changes(path, a.content, b.content)
        was = _attributes(a.content)
        found += [Words(path, v, was.get(k, ""), *k) for k, v in _attributes(b.content).items() if v and was.get(k) != v]
    for path in sorted(now.keys() - old.keys()):
        if now[path] in _pages(live):
            found += [Words(path, r.text, heading=r.heading) for r in runs(now[path].content)]
            found += [Words(path, v, "", *k) for k, v in _attributes(now[path].content).items() if v]
    for path in sorted(old.keys() - now.keys()):
        if old[path] in _pages(ours):
            found += [Words(path, "", r.text, heading=r.heading) for r in runs(old[path].content)]
    # A text that only moved is neither new nor deleted.
    had, has = " \n ".join(said(f.content) for f in _pages(ours)), " \n ".join(said(f.content) for f in _pages(live))
    kept = []
    for w in found:
        if w.kind == "text":
            text = w.text if w.page not in old or _times(w.text, has) > _times(w.text, had) else ""
            was = w.was if _times(w.was, has) < _times(w.was, had) else ""
            if not text and not was:
                continue
            w = Words(w.page, text, was, heading=w.heading)
        kept.append(w)
    merged = Edits([*earlier.words, *kept], earlier.added | (now.keys() - old.keys()),
                   (earlier.changed | changed) - earlier.added, earlier.gone | (old.keys() - now.keys()))
    return merged.after(live)


_WEIGHTY = re.compile(r"\d|@")  # a price, a phone number, opening hours, an address, a date, an email


def of_unknown_site(files: list[SiteFile]) -> Edits:
    """For a chat that starts from a live site it knows nothing about (its chat is gone, or the owner uploaded it): what a
    change may not touch unasked. Facts with a number or an email, and where links lead: a model's slip there costs the
    owner a customer, while the rest of the words stay free to improve. On a site this service didn't build, every file
    is the owner's as well: scripts and data go along untouched."""
    found = compare([], files)
    words = [w for w in found.words if w.kind == "link" or _WEIGHTY.search(w.text)]
    return Edits(words, set() if built_here(files) else {f.path for f in files})


def built_here(files: list[SiteFile]) -> bool:
    return any(f.path == BASE_CSS for f in files)


# ---- what the models are told --------------------------------------------------------------------------------------------

def _quoted(text: str) -> str:
    return "“" + (text if len(text) <= 200 else text[:199] + "…") + "”"


def note(edits: Edits) -> str:
    """For the plan's notes and the Planner; "" when the owner changed nothing."""
    lines = []
    written, deleted = [w for w in edits.words if w.text], [w for w in edits.words if w.was]
    if written:
        lines.append("The owner changed these texts by hand. Keep each exactly, letter for letter, unless the request asks to change it:")
        lines += [f"- {w.page}{'' if w.kind == 'text' else f' ({w.kind})'}: {_quoted(w.text)}" for w in written[-MAX_TOLD:]]
        if len(written) > MAX_TOLD:
            lines.append("- and every other text on " + ", ".join(sorted({w.page for w in written})[:20]))
    if deleted:
        lines.append("The owner took these texts off the site. Never bring one back unless the request asks for it:")
        lines += [f"- {_quoted(w.was)}" for w in deleted[-MAX_TOLD:]]
    if edits.files:
        lines.append("The owner added or changed these files. Never delete them: " + ", ".join(sorted(edits.files)[:MAX_TOLD]))
    if edits.gone:
        lines.append("The owner removed these files. Never make them again: " + ", ".join(sorted(edits.gone)[:MAX_TOLD]))
    return "\n".join(lines)


def without_old_made_up(made_up: list, live: list[SiteFile]) -> list:
    """The made-up details still on the live pages: one the owner replaced is no longer listed for the Builder."""
    words = " ".join(said(f.content) for f in _pages(live)).casefold()
    return [m for m in made_up if " ".join(m.value.split()).casefold() in words]


def brief(files: list[SiteFile], paths: set[str]) -> list[SiteFile]:
    """For a prompt: the owner's own data files by name, not in full."""
    return [f.model_copy(update={"content": "(the owner's own file, kept as it is)"})
            if f.path in paths and f.encoding == "utf8" and len(f.content) > 2000 else f for f in files]


# ---- the guard -------------------------------------------------------------------------------------------------------------

def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+", text))


def _whole(html: str, n: structure.Node, text: str) -> structure.Node:
    """The widest element that says `text` and nothing else, and holds no picture beside it."""
    while n.parent is not None and n.parent.parent is not None and n.parent.tag not in ("main", "body", "header", "footer", "nav", "html") \
            and _key(said(html[n.parent.inner:n.parent.close])) == _key(text) \
            and n.parent.find("img", "picture", "video", "form") is None:
        n = n.parent
    return n


class Guard:
    """The owner's edits against one request and the live files the change starts from."""

    def __init__(self, edits: Edits, live: list[SiteFile], asked: Asked, listed: list[str] = ()):
        self.edits, self.asked, self.request = edits, asked, asked.request
        self.live = {f.path: f for f in live}
        self.listed = [_key(t) for t in listed if t.strip()]  # what the Planner read in the request, in any language
        self.live_words = {f.path: said(f.content) for f in _pages(live)}
        self.live_runs = {f.path: runs(f.content) for f in _pages(live)}
        self.clauses = [c for c in re.split(r"[.;:!?\n]+(?:\s|$)|,\s|\band\b|\bthen\b|\bbut\b", self.request) if c.strip()]
        self.written = [w for w in edits.words if w.text and not self._may_change(w)]
        self.deleted = [w for w in edits.words if w.was and w.kind == "text" and not self._may_return(w)]
        # "Add a line to the haircut": something may come between the owner's words, and each still stands, in order.
        adding = [_stems(c) - _SMALL for c in self.clauses if _ADD.search(c)]
        self.roomy = {id(w) for w in self.written if any(_meet(_stems(w.text), own) for own in adding)}

    # What the request lets go

    def _named(self, text: str) -> bool:
        key = _key(text)
        return any(t == key or len(t) > 5 and t in key or len(key) > 5 and key in t for t in self.listed)

    def _another(self, words: set[str], w: Words) -> bool:
        """The clause names something else on the site."""
        return any(_meet(words, _stems(r.text)) for page in self.live_runs.values() for r in page if _key(r.text) != _key(w.text))

    def _may_change(self, w: Words) -> bool:
        a = self.asked
        words = _stems(w.key if w.kind == "link" else w.text)
        if a.everything or self._named(w.text) or a._list(words) or w.heading and a._list(_stems(w.heading)):
            return True
        for clause in [*a.changes, *a.goes]:
            wording = bool(_WORDING.search(clause))
            if _LOOKS.search(clause) and not (wording or _GO.search(clause) or re.search(r"\d", clause)):
                continue  # how it looks, not what it says
            own = _stems(clause) - _SMALL
            both = _meet(words, own)
            if both and (len(words) <= 6 or len(both) >= 2 or wording):
                return True
            if (wording or _GO.search(clause)) and _meet(_stems(w.heading), own):
                return True
            if not words and _numbers(w.text) & _numbers(clause):
                return True
            about = wording or any(_KIND[k].search(clause) and v.search(w.text) for k, v in _VALUE.items())
            if about and not self._another(own, w):
                return True
        return bool(_SHORTER.search(self.request)) and w.kind == "text" and not _numbers(w.text)

    def _may_return(self, w: Words) -> bool:
        if self.asked.everything or self._named(w.was):
            return True
        back, adds = bool(_BACK.search(self.request)), bool(_ADD.search(self.request))
        numbers = _numbers(w.was) - _numbers(w.text)
        if numbers and numbers <= _numbers(self.request):
            return True
        words, title = _stems(w.was) - _SMALL, _stems(w.heading)
        for clause in self.clauses:
            own = _stems(clause) - _SMALL
            if back and (not own or _meet(words | title, own)):
                return True
            if not numbers and (both := _meet(words, own)) and len(both) * 2 >= min(len(words), len(own)):
                return True
            if adds and not w.text and _meet(title, own):
                return True
        # One or two words ("Contact") are no sign of old text when the request adds something.
        return adds and not numbers and len(w.was.split()) < 3

    def _file_named(self, path: str) -> bool:
        name = path.rsplit("/", 1)[-1].casefold()
        return self.asked.everything or name in self.request.casefold() or any(name in t.casefold() for t in self.asked.listed)

    @property
    def carried(self) -> list[SiteFile]:
        """The owner's data files (text, JSON, scripts, drawings): they go along untouched, like pictures."""
        return [f for p, f in self.live.items() if f.encoding == "utf8" and not self._file_named(p) and (
            p in self.edits.added and extension(p) not in ("html", "css") or p in self.edits.changed and extension(p) in ("svg", "txt", "json"))]

    def told(self) -> str:
        return note(Edits([*(Words(w.page, w.text, "", w.kind, w.key) for w in self.written), *(Words(w.page, "", w.was) for w in self.deleted)],
                          self.edits.added, self.edits.changed, {p for p in self.edits.gone if not self._file_named(p)}))

    # After the AI and after every step in code

    def untouched(self, built: list[SiteFile]) -> set[str]:
        """The owner's pages and styles that the AI left exactly as they are: our clean-up leaves them alone too."""
        now = {f.path: f.content.strip() for f in built}
        return {p for p in self.edits.files if p in self.live and self.live[p].encoding == "utf8" and now.get(p) == self.live[p].content.strip()}

    def uncleaned(self, files: list[SiteFile], built: list[SiteFile]) -> list[SiteFile]:
        """Right after the clean-up: its changes to the owner's own pages and stylesheets are taken back."""
        same, wrote = self.untouched(built), {f.path: f for f in built}
        out = []
        for f in files:
            if f.path in same:
                f = self.live[f.path]
            elif f.path != BASE_CSS and f.path in wrote and extension(f.path) == "css" and self.edits.files:
                f = wrote[f.path]  # rules the clean-up calls unused may belong to a page it doesn't know
            out.append(f)
        return out

    def restore(self, files: list[SiteFile]) -> list[SiteFile]:
        """The files with the owner's words, deletions and files as they left them. A second run changes nothing."""
        if not self.edits:
            return files
        there = {f.path for f in files}
        for path in sorted(self.edits.added - there):  # an added page or stylesheet the AI left out
            if path in self.live and not self._file_named(path) and not self.asked.part(path.rsplit(".", 1)[0]):
                files = [*files, self.live[path]]
        for path in sorted((self.edits.gone & there) - self.live.keys()):
            if not self._file_named(path) and not (extension(path) == "html" and _ADD.search(self.request)
                                                   and _meet(_stems(path.rsplit(".", 1)[0]), _stems(self.request))):
                files = [f.model_copy(update={"content": structure.unlink_page(f.content, f.path, path)}) if f in _pages(files) else f
                         for f in files if f.path != path]
        out = []
        for f in files:
            if f.encoding == "utf8" and extension(f.path) == "html":
                html = f.content
                for w in self.written:
                    if w.page == f.path and not self._holds(w, html):
                        html = self._put_back(w, html)
                f = f.model_copy(update={"content": html}) if html != f.content else f
            out.append(f)
        return self._take_out(out)

    def _translated(self, html: str, page: str) -> bool:
        old, new = _LANG.search(self.live[page].content) if page in self.live else None, _LANG.search(html)
        return bool(old and new and old[1].lower() != new[1].lower())

    def _holds(self, w: Words, html: str) -> bool:
        if w.kind != "text":
            now = _attributes(html).get((w.kind, w.key))
            if w.kind in ("alt", "link"):  # the picture or the link itself may have gone
                return now is None or now == w.text
            return now == w.text or self._translated(html, w.page)
        if self._translated(html, w.page):
            return _numbers(w.text) <= _numbers(said(html))
        if id(w) in self.roomy and re.search(r"(?<!\w)" + r".{0,200}?".join(map(re.escape, w.text.split())) + r"(?!\w)", said(html)):
            return True
        return _times(w.text, said(html)) >= max(1, _times(w.text, self.live_words.get(w.page, "")))

    def _put_back(self, w: Words, html: str) -> str:
        if self._translated(html, w.page):
            return html
        if w.kind != "text":
            return self._put_attribute(w, html)
        live = self.live_runs.get(w.page, [])
        for _ in range(max(1, sum(_key(r.text) == _key(w.text) for r in live))):  # the same words may stand twice
            if self._holds(w, html):
                break
            now = runs(html)
            edit = self._place(w, live, now, html)
            if edit is None:
                break
            html = structure.splice(html, [edit])
        return html

    def _place(self, w: Words, live: list[Run], now: list[Run], html: str) -> tuple[int, int, str] | None:
        """Where the words belong in the new page: in place of what replaced them, else beside their old neighbour."""
        source = self.live[w.page].content
        matcher = SequenceMatcher(None, [_key(r.text) for r in live], [_key(r.text) for r in now], autojunk=False)
        codes = matcher.get_opcodes()
        for op, i1, i2, j1, j2 in codes:
            mine = [i for i in range(i1, i2) if _pattern(w.text).search(live[i].text)]
            if op in ("equal", "insert") or not mine:
                continue
            i = mine[0]
            known = {_key(r.text) for r in live} - {_key(w.was)}
            spots = [r for r in now[j1:j2] if _key(r.text) not in known]
            likely = max(spots, key=lambda r: max(_alike(r.text, live[i].text), _alike(r.text, w.was) if w.was else 0), default=None)
            if likely is not None and (max(_alike(likely.text, live[i].text), _alike(likely.text, w.was)) >= 0.45
                                       or i2 - i1 == j2 - j1 and now[j1 + i - i1] is likely):
                return likely.start, likely.end, source[live[i].start:live[i].end]
            whole = _whole(source, live[i].node, live[i].text)
            if whole.parent is None or _key(said(source[whole.start:whole.end])) != _key(live[i].text):
                return None
            block = source[whole.start:whole.end]
            same = {a: b for o, a1, a2, b1, _ in codes if o == "equal" for a, b in zip(range(a1, a2), range(b1, b1 + a2 - a1))}
            for step in (range(i - 1, -1, -1), range(i + 1, len(live))):
                for k in step:
                    beside = _whole(source, live[k].node, live[k].text)
                    if k in same and beside.parent is whole.parent:
                        at = now[same[k]].node
                        while at.tag != beside.tag and at.parent.parent is not None and _key(said(html[at.parent.inner:at.parent.close])) == _key(live[k].text):
                            at = at.parent
                        return (at.end, at.end, block) if k < i else (at.start, at.start, block)
            return None
        return None

    def _put_attribute(self, w: Words, html: str) -> str:
        value = html_lib.escape(w.text)
        if w.kind == "title":
            if _TITLE.search(html):
                return _TITLE.sub(lambda m: m[1] + value + m[3], html, count=1)
            return re.sub(r"</head>", lambda m: f"<title>{value}</title>{m[0]}", html, count=1, flags=re.I)
        if w.kind == "description":
            if _DESCRIPTION.search(html):
                return _DESCRIPTION.sub(lambda m: f'{m[1]}"{value}"', html, count=1)
            return re.sub(r"</head>", lambda m: f'<meta name="description" content="{value}">{m[0]}', html, count=1, flags=re.I)
        name, edits = {"alt": "alt", "link": "href"}[w.kind], []
        for n in _parsed(html).walk():
            if w.kind == "alt" and n.tag == "img" and n.attrs.get("src") == w.key or w.kind == "link" and n.tag == "a" and said(html[n.inner:n.close]) == w.key:
                tag = re.sub(rf"""\s{name}\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", "", html[n.start:n.inner], count=1, flags=re.I)
                edits.append((n.start, n.inner, re.sub(r"\s*(/?)>$", lambda m: f' {name}="{value}"{m[1]}>', tag, count=1)))
        return structure.splice(html, edits)

    def _take_out(self, files: list[SiteFile]) -> list[SiteFile]:
        for w in self.deleted:
            allowed = sum(_times(w.was, t) for t in self.live_words.values())
            count = {f.path: _times(w.was, said(f.content)) for f in _pages(files)}
            more = sum(count.values()) - allowed
            if more <= 0:
                continue
            out = []
            for f in files:
                spare = count.get(f.path, 0) - _times(w.was, self.live_words.get(f.path, ""))
                html = f.content
                while more > 0 and spare > 0:
                    left = self._without(html, w)
                    if left == html:
                        break
                    html, more, spare = left, more - 1, spare - 1
                out.append(f.model_copy(update={"content": html}) if html != f.content else f)
            files = out
        return files

    def _without(self, html: str, w: Words) -> str:
        """`html` with the deleted text out, in its last place there, and what is left empty by it."""
        find, all_runs = _pattern(w.was), runs(html)
        held = [r for r in all_runs if find.search(r.text)]
        guarded = [o for o in self.written if o.page and _times(w.was, o.text)]
        held = [r for r in held if not any(_times(o.text, r.text) for o in guarded)] or []
        if not held:  # it runs over several pieces: "Haircut" and "€25" in two cells
            return self._across(html, find, all_runs)
        r = held[-1]
        rest = " ".join(find.sub(" ", r.text, count=1).split()).strip(" ,;·–—-")
        if re.search(r"\w", rest):
            raw = html[r.start:r.end]
            spot = re.search(r"\s*".join(re.escape(html_lib.escape(t, quote=False)) for t in re.findall(r"\w+|[^\w\s]", w.was)), raw)
            return html[:r.start] + (raw[:spot.start()] + raw[spot.end():] if spot else html_lib.escape(rest, quote=False)) + html[r.end:]
        if _key(said(html[r.node.inner:r.node.close])) != _key(r.text):
            return html[:r.start] + html[r.end:]
        return self._cut(html, r.node, r.text)

    @staticmethod
    def _cut(html: str, node: structure.Node, text: str) -> str:
        n = _whole(html, node, text)
        return html[:n.start] + html[n.end:]

    def _across(self, html: str, find: re.Pattern, all_runs: list[Run]) -> str:
        for size in (2, 3, 4):
            for i in range(len(all_runs) - size, -1, -1):
                group = all_runs[i:i + size]
                if find.fullmatch(" ".join(r.text for r in group)):
                    return structure.splice(html, [(n.start, n.end, "") for r in group if (n := _whole(html, r.node, r.text)).parent is not None])
        return html

    def missing(self, files: list[SiteFile]) -> list[tuple[str, Words]]:
        """("gone", words): the owner's words that are not on their page, nor moved to another; ("back", words): text they deleted."""
        pages = {f.path: f.content for f in _pages(files)}
        total, before = " \n ".join(said(h) for h in pages.values()), " \n ".join(self.live_words.values())
        out = []
        for w in self.written:
            if w.page in pages:
                moved = w.kind == "text" and _times(w.text, total) >= max(1, _times(w.text, before))
                if not moved and not self._holds(w, pages[w.page]):
                    out.append(("gone", w))
            elif w.kind == "text" and not self.asked.part(w.page.rsplit(".", 1)[0]) and not _times(w.text, total):
                out.append(("gone", w))
        return out + [("back", w) for w in self.deleted if _times(w.was, total) > _times(w.was, before)]

    def issues(self, files: list[SiteFile]) -> list[Issue]:
        return [Issue(category="quality", path=w.page, detail=(
            f"the owner wrote {_quoted(w.text)} here by hand and it is gone or changed; put it back exactly" if what == "gone" else
            f"the owner deleted {_quoted(w.was)} by hand and it is back; take it out")) for what, w in self.missing(files)]
