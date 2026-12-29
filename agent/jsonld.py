"""Structured data (schema.org JSON-LD) written in code for a local business, from facts the site's own text states.

The home page gets one <script type="application/ld+json" id="agentack-ld"> with @type Dentist (the name, title or
description says so) or LocalBusiness, and only the fields the site gives:
- name: the plan's site name, if the site's text shows it;
- description: the home page's own meta description;
- telephone: the first tel: link of the site;
- address: the <address> element, or the line with a map-pin icon (the whole line as streetAddress: we don't
  guess where the street ends and the city starts);
- openingHoursSpecification: lines that give days and a clock range ("Mon-Fri 09:00-18:00", "Saturday 10am-2pm",
  Persian day names), only in a block with a clock icon, with an hours word, or under a heading with one.
Never written: ratings, reviews, prices, an address or hours the text doesn't state. When unsure, a field is left out;
hours that contradict each other are all left out.
A site is a local business when it has an address or opening hours, or is a dentist with a phone number; otherwise
nothing is written. The JSON is checked (parsed back, equal to what was meant, `<`, `>` and `&` escaped so no text
can close the script) and any failure means no JSON-LD: the page is never changed for the worse.
Our block is taken out and written again on each run (a follow-up that changes the phone number changes it); a page
that has JSON-LD of its own is left alone. Not for guest and Free sites, whose upload
rules forbid every <script>.
"""

import json
import logging
import re
import unicodedata
from html.parser import HTMLParser
from urllib.parse import unquote

from agent import examples
from agent.checks import extension
from agent.schemas import SiteFile

log = logging.getLogger(__name__)

BLOCK_ID = "agentack-ld"
_OURS = re.compile(r"""\s*<script\b[^>]*\bid\s*=\s*["']?%s["']?[^>]*>.*?</script>""" % BLOCK_ID, re.I | re.S)
_OWN = re.compile(r"""<script\b[^>]*\btype\s*=\s*["']?application/ld\+json""", re.I)
_BLOCKS = {
    "li", "p", "tr", "div", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6", "dd", "dt", "address", "br",
    "header", "footer", "nav", "ul", "ol", "table", "main", "aside", "details", "summary", "blockquote", "figure",
    "figcaption", "body", "hr",
}
_HEADINGS = {"dt", "h1", "h2", "h3", "h4", "h5", "h6"}
_SKIP = {"script", "style", "svg", "title", "head", "noscript", "template"}
_DENTIST = re.compile(
    r"(?<!\w)(?:dentists?|dentistry|dental|dentiste|dentaire|dentista|zahnarzt|zahnmedizin|zahnärzt\w*|odontolog\w*|diş\s?hekimi|"
    r"dişçi|دندان\w*|стоматолог\w*|зубн\w*|ատամնաբույժ\w*|ստոմատոլոգ\w*)",
    re.I,
)
_HOURS_WORD = re.compile(
    r"opening hours|open(?:ing)?\b|hours|ساعت|ساعات|باز\b|часы|режим|график|öffnungszeiten|horario|horaires|orari|çalışma", re.I
)
_CLOCK = "clock"


