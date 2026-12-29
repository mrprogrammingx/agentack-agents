"""A change to a live site never harms it: what the change took away that the person didn't ask to lose, and which serious
faults it brought. With either, the pipeline publishes nothing, the live site stays, and the person is told why in plain
words (docs/API.md, `refused`); no AI credits are charged. Matters of taste never count here.

What may go: what the person's message says goes or changes, and what the Planner read there (MasterPlan.asked_to_go, part
of its one answer, in whatever language they write)."""

import re

from agent import examples, facts, orders, quality, structure
from agent.checks import extension
from agent.schemas import Issue, MasterPlan, OwnerFact, SiteFile

_GO = re.compile(r"\b(?:remov\w*|delet\w*|drop|take (?:\w+ ){0,4}(?:out|off|down|away)|get rid|without|no longer|not any ?more|replac\w*|instead|swap\w*|"
                 r"merg\w*|combin\w*|renam\w*|hide|cut|lose|stop(?:ped)?|don['’]t (?:have|sell|offer|do|need|want)|no more)\b", re.I)
_CHANGE = re.compile(_GO.pattern + r"|\b(?:chang\w*|updat\w*|edit\w*|correct\w*|fix\w*|mov\w*|rais\w*|lower\w*|increas\w*|reduc\w*|rewrit\w*|now|new (?:price|hour|time|date|phone|number|email)\w*)\b|\d", re.I)
_ADD = re.compile(r"\b(?:add(?:ing)?|also (?:show|mention|include)|include|insert|one more|another)\b", re.I)
_ALL = re.compile(r"\bstart (?:over|again|from scratch)\b|\bfrom scratch\b|\b(?:completely|entirely|totally|whole|brand)[- ]new (?:web ?)?(?:site|page)\b|"
                  r"\b(?:remove|delete|replace|redo|change) (?:everything|(?:the )?(?:whole|entire) (?:web ?)?(?:site|page))\b", re.I)
_ONE_PAGE = re.compile(r"\b(?:one|single)[- ]page\b|\b(?:all|everything) on (?:one|a single) page\b", re.I)
_SHORTER = re.compile(r"\b(?:shorter|shorten|simpler|simplif\w*|fewer|less text|too long|too much)\b", re.I)
_WORDING = re.compile(r"\b(?:re-?writ\w*|re-?word\w*|translat\w*|tone|wording|words?|texts?|copy|headings?|titles?)\b", re.I)
_KIND = {
    "price": re.compile(r"\b(?:pric\w*|costs?|cheaper|discount\w*|menu|price ?list)\b|%", re.I),
    "hours": re.compile(r"\b(?:hours?|open\w*|clos\w*|times?|(?:mon|tues|wednes|thurs|fri|satur|sun)days?|weekends?)\b", re.I),
    "date": re.compile(r"\b(?:dates?|days?|times?|postpon\w*|cancel\w*)\b", re.I),
    "contact": re.compile(r"\b(?:phone|number|e-?mail|contacts?|whatsapp|telegram|viber|call)\b", re.I),
}
_LANG = re.compile(r"<html[^>]*\blang=[\"']?([a-z]{2})", re.I)


def _pages(files: list[SiteFile]) -> list[SiteFile]:
    return [f for f in files if f.encoding == "utf8" and extension(f.path) == "html"]


def _stems(text: str) -> set[str]:
    return set(facts._stems(re.sub(r"[-_/.]", " ", text)))


def _meet(one: set[str], other: set[str]) -> set[str]:
    return {a for a in one if any(a.startswith(b) or b.startswith(a) for b in other)}


