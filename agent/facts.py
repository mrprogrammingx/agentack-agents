"""What the owner told us is on the site: hours, prices, dates, services, address, contact.

The Planner lists each fact with the person's own words (MasterPlan.owner_facts, part of the same answer); code keeps
only those whose words really are the person's, and adds the prices, hours, dates and contacts it finds itself.
- missing: the facts the finished pages don't show;
- restore: puts them back, free, where such a fact belongs: a price in the price list, hours in the row of facts.
- what the person asks of us (design, buttons, photos, "no reviews") is no fact, in any language (agent/orders.py);
- for_visitors: says it to the visitor: "Customers book a time" is "By appointment". A fact that can't be said so is not
  put back; the owner's own instructions never stand on the site.
The pipeline does this last. A fact still missing never stops publishing: the owner is told which, with a ready message to
add it (agent/details.py). (A live tea room was published
without its opening hours: a correction had taken them out of the page and the footer both.)"""

import html as html_lib
import logging
import math
import re

from agent import bare, orders, quality, structure
from agent.checks import extension
from agent.schemas import MasterPlan, OwnerFact, SiteFile

log = logging.getLogger(__name__)
KINDS = ("price", "hours", "date", "service", "address", "contact", "feature")
MAX = 40
_CURRENCY = r"(?:€|\$|£|¥|euros?|eur|usd|gbp|dollars?|pounds?|dram|դրամ|درهم|ریال|تومان|руб\w*|₽|֏)"
_PRICED = re.compile(rf"(?:{_CURRENCY}\s?\d+(?:[.,]\d+)*|\d+(?:[.,]\d+)*\s?{_CURRENCY})(?!\w)", re.I)
_MONTH = r"(?:jan\w*|feb\w*|mar(?:ch)?|apr\w*|may|june?|july?|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*)"
_DATE = re.compile(rf"(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day,? )?(?:\d{{1,2}}(?:st|nd|rd|th)? {_MONTH}|{_MONTH} \d{{1,2}}(?:st|nd|rd|th)?)(?:,? \d{{4}})?", re.I)
_DAYS = re.compile(r"\b(?:every ?day|daily|weekdays|weekends|(?:mon|tues|wednes|thurs|fri|satur|sun)days?(?:\s*(?:to|-|–|and|,)\s*(?:mon|tues|wednes|thurs|fri|satur|sun)days?)*)\b", re.I)
_LEAD = re.compile(r"^(?:(?:a|the|our) )?(?:website|site|page) (?:for|about) [^.,]*,?\s*|^(?:and|also|we|with|open)\s+", re.I)
_SMALL = frozenset("the and for with from our your are who can has have its all any this that they them open price prices "
                   "hours opening euro euros eur available "
                   "customers customer clients client guests guest visitors people should must can may".split())
_WINDOW = 180
_COMING = re.compile(r"\b(?:tell|let|know|reply|rsvp)\b[^.!?]{0,40}\bcoming\b|\brsvp\b", re.I)
_CLOCK = re.compile(r"\b(?:from |at )?\d{1,2}:\d{2}\b")


# How the owner told us that people book, and how visitors read it, by the site's language.
_OWNERS_VOICE = re.compile(
    r"\b(?:customers?|clients?|guests?|visitors?|patients?|people|they)\b(?: \w+){0,3}? (?:should|must|can|need to|have to|may|will|book\w*|call|come|bring|"
    r"reserve|order|pay|tell|let|make|write)\b|^\W*(?:please |i want|we want|i need|we need|make|add|show|put|use|write|mention|say|include|create|build|don['’]t|"
    r"do not|let (?:people|them)|tell (?:people|them|visitors|guests|customers))\b|"
    r"(?<!\w)(?:հաճախորդներ|այցելուներ|հյուրեր)\w*|(?<!\w)(?:الزبائن|العملاء|الضيوف|الزوار)(?!\w)|(?<!\w)(?:مشتری|مهمان)\w*|\b(?:клиент|посетител|гост)\w*", re.I)
