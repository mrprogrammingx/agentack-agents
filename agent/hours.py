"""Opening hours the owner never gave are not on a site. A live bakery showed "Tuesday – Sunday, 7:00 am – 4:00 pm.
Closed on Mondays." that nobody had said, on the page and in Google's data: the fact check passes such a line (a line of
numbers is no sentence to it). So code holds every clock time, and every weekday, against the owner's words. What goes is
replaced, on a new site, by the marked example (agent/examples.py). Free: no model."""

import html as html_lib
import json
import re

from agent import examples, quality, structure, wording
from agent.schemas import SiteFile

_CLOCK = re.compile(r"(?<![\d.,])(\d{1,2})[:٫](\d{2})(?!\d)|(?<![\d.,])(\d{1,2}) ?(?:am\b|pm\b|a\.m\.|p\.m\.)", re.I)
# "Tue – Sun" too; "sun", "sat" and "wed" alone are words.
_SHORT_DAYS = re.compile(r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b ?[-–—] ?(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b")
_PRICE = re.compile(r"[$€£֏₽]\s?[\d.,]+|[\d.,]+\s?(?:[$€£֏₽]|(?:euros?|eur|usd|gbp|amd|dollars?|pounds?)\b)", re.I)
_BOXES = ("p", "li", "dd", "td", "h1", "h2", "h3", "h4", "span", "div", "address")
_META = re.compile(r"""(<meta\b[^>]*?\bcontent\s*=\s*)(["'])(.*?)\2""", re.I | re.S)
_LD = re.compile(r"""(<script\b[^>]*application/ld\+json[^>]*>)(.*?)(</script>)""", re.I | re.S)


def _checker(said: str):
    plain = quality.plain(_PRICE.sub(" ", said or ""))
    numbers = {int(n) % 12 for n in re.findall(r"(?<!\d)\d{1,2}(?!\d)", plain)}
    days = bool(examples._TIMES.search(said or "") or _SHORT_DAYS.search(said or ""))

    def made_up(text: str) -> bool:
        if examples.marked(text):
            return False
        t = quality.plain(text)
        if any(int(m[1] or m[3]) % 12 not in numbers for m in _CLOCK.finditer(t)):
            return True
        # Their days, in whatever words: only when they named none at all is a named day ours.
        return not days and bool(examples._TIMES.search(text) and re.search(r"(?i)days?\b|[^\x00-\x7f]", examples._TIMES.search(text)[0]) or _SHORT_DAYS.search(text))

    return made_up


def gave(said: str) -> bool:
    """The person's words hold a time or a day."""
    return bool(re.search(r"\d{1,2}[:٫]\d{2}|\d ?(?:am|pm)\b|\d ?[-–] ?\d{1,2}(?!\d)", quality.plain(_PRICE.sub(" ", said or ""))) or examples._TIMES.search(said or "") or _SHORT_DAYS.search(said or ""))


def about(detail: str) -> bool:
    return bool(re.search(r"(?i)\bopening (?:hours|times)\b|\bhours\b", detail or ""))


def _words(html: str) -> str:
    """Every text and text attribute of a page, so what was live is known again wherever it stood."""
    return " ".join(html_lib.unescape(re.sub(r"<[^>]*>", "", re.sub(r"</(?:p|li|dd|div|h\d)>", " ", html)) + " " + " ".join(m[3] for m in _META.finditer(html))).split())


def only_given(files: list[SiteFile], said: str, before: dict[str, str] | None = None) -> tuple[list[SiteFile], int]:
    made_up = _checker(said)
    live = " ".join(_words(h) for p, h in (before or {}).items() if p.endswith(".html"))
    out, total = [], 0
    for f in files:
        if f.encoding != "utf8" or not f.path.endswith(".html"):
            out.append(f)
            continue
        html, n = _page(f.content, lambda t: made_up(t) and " ".join(t.split()) not in live)
        total += n
        out.append(f.model_copy(update={"content": html}) if n else f)
    return out, total


def _page(html: str, gone) -> tuple[str, int]:
    edits = []
    for node in structure.tree(html).walk():
        if node.tag not in _BOXES or node.end <= node.inner or any(a <= node.start < b for a, b, _ in edits):
            continue
        if any(c.tag not in ("br", "strong", "em", "b", "i", "bdi", "span", "time", "a", "svg", "path", "circle") for c in node.walk() if c is not node):
            continue
        if node.tag in ("span", "div") and node.parent is not None and node.parent.tag in ("p", "li", "dd", "h1", "h2", "h3"):
            continue
        text = " ".join(html_lib.unescape(structure.text_of(html, node)).split())
        if not gone(text):
            continue
        sentences = [s.strip() for s in wording._SENTENCE.findall(text) if s.strip()]
        kept = [s for s in sentences if not gone(s)]
        if node.tag == "p" and kept and len(kept) < len(sentences) and "<" not in html[node.inner:node.close]:
            edits.append((node.inner, node.close, html_lib.escape(" ".join(kept), quote=False)))
            continue
        box = node
        if node.tag == "dd" and node.parent is not None:  # the row with its label
            box = node.parent if node.parent.tag == "div" else node
        if not any(a <= box.start < b for a, b, _ in edits):
            edits = [e for e in edits if not box.start <= e[0] < box.end] + [(box.start, box.end, "")]
    n = len(edits)
    if n:
        html = _no_empty(structure.splice(html, sorted(edits)))

    def meta(m: re.Match) -> str:
        nonlocal n
        text = html_lib.unescape(m[3])
        kept = " ".join(s.strip() for s in wording._SENTENCE.findall(text) if not gone(s.strip()))
        if not gone(text) or kept == text:
            return m[0]
        n += 1
        return f"{m[1]}{m[2]}{html_lib.escape(kept)}{m[2]}"

    html = _META.sub(meta, html)

    def data(m: re.Match) -> str:
        nonlocal n
        try:
            d = json.loads(m[2])
        except ValueError:
            return m[0]
        changed = False
        spec = d.get("openingHoursSpecification") or []
        if any(gone(" ".join([str(s.get("opens", "")), str(s.get("closes", ""))])) for s in spec if isinstance(s, dict)):
            del d["openingHoursSpecification"]
            changed = True
        if isinstance(d.get("description"), str) and gone(d["description"]):
            d["description"] = " ".join(s.strip() for s in wording._SENTENCE.findall(d["description"]) if not gone(s.strip()))
            changed = True
        if not changed:
            return m[0]
        n += 1
        return m[1] + json.dumps(d, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + m[3]

    return _LD.sub(data, html), n


def _no_empty(html: str) -> str:
    """The list whose rows all went goes too, and the footer column that then holds only its heading."""
    for _ in range(3):
        root = structure.tree(html)
        empty = [n for n in root.walk() if n.tag in ("ul", "ol", "dl") and n.end > n.inner and not html[n.inner:n.close].strip()]
        footer = next((n for n in root.walk() if "site-footer" in n.classes), None)
        if footer is not None:
            empty += [n for n in footer.walk() if n.tag == "div" and len(n.children) == 1 and n.children[0].tag in ("h2", "h3", "h4")
                      and not re.sub(r"<[^>]*>", "", html[n.children[0].end:n.close]).strip()]
        if not empty:
            break
        html = structure.splice(html, sorted((n.start, n.end, "") for n in empty))
    return html


def without_bare_sections(files: list[SiteFile]) -> list[SiteFile]:
    """A section whose hours went and that no example filled is a heading alone: it goes."""
    out = []
    for f in files:
        if f.encoding == "utf8" and f.path.endswith(".html"):
            bare = [x for x in structure.top_sections(structure.tree(f.content)) if "hero" not in x.classes and x.find("h1") is None and examples._bare(f.content, x)]
            if bare:
                f = f.model_copy(update={"content": structure.splice(f.content, [(x.start, x.end, "") for x in bare])})
        out.append(f)
    return out