class Asked:
    """What the person's message lets go."""

    def __init__(self, request: str, plan: MasterPlan):
        self.request = request
        self.listed = [t for t in plan.asked_to_go if t.strip()]
        self.everything = bool(_ALL.search(request)) or any(t.strip() == "*" for t in self.listed)
        letters = [c for c in request if c.isalpha()]
        foreign = sum(c > "\u024f" for c in letters) * 2 > len(letters)
        self.goes, self.changes, adding = [], [], False
        for clause in re.split(r"[.;:!?\n]+(?:\s|$)|,\s|\band\b|\bthen\b|\bbut\b", request):
            go, change = bool(_GO.search(clause)), bool(_CHANGE.search(clause))
            if _ADD.search(clause) and not go:
                adding = True
            elif change and not clause.strip().isdigit() and re.search(r"[a-z]", clause, re.I) and _CHANGE.search(re.sub(r"\d", "", clause)):
                adding = False
            if adding:
                continue
            if change or foreign or self.changes:  # "remove the team section and the gallery": the second half too
                self.changes.append(clause)
            if go or foreign or self.goes and not change:
                self.goes.append(clause)

    def _list(self, words: set[str]) -> bool:
        for entry in map(_stems, self.listed):
            both = _meet(entry, words)
            if both and len(both) * 2 >= min(len(entry), len(words)):
                return True
        return False

    def part(self, name: str) -> bool:
        """A page or section with these words in its heading, id or file name may go."""
        words = _stems(name)
        return self.everything or self._list(words) or any(_meet(words, _stems(c)) for c in self.goes)

    def fact(self, f: OwnerFact) -> bool:
        words, kind = _stems(f"{f.label} {f.said}"), _KIND.get(f.kind)
        numbers = set(re.findall(r"\d+", f.value))
        return self.everything or self._list(words) or any(
            kind and kind.search(t) for t in self.listed) or any(
            _meet(words, _stems(c)) or kind and kind.search(c) or f.kind == "contact" and numbers & set(re.findall(r"\d+", c))
            for c in self.changes)


# ---- facts --------------------------------------------------------------------------------------------------------

def _here(f: OwnerFact, files: list[SiteFile], translated: bool = False) -> bool:
    for p in _pages(files):
        text = facts.page_words(p.content, footer=True)
        if facts._shown(f, text, p.content):
            return True
        if translated and f.kind == "price" and facts._amounts(f.value) <= facts._amounts(text):
            return True
        if translated and f.kind == "hours":
            from agent.wording import _hours
            if (hours := _hours(f.value or f.said)) and hours <= _hours(text):
                return True
    return False


def owner_facts(history: str, live: list[SiteFile], asked: Asked) -> list[OwnerFact]:
    """What the person told us in this chat, the live site shows, and this change doesn't touch."""
    found = facts._own(history)
    for clause in re.split(r"[.;!?\n]+(?:\s|$)|,\s|\s+and\s+", history):
        clause = re.sub(r"^\W*(?:(?:please|also|add|and|show|mention|say|that|we have|there (?:is|are)) )*", "", clause.strip(), flags=re.I)
        if 1 < len(clause.split()) <= 9 and not re.search(r"\d", clause) and len(_stems(clause)) > 1 and not orders.is_instruction(clause) and not orders.is_topic(clause):
            found.append(OwnerFact(kind="feature", said=clause, label=clause))
    left = _without(live, asked)
    return [f for f in found if not asked.fact(f) and _here(f, left)]


def _lost_fact(f: OwnerFact, files: list[SiteFile], translated: bool) -> bool:
    if _here(f, files, translated):
        return False
    if f.kind != "feature":
        return True
    if translated:
        return False  # said in another language now: code can't tell
    words = _stems(f.said)  # said a little differently is not lost
    return not any(len(_meet(words, _stems(facts.page_words(p.content, footer=True)))) * 3 >= len(words) * 2 for p in _pages(files))


# ---- pages and sections --------------------------------------------------------------------------------------------

class _Part:
    def __init__(self, path: str, html: str, n):
        self.path, self.node = path, n
        head = n.find("h1", "h2", "h3")
        self.title = " ".join(structure.text_of(html, head).split()) if head is not None else ""
        self.id = n.attrs.get("id", "")
        self.hero = "hero" in n.classes
        self.text = " ".join(structure.text_of(html, n).split())
        self.words = _stems(self.text)
        self.pictures = {i.attrs.get("src", "").rsplit("/", 1)[-1] for i in n.walk() if i.tag == "img"} - {""}
        self.name = self.title or self.id or " ".join(self.text.split()[:6])

    def like(self, other: "_Part") -> int:
        """How surely `other` is this same section in the new version; 0: it isn't."""
        here = self.path == other.path
        if self.id and self.id == other.id or self.title and self.title.casefold() == other.title.casefold():
            return 4 if here else 2
        if here and (self.hero and other.hero or self.pictures & other.pictures):
            return 3
        if len(self.words) > 2 and len(_meet(self.words, other.words)) * 2 >= len(self.words):
            return 3 if here else 1
        return 0


def _parts(files: list[SiteFile]) -> list[_Part]:
    return [p for f in _pages(files) for ours in [examples.sample_sections(f.content)] for n in structure.top_sections(structure.tree(f.content))
            if n.start not in ours and ((p := _Part(f.path, f.content, n)).words or p.pictures)]


