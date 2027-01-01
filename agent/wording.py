"""Words on the pages put right in code, free, instead of paying the Builder for another round.

- apply: the Reviewer quotes the wrong words and writes the right ones (Issue.words, Issue.instead); they are swapped
  here. Four live builds each paid for two whole rounds, most of them to change one sentence.
- set_headline: a first headline that is only the name, or "You're Invited", gives way to the plan's own.
- strip_claims: the last look before publishing: a sentence that still promises what the person never said goes.
- hours_once: opening hours stand once in the page and once in the footer.
- keep_dates: a date and a time in a row of facts never break in the middle.
"""

import html as html_lib
import re

from agent import bare, facts as owner, quality, structure
from agent.checks import extension
from agent.reword import _claims, _each_text
from agent.schemas import Issue, SiteFile

_BLOCKS = ("p", "li", "dd", "dt", "figcaption", "h2", "h3", "h4", "blockquote")
_INLINE = {"br", "span", "strong", "em", "b", "i", "small", "time", "bdi"}
_SENTENCE = re.compile(r".+?(?:[.!?։؟…]+(?=\s|$)|$)\s*", re.S)


def _is_page(f: SiteFile) -> bool:
    return f.encoding == "utf8" and extension(f.path) == "html"


def _words(text: str) -> str:
    return " ".join(html_lib.unescape(text or "").split())


def _plain(node) -> bool:
    """Only words inside: no link, picture or block that a new text would lose."""
    return all(c.tag in _INLINE and "icon" not in c.classes for c in node.walk() if c is not node)


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+", text))


def _whole(html: str, node):
    """`node`, or the list item or wrapper that holds nothing else."""
    while node.parent is not None and node.parent.tag in ("li", "div") and not {"container", "hero__content"} & set(node.parent.classes) \
            and structure.text_of(html, node.parent) == structure.text_of(html, node) and node.parent.find("img", "a") is None:
        node = node.parent
    return node


# ---- the Reviewer's own words ----------------------------------------------------------------------------------

def _given_numbers(text: str, said: str) -> set[int]:
    """The person's own hours, prices and dates in `text` ("09:00" is their "9")."""
    return {int(n) for n in _numbers(text)} & {int(n) for n in _numbers(said)} - {0}


def _loses(old: str, new: str, said: str) -> bool:
    """A correction that would take away a number the person gave. A live tea room lost its opening hours, page and
    footer both, because the Reviewer called the second telling a repeat."""
    return bool(_given_numbers(old, said) - {int(n) for n in _numbers(new)})


def _usable(old: str, new: str, said: str) -> bool:
    return (bool(old) and old != new and not re.search(r"[<>]", new) and len(new) <= len(old) * 1.6 + 60
            and _numbers(new) <= _numbers(old) | _numbers(said) and not _claims(new, said))


def _swap(html: str, old: str, new: str) -> str:
    """`html` with `old` said as `new` wherever it stands in the visible words; unchanged when it isn't there."""
    if not new or new.isspace():
        root = structure.tree(html)
        gone = [_whole(html, n) for n in root.walk() if n.tag in _BLOCKS and n.find("a", "img") is None
                and _words(structure.text_of(html, n)) == old]
        html = structure.splice(html, [(n.start, n.end, "") for n in gone])
        if gone and old not in _words(re.sub(r"<[^>]+>", " ", html)):
            return html

    def change(raw: str, attr: bool) -> str:
        text = _words(raw)
        if old not in text:
            return raw
        left = " ".join(text.replace(old, new).split())
        if not left:
            return raw  # an empty button or title is worse
        lead, tail = raw[:len(raw) - len(raw.lstrip())], raw[len(raw.rstrip()):]
        return lead + html_lib.escape(left, quote=attr) + tail

    changed = _each_text(html, change)
    if changed != html:
        return changed
    edits = []  # the words run through a <strong> or a <br>
    for n in structure.tree(html).walk():
        if n.tag in _BLOCKS and _plain(n) and old in (text := _words(structure.text_of(html, n))):
            left = " ".join(text.replace(old, new).split())
            edits.append((n.inner, n.close, html_lib.escape(left, quote=False)) if left else (n.start, n.end, ""))
    return structure.splice(html, edits)


