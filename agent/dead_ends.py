"""A new site whose owner gave no contact: nothing on it may ask visitors to book, reply or write, because they can't.

The Builder is told so (pipeline._NOT_GIVEN) and still wrote "Book your appointment" buttons leading to a page that
said "Add your contact details". So it is made sure of here, free, on every plan:
- without_contact_pages: the plan loses its booking or contact page and what it promised there, unless the person asked
  for that page by name;
- without_notes: on every site, a sentence about what the site still lacks ("Contact details will be added shortly");
- close: buttons and menu links that ask, sentences that ask, notes meant for the owner, and a closing section left with
  nothing but a heading go. Facts (hours, prices, "by arrangement") stay.
A closing section left without words says when to come ("Visit us Tuesday to Sunday, 10:00 to 19:00"), if the owner told us.
The summary tells the person instead, with a message to add the contact (details.needed_line)."""

import re

from agent import details, quality, structure
from agent.checks import extension, resolve
from agent.schemas import MasterPlan, SiteFile

# What only a visitor with a way to reach the owner can do, as a request. Not "Bridal hair by arrangement".
_ASK = re.compile(
    r"\brsvp\b|\b(?:get|be|stay) in touch\b|\breach out\b|\b(?:contact|call|message|text|email|e-mail|ask|tell) (?:me|us|the hosts?|your hosts?)\b|"
    r"\bwrite to (?:me|us)\b|\blet (?:me|us|the hosts?) know\b|\bdrop (?:me|us)\b|\bhear (?:from you|about it|about your)\b|\bhire me\b|"
    r"\b(?:book|reserve) (?:your|a|an|the|my|now|online|ahead|early|in advance|in|us|with)\b|\bask (?:when|if) you book\b|\bready to book\b|\bbooking ahead\b|"
    r"\bbook (?:now|today)\b|^\s*(?:book|reserve|contact|reply|enquire|inquire|book now)\s*[→›>]?\s*$|\b(?:enquire|inquire) (?:about|now|today)\b|"
    r"\breply (?:by|before|to)\b|\bstart (?:a|your) project\b|\bsend (?:me|us) (?:a|your|an)\b|"
    r"գրեք (?:մեզ|ինձ)|զանգահարեք|զանգեք|կապվեք|ամրագրեք|ամրագրել|պատասխանեք|պատասխանել|տեղեկացրեք|"
    r"اتصل(?:وا)? بنا|تواصل(?:وا)? مع|راسلنا|أخبرنا|احجز|أرسل ردك|أكدوا? حضور|"
    r"تماس بگیرید|پیام (?:بدهید|دهید)|رزرو کنید|رزرو نوبت|نوبت بگیرید|خبر (?:دهید|بدهید)|"
    r"свяжитесь|напишите (?:нам|мне)|позвоните|запишитесь|записаться|забронируйте|забронировать|сообщите (?:нам|мне)|"
    r"\bkontaktieren sie\b|\bjetzt buchen\b|\btermin (?:buchen|vereinbaren)\b|\bcontactez\b|\bréservez\b|\bréserver\b|"
    r"\bcontáct(?:anos|ame|enos)\b|\breserva (?:tu|tu cita|ahora)\b|\bentre em contato\b|\breserve (?:sua|seu|já)\b|\bcontatta(?:ci|mi)\b|\bprenota\b",
    re.I)
# A note to the owner that slipped onto the page.
_OWNER = re.compile(r"\b(?:add|insert|put) your (?:own )?(?:contact|phone|email|e-mail|number|address|whatsapp|details)", re.I)
# A note about what the site still lacks. Visitors never see one: the owner is told instead.
_REACH = (r"(?:contact (?:details?|information|info|page|form|numbers?|options?)|(?:our |my |the |a )?(?:phone|telephone|whatsapp|telegram)(?: numbers?| details?)?|"
          r"e-?mail(?: address)?|booking (?:details?|link|form|information)|ways? to (?:reach|contact|book))")
_DETAIL = rf"(?:{_REACH}|(?:our |the |full |exact )?(?:address|location|opening hours|hours|price ?list|prices)|(?:more |further |full )?(?:details|information))"
_STATE = r"(?:added|available|announced|published|posted|listed|confirmed|provided|updated|online|live|up|here|on (?:the|this|our) (?:site|website|page))\b"
_LATER = (rf"(?:(?:will|shall) (?:(?:soon|shortly|also) )?(?:be (?:(?:soon|shortly) )?{_STATE}|appear|follow)|(?:is|are) (?:coming|on (?:its|their) way|not (?:yet|available|listed|on)|being added|to be {_STATE})|"
          rf"(?:to follow|coming soon|coming shortly|to be {_STATE}|not yet {_STATE}))")
