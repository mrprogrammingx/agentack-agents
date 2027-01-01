"""One section says a thing once. A live guest house read "The small restaurant at Dilijan House serves guests. The small
restaurant at Dilijan House serves a proper meal", and a list of four lines told the town twice. The Builder's words, a
correction and an owner's fact put back in code can each be right and together say the same. Free: no model."""

import html as html_lib
import re

from agent import facts, quality, structure, wording
from agent.checks import extension
from agent.schemas import OwnerFact, SiteFile

_COUNT = {w: str(n) for n, words in enumerate((
    "one один одна одно մեկ یک واحد", "two два две երկու دو اثنان", "three три երեք سه ثلاث", "four четыре չորս چهار أربع", "five пять հինգ پنج خمس",
    "six шесть վեց شش ست", "seven семь յոթ هفت سبع", "eight восемь ութ هشت ثماني", "nine девять ինը نه تسع", "ten десять տասը ده عشر", "eleven", "twelve двенадцать"), 1) for w in words.split()}
_SMALL = frozenset((
    "a an the and or of in on at to for with from by as is are was be it its our your you we us this that here there has have offer offers set sits serves serve "
    "и в на с у к о по для от из мы вас наш ваш это есть և ու է են մեր ձեր որ հետ در و به از با که را این است ما شما في من على مع هو هي هذا").split())
_ALIKE, _OPENING = .75, 5


def _said(text: str) -> set[str]:
    """What the words tell: their stems and numbers ("eight" is 8), without the small words."""
    out = set()
    for w in re.findall(r"\w+", quality.plain(text).casefold()):
        if w in _COUNT:
            out.add(_COUNT[w])
        elif w.isdigit():
            out.add(str(int(w)))
        elif w not in _SMALL and len(w) > 1:
            out.add(w if len(w) <= 4 else w[:max(4, len(w) - 2)])
    return out


def _numbers(words: set[str]) -> set[str]:
    return {w for w in words if w.isdigit()}


def _opening(one: str, other: str) -> bool:
    a, b = (re.findall(r"\w+", t.casefold()) for t in (one, other))
    return len(a) > _OPENING and len(b) > _OPENING and a[:_OPENING] == b[:_OPENING]


def _again(text: str, before: list[str], bare: bool) -> bool:
    """`text` tells nothing that the texts `before` it did not. `bare`: a line of a list, or a sentence without a verb of its own."""
    new = _said(text)
    if len(new) < 2:
        return any(new and new == _said(b) for b in before)
    all_said = set().union(*map(_said, before)) if before else set()
    if not _numbers(new) <= all_said:
        return False
    if any(_opening(text, b) for b in before) or any(len(new & _said(b)) >= _ALIKE * len(new) and len(new - _said(b)) <= 1 for b in before):
        return True
    return bare and new <= all_said


def _place_again(html: str, section, name: set[str]) -> list[tuple[int, int, str]]:
    """What only repeats the section's own heading once the business's name is left out: "Bright Dental is in Lyon." under "Find
    us in Lyon", and the row "Where: Bristol" under "Come and find us in Bristol"."""
    heads = [_said(structure.text_of(html, n)) for n in section.walk() if n.tag in ("h1", "h2")]
    told, out = set().union(*heads) if heads else set(), []
    for n, sentences in _units(html, section):
        if n.tag == "p" and len(sentences) == 1 and (new := _said(sentences[0]) - name) and new <= told:
            box = wording._whole(html, n)
            out.append((box.start, box.end, ""))
        elif n.tag == "p":
            told |= set().union(*map(_said, sentences)) if sentences else set()
    for n in section.walk():
        if n.tag == "dd" and n.parent.tag == "div" and wording._plain(n) and (new := _said(structure.text_of(html, n)) - name) and new <= told and not _numbers(new):
            out.append((n.parent.start, n.parent.end, ""))
    return out


def _units(html: str, section) -> list[tuple[object, list[str]]]:
    """The section's texts that may go, with their sentences, in order: paragraphs and list lines made only of words."""
    return [(n, [s.strip() for s in wording._SENTENCE.findall(wording._words(structure.text_of(html, n))) if s.strip()])
            for n in section.walk() if n.tag in ("p", "li") and wording._plain(n) and n.end > n.inner
            and not {"menu__line", "eyebrow", "example-note", "note"} & set(n.classes)
            and not any("menu" in p.classes or p.tag in ("li", "figure", "blockquote") or p.attrs.get("aria-hidden") == "true" for p in [*structure._ancestors(n)])
            and n.attrs.get("aria-hidden") != "true"]


def _section(html: str, section) -> list[tuple[int, int, str]]:
    edits, told = [], []
    for n, sentences in _units(html, section):
        kept = []
        for s in sentences:
            if _again(s, told, n.tag == "li" or len(s.split()) <= 6 and "big-words" not in n.classes):
                continue
            kept.append(s)
            told.append(s)
        if len(kept) < len(sentences):
            box = wording._whole(html, n)
            edits.append((n.inner, n.close, html_lib.escape(" ".join(kept), quote=False)) if kept else (box.start, box.end, ""))
    return edits


def _footer(html: str, footer) -> list[tuple[int, int, str]]:
    """In the footer: a line whose very words another line there holds already ("Location: Dilijan, Armenia" under
    "Guest house & restaurant in Dilijan, Armenia")."""
    lines = [(n, " ".join(re.findall(r"\w+", structure.text_of(html, n).casefold()))) for n in footer.walk()
             if n.tag in ("p", "li", "dd", "address") and wording._plain(n) and not any(p.tag in ("nav", "li", "p", "dd") for p in structure._ancestors(n))]
    gone = [n for i, (n, text) in enumerate(lines) if len(text.split()) >= 2 and not re.search(r"\d", text)
            and any(j != i and (text != other or j < i) and f" {text} " in f" {other} " for j, (_, other) in enumerate(lines))]
    return [(b.start, b.end, "") for n in gone for b in [n.parent if n.tag == "dd" and n.parent.tag == "div" else wording._whole(html, n)]]


def once(files: list[SiteFile], owner: list[OwnerFact], name: str = "") -> tuple[list[SiteFile], int]:
    """The pages with each sentence and fact once per section, and how many went. A price, an hour, a date or a contact
    of the owner's never goes."""
    firm = [f for f in owner if f.kind in ("price", "hours", "date", "contact") or re.search(r"\d", f.said)]
    total = 0
    for i, f in enumerate(files):
        if f.encoding != "utf8" or extension(f.path) != "html":
            continue
        html, root = f.content, structure.tree(f.content)
        footer = next((n for n in root.walk() if "site-footer" in n.classes or n.tag == "footer"), None)
        edits = [e for s in structure.top_sections(root) if s is not footer and s.tag != "footer"
                 for e in {*_section(html, s), *(_place_again(html, s, _said(name)) if "hero" not in s.classes else ())}]
        edits += _footer(html, footer) if footer is not None else []
        for edit in sorted(edits, reverse=True):  # from the end, so the places before it stay right
            new = f.model_copy(update={"content": structure.splice(f.content, [edit])})
            after = [*files[:i], new, *files[i + 1:]]
            if facts.lost(firm, files, after):
                continue
            files, f, total = after, new, total + 1
        if f.content != html:
            files = [*files[:i], f.model_copy(update={"content": wording.tidy(f.content)}), *files[i + 1:]]
    return files, total