def already_right(before: list[SiteFile], after: list[SiteFile], issue: Issue) -> bool:
    old = _words(issue.words)
    return bool(old) and _gone(after, old) and not _gone(before, old)


FACTS = {"name", "time", "number", "rule", "service", "food_or_drink", "promise", "history"}
MAX_CUT, FEW = 0.12, 15  # of a page's words, or this many: past this the Reviewer is stripping the page, not correcting it


tidy = bare.labels


def invented(words: str, said: str) -> bool:
    """A fact code itself can tell is not the person's: a claim of a known kind, or a number they never wrote."""
    return bool(_claims(words, quality.plain(said))) or bool(_numbers(words) - _numbers(said))


def hollowed(first: str, before: str, after: str) -> bool:
    """`after` has a hole `before` hadn't, or too few of the words the page had at `first`."""
    return bare.count(after) > bare.count(before) or _count(after) < _count(first) - max(FEW * 2, _count(first) * MAX_CUT)


def _worse(before: list[SiteFile], after: list[SiteFile], was: dict[str, int]) -> bool:
    """A page with a new hole in it, or with too few of the words it had at first."""
    old = {f.path: f.content for f in before if _is_page(f)}
    return any(_is_page(f) and (_count(f.content) < was.get(f.path, 0) - max(FEW, was.get(f.path, 0) * MAX_CUT)
                                or bare.count(f.content) > bare.count(old.get(f.path, f.content))) for f in after)


def _count(html: str) -> int:
    return len(_words(re.sub(r"<(script|style|svg)\b.*?</\1>|<[^>]+>", " ", html, flags=re.S)).split())


def take_out(files: list[SiteFile], found: list, said: str, facts: list = ()) -> tuple[list[SiteFile], int]:
    """The files with what the Reviewer lists as not given put right: facts only (`FACTS`), never plain description,
    never what the person gave, and never so much that the page is left bare (a live barber's page was)."""
    done, was = 0, {f.path: _count(f.content) for f in files if _is_page(f)}
    for n in found:
        if n.kind.strip().lower() not in FACTS or quality.said_by(n.words, said):
            continue
        changed, left = apply(files, [Issue(category="made_up", detail="not given", words=n.words, instead=n.instead)], said, facts, was)
        if left or changed == files:
            continue
        files, done = changed, done + 1
    return files, done


def settle(files: list[SiteFile], issues: list[Issue], said: str, facts: list = ()) -> tuple[list[SiteFile], list[Issue]]:
    """What `apply` left open about words: an invented sentence is taken out, and the rest is no reason for a paid round.
    Only what is wrong with more than words stays an issue."""
    left = []
    for issue in issues:
        if issue.category.strip().lower() == "safety" or not issue.words.strip():
            left.append(issue)
        elif issue.category.strip().lower() in ("made_up", "placeholder") and not _gone(files, _words(issue.words)):
            files, _ = apply(files, [issue.model_copy(update={"instead": ""})], said, facts)
    return files, left


def _gone(files: list[SiteFile], old: str) -> bool:
    """Nowhere on the site any more: already put right."""
    return bool(old) and not any(old in _words(f.content) or old in _words(re.sub(r"<[^>]+>", " ", f.content))
                                 or old in f.content for f in files if f.encoding == "utf8")