def _title(f: SiteFile) -> str:
    root = structure.tree(f.content)
    head = root.find("h1") or root.find("title")
    return " ".join(structure.text_of(f.content, head).split()) if head is not None else f.path


def _page_asked(f: SiteFile, asked: Asked) -> bool:
    return asked.part(f"{f.path.rsplit('.', 1)[0]} {_title(f)}")


def _without(live: list[SiteFile], asked: Asked) -> list[SiteFile]:
    """The live pages without the pages and sections the person asks to be gone: their facts may go with them."""
    out = []
    for f in _pages(live):
        if f.path != "index.html" and _page_asked(f, asked):
            continue
        gone = [p.node for p in _parts([f]) if not p.hero and asked.part(f"{p.title} {p.id}")]
        out.append(f.model_copy(update={"content": structure.splice(f.content, [(n.start, n.end, "") for n in gone])}) if gone else f)
    return out


def _lost_parts(live: list[SiteFile], new: list[SiteFile], asked: Asked, translated: bool) -> list[_Part]:
    if asked.everything or _SHORTER.search(asked.request):
        return []
    old, now = _parts(live), _parts(new)
    kept = {f.path for f in _pages(new)}
    # Each old section needs one of its own in the new version, the surest pairs first: the same words said on another
    # page, or in another section that was there already, don't stand in for it.
    pairs = sorted(((p.like(q), -abs(i - j), i, j) for i, p in enumerate(old) for j, q in enumerate(now) if p.like(q)), reverse=True)
    mate: dict[int, int] = {}
    for _, _, i, j in pairs:
        if i not in mate and j not in mate.values():
            mate[i] = j

    def merged(p: _Part) -> bool:
        """Its words moved into a section that has another one's too."""
        for i, j in mate.items():
            own = p.words - _meet(p.words, old[i].words)
            if own and len(_meet(own, now[j].words)) * 5 >= len(own) * 4:
                return True
        return False

    gone = [p for i, p in enumerate(old) if i not in mate and not merged(p)]
    fresh = [q for j, q in enumerate(now) if j not in mate.values()]
    out = []
    for p in gone:
        if p.path not in kept or asked.part(f"{p.title} {p.id}"):
            continue  # a page that is gone is told as a page
        # The same section in other words: anything goes when words were what they asked to change.
        twin = next((q for q in fresh if q.path == p.path and (
            translated or _WORDING.search(asked.request) or len(_meet(p.words, q.words)) * 4 >= max(len(p.words), 1))), None)
        if twin is not None:
            fresh.remove(twin)
        else:
            out.append(p)
    return out


def lost(live: list[SiteFile], new: list[SiteFile], asked: Asked, given: list[OwnerFact]) -> list[tuple[str, str]]:
    """What the live site has, `new` hasn't, and the person didn't ask to lose: ("page" | "section" | "fact", its name)."""
    if asked.everything:
        return []
    def lang(files: list[SiteFile]) -> str:
        page = next((f for f in _pages(files) if f.path == "index.html"), None)
        return (m[1].lower() if page and (m := _LANG.search(page.content)) else "")

    translated = lang(live) != lang(new)
    there = {f.path for f in _pages(new)}
    out = [("page", _title(f)) for f in _pages(live) if f.path not in there and not _page_asked(f, asked) and not _ONE_PAGE.search(asked.request)]
    out += [("section", p.name) for p in _lost_parts(live, new, asked, translated)]
    out += [("fact", f.said) for f in given if _lost_fact(f, new, translated)]
    return list(dict.fromkeys(out))


# ---- faults ---------------------------------------------------------------------------------------------------------

def serious(issues: list[Issue]) -> list[Issue]:
    """What makes a page not work or not readable; a leftover note or a matter of taste is not."""
    return [i for i in issues if i.category == quality.BROKEN and " is in the hero (the first screen) but " not in i.detail
            or i.category == "check" and not i.detail.startswith("contains placeholder text")]


def new_faults(issues: list[Issue], live: list[Issue]) -> list[Issue]:
    """The serious ones the live pages don't have already."""
    def key(i: Issue) -> tuple[str, str]:
        return i.path, re.sub(r"\d+", "#", i.detail)

    had = {key(i) for i in live}
    return [i for i in serious(issues) if key(i) not in had]


# ---- what the person is told -----------------------------------------------------------------------------------------