class _Lines(HTMLParser):
    """The text of a page as lines (one per block), each with what stood in it."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[dict] = []
        self.tel: str | None = None
        self.address_tag: list[str] = []
        self.description = ""
        self._buf: list[str] = []
        self._flags: set[str] = set()
        self._skip = 0
        self._heading: list[str] | None = None
        self._last_heading = ""
        self._leads = ""
        self._addr_depth = 0
        self._addr_parts: list[str] = []

    def _flush(self) -> None:
        text = " ".join(" ".join(self._buf).split())
        if text:
            self.lines.append({"text": text, "flags": set(self._flags), "heading": self._last_heading})
        self._buf, self._flags = [], set()

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "").strip() for k, v in attrs}
        if tag in _SKIP:
            self._skip += 1
            return
        if tag == "meta" and a.get("name", "").lower() == "description" and not self.description:
            self.description = a.get("content", "")
        if tag == "a" and a.get("href", "").lower().startswith("tel:") and self.tel is None:
            number = re.sub(r"[^\d+]", "", unquote(a["href"][4:]).split(";")[0].split("?")[0])
            if sum(c.isdigit() for c in number) >= 5:
                self.tel = number
        if tag == "a":
            self._leads = a.get("href", "").lower()
        if a.get("data-icon", "").lower() == "map-pin" and (not self._leads or self._leads.startswith(("http", "geo:"))):  # not a "Find us" button
            self._flags.add("pin")
        if a.get("data-icon", "").lower() == _CLOCK:
            self._flags.add("clock")
        if tag in _BLOCKS:
            self._flush()
        if tag == "address":
            self._addr_depth += 1
        if tag in _HEADINGS:
            self._heading = []

    def handle_endtag(self, tag):
        if tag in _SKIP:
            self._skip = max(0, self._skip - 1)
            return
        if tag == "a":
            self._leads = ""
        if tag in _BLOCKS:
            self._flush()
        if tag == "address" and self._addr_depth:
            self._addr_depth -= 1
            if not self._addr_depth:
                text = " ".join(" ".join(self._addr_parts).split())
                if text:
                    self.address_tag.append(text)
                self._addr_parts = []
        if tag in _HEADINGS and self._heading is not None:
            self._last_heading = " ".join(" ".join(self._heading).split())
            self._heading = None

    def handle_data(self, data):
        if self._skip or not data.strip():
            return
        self._buf.append(data)
        if self._addr_depth:
            self._addr_parts.append(data)
        if self._heading is not None:
            self._heading.append(data)

    def close(self) -> None:
        super().close()
        self._flush()


# ---- opening hours ----------------------------------------------------------------------------------

_EN_DAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tues": 1, "tue": 1, "wednesday": 2, "wed": 2, "thursday": 3, "thurs": 3,
    "thur": 3, "thu": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}
_FA_DAYS = {"شنبه": 5, "یکشنبه": 6, "دوشنبه": 0, "سهشنبه": 1, "چهارشنبه": 2, "پنجشنبه": 3, "جمعه": 4}
_FA_ORDER = [5, 6, 0, 1, 2, 3, 4]  # Persian weeks start on Saturday
_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_DAY = re.compile(
    r"(?<![A-Za-z])(?P<en>%s)\.?(?![A-Za-z])|(?<![؀-ۿ])(?P<fa>%s)(?![؀-ۿ])"
    % ("|".join(sorted(_EN_DAYS, key=len, reverse=True)), "|".join(sorted(_FA_DAYS, key=len, reverse=True))),
    re.I,
)
_DAILY = re.compile(r"\b(?:daily|every day|7 days(?: a week)?|all week)\b|هر روز|روزانه|ежедневно", re.I)
_TIME = r"(?:\d{1,2}:\d{2}\s*(?:am|pm)?|\d{1,2}\s*(?:am|pm))"
_RANGE = re.compile(r"(?P<a>%s)\s*(?:-|to|until|till|تا|до)\s*(?P<b>%s)" % (_TIME, _TIME), re.I)
_CONNECTOR = re.compile(r"^\s*(?:-|to|until|till|through|thru|تا|до)\s*$", re.I)


def _normalise(text: str) -> str:
    """ASCII digits, one kind of dash, Persian day names written as one word."""
    text = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in text)
    text = re.sub(r"[–—−‒]", "-", text).replace("‌", "")
    return re.sub(r"(یک|دو|سه|چهار|پنج)\s*(?=شنبه)", r"\1", text)


def _clock(token: str) -> str | None:
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", token.strip().lower())
    if not m:
        return None
    hour, minute, suffix = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if suffix:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if suffix == "pm" else 0)
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def _days_in(text: str) -> list[int] | None:
    """The days a piece of text names (a range, a list, or "daily"); None if it names none."""
    if _DAILY.search(text):
        return list(range(7))
    found = [(m.start(), m.end(), "fa" if m.group("fa") else "en",
              _FA_DAYS[m.group("fa")] if m.group("fa") else _EN_DAYS[m.group("en").lower()]) for m in _DAY.finditer(text)]
    if not found:
        return None
    days: list[int] = []
    i = 0
    while i < len(found):
        start, end, lang, day = found[i]
        if i + 1 < len(found) and found[i + 1][2] == lang and _CONNECTOR.match(text[end:found[i + 1][0]]):
            order = _FA_ORDER if lang == "fa" else list(range(7))
            a, b = order.index(day), order.index(found[i + 1][3])
            days += [order[(a + k) % 7] for k in range(((b - a) % 7) + 1)]
            i += 2
        else:
            days.append(day)
            i += 1
    return sorted(set(days))


def _hours_in(text: str) -> list[tuple[tuple[int, ...], str, str]] | None:
    """(days, opens, closes) for one line, or None when the line is not clearly hours."""
    text = _normalise(text)
    specs: list[tuple[tuple[int, ...], str, str]] = []
    previous: list[int] | None = None
    for segment in re.split(r"\s*[;|•·؛]\s*", text):
        parts = [segment]
        if len(_RANGE.findall(segment)) > 1:
            parts = re.split(r"[,،]\s*(?=[^,،]*\d)", segment)
        for part in parts:
            ranges = list(_RANGE.finditer(part))
            if len(ranges) != 1:
                if ranges:
                    return None
                continue
            m = ranges[0]
            opens, closes = _clock(m.group("a")), _clock(m.group("b"))
            if not opens or not closes or opens == closes:
                return None
            days = _days_in(part[: m.start()] + " " + part[m.end():])
            if days is None:
                days = previous  # "Mon-Fri 9:00-13:00, 15:00-19:00": the second range keeps the days
            if days is None:
                return None
            previous = days
            specs.append((tuple(days), opens, closes))
    return specs or None


def opening_hours(lines: list[dict]) -> list[dict]:
    specs: list[tuple[tuple[int, ...], str, str]] = []
    for line in lines:
        if not ({"clock"} & line["flags"] or _HOURS_WORD.search(line["text"]) or _HOURS_WORD.search(line["heading"])):
            continue
        found = _hours_in(line["text"])
        if found:
            specs += [s for s in found if s not in specs]
    # The same day with two different, unrelated ranges is a clash we can't settle: say nothing.
    seen: dict[int, list[tuple[str, str]]] = {}
    for days, a, b in specs:
        for d in days:
            seen.setdefault(d, []).append((a, b))
    for ranges in seen.values():
        ordered = sorted(ranges)
        if any(x[1] > y[0] for x, y in zip(ordered, ordered[1:])):  # overlapping ranges
            return []
    if not specs or len(specs) > 14:
        return []
    return [
        {"@type": "OpeningHoursSpecification", "dayOfWeek": [_NAMES[d] for d in days], "opens": a, "closes": b}
        for days, a, b in specs
    ]


# ---- the block --------------------------------------------------------------------------------------

def facts(files: list[SiteFile], site_name: str) -> dict | None:
    """The JSON-LD data for the site, or None if it is not a local business we can describe."""
    pages = sorted(
        (f for f in files if f.encoding == "utf8" and extension(f.path) == "html"), key=lambda f: f.path != "index.html"
    )
    if not pages or pages[0].path != "index.html":
        return None
    lines: list[dict] = []
    tel, addresses, description = None, [], ""
    for f in pages:
        scan = _Lines()
        scan.feed(_OURS.sub("", f.content))
        scan.close()
        lines += [x for x in scan.lines if not examples.marked(x["text"])]  # a sample is never told to Google
        tel = tel or scan.tel
        addresses += [a for a in scan.address_tag if not examples.marked(a)]
        if f.path == "index.html":
            description = " ".join(scan.description.split())
    name = " ".join((site_name or "").split())
    everything = " ".join(line["text"] for line in lines)
    if not name or name.lower() not in everything.lower():
        return None
    address = addresses[0] if addresses else next((x["text"] for x in lines if "pin" in x["flags"] and len(x["text"].split()) > 1), "")  # not a bare "Where"
    hours = opening_hours(lines)
    kind = "Dentist" if _DENTIST.search(" ".join([name, description])) else "LocalBusiness"
    if not (address or hours or (kind == "Dentist" and tel)):
        return None
    data: dict = {"@context": "https://schema.org", "@type": kind, "name": name}
    if description:
        data["description"] = description
    if tel:
        data["telephone"] = tel
    if address:
        data["address"] = {"@type": "PostalAddress", "streetAddress": address[:200]}
    if hours:
        data["openingHoursSpecification"] = hours
    return data


def serialise(data: dict) -> str:
    """The JSON as it goes inside <script>: no `<`, `>` or `&` and no line separators, so nothing in the text can
    end the script or the page. Raises ValueError unless it parses back to exactly `data`."""
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    safe = (
        raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
        .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    )
    if json.loads(safe) != data or "</" in safe or "<!--" in safe:
        raise ValueError("the JSON-LD does not round-trip")
    return safe


def remove(files: list[SiteFile]) -> list[SiteFile]:
    """The files without our block: an account that may not have scripts (Pro before, Free now) can't keep it."""
    return [f.model_copy(update={"content": _OURS.sub("", f.content)})
            if f.encoding == "utf8" and extension(f.path) == "html" and _OURS.search(f.content) else f for f in files]