def apply(files: list[SiteFile], issues: list[Issue], said: str, facts: list = (),
          was: dict[str, int] | None = None) -> tuple[list[SiteFile], list[Issue]]:
    """The files with every issue that comes with its own words put right, and the issues still open. A correction that
    loses one of the owner's `facts`, or leaves the page worse (`_worse`, against its words at first, `was`), is not
    made and costs no round; words code knows to be invented go all the same."""
    was = was if was is not None else {f.path: _count(f.content) for f in files if _is_page(f)}
    given, said, left = said, quality.plain(said), []
    for issue in issues:
        old, new = _words(issue.words), _words(issue.instead)
        if issue.category.strip().lower() == "safety":
            left.append(issue)
            continue
        if _loses(old, new, said):
            continue  # what the person gave stays, and is no reason for a round
        if not _usable(old, new, said):
            left.append(issue)
            continue
        # A short piece ("10:00") may be right elsewhere: only where it was reported, and only when it stands there once.
        short = len(old) < 15 and not (issue.path and _numbers(old) and not _numbers(old) <= _numbers(said))
        done, start = False, files
        for i, f in enumerate(files):
            if not _is_page(f) or short and (f.path != issue.path or _words(re.sub(r"<[^>]+>", " ", f.content)).count(old) != 1):
                continue
            page = _swap(f.content, old, new)
            if page != f.content:
                page = tidy(page)
                files = [*files[:i], f.model_copy(update={"content": page}), *files[i + 1:]]
                done = True
        if not done:
            left.append(issue)
        elif owner.lost(facts, start, files) or _worse(start, files, was) and not invented(old, given):
            files = start
    return files, left


# ---- the first headline ------------------------------------------------------------------------------------------

_EMPTY_HEADLINE = re.compile(
    r"(?:you(?:['’]re| are)(?: (?:warmly|cordially|all))? invited|(?:a )?(?:warm )?welcome(?: (?:to|at)\b.*)?|join us|save the date|"
    r"(?:our|the|your)? ?(?:home ?page|website|invitation|party|event|celebration|hair salon|salon|cafe|café|restaurant|shop)|"
    r"(?:merry |our |the )?(?:christmas|xmas|birthday|wedding|new year)(?: eve)?(?: (?:party|gathering|celebration|dinner))?(?: \d{4})?|"
    r"(?:դուք )?հրավիրված եք|բարի գալուստ.*|(?:أنتم|أنت) مدعوون?|(?:أهلا|أهلاً|مرحبا|مرحبًا)(?: بكم)?.*|(?:شما )?دعوت (?:شده‌اید|هستید)|خوش آمدید.*|"
    r"вы приглашены|добро пожаловать.*)[\s.!…]*", re.I)


def weak_headline(text: str, name: str = "") -> bool:
    """Only the site's name, or words any invitation or shop could open with."""
    def bare(s: str) -> str:
        return re.sub(r"[^\w]+", " ", _words(s)).strip().casefold()

    said = bare(text)
    return not said or said == bare(name) or bool(_EMPTY_HEADLINE.fullmatch(_words(text)))


# A condition that is often true for one service only. (A live barber's page opened with "Hair and beard by arrangement",
# where only the wedding mornings are.)
_CONDITION = re.compile(
    r"\bby (?:prior )?(?:arrangement|appointment|request)\b|\bon request\b|\bfree(?: of charge)?\b|\bhalf price\b|\bin (?:the )?(?:summer|winter|spring|autumn)\b|"
    r"\b(?:all summer|all winter|only on \w+days?|on \w+days only)\b|\bfrom (?:€|\$|£)?\d[\d.,]*(?: ?(?:€|euros?|dollars?|pounds?))?|"
    r"պայմանավորվածությամբ|նախնական գրանցմամբ|անվճար|ամռանը|حسب الاتفاق|بموعد(?: مسبق)?|مجان[اًي]+|في الصيف|با هماهنگی|با وقت قبلی|رایگان|در تابستان|"
    r"по договор[её]нности|по записи|бесплатно|летом", re.I)


def _alike(one: list[str], other: list[str]) -> set[str]:
    """The word beginnings of `one` that `other` has too ("trim", "trims")."""
    return {a for a in one if any(a.startswith(b) or b.startswith(a) for b in other)}