_MORE = r"(?: (?:and|or|for|to) [\w’' ]{1,30}?)?"  # "contact details for bookings will be …"
_ELSEWHERE = (
    r"(?:կոնտակտ\w*|կապի (?:տվյալ|միջոց)\w*|հեռախոս\w*|հասցե\w*)[^.։]{0,40}(?:շուտով|կավելաց\w*|կհայտնվ\w*|ավելի ուշ)|շուտով[^.։]{0,40}(?:կոնտակտ|կապի (?:տվյալ|միջոց)|հեռախոս|հասցե)|"
    r"(?:(?:بيانات|معلومات|تفاصيل|وسائل) (?:الاتصال|التواصل)|رقم الهاتف|العنوان)[^.؟]{0,40}(?:قريب|ستضاف|ستُضاف|سيضاف|سيُضاف|سنضيف|لاحق)|(?:قريب[اًا]*|سنضيف|ستضاف|ستُضاف|سيتم إضافة)[^.؟]{0,40}(?:بيانات|معلومات|تفاصيل|وسائل) (?:الاتصال|التواصل)|"
    r"(?:اطلاعات تماس|راه‌?های? (?:تماس|ارتباطی)|شماره تماس|نشانی|آدرس)[^.؟]{0,40}(?:به‌? ?زودی|اضافه (?:می|خواه)|بعد[اًا]+)|به‌? ?زودی[^.؟]{0,40}(?:اطلاعات تماس|شماره تماس|نشانی|آدرس)|"
    r"(?:контакт\w*|телефон\w*|адрес\w*)[^.]{0,40}(?:скоро|появ\w*|добав\w*|позже)|скоро[^.]{0,40}(?:контакт|телефон|адрес)")
_CHECK_BACK = r"\b(?:check|come|look|stop|visit) back (?:here |again )?(?:soon|shortly|later|for (?:contact|booking|more|the) ?(?:details|information|info)?|to (?:book|order|reserve|contact|get in touch)|when|once)\b"
_ONCE = r"\b(?:once|when|until|till|as soon as|after) (?:the |our |my |we have |we add )?"  # "get in touch once contact details are on the site"
_NOTE = re.compile(rf"\b{_DETAIL}\b{_MORE} {_LATER}|{_ONCE}{_DETAIL} (?:is|are|have been|has been) {_STATE}|{_CHECK_BACK}|{_ELSEWHERE}", re.I)
_REACH_NOTE = re.compile(rf"\b{_REACH}\b{_MORE} {_LATER}|{_ONCE}{_REACH} (?:is|are|have been|has been) {_STATE}|{_CHECK_BACK}|{_ELSEWHERE}", re.I)
_PAGE = re.compile(r"(?:^|/)[\w-]*(?:contact|book|booking|reserv\w*|rsvp|appointments?|enquir\w*)[\w-]*\.html?$", re.I)
_ASKED_FOR_PAGE = re.compile(
    r"\b(?:contact|booking|rsvp|reservations?)\b[^.\n]{0,12}\bpage|\bpages?\b[^.\n]{0,80}\b(?:contact|booking|rsvp|reservations?)\b|"
    r"կապ(?:ի|ն)?\b|կոնտակտ|صفحة[^.\n]{0,20}(?:اتصل|تواصل)|صفحه[^.\n]{0,20}تماس|страниц\w*[^.\n]{0,20}контакт|контакты", re.I)
_SENTENCE = re.compile(r"[^.!?։؟…]+(?:[.!?։؟…]+|$)\s*")


# A host's "tell us if you are coming" needs no button: the guests know the host, who sent them the page. It stays, in
# plain words, when the host asked for it. (A live invitation lost the whole request.)
_COMING = re.compile(
    r"^\W*(?:(?:please|and|so|just|do) )*(?:tell|let) (?:me|us|the hosts?)(?: know)? (?:if|whether|that) you(?:['’]re| are|['’]ll| will| can)? ?(?:be )?(?:coming|come|there|make it|join\w*)[^,;:]{0,30}$|"
    r"^\W*(?:please )?let (?:me|us) know (?:if )?you['’]re coming\W*$", re.I)