def apply(files: list[SiteFile], *, site_name: str) -> tuple[list[SiteFile], list[str]]:
    """The files with our JSON-LD block on index.html (written again from the site as it is now). (files, notes)."""
    old = next((m.group(0).strip() for f in files if f.path == "index.html" and (m := _OURS.search(f.content))), None)
    out = [
        f.model_copy(update={"content": _OURS.sub("", f.content)})
        if f.encoding == "utf8" and extension(f.path) == "html" and _OURS.search(f.content) else f
        for f in files
    ]
    index = next((f for f in out if f.path == "index.html" and f.encoding == "utf8"), None)
    block = None
    if index is not None and not _OWN.search(index.content) and re.search(r"</head>", index.content, re.I):
        try:
            data = facts(out, site_name)
            block = f'<script type="application/ld+json" id="{BLOCK_ID}">{serialise(data)}</script>' if data else None
        except Exception as exc:  # noqa: BLE001 - structured data is optional: never at the page's cost
            log.warning("jsonld.skipped error=%s", type(exc).__name__)
            block = None
        if block:
            new = re.sub(r"</head>", lambda m: "\n" + block + m.group(0), index.content, count=1, flags=re.I)
            out = [f.model_copy(update={"content": new}) if f.path == "index.html" else f for f in out]
    return out, ["wrote the JSON-LD"] if block != old else []