def true_headline(text: str, said: str) -> str:
    """`text` without a condition the person gave for something else, or for one of several services. Unchanged when it is true."""
    clauses = re.split(r"[.,;:\n]|\band\b|(?<!\w)(?:և|و|и)(?!\w)", said)
    for m in list(_CONDITION.finditer(text)):
        about = [c for c in clauses if m[0].casefold() in c.casefold()]
        if not about:
            continue
        rest = _CONDITION.sub(" ", text)
        named = [owner._stems(_CONDITION.sub(" ", c)) for c in about]
        if any(not s for s in named):
            continue  # said of the whole business
        booked = bool(re.search(r"arrange|appoint|request|free|half|from|պայման|գրանց|անվճար|الاتفاق|موعد|مجان|هماهنگی|وقت|رایگان|договор|запис|беспл", m[0], re.I))
        others = [s for c in clauses if c not in about and owner._PRICED.search(c) and (s := owner._stems(owner._PRICED.sub(" ", c)))]
        near = " ".join(re.split(r"[,.;:–—]", text[:m.start()])[-1].split())  # what the condition stands beside
        beside = [s for s in named if _alike(s, owner._stems(near))]
        if beside and not (booked and any(_alike(o, owner._stems(rest)) - set(beside[0]) for o in others)):
            continue
        text = " ".join(text.replace(m[0], " ").split())
        text = re.sub(r"\s+([,.;:!?])", r"\1", re.sub(r"[,;:–—-]\s*(?=[,.;:!?]|$)", "", text)).strip(" ,;:–—")
        return true_headline(text, said)
    return text


def true_headlines(files: list[SiteFile], said: str) -> list[SiteFile]:
    """The pages whose <h1> says only what is true for the whole business."""
    out = []
    for f in files:
        h1 = structure.tree(f.content).find("h1") if _is_page(f) else None
        if h1 is not None and h1.find("img") is None:
            old = _words(structure.text_of(f.content, h1))
            new = true_headline(old, said)
            if new != old and new:
                f = f.model_copy(update={"content": f.content[:h1.inner] + html_lib.escape(new, quote=False) + f.content[h1.close:]})
        out.append(f)
    return out


# "Wedding mornings are by arrangement. ... By arrangement.": said once is enough.
_ARRANGED = (
    r"by (?:prior )?(?:arrangement|appointment)", "(?:նախնական )?պայմանավորվածությամբ", "նախնական գրանցմամբ", "حسب الاتفاق", "بموعد مسبق",
    "با هماهنگی(?: قبلی)?", "با (?:تعیین )?وقت قبلی", "по (?:предварительной )?договор[её]нности", "по (?:предварительной )?записи")
_ITEM = {"li", "article", "tr", "dl", "header", "footer", "nav"}


def arranged_once(html: str) -> str:
    """`html` without a second "By arrangement." that stands alone in a section that says so already. One beside a
    service of its own, in a list, a card or a price, is about that service and stays."""
    root, edits = structure.tree(html), []
    for section in structure.top_sections(root):
        for phrase in _ARRANGED:
            told = []
            for n in section.walk():
                if n.tag not in ("p", "h2", "h3", "h4", "div", "span", "strong", "em", "small") or any(c.tag in _BLOCKS or c.tag == "div" for c in n.walk()) \
                        or n.tag in _INLINE and n.parent.tag in ("p", "h2", "h3", "h4", "span") or any(
                            p.tag in _ITEM or "card" in p.classes for p in structure._ancestors(n) if p is not section and p.start > section.start):
                    continue
                text = _words(structure.text_of(html, n))
                if re.search(rf"(?<!\w){phrase}(?!\w)", text, re.I):
                    told.append((n, bool(re.fullmatch(rf"\W*{phrase}\W*", text, re.I))))
            # Cards of a plain grid: each column with a heading of its own speaks of its own service.
            heads = sum(1 for n in section.walk() if n.tag in ("h2", "h3", "h4"))
            alone = [n for n, only in told if only]
            if len(told) > 1 and alone and heads <= 1:
                first_kept = len(alone) == len(told)
                edits += [(n.start, n.end, "") for n in (alone[1:] if first_kept else alone)]
    return structure.splice(html, sorted(set(edits))) if edits else html


def set_headline(files: list[SiteFile], headline: str, name: str, said: str) -> list[SiteFile]:
    """The home page's <h1> from the plan, when the one written says nothing about this business or event."""
    new = _words(headline).rstrip(".")
    if weak_headline(new, name) or len(new) > 90 or re.search(r"[<>]", new) or not _numbers(new) <= _numbers(said) \
            or _claims(new, quality.plain(said)):
        return files
    out = []
    for f in files:
        if f.path == "index.html" and _is_page(f):
            h1 = structure.tree(f.content).find("h1")
            if h1 is not None and h1.find("img") is None and weak_headline(structure.text_of(f.content, h1), name) \
                    and _words(structure.text_of(f.content, h1)):
                f = f.model_copy(update={"content": f.content[:h1.inner] + html_lib.escape(new, quote=False) + f.content[h1.close:]})
        out.append(f)
    return out