_BOOKS = re.compile(
    r"\bbook(?:s|ed|ing|ings)?\b(?! (?:shop|store|club|shel|swap))|\bappointments?\b|\breserv\w+|(?<!\w)(?:ամրագր|գրանցվ|պայմանավորվ)\w*|"
    r"موعد|حجز|يحجز|وقت قبلی|نوبت|رزرو|\bзапис\w*|\bброн\w*", re.I)
APPOINTMENT = {"en": "By appointment", "hy": "Նախնական գրանցմամբ", "ar": "بموعد مسبق", "fa": "با تعیین وقت قبلی", "ru": "По предварительной записи",
               "uk": "За попереднім записом", "es": "Con cita previa", "fr": "Sur rendez-vous", "de": "Nach Vereinbarung", "pt": "Com hora marcada",
               "it": "Su appuntamento", "tr": "Randevu ile"}
_LABELS = {"en": ("Email", "Phone", "Date"), "hy": ("Էլ. փոստ", "Հեռախոս", "Ամսաթիվ"), "ar": ("البريد", "الهاتف", "التاريخ"),
           "fa": ("ایمیل", "تلفن", "تاریخ"), "ru": ("Почта", "Телефон", "Дата"), "uk": ("Пошта", "Телефон", "Дата"), "es": ("Correo", "Teléfono", "Fecha"),
           "fr": ("E-mail", "Téléphone", "Date"), "de": ("E-Mail", "Telefon", "Datum"), "pt": ("E-mail", "Telefone", "Data"),
           "it": ("Email", "Telefono", "Data"), "tr": ("E-posta", "Telefon", "Tarih")}


def _code(language: str) -> str:
    return (language or "en").strip().lower().replace("_", "-").split("-")[0]


def _books(fact: OwnerFact) -> bool:
    """People come by booking: not a priced or named service that happens to say so."""
    return fact.kind in ("feature", "service") and bool(_BOOKS.search(fact.said)) and bool(_OWNERS_VOICE.search(fact.said))


_A_CONTROL = re.compile(r"(?i)\b(?:button|link)s?\W*$")


def for_visitors(fact: OwnerFact, language: str = "en", talk: str = "", sites: bool = False) -> OwnerFact | None:
    """The fact as the site says it to its visitors, or None when code has no such words for it. `sites`: the owner makes
    sites, so "logo and colour palette" may be a service (orders.makes_sites)."""
    code = _code(language)
    if fact.kind in ("feature", "service") and (orders.is_instruction(fact.label, sites) or orders.is_instruction(fact.said, sites)) \
            or not fact.value and orders.is_topic(fact.label):
        return None  # how the site should look, or what not to put on it
    if fact.kind in ("feature", "contact") and not fact.value and (_A_CONTROL.search(fact.label) or _A_CONTROL.search(fact.said.strip(" .\"'”»"))):
        return None  # "a 'Find us' button": how to build it, nothing to tell a visitor
    if _books(fact):
        return fact.model_copy(update={"label": APPOINTMENT[code], "value": ""}) if code in APPOINTMENT else None
    if fact.kind in ("contact", "date") and fact.label in _LABELS["en"]:
        return fact.model_copy(update={"label": _LABELS[code][_LABELS["en"].index(fact.label)]}) if code in _LABELS else None
    label = fact.label
    if code == "en" and _COMING.search(fact.said):
        label = "Please tell us if you are coming"
    elif code == "en" and (m := re.match(r"\W*(?:guests?|customers?|clients?|visitors?|people) (?:should|must|need to|have to|can) (bring|wear|arrive|come|park|ring|call|pay)\b(.*)", label, re.I)) \
            and not re.search(r"\b(?:they|them|their)\b", m[2]):
        label = f"Please {m[1].lower()}{m[2]}"
    elif _OWNERS_VOICE.search(label) or orders.is_order(label):
        return None
    if talk and _code(talk) != code and _bare(label) in _bare(fact.said) and re.search(r"[^\W\d_]", label):
        return None  # the owner's words in another language than the site's
    return fact.model_copy(update={"label": label})


