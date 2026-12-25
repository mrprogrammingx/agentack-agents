"""A new site whose owner gave no contact: nothing on it may ask visitors to book, reply or write, because they can't.

The Builder is told so (pipeline._NOT_GIVEN) and still wrote "Book your appointment" buttons leading to a page that
said "Add your contact details". So it is made sure of here, free, on every plan:
- without_contact_pages: the plan loses its booking or contact page and what it promised there, unless the person asked
  for that page by name;
- close: buttons and menu links that ask, sentences that ask, notes meant for the owner, and a closing section left with
  nothing but a heading go. Facts (hours, prices, "by arrangement") stay.
The summary tells the person instead, with a message to add the contact (details.needed_line)."""

import re

from agent import details, structure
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


def _plain_sentences(text: str) -> str:
    return "".join(s for s in _SENTENCE.findall(text) if not asks(s)).strip()


def _close_page(html: str, path: str) -> str:
    # 1. Links that ask and stay on the site: a menu item, a button, a row of buttons left empty.
    root, edits = structure.tree(html), []
    for a in root.walk():
        if a.tag != "a" or not asks(structure.text_of(html, a)) or re.match(r"(?:[a-z]+:|//)", a.attrs.get("href") or "", re.I):
            continue
        n = a
        while n.parent is not None and n.parent.tag in ("li", "p", "div", "span") and len(n.parent.children) == 1 \
                and structure.text_of(html, n.parent) == structure.text_of(html, a) \
                and not {"container", "hero__content", "section__head"} & set(n.parent.classes):
            n = n.parent
        edits.append((n.start, n.end, ""))
    html = _drop_empty_rows(structure.splice(html, edits))
    # 2. Sentences that ask, in running text. A paragraph with links or markup inside goes only when all of it asks.
    root, edits = structure.tree(html), []
    for n in root.walk():
        if n.tag not in ("p", "li", "dd", "figcaption") or any(c.tag not in ("br", "span", "strong", "em", "b", "i") for c in n.children):
            continue
        text = structure.text_of(html, n)
        if not asks(text):
            continue
        left = _plain_sentences(text)
        edits.append((n.start, n.end, "") if not left else (n.inner, n.close, left))
    html = structure.splice(html, edits)
    # 3. A section whose heading asks, or that lost everything under its heading.
    root = structure.tree(html)
    sections = [s for s in structure.top_sections(root) if "hero" not in s.classes]
    edits = []
    for s in sections:
        head = s.find("h2", "h3")
        words = structure.text_of(html, s)
        title = structure.text_of(html, head) if head is not None else ""
        solid = any(c.tag in ("ul", "ol", "dl", "table", "img", "picture", "video", "details", "form") for c in s.walk())
        if not solid and (asks(title) or (words == title and "big-words" not in html[s.start:s.end])):
            edits.append((s.start, s.end, ""))
    if len(edits) < len(sections):
        html = structure.splice(html, edits)
    # 4. The page's own description, which share cards repeat.
    def meta(m: re.Match) -> str:
        left = _plain_sentences(m.group(2))
        return m.group(1) + (left or m.group(2)) + m.group(3)

    return re.sub(r"""(<meta\s+name=["']description["']\s+content=")([^"]*)(")""", meta, html, flags=re.I)


def _drop_empty_rows(html: str) -> str:
    root = structure.tree(html)
    return structure.splice(html, [
        (n.start, n.end, "") for n in root.walk()
        if n.tag in ("div", "p", "ul") and not n.children and not structure.text_of(html, n)
        and ({"actions", "button-row"} & set(n.classes))])


def close(files: list[SiteFile], said: str) -> list[SiteFile]:
    """The files with nothing on them that needs a contact. A site that turns out to have one is left alone."""
    pages = [f for f in files if f.encoding == "utf8" and extension(f.path) == "html"]
    if any(details._REACHABLE.search(f.content) for f in pages):
        return files
    out = {f.path: _close_page(f.content, f.path) for f in pages}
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