# ---- the last look before publishing -------------------------------------------------------------------------------

def strip_claims(files: list[SiteFile], said: str, *, headings: bool = False) -> tuple[list[SiteFile], int]:
    """The files without the sentences that still promise something the person never said, and how many went. A heading is
    left for the Builder to write anew, unless `headings` (just before publishing: no heading is better than "Everything
    made here, daily"). An <h1>, a button or a sentence built around a link stays: a hole there breaks the page."""
    said, out, n = quality.plain(said), [], 0
    for f in files:
        if _is_page(f) and quality.unprovided_claims([f], said):
            html, edits = f.content, []
            for node in structure.tree(html).walk():
                if node.tag not in (("p", "li", "dd", "figcaption", "blockquote") + (("h2", "h3", "h4") if headings else ())) or not _plain(node):
                    continue
                text = _words(structure.text_of(html, node))
                kept = "".join(s for s in _SENTENCE.findall(text) if not _claims(s, said)).strip()
                if kept != text:
                    target = _whole(html, node)
                    edits.append((node.inner, node.close, html_lib.escape(kept, quote=False)) if kept else (target.start, target.end, ""))
            n += len(edits)
            html = tidy(structure.splice(html, edits)) if edits else html

            def shorter(raw: str, attr: bool) -> str:
                if not attr or not _claims(raw, said):
                    return raw
                kept = "".join(s for s in _SENTENCE.findall(_words(raw)) if not _claims(s, said)).strip()
                return html_lib.escape(kept) if kept else raw

            f = f.model_copy(update={"content": _each_text(html, shorter)})
        out.append(f)
    return out, n


def headline_without_claims(text: str, said: str) -> str:
    """The headline without the part that claims what the person never said: "Eight rooms in the hills, with dinner downstairs"
    -> "Eight rooms in the hills". "" when nothing true is left."""
    said = quality.plain(said)
    if not text or not _claims(text, said):
        return text
    parts = re.split(r"(\s*[,;:،؛]\s+|\s+[—–|-]\s+|(?<=[.!?։؟])\s+)", text)
    kept = [i for i in range(0, len(parts), 2) if parts[i].strip() and not _claims(parts[i], said)]
    out = "".join(parts[i] + (parts[i + 1] if i + 2 in kept and i + 1 < len(parts) else " " if i != kept[-1] else "") for i in kept).strip(" ,;:—–-|،؛") if kept else ""
    return out[:1].upper() + out[1:] if len(out.split()) >= 2 and not _claims(out, said) else ""


def true_h1(files: list[SiteFile], said: str, name: str) -> list[SiteFile]:
    """The pages whose headline still claims what nobody said, with the true part of it, else the business's name: code puts
    it right, for a hole there breaks the page and a whole round costs more than the rest of the build."""
    out = []
    for f in files:
        h1 = structure.tree(f.content).find("h1") if _is_page(f) else None
        if h1 is not None and h1.find("img") is None:
            old = _words(structure.text_of(f.content, h1))
            new = headline_without_claims(old, said)
            if new != old and (new := new or name):
                f = f.model_copy(update={"content": f.content[:h1.inner] + html_lib.escape(new, quote=False) + f.content[h1.close:]})
        out.append(f)
    return out


# ---- opening hours, once ---------------------------------------------------------------------------------------------

_TO = r"\s*(?:to|until|till|and|[-–—]|-?ից(?: մինչև)?|մինչև|إلى|الى|حتى|تا|до|bis|a|à|al|às)\s*"
_TIME = r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?"
_RANGE = re.compile(rf"(?<![\d.,:]){_TIME}{_TO}{_TIME}(?![\d.,:]*\d)", re.I)