_COMING_ASKED = re.compile(r"\b(?:tell|let) (?:me|us)\b[^.\n]{0,20}\b(?:coming|come|there|attend\w*|join\w*)\b|\brsvp\b", re.I)


def asks(text: str) -> bool:
    return bool(_ASK.search(text or "") or _OWNER.search(text or "")) and not _COMING.search(text or "")


def is_note(text: str, said: str | None = "") -> bool:
    """About what the site still lacks, and not the owner's own words. On a change to a live site (`said` is None) only
    a note about a contact counts: whatever else it says may be what its owner once asked for."""
    if said is None:
        return bool(_REACH_NOTE.search(text or ""))
    return bool(_NOTE.search(text or "")) and not quality.said_by(text, said)


def may_stay(text: str) -> bool:
    """A host's plain "Please tell us if you are coming.", which the Reviewer may not take out."""
    return any(_COMING.search(s) for s in _SENTENCE.findall(text or ""))


def keep_reply(html: str, said: str) -> str:
    """An invitation whose host wants to know who comes says so once, at the end of its last section."""
    if not re.search(r"<html[^>]*\blang=[\"']en", html, re.I) or not _COMING_ASKED.search(said or ""):
        return html
    root = structure.tree(html)
    if any(_COMING.search(s) for n in root.walk() if n.tag in ("p", "h2", "h3", "li") for s in _SENTENCE.findall(structure.text_of(html, n))):
        return html
    last = [s for s in structure.top_sections(root) if "hero" not in s.classes]
    if not last:
        return html
    dark = " section--tint" if "section--dark" in last[-1].classes else ""
    return html[:last[-1].end] + (f'<section class="section{dark}"><div class="container"><p class="big-words">Please tell us if you are coming.</p>'
                                  "</div></section>") + html[last[-1].end:]


def without_contact_pages(plan: MasterPlan, said: str) -> MasterPlan:
    """The plan without a page, a section or a promise that only works with a contact."""
    keep_page = bool(_ASKED_FOR_PAGE.search(said or ""))
    pages = [p for p in plan.pages if keep_page or not _PAGE.search(p.path)] or plan.pages
    pages = [p.model_copy(update={"sections": _told(p.sections) or p.sections}) for p in pages]
    return plan.model_copy(update={"pages": pages, "must_include": _told(plan.must_include)})


def _told(lines: list[str]) -> list[str]:
    """The lines without what asks: "Book a visit: button" goes; "Bridal hair: styling by arrangement, book a trial"
    keeps the bridal part. (A live salon lost its whole bridal section to one such word.)"""
    out = []
    for line in lines:
        if asks(line):
            head, colon, rest = line.partition(":")
            if asks(head):
                continue
            line = head + colon + "".join(p for p in re.findall(r"[^,;.]+(?:[,;.]\s*|$)", rest) if not asks(p)).rstrip(" ,;")
            if colon and not line.partition(":")[2].strip():
                line = head
            if asks(line):
                continue
        out.append(line)
    return out


_TAIL = re.compile(r"\s*[,;]\s*(?:so|and|but|or)\s+", re.I)


def _plain_sentences(text: str, bad=asks) -> str:
    """The text without the sentences that are `bad`. One that only ends so ("Priced by arrangement, so get in touch")
    keeps its first part, when that is a sentence by itself."""
    out = []
    for s in _SENTENCE.findall(text):
        if bad(s):
            head = _TAIL.split(s, maxsplit=1)[0].strip()
            if head == s.strip() or bad(head) or len(head.split()) < 3 or structure.HALF.match(head):
                continue
            s = head + ". "
        out.append(s)
    return "".join(out).strip()


def _heading(text: str) -> str:
    """"Come in or get in touch" without the part that asks: "Come in"; "" when nothing else is left."""
    left = [p for p in re.split(r"\s+(?:or|and)\s+", text) if not asks(p)]
    return structure._first_upper(left[0].strip()) if len(left) == 1 and len(left[0].split()) > 1 else ""


def _take_sentences(html: str, bad) -> str:
    """Without the `bad` sentences in running text. A paragraph with links or markup inside goes only when all of it is."""
    edits = []
    for n in structure.tree(html).walk():
        if n.tag not in ("p", "li", "dd", "figcaption") or any(c.tag not in ("br", "span", "strong", "em", "b", "i") for c in n.walk() if c is not n):
            continue
        text = structure.text_of(html, n)
        if not bad(text):
            continue
        left = _plain_sentences(text, bad)
        edits.append((n.start, n.end, "") if not left else (n.inner, n.close, left))
    return structure.splice(html, edits)


