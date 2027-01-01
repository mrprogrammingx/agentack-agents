"""The model's part of a food site: one content object, checked here. It writes no HTML, no CSS, no path and no link."""

import html as html_lib
import logging
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent import hours as opening_hours
from agent import quality, structure
from agent.agents.builder import person_part, today_line
from agent.food.content import Contact, FoodContent, Group, Hours, Item
from agent.schemas import Issue, MasterPlan, SiteFile

log = logging.getLogger(__name__)
PROMPT = (Path(__file__).parent / "prompt.md").read_text(encoding="utf-8")


class _Strict(BaseModel):
    """Every field is required and no other is allowed. Lengths are checked below rather than in the JSON Schema, so that
    a provider's own structured output can take the schema."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="after")
    def _plain_text(self):
        for name, value in self:
            for text in value if isinstance(value, list) else [value]:
                if isinstance(text, str) and re.search(r"</?[a-zA-Z][^>]*>|[{}]|\bjavascript:", text):
                    raise ValueError(f"{name}: plain text only, no markup")
        for name, most in getattr(self, "_MOST", {}).items():
            value = getattr(self, name)
            if isinstance(value, list):
                if len(value) > most:
                    raise ValueError(f"{name}: at most {most} entries")
            elif len(value) > most:
                raise ValueError(f"{name}: at most {most} characters")
        return self


class DraftItem(_Strict):
    _MOST = {"name": 90, "price": 30, "text": 160, "photo": 60}
    name: str
    price: str
    text: str
    photo: str = Field(description="English search words for exactly this item")


class DraftGroup(_Strict):
    _MOST = {"title": 60, "items": 40}
    title: str
    items: list[DraftItem]


class DraftHours(_Strict):
    _MOST = {"days": 60, "times": 60}
    days: str
    times: str


class DraftContact(_Strict):
    _MOST = {"value": 120}
    kind: Literal["phone", "whatsapp", "email", "instagram", "telegram", "website"]
    value: str


class FoodDraft(_Strict):
    _MOST = {"cannot_words": 200, "kind": 60, "headline": 90, "headline_food": 60, "headline_photo": 60, "intro": 240, "items_title": 60,
             "groups": 12, "about_title": 80, "about": 4, "features": 8, "moment": 80, "moment_photo": 60, "place_photo": 60,
             "address": 160, "map_url": 500, "hours": 7, "contacts": 6, "summary": 500}
    cannot: Literal["", "booking_form", "message_form", "calendar", "online_shop", "page_layout"]
    cannot_words: str = Field(description="The owner's own words asking for it, copied letter for letter; empty with an empty `cannot`")
    kind: str
    look: Literal["morning", "garden", "evening"]
    colour: str
    headline: str
    headline_food: str
    headline_photo: str
    intro: str
    items_title: str
    groups: list[DraftGroup]
    about_title: str
    about: list[str]
    features: list[str]
    moment: str
    moment_photo: str
    place_photo: str
    address: str
    map_url: str
    hours: list[DraftHours]
    contacts: list[DraftContact]
    summary: str

    @model_validator(mode="after")
    def _shapes(self):
        if self.colour and not re.fullmatch(r"#[0-9a-fA-F]{6}", self.colour):
            raise ValueError("colour: #rrggbb or empty")
        if not self.headline:
            raise ValueError("headline: required")
        if any(len(x) > 400 for x in self.about) or any(len(x) > 60 for x in self.features):
            raise ValueError("about: sentences of at most 400 characters; features: at most 60")
        return self


def ask(llm, model: str, plan: MasterPlan, request: str, said: str, issues: list[Issue] | None = None,
        previous: FoodDraft | None = None) -> FoodDraft:
    """The content from the model. An answer that doesn't fit the schema is asked for once more by the client
    (agent/llm.structured_chat); a second one raises LLMError("llm_invalid_output")."""
    parts = [f"## The owner's request\n{request}"]
    if said.strip() != request.strip():
        parts.append(f"## The request and every answer\n{said}")
    facts = "\n".join(f"- {f.kind}: {f.label} {f.value}".rstrip() for f in plan.owner_facts)
    parts.append(f"## The plan\nName: {plan.site_name or '(none)'}\nOur own guess of what it is, never a source of facts: {plan.summary}\nMood: {plan.tone}\nSite language: {plan.language}"
                 + (f"\nFacts that must all appear:\n{facts}" if facts else ""))
    parts.append(today_line())
    parts.append(person_part(plan))
    task = "Return the content."
    if previous is not None and issues:
        parts.append("## Your previous content\n" + previous.model_dump_json(indent=1))
        parts.append("## What is wrong with it\n" + "\n".join(f"- {i.detail}" for i in issues[:20]))
        task = "Correct these points, change nothing else and return the complete content."
    parts.append(f"## Task\n{task}")
    return FoodDraft.model_validate(llm.chat(model, PROMPT, [{"role": "user", "content": "\n\n".join(parts)}], FoodDraft))


# ---- only what the owner gave --------------------------------------------------------------------------------------

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_COLOUR = re.compile(
    r"#[0-9a-f]{6}\b|colou?r|\b(?:red|green|blue|pink|yellow|orange|purple|violet|brown|gold(?:en)?|turquoise|teal|burgundy|olive|terracotta|lilac|navy|mint|coral)\b|"
    r"farb|rot\b|grün|blau|цвет|красн|зел[её]н|син(?:ий|ем|яя)|роз|ж[её]лт|գույն|կարմիր|կանաչ|կապույտ|վարդագույն|դեղին|رنگ|قرمز|سبز|آبی|صورتی|لون|أحمر|أخضر|أزرق|rojo|verde|azul|couleur|rouge|vert|bleu|cor\b|renk", re.I)


def _numbers(text: str) -> list[str]:
    """Each number as its bare digits: "70,000", "۷۰٬۰۰۰" and "70000" are one; "3.50" and "3,5" are too."""
    out = []
    for n in re.findall(r"\d+(?:[.,٬٫\s\u00a0]\d{3})+(?!\d)|\d+(?:[.,٫]\d{1,2})?", (text or "").translate(_DIGITS)):
        part = re.fullmatch(r"(\d+)[.,٫](\d{1,2})", n)
        out.append(f"{int(part[1])}.{part[2].rstrip('0')}".rstrip(".") if part else str(int(re.sub(r"\D", "", n))))
    return out


def _words(text: str) -> set[str]:
    return {w[:4] for w in re.findall(r"[^\W\d_]{2,}", quality.plain(text or "").casefold())}


def _clock(text: str) -> set[int]:
    """The hours named in a text, on a 12-hour dial, so "7am to 6pm" and "7:00–18:00" agree."""
    return {int(m[1]) % 12 for m in re.finditer(r"(?<![\d.,:])(\d{1,2})(?:[:.٫]\d{2})?(?!\d)", (text or "").translate(_DIGITS)) if int(m[1]) <= 24}


def _minutes(text: str) -> set[str]:
    return {m for m in re.findall(r"\d[:.٫](\d{2})(?!\d)", (text or "").translate(_DIGITS)) if m != "00"}


_BY_PHONE = re.compile(r"phone|\bcall|whatsapp|telegram|instagram|e-?mail|телефон|звон|հեռախոս|զանգ|تلفن|تماس|هاتف|اتصل|tel[eé]f|telefon|\bllam|appel|\banruf|\blig(?:ar|ue)|\bara", re.I)


def really_asked(d: FoodDraft, said: str) -> bool:
    """Whether the owner asked for a thing the design can't hold: their own words must say it. "Order by phone" is a
    fact about the place, and the site tells it."""
    told = " ".join(d.cannot_words.casefold().split()).strip(" .\"'")
    return bool(d.cannot) and len(told) >= 4 and told in " ".join(said.casefold().split()) and not (d.cannot != "page_layout" and _BY_PHONE.search(told))


def grounded(d: FoodDraft, said: str, same_language: bool = True) -> FoodDraft:
    """The draft without a price, item, time, address or contact the owner never gave: code compares each with their
    words. `same_language`: the site is in the language they wrote in, so their names for things can be compared too."""
    numbers, words_ = set(_numbers(said)), _words(said)
    plain = quality.plain(said).casefold()
    digits = re.sub(r"\D", "", said.translate(_DIGITS))
    groups, dropped = [], 0
    for g in d.groups:
        items = []
        for i in g.items:
            if not i.name or same_language and not _words(i.name) & words_ and not set(_numbers(i.name)) & numbers:
                dropped += 1
                continue
            priced = i.price and _numbers(i.price) and set(_numbers(i.price)) <= numbers
            items.append(i.model_copy(update={"price": i.price if priced else ""}))
        if items:
            groups.append(g.model_copy(update={"items": items}))
    gave_hours = opening_hours.gave(said)
    times = [h for h in d.hours if gave_hours and h.days and h.times and _clock(h.times) <= _clock(said) and _minutes(h.times) <= _minutes(said)]

    def reached(c: DraftContact) -> bool:
        if c.kind in ("phone", "whatsapp"):
            number = re.sub(r"\D", "", c.value.translate(_DIGITS))
            return len(number) >= 5 and number[-7:] in digits
        handle = re.sub(r"^(?:https?://)?(?:www\.)?(?:instagram\.com|t\.me|telegram\.me)?/?@?", "", c.value.casefold()).strip("/ ")
        return len(handle) >= 2 and handle in plain

    where = d.address
    if where and (not set(_numbers(where)) <= numbers or not same_language and not _numbers(where) or same_language and len(_words(where) & words_) < .6 * len(_words(where))):
        where = ""
    if dropped or len(times) < len(d.hours) or where != d.address:
        log.info("food.not_given items=%d hours=%d address=%s", dropped, len(d.hours) - len(times), where != d.address)
    food = d.headline_food
    named = bool(food) and food.casefold() in d.headline.casefold() and bool(d.headline_photo)
    return d.model_copy(update={
        "groups": groups, "hours": times, "address": where, "contacts": [c for c in d.contacts if reached(c)],
        "map_url": d.map_url if d.map_url and d.map_url in said else "", "colour": d.colour if _COLOUR.search(said) else "",
        "cannot": d.cannot if really_asked(d, said) else "",
        "headline_food": food if named else "", "headline_photo": d.headline_photo if named else ""})


_TEXTS = ("headline", "kind", "intro", "items_title", "about_title", "moment")


def _repeats(text: str, said: list[str]) -> bool:
    """Whether a sentence only says again, in nearly the same words, what the visitor has just read."""
    new, read = _words(text), set().union(*map(_words, said))
    return bool(new) and len(new & read) >= .7 * len(new) and set(_numbers(text)) <= set(_numbers(" ".join(said)))


_JOINING = (r"(?:(?:at|in|by|from|with|of|to|the|our|and|and the|в|у|из|от|с|и|на|հետ|և|در|از|با|و|في|من|مع|en|de|del|chez|bei|im|da|em|no|na|a|à)\s+)*")
_LITTLE = frozenset(("a an the and or of in on at to for with from by our your you we us is are it its this that и в на с у по для из от և ու է ենք մեր ձեր "
                     "و در به از با را ما شما یک یه في من على مع մի bir ve ein eine el la los las un una de del en y le les des du et der die das und im am il lo di da e o os as em no na").split())


def _content_words(text: str) -> list[str]:
    return [w for w in re.findall(r"[^\W\d_]{2,}|\d+", quality.plain(text or "").casefold()) if w not in _LITTLE]


def _same(a: str, b: str) -> bool:
    """One word in two forms ("coffee", "coffees"; "bake", "bakery"), never two words that only start alike ("bread", "breakfast")."""
    a, b = re.sub(r"^ال(?=\w{3})", "", a), re.sub(r"^ال(?=\w{3})", "", b)
    short, long_ = sorted((a, b), key=len)
    return a == b or len(short) >= 4 and len(long_) - len(short) <= 2 and long_.startswith(short)


def _adds_nothing(text: str, *others: str) -> bool:
    """Every word that says something in `text` stands in the others already."""
    read = [w for o in others for w in _content_words(o)]
    return all(any(_same(w, r) for r in read) for w in _content_words(text))


def _without_name(headline: str, name: str) -> str:
    """"Coffee in Dubai at Creek Coffee" -> "Coffee in Dubai": the header shows the name already."""
    if not name.strip():
        return headline
    out = re.sub(rf"(?:\s*[—–|:,·-])?\s*(?<!\w){_JOINING}{re.escape(name.strip())}(?:['’]s)?(?!\w)\s*[—–|:,·-]?\s*", " ", headline, flags=re.I)
    return " ".join(out.split()).strip(" ,;:–—-|·") if out != headline else headline


def _said_once(headline: str) -> str:
    """The headline up to the part where it comes back to a word it has used ("Bread, warm bread from the oven" -> "Bread",
    "Coffee in Dubai at the coffee bar" -> "Coffee in Dubai")."""
    seen: list[str] = []
    cut, small = 0, False  # where the part the word stands in began: after a comma or a dash, or before "at", "in", "from"
    for m in re.finditer(r"[,;:–—|]|\w+", headline):
        w = quality.plain(m[0]).casefold()
        if not w[0].isalnum() or w in _LITTLE:
            if seen and not small:
                cut = m.start()
            small = True
            continue
        small = False
        if any(_same(w, s) for s in seen):
            return (headline[:cut] if cut else headline[:m.start()]).strip(" ,;:–—-|")
        seen.append(w)
    return headline


def opening(d: FoodDraft, name: str, quoted: bool = False) -> FoodDraft:
    """The first screen says each thing once: the headline repeats neither a word of its own nor the name that stands in the
    header, and label, headline and intro each add something. `quoted`: the owner's own headline stays word for word.
    (Live: "Small café" / "Coffee in Dubai at Creek Coffee" / "A small café in Dubai.")"""
    head = d.headline
    if not quoted and head:
        head = _said_once(_without_name(head, name))
        head = head if _content_words(head) else ""
        head = head[:1].upper() + head[1:] if head != d.headline else head
    kind, intro = d.kind, d.intro
    short = intro and len(intro) <= 60 and len(_content_words(head)) < 2 and not quoted
    if short and _adds_nothing(head or kind, intro):  # too little left: the intro says it in full ("A small café in Dubai")
        head, intro, kind = intro.rstrip(" .։。"), "", "" if _adds_nothing(kind, intro) else kind
    if intro and _adds_nothing(intro, head, kind if head else ""):
        intro = ""
    if kind and head and _adds_nothing(kind, head, intro):
        kind = ""
    food = d.headline_food if d.headline_food and d.headline_food.casefold() in head.casefold() else ""
    if (head, kind, intro) != (d.headline, d.kind, d.intro):
        log.info("food.opening headline=%s label=%s intro=%s", head != d.headline, kind != d.kind, intro != d.intro)
    return d.model_copy(update={"headline": head, "kind": kind, "intro": intro, "headline_food": food, "headline_photo": d.headline_photo if food else ""})


def checked_words(d: FoodDraft, clean) -> FoodDraft:
    """The draft's sentences read by the same checks as any page (`clean(files) -> files`: agent/invented.py and the
    claims in agent/wording.py), before anything is drawn: one that goes leaves no empty place. A headline that goes is
    left empty, and the page opens with the place's name."""
    rows: list[tuple[str, str]] = [(name, getattr(d, name)) for name in _TEXTS]
    rows += [(f"about-{n}", x) for n, x in enumerate(d.about)] + [(f"feature-{n}", x) for n, x in enumerate(d.features)]
    rows += [(f"item-{g}-{n}", i.text) for g, group in enumerate(d.groups) for n, i in enumerate(group.items)]
    rows = [(k, v) for k, v in rows if v]
    body = "\n".join(f'<section><p id="t-{k}">{html_lib.escape(v)}</p></section>' for k, v in rows)
    page = next(f.content for f in clean([SiteFile(path="index.html", content=f"<html><body><main>{body}</main></body></html>")]) if f.path == "index.html")
    left = {n.attrs["id"][2:]: " ".join(html_lib.unescape(structure.text_of(page, n)).split())
            for n in structure.tree(page).walk() if (n.attrs.get("id") or "").startswith("t-")}
    gone = sum(left.get(k, "") != " ".join(v.split()) for k, v in rows)
    if gone:
        log.info("food.reworded texts=%d", gone)
    headline = left.get("headline", "")
    keeps = d.headline_food and d.headline_food.casefold() in headline.casefold()
    groups = [g.model_copy(update={"items": [i.model_copy(update={"text": left.get(f"item-{a}-{b}", "")}) for b, i in enumerate(g.items)]})
              for a, g in enumerate(d.groups)]
    said = [left.get("intro", "")]
    about = [x for n in range(len(d.about)) if (x := left.get(f"about-{n}", "")) and not _repeats(x, said)]
    return d.model_copy(update={
        **{name: left.get(name, "") for name in _TEXTS}, "groups": groups,
        "about": about,
        "features": [x for n in range(len(d.features)) if (x := left.get(f"feature-{n}", ""))],
        "headline_food": d.headline_food if keeps else "", "headline_photo": d.headline_photo if keeps else ""})


def content(d: FoodDraft, name: str, language: str, look: str, shape: str) -> FoodContent:
    """The typed object the pages are drawn from, without pictures yet."""
    return FoodContent(
        name=name[:90], language=language, look=look, shape=shape, colour=d.colour, kind=d.kind, headline=d.headline, intro=d.intro,
        items_title=d.items_title,
        groups=[Group(title=g.title, items=[Item(name=i.name, price=i.price, text=i.text) for i in g.items]) for g in d.groups],
        about_title=d.about_title, about=d.about, features=d.features, address=d.address, map_url=d.map_url,
        hours=[Hours(days=h.days, times=h.times) for h in d.hours], contacts=[Contact(kind=c.kind, value=c.value) for c in d.contacts],
        moment=d.moment)