_SAY = {
    "en": ("Your live site was not changed.", "This change would have removed {}, which you didn't ask for.",
           "The new version had a serious fault that your live site doesn't have: {}.",
           "You were not charged AI credits. Please try again, or say it differently.",
           {"page": "the page “{}”", "section": "the section “{}”", "fact": "“{}”"},
           ("a page stopped part-way", "a link or picture didn't work", "part of a page didn't show properly")),
    "hy": ("Ձեր կայքը չի փոխվել։", "Այս փոփոխությունը կհեռացներ {}, ինչը դուք չէիք խնդրել։",
           "Նոր տարբերակն ուներ լուրջ խնդիր, որը ձեր կայքը չունի՝ {}։",
           "AI կրեդիտներ չեն գանձվել։ Փորձեք կրկին կամ ձևակերպեք այլ կերպ։",
           {"page": "«{}» էջը", "section": "«{}» բաժինը", "fact": "«{}»"},
           ("էջը կիսատ էր", "հղումը կամ նկարը չէր աշխատում", "էջի մի մասը ճիշտ չէր երևում")),
    "ar": ("لم يتغيّر موقعك.", "كان هذا التغيير سيحذف {}، وأنت لم تطلب ذلك.",
           "في النسخة الجديدة خلل كبير لا يوجد في موقعك الحالي: {}.",
           "لم تُخصم منك أرصدة الذكاء الاصطناعي. حاول مرة أخرى أو اكتب طلبك بطريقة أخرى.",
           {"page": "صفحة «{}»", "section": "قسم «{}»", "fact": "«{}»"},
           ("صفحة غير مكتملة", "رابط أو صورة لا تعمل", "جزء من الصفحة لا يظهر كما يجب")),
    "fa": ("سایت شما تغییری نکرد.", "این تغییر {} را حذف می‌کرد، در حالی که شما نخواسته بودید.",
           "نسخهٔ جدید ایرادی جدی داشت که سایت فعلی شما ندارد: {}.",
           "اعتبار هوش مصنوعی از شما کم نشد. دوباره امتحان کنید یا درخواست را طور دیگری بنویسید.",
           {"page": "صفحهٔ «{}»", "section": "بخش «{}»", "fact": "«{}»"},
           ("یک صفحه ناقص بود", "یک پیوند یا عکس کار نمی‌کرد", "بخشی از صفحه درست دیده نمی‌شد")),
    "ru": ("Ваш сайт не изменён.", "Это изменение убрало бы {}, а вы об этом не просили.",
           "В новой версии была серьёзная ошибка, которой нет на вашем сайте: {}.",
           "AI-кредиты не списаны. Попробуйте ещё раз или напишите иначе.",
           {"page": "страницу «{}»", "section": "раздел «{}»", "fact": "«{}»"},
           ("страница оборвана", "не работала ссылка или картинка", "часть страницы отображалась неправильно")),
}


# For ("back", text): what the owner had deleted by hand (agent/owner_edits.py).
_BROUGHT_BACK = {
    "en": "This change would have brought back {}, which you had deleted.",
    "hy": "Այս փոփոխությունը կվերադարձներ {}, ինչը դուք ջնջել էիք։",
    "ar": "كان هذا التغيير سيعيد {}، وقد حذفته أنت.",
    "fa": "این تغییر {} را برمی‌گرداند، در حالی که شما آن را حذف کرده بودید.",
    "ru": "Это изменение вернуло бы {}, а вы это удалили.",
}


def reason(gone: list[tuple[str, str]], faults: list[Issue], language: str) -> str:
    """Why the live site was kept, in the person's language, at most 300 characters."""
    kept, taken, fault, free, names, kinds = _SAY.get(facts._code(language), _SAY["en"])
    if gone and gone[0][0] == "back":
        taken = _BROUGHT_BACK.get(facts._code(language), _BROUGHT_BACK["en"])
        gone = [("fact", text) for kind, text in gone if kind == "back"]
    else:
        gone = [g for g in gone if g[0] != "back"]
    if gone:
        room = 60 if len(gone) == 1 else 34
        said = [names[k].format(n if len(n) <= room else n[: room - 1].rstrip() + "…") for k, n in gone[:2]]
        middle = taken.format(", ".join(said) + (" …" if len(gone) > 2 else ""))
    else:
        first = faults[0]
        at = 0 if re.search(r"does not end with|cut off:|stops part|ends in the middle", first.detail) else 1 if first.category == "check" else 2
        middle = fault.format(kinds[at])
    return f"{kept} {middle} {free}"