# "Visit us", as a heading and before the hours. English says the hours as a sentence.
_VISIT = {"en": "Visit us", "hy": "Այցելեք մեզ", "ar": "زورونا", "fa": "به ما سر بزنید", "ru": "Приходите к нам", "uk": "Завітайте до нас",
          "de": "Besuchen Sie uns", "fr": "Venez nous voir", "es": "Visítanos", "pt": "Visite-nos", "it": "Vieni a trovarci", "tr": "Bizi ziyaret edin"}
_BY_BOOKING = re.compile(r"\bappointments?\b|\bby booking\b|պայմանավորվ|ամրագր|بموعد|بالحجز|با وقت قبلی|по записи", re.I)


def visit_line(html: str, said: str | None) -> str:
    """When to come, in the page's own words for the hours the owner gave; "" when it tells none, or people come by booking."""
    from agent import wording  # it imports what imports this

    code = (re.search(r"""<html[^>]*\blang=["']([a-z]{2})""", html, re.I) or [None, "en"])[1].lower()
    given = wording._hours(said) if said is not None else None
    if code not in _VISIT or said is not None and (len(given) != 1 or _BY_BOOKING.search(said)) or _BY_BOOKING.search(quality.plain(html)):
        return ""
    found = []
    for n in structure.tree(html).walk():
        if n.tag in ("p", "li", "dd") and n.find("a", "p", "li") is None:
            text = re.sub(r"^(?:we are |we're )?(?:open|opening hours|hours)\s*:?\s+", "", structure.text_of(html, n).strip(" .։"), flags=re.I)
            if wording._hours(text) and len(text) <= 60 and re.search(r"[^\W\d_]{3,}", text) and not re.search(r"[.!?։؟]\s", text):
                found.append(text)
    if not found or len({frozenset(wording._hours(t)) for t in found}) != 1 or given is not None and wording._hours(found[0]) != given:
        return ""
    if code == "en":
        return f"{_VISIT[code]} {re.sub(r'\s*[–—-]\s*', ' to ', found[0])}."
    return f"{_VISIT[code]}{'՝' if code == 'hy' else ':'} {found[0]}{'։' if code == 'hy' else '.'}"


def _say_when(html: str, was: str, said: str | None) -> str:
    """A section that lost its only words, and still has a button under its heading, says when to come."""
    line = visit_line(was, said)
    if not line:
        return html
    had = {structure.text_of(was, h) for s in structure.top_sections(structure.tree(was)) if s.find("p", "li", "dd") for h in [s.find("h2")] if h}
    edits = []
    for s in structure.top_sections(structure.tree(html)):
        head = s.find("h2")
        if head is not None and "hero" not in s.classes and structure.text_of(html, head) in had and s.find("p", "li", "dd", "img", "form", "table") is None:
            edits.append((head.end, head.end, f"<p>{line}</p>"))
    return structure.splice(html, edits)


def _meta(html: str, bad) -> str:
    """The page's own description, which share cards repeat."""
    def meta(m: re.Match) -> str:
        left = _plain_sentences(m.group(2), bad)
        return m.group(1) + (left or m.group(2)) + m.group(3)

    return re.sub(r"""(<meta\s+name=["']description["']\s+content=")([^"]*)(")""", meta, html, flags=re.I)


def without_notes(files: list[SiteFile], said: str | None) -> list[SiteFile]:
    """The files with no note to visitors about what is missing. `said`: the owner's words; None on a change to a live site."""
    def bad(text: str) -> bool:
        return any(is_note(s, said) for s in _SENTENCE.findall(text))

    out = []
    for f in files:
        if f.encoding == "utf8" and extension(f.path) == "html" and bad(quality.plain(f.content)):
            html = _take_sentences(f.content, bad)
            html = _bare_sections(_say_when(html, f.content, said), f.content) if html != f.content else html
            f = f.model_copy(update={"content": _meta(html, bad)})
        out.append(f)
    return out