def by_appointment(files: list[SiteFile], said: str) -> list[SiteFile]:
    """"By appointment only" is "By appointment" when the owner said that people book: "only" is a rule they never gave.
    Done in code before the claims are reworded. (A live barber's "Appointments: By appointment only" became "How to visit".)"""
    if not any(_books(OwnerFact(kind="feature", said=s, label=s)) for s in re.split(r"(?<=[.!?;])\s+|\n", said)):
        return files
    return [f.model_copy(update={"content": re.sub(r"\b(by appointment),? only\b", r"\1", f.content, flags=re.I)})
            if f.encoding == "utf8" and extension(f.path) == "html" else f for f in files]


def speak_to_visitors(files: list[SiteFile], facts: list[OwnerFact], language: str = "en") -> list[SiteFile]:
    """The pages with a sentence that is the owner's own instruction said to the visitor instead."""
    told = [(f, v) for f in facts if _OWNERS_VOICE.search(f.said) and (v := for_visitors(f, language)) is not None]
    out = []
    for page in files:
        html = page.content
        if told and page.encoding == "utf8" and extension(page.path) == "html":
            edits = []
            for n in structure.tree(html).walk():
                if n.tag in ("p", "li", "dd", "span", "h2", "h3", "small", "div") and not n.children:
                    text = structure.text_of(html, n)
                    fact = next((v for f, v in told if _bare(text) == _bare(f.said)), None)
                    if fact is not None:
                        edits.append((n.inner, n.close, _esc(fact.label) + ("." if _plain(text).endswith(".") else "")))
            page = page.model_copy(update={"content": structure.splice(html, edits)}) if edits else page
        out.append(page)
    return out


def _plain(text: str) -> str:
    return " ".join(html_lib.unescape(text or "").split())


def page_words(html: str, *, footer: bool = True) -> str:
    if not footer:
        root = structure.tree(html)
        html = structure.splice(html, [(n.start, n.end, " ") for n in root.walk() if "site-footer" in n.classes or n.tag == "footer"])
    html = re.sub(r"<head\b.*?</head>", " ", html, flags=re.S | re.I)
    return _plain(re.sub(r"<!--.*?-->|<(script|style|svg)\b.*?</\1>|<[^>]+>", " ", html, flags=re.S | re.I))