def _hours(text: str) -> set[tuple[int, int]]:
    out = set()
    for m in _RANGE.finditer(_words(text)):
        a, b = int(m[1]), int(m[4])
        if (m[6] or "").lower().startswith("p") and b < 12:
            b += 12
        if (m[3] or "").lower().startswith("p") and a < 12:
            a += 12
        if a < b <= 24 and (b >= 13 or m[2] or m[5] or m[6]):
            out.add((a, b))
    return out


def hours_once(html: str, said: str) -> str:
    """The page with its opening hours told in one section, the fullest, and once in the footer. Only for a business with
    one set of hours: a different day with other hours is never a repeat."""
    hours = _hours(said)
    if len(hours) != 1:
        return html
    root = structure.tree(html)
    footer = next((n for n in root.walk() if "site-footer" in n.classes or n.tag == "footer"), None)
    sections = structure.top_sections(root)

    def told(box) -> list:
        """The innermost pieces of `box` that tell the hours."""
        hits = [n for n in box.walk() if n is not box and n.tag in (*_BLOCKS, "div", "span") and _hours(structure.text_of(html, n)) == hours]
        return [n for n in hits if not any(p is not n and n in structure._ancestors(p) for p in hits)]

    def rank(n) -> int:
        over = {c for p in [n, *structure._ancestors(n)] for c in p.classes}
        return 3 if {"fact-row", "contact-list", "visit"} & over else 0 if "hero" in over or n.tag in ("h2", "h3") else 1

    edits = []
    places = [(s, told(s)) for s in sections]
    places = [(s, t) for s, t in places if t]
    if len(places) > 1:
        keep = max(range(len(places)), key=lambda i: (max(map(rank, places[i][1])), i))
        for i, (section, nodes) in enumerate(places):
            if i == keep:
                continue
            cut = [e for n in nodes if (e := _without_hours(html, n)) is not None]
            inside = structure.splice(html, cut)[section.start:section.end - sum(b - a - len(new) for a, b, new in cut)]
            left = structure.tree(inside)
            solid = left.find("ul", "ol", "dl", "img", "table", "details", "a") is not None
            if "hero" not in section.classes and not solid and len(_words(re.sub(r"<[^>]+>", " ", inside))) <= 80 \
                    and not (section.attrs.get("id") and f'#{section.attrs["id"]}"' in html):
                edits.append((section.start, section.end, ""))
            else:
                edits += cut
    if footer is not None and len(nodes := told(footer)) > 1:
        keep_node = next((n for n in reversed(nodes) if any(p.tag == "li" for p in [n, *structure._ancestors(n)])), nodes[-1])
        edits += [e for n in nodes if n is not keep_node and (e := _without_hours(html, n)) is not None]
    return tidy(structure.splice(html, edits)) if edits else html


def _without_hours(html: str, node) -> tuple[int, int, str] | None:
    if node.tag in ("h2", "h3", "h4") or node.find("a", "img") is not None or not _plain(node):
        return None
    text = _words(structure.text_of(html, node))
    kept = "".join(s for s in _SENTENCE.findall(text) if not _hours(s)).strip()
    if kept:
        return node.inner, node.close, html_lib.escape(kept, quote=False)
    if len(text) > 70:
        return None
    target = _whole(html, node)
    if target.tag in ("dd", "dt"):
        target = target.parent if target.parent.tag == "div" else target
    return target.start, target.end, ""


# ---- dates that hold together ----------------------------------------------------------------------------------------

def keep_dates(html: str) -> str:
    """In a row of facts, each part of "Friday 24 December 2027, 19:00" stays on one line (.keep in base.css)."""
    edits = []
    for row in structure.tree(html).walk():
        if "fact-row" not in row.classes:
            continue
        for dd in row.walk():
            if dd.tag != "dd" or any(c is not dd for c in dd.walk()):
                continue
            text = _words(html[dd.inner:dd.close])
            parts = [p for p in re.split(r"(?<=[,،·])\s+", text) if p]
            if not _numbers(text) or any(len(p) > 28 for p in parts):
                continue
            edits.append((dd.inner, dd.close, " ".join(f'<span class="keep">{html_lib.escape(p, quote=False)}</span>' for p in parts)))
    return structure.splice(html, edits)