def _bare_sections(html: str, was: str) -> str:
    """Without the sections that `was` had words in and that now hold a heading alone."""
    alone = {structure.text_of(was, s) for s in structure.top_sections(structure.tree(was))}
    sections = structure.top_sections(structure.tree(html))
    edits = [(s.start, s.end, "") for s in sections if "hero" not in s.classes and (h := s.find("h2", "h3")) is not None
             and s.find("img", "picture", "video", "form", "iframe") is None and structure.text_of(html, s) == structure.text_of(html, h) not in alone]
    return structure.splice(html, edits) if len(edits) < len(sections) else html


def _close_page(html: str, path: str, bad=asks, said: str = "") -> str:
    was = html
    # 1. Links that ask and stay on the site: a menu item, a button, a row of buttons left empty.
    root, edits = structure.tree(html), []
    for a in root.walk():
        if a.tag != "a" or not bad(structure.text_of(html, a)) or re.match(r"(?:[a-z]+:|//)", a.attrs.get("href") or "", re.I):
            continue
        n = a
        while n.parent is not None and n.parent.tag in ("li", "p", "div", "span") and len(n.parent.children) == 1 \
                and structure.text_of(html, n.parent) == structure.text_of(html, a) \
                and not {"container", "hero__content", "section__head"} & set(n.parent.classes):
            n = n.parent
        edits.append((n.start, n.end, ""))
    html = _drop_empty_rows(structure.splice(html, edits))
    # 2. Sentences that ask, and the part of a heading that does.
    html = _take_sentences(html, bad)
    html = structure.splice(html, [(h.inner, h.close, left) for h in structure.tree(html).walk() if h.tag in ("h1", "h2", "h3") and not h.children
                                   and bad(structure.text_of(html, h)) and (left := _heading(structure.text_of(html, h)))])
    # 3. A section whose heading asks, or that lost everything under its heading.
    root = structure.tree(html)
    sections = [s for s in structure.top_sections(root) if "hero" not in s.classes]
    edits = []
    for s in sections:
        head = s.find("h2", "h3")
        words = structure.text_of(html, s)
        title = structure.text_of(html, head) if head is not None else ""
        solid = any(c.tag in ("ul", "ol", "dl", "table", "img", "picture", "video", "details", "form") for c in s.walk())
        if not solid and (bad(title) or (words == title and "big-words" not in html[s.start:s.end])):
            edits.append((s.start, s.end, ""))
    if len(edits) < len(sections):
        html = structure.splice(html, edits)
    return _meta(_say_when(html, was, said), bad)


def _drop_empty_rows(html: str) -> str:
    root = structure.tree(html)
    return structure.splice(html, [
        (n.start, n.end, "") for n in root.walk()
        if n.tag in ("div", "p", "ul") and not n.children and not structure.text_of(html, n)
        and ({"actions", "button-row"} & set(n.classes))])


_IN_PERSON = re.compile(r"\b(ask|tell) (?:me|us)\b", re.I)


def asks_from_afar(text: str) -> bool:
    """`asks`, on the site of a place people walk into: "Ask us about the season's flowers" they can do there."""
    return asks(_IN_PERSON.sub(r"\1", text or ""))


def close(files: list[SiteFile], said: str, walk_in: bool = False) -> list[SiteFile]:
    """The files with nothing on them that needs a contact. A site that turns out to have one is left alone.
    `walk_in`: nobody planned for a contact, people just come (asks_from_afar)."""
    pages = [f for f in files if f.encoding == "utf8" and extension(f.path) == "html"]
    if any(details._REACHABLE.search(f.content) for f in pages):
        return files
    out = {f.path: _close_page(f.content, f.path, asks_from_afar if walk_in else asks, said) for f in pages}
    if "index.html" in out:
        out["index.html"] = keep_reply(out["index.html"], said)
    if not _ASKED_FOR_PAGE.search(said or ""):
        gone = {p for p in out if _PAGE.search(p)}
        for path in out:
            root, edits = structure.tree(out[path]), []
            for a in root.walk():
                target = resolve(path, (a.attrs.get("href") or "").split("#")[0]) if a.tag == "a" and a.attrs.get("href") else None
                if target in gone:
                    n = a.parent if a.parent is not None and a.parent.tag == "li" and len(a.parent.children) == 1 else a
                    edits.append((n.start, n.end, ""))
            out[path] = _drop_empty_rows(structure.splice(out[path], edits))
        if len(gone) < len(out):
            files, out = [f for f in files if f.path not in gone], {p: h for p, h in out.items() if p not in gone}
    return [f.model_copy(update={"content": out[f.path]}) if f.path in out and out[f.path] != f.content else f for f in files]