def _stems(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[^\W\d_]+", text.casefold()):
        w = re.sub(r"^[وفبلك]?ال(?=\w{3})", "", w)  # Arabic "the", written onto the word
        if len(w) > 2 and w not in _SMALL:
            out.append(w[:3] if len(w) <= 4 else w[:max(4, len(w) - 3)])
    return list(dict.fromkeys(out))


def _amounts(text: str) -> set[float]:
    return {quality._amount(m.group(0)) for m in quality._AMOUNT.finditer(text)}


def _at(stem: str) -> str:
    """Where a word starts; anywhere in Arabic letters, where small words are written onto the next one."""
    return re.escape(stem) if re.match(r"[\u0600-\u06ff]", stem) else rf"(?<!\w){re.escape(stem)}"


def _near(text: str, stems: list[str], need: int) -> list[str]:
    """The stretches of `text` that hold at least `need` of the word beginnings close together."""
    low, out = text.casefold(), []
    starts = [m.start() for s in stems for m in re.finditer(_at(s), low)]
    for at in sorted(starts):
        start = max(0, at - 30)  # a time often stands before what it is for: "19:00 House tour"
        part = low[start:at + _WINDOW]
        if sum(bool(re.search(_at(s), part)) for s in stems) >= need:
            out.append(text[start:at + _WINDOW + 40])
    return out


def _shown(fact: OwnerFact, text: str, raw: str) -> bool:
    from agent.wording import _hours

    if fact.kind == "contact":
        value = fact.value or fact.said
        digits = re.sub(r"\D", "", value)
        if "@" in value:
            return value.strip().casefold() in raw.casefold() or value.strip().lstrip("@").casefold() in raw.casefold()
        return len(digits) >= 6 and digits[-8:] in re.sub(r"\D", "", re.sub(r"<svg\b.*?</svg>", "", raw, flags=re.S)) or bool(value) and value.casefold() in raw.casefold()
    if _COMING.search(fact.said) and _COMING.search(text):
        return True  # "let us know if they are coming" reads "Please tell us if you are coming"
    if _books(fact):
        return bool(_BOOKS.search(text)) or any(p.casefold() in text.casefold() for p in APPOINTMENT.values())
    for words in dict.fromkeys(filter(None, (f"{fact.label} {fact.value}", fact.said))):
        stems = _stems(_PRICED.sub(" ", words) if fact.kind == "price" else words)
        if fact.kind == "hours":
            hours, days = _hours(words), [d[:3] for d in re.findall(r"(?:mon|tues|wednes|thurs|fri|satur|sun)day", words.casefold())]
            if hours:
                near = _near(text, days, len(set(days))) if days else [text]
                if any(hours <= _hours(t) for t in near):
                    return True
                continue
        need = len(stems) if len(stems) <= 4 else math.ceil(len(stems) * .75)
        numbers = _amounts(words)
        if not stems:
            if numbers and numbers <= _amounts(text):
                return True
            continue
        if any(numbers <= _amounts(part) for part in _near(text, stems, need)):
            return True
    return False


def on_site(fact: OwnerFact, files: list[SiteFile]) -> bool:
    """Whether a visitor can read the fact. Hours in the footer alone are not enough."""
    pages = [f.content for f in files if f.encoding == "utf8" and extension(f.path) == "html"]
    return any(_shown(fact, page_words(p, footer=fact.kind != "hours"), p) for p in pages)


def missing(facts: list[OwnerFact], files: list[SiteFile]) -> list[OwnerFact]:
    return [f for f in facts if not on_site(f, files)]


def lost(facts: list[OwnerFact], before: list[SiteFile], after: list[SiteFile]) -> bool:
    """Whether a change took away a fact that was there."""
    return any(on_site(f, before) and not on_site(f, after) for f in facts)


# ---- which facts -------------------------------------------------------------------------------------------------

def _bare(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def _own(said: str) -> list[OwnerFact]:
    """The prices, hours, dates and contacts in the person's words, found in code."""
    out = []
    for sentence in re.split(r"(?<=[.!?;։؟؛])\s+|\n", said):
        for m in quality._EMAIL.finditer(sentence):
            out.append(OwnerFact(kind="contact", said=m[0], label="Email", value=m[0]))
        for m in quality._PHONE.finditer(sentence):
            if len(re.sub(r"\D", "", m[0])) >= 7 and not _PRICED.search(m[0]):
                out.append(OwnerFact(kind="contact", said=m[0].strip(), label="Phone", value=m[0].strip()))
        for part in re.split(r",\s+(?!\d{4}\b)|\s+and\s+(?=[^,]*\d)", sentence):
            if (p := _PRICED.search(part)) and (label := _LEAD.sub("", part[:p.start()]).strip(" :,.-–")):
                start = re.search(r"\bfrom$", label, re.I)
                name = label[:start.start()].strip() if start else label
                if name:
                    out.append(OwnerFact(kind="price", said=part.strip(" .,"), label=name[0].upper() + name[1:], value=("from " if start else "") + p[0]))
        from agent.wording import _RANGE, _hours
        if _hours(sentence) and (d := _DAYS.search(sentence)) and (r := _RANGE.search(sentence)):
            out.append(OwnerFact(kind="hours", said=sentence.strip(" ."), label=d[0][0].upper() + d[0][1:], value=r[0].strip()))
        dates = list(_DATE.finditer(sentence))
        for m in dates:
            clock = _CLOCK.search(sentence[m.end():m.end() + 20])
            whole = sentence[m.start():m.end() + clock.end()] if clock else m[0]
            out.append(OwnerFact(kind="date", said=whole, label="Date", value=whole))
        if not dates and not _hours(sentence):
            for part in re.split(r",\s+|\s+and\s+", sentence):
                if _CLOCK.search(part) and _stems(part) and not orders.is_instruction(part):
                    part = part.strip(" .!?")
                    out.append(OwnerFact(kind="feature", said=part, label=part[0].upper() + part[1:]))
    return out


def collect(plan: MasterPlan, said: str) -> list[OwnerFact]:
    """The Planner's facts that are truly the person's, and those code finds that it left out."""
    known, out, sites = _bare(said), [], orders.makes_sites(said)
    for f in plan.owner_facts[:MAX]:
        if bare.nothing(f.value):  # "Opening hours", "—": the person gave none
            f = f.model_copy(update={"value": ""})
        if not f.value and orders.is_topic(f.label):
            if orders.is_topic(f.said) or not f.said.strip():
                continue
            f = f.model_copy(update={"label": f.said[0].upper() + f.said[1:]})
        kind = f.kind.strip().lower()
        if kind not in KINDS or not _bare(f.said) or _bare(f.said) not in known or not f.label.strip() \
                or re.search(r"[<>]", f.label + f.value) or not _amounts(f"{f.label} {f.value}") <= _amounts(said) | {0.0}:
            continue
        if kind in ("feature", "service") and (orders.is_instruction(f.said, sites) or orders.is_instruction(f.label, sites)):
            continue  # how the site should look is not for its visitors
        if quality.unprovided_claims([SiteFile(path="x.html", content=f"<p>{f.label} {f.value}</p>")], said):
            if kind not in ("feature", "service") or len(f.said) > 80:
                continue
            f = f.model_copy(update={"label": f.said[0].upper() + f.said[1:], "value": ""})  # the claim is the Planner's: their own words stay
        value = _plain(f.value)
        if kind in ("feature", "service") and re.search(r"[a-z]", value, re.I) and _bare(value) not in known:
            value = ""  # "On the shelf, free to borrow": the second half is the Planner's own
        label = _plain(f.label) if value or not f.value or kind not in ("feature", "service") else f.said[0].upper() + f.said[1:]
        out.append(f.model_copy(update={"kind": kind, "label": label, "value": value}))
    # In a language code can't read, an instruction looks like a fact: there only the Planner's own list counts.
    readable = orders.reads(getattr(plan, "request_language", "") or getattr(plan, "language", ""))
    listed = [_plain(m).strip(" .") for m in getattr(plan, "must_include", [])] if readable else []
    for text in listed:  # a second net: what the Planner put only among the things to include
        if _bare(text) and _bare(text) in known and len(text.split()) > 1 and not re.search(r"\d", text) \
                and not orders.is_instruction(text, sites) and not orders.is_topic(text) \
                and not any(set(_stems(text)) <= set(_stems(f"{o.said} {o.label}")) for o in out):
            out.append(OwnerFact(kind="feature", said=text, label=text[0].upper() + text[1:]))
    for f in _own(said):
        same = [o for o in out if o.kind == f.kind or {o.kind, f.kind} <= {"price", "service"}]
        if f.kind == "price":
            covered = any(_amounts(f.value) <= _amounts(f"{o.value} {o.said}") and set(_stems(f.label)) & set(_stems(f"{o.said} {o.label}")) for o in same)
        else:
            covered = any(_bare(f.value) in _bare(f"{o.said} {o.value}") for o in same)
        if not covered:
            out.append(f)
    return out[:MAX]


# ---- putting them back --------------------------------------------------------------------------------------------

def _esc(text: str) -> str:
    return html_lib.escape(text, quote=False)


def _price_row(html: str, fact: OwnerFact) -> str | None:
    """`html` with one more line in its price list, written like the others."""
    root = structure.tree(html)
    menu = next((n for n in root.walk() if n.tag in ("ul", "ol") and "menu" in n.classes and n.children), None)
    if menu is None:
        return None
    price = f'<span class="menu__dots" aria-hidden="true"></span><span class="menu__price">{_esc(fact.value)}</span>' if fact.value else ""
    row = f'<li><div class="menu__line"><span class="menu__name">{_esc(fact.label)}</span>{price}</div></li>'
    return html[:menu.close] + row + html[menu.close:]


def _value(fact: OwnerFact) -> str:
    text = _esc(fact.value or fact.said)
    if fact.kind == "contact" and "@" in text and "." in text.rpartition("@")[2]:
        return f'<a href="mailto:{text}">{text}</a>'
    if fact.kind == "contact" and len(digits := re.sub(r"[^\d+]", "", text)) >= 7:
        return f'<a href="tel:{digits}"><bdi dir="ltr">{text}</bdi></a>'
    return text


def restore(files: list[SiteFile], facts: list[OwnerFact], language: str = "en", talk: str = "", sites: bool = False) -> tuple[list[SiteFile], list[OwnerFact]]:
    """The files with every missing fact put back in words for visitors, in the site's `language`, and the facts put
    back. `talk`: the language the owner writes in."""
    files = speak_to_visitors(files, facts, language)
    gone = [v for f in missing(facts, files) if (v := for_visitors(f, language, talk, sites)) is not None]
    index = next((f for f in files if f.path == "index.html" and f.encoding == "utf8"), None)
    if not gone or index is None:
        return files, gone
    html, rows, words = index.content, [], []
    others = {}
    for fact in gone:
        if fact.kind in ("price", "service"):
            if (new := _price_row(html, fact)) is not None:
                html = new
                continue
            page = next((f for f in files if f is not index and f.encoding == "utf8" and extension(f.path) == "html"
                         and _price_row(others.get(f.path, f.content), fact)), None)
            if page is not None:
                others[page.path] = _price_row(others.get(page.path, page.content), fact)
                continue
        if fact.value:
            rows.append(f"<div><dt>{_esc(fact.label)}</dt><dd>{_value(fact)}</dd></div>")
        elif _esc(fact.label.rstrip(".") + ".") not in html:  # put back once, however often this runs
            words.append(fact.label.rstrip(".") + ".")
    root = structure.tree(html)
    row = next((n for n in root.walk() if n.tag == "dl" and "fact-row" in n.classes
                and not any("hero" in p.classes for p in structure._ancestors(n))), None)
    if rows and row is not None:
        html = html[:row.close] + "".join(rows) + html[row.close:]
        rows = []
    if words and not rows:  # a sentence stands with the hours, or under the price list, not alone in a section
        root = structure.tree(html)
        inside = [n for n in root.walk() if {"fact-row", "visit", "menu"} & set(n.classes)
                  and not any({"hero", "site-footer", "split"} & set(p.classes) for p in structure._ancestors(n))]
        spot = next((n for n in inside if n.tag == "dl" and re.search(r"\d", structure.text_of(html, n))), inside[-1] if inside else None)
        if spot is not None:
            line = f'<p class="lead kept">{_esc(" ".join(words))}</p>'
            at = spot.close if "visit" in spot.classes else spot.end
            html, words = html[:at] + line + html[at:], []
    if rows or words:
        block = (f'<p class="lead">{_esc(" ".join(words))}</p>' if words else "") + (f'<dl class="fact-row">{"".join(rows)}</dl>' if rows else "")
        last = [s for s in structure.top_sections(structure.tree(html)) if "hero" not in s.classes]
        light = [s for s in last if "section--dark" not in s.classes and "section--accent" not in s.classes]
        at = light[-1].end if light else last[-1].start if last else (m.start() if (m := re.search(r"</main>|<footer\b|</body>", html, re.I)) else len(html))
        html = html[:at] + f'<section class="section"><div class="container">{block}</div></section>' + html[at:]
    log.info("facts.restored count=%d kinds=%s", len(gone), ",".join(sorted(f.kind for f in gone)))
    new = {index.path: html, **others}
    return [f.model_copy(update={"content": new[f.path]}) if f.path in new else f for f in files], gone
