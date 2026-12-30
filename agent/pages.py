"""A new shop's pages: which ones it plans (plan_shop_pages) and which are too thin to publish.

The Planner is told the same rules (agents/prompts/planner.md), but code has the last word: Home, a catalogue page
(only with products or kinds of goods), About, How to order, Contact. Delivery or FAQ stay only when the Planner
planned them and the person's words hold facts for them.
A built page needs a heading, two sections with something to look at and, when the site has any contact link, a way
to order or contact; one that has less is removed with every link to it (drop_thin_pages). Only for new sites: a follow-up keeps the person's pages."""

import re

from agent import structure
from agent.checks import resolve
from agent.schemas import Issue, MasterPlan, PagePlan, SiteFile

MAX_PAGES = 8

_ONE_PAGE = re.compile(
    r"\b(?:one|single|1)[\s-]?page(?:r|d)?\b|\blanding[\s-]?page\b|تک[\s‌-]?صفحه|(?<!\w)(?:یک|۱) صفحه|صفحه[\s‌]?(?:ی )?فرود|"
    r"одностранич|лендинг|одна страница|մեկ էջ|լենդինգ|صفحة واحدة|صفحة هبوط|una sola p[aá]gina|p[aá]gina [uú]nica|"
    r"une seule page|page unique|einseitig|onepage|tek sayfa", re.IGNORECASE)
# A way to reach the shop in the person's words: a number, an @name, a chat link, an email or a street address.
_CONTACT = re.compile(
    r"(?<![\w$€£])\+?[\d۰-۹][\d۰-۹ ()\-]{6,}[\d۰-۹]|(?<![\w.])@\w{3,}|[\w.+-]+@[\w-]+\.\w+|\b(?:t\.me|wa\.me|instagram\.com)/|"
    r"\b(?:address|street|avenue)\b|(?<!\w)(?:آدرس|نشانی|خیابان)|адрес|улиц|հասցե|փողոց|عنوان|شارع", re.IGNORECASE)
_DELIVERY = re.compile(
    r"deliver|shipping|\bship\b|courier|\bpost(?:al|age)?\b|ارسال|(?<!\w)(?:پیک|پست)|достав|отправ|առաք|توصيل|شحن|"
    r"env[ií]o|livraison|liefer|versand|entrega|consegna|spedi|kargo|teslimat", re.IGNORECASE)
_FAQ = re.compile(
    r"\bfaqs?\b|frequently asked|questions? and answers?|\breturns?\b|\brefunds?\b|\bexchanges?\b|\bwarranty\b|"
    r"\bpay(?:ment)?s?\b|سوالات|پرسش|مرجوع|پرداخت|вопрос|возврат|оплат|հարց|վճար|أسئلة|الدفع|الإرجاع", re.IGNORECASE)

# kind -> (file name, the words in a planned page's path that make it this kind)
_KINDS = {
    "catalogue": ("products.html", r"product|catalog|collection|carry|goods|shop|store|range|menu"),
    "about": ("about.html", r"about"),
    "order": ("how-to-order.html", r"order|how"),
    "contact": ("contact.html", r"contact"),
    "delivery": ("delivery.html", r"deliver|shipping"),
    "faq": ("faq.html", r"faq|question"),
}
_TITLES = {  # about, order, contact, delivery, faq, products, what we carry
    "en": ("About", "How to order", "Contact", "Delivery", "FAQ", "Products", "What we carry"),
    "fa": ("درباره‌ی ما", "روش سفارش", "تماس", "ارسال", "سوالات متداول", "محصولات", "آنچه داریم"),
    "ar": ("من نحن", "طريقة الطلب", "اتصل بنا", "التوصيل", "أسئلة شائعة", "المنتجات", "ما نقدمه"),
    "ru": ("О нас", "Как заказать", "Контакты", "Доставка", "Вопросы и ответы", "Товары", "Что у нас есть"),
    "hy": ("Մեր մասին", "Ինչպես պատվիրել", "Կապ", "Առաքում", "Հարցեր", "Ապրանքներ", "Ինչ ունենք"),
}
_TITLE_AT = {"about": 0, "order": 1, "contact": 2, "delivery": 3, "faq": 4, "products": 5, "kinds": 6}
_BAND = "Order band: one line and the order buttons"
_SECTIONS = {
    "catalogue": ["Heading (h1) with one line and an order button",
                  "Photo tiles or product cards of only what the person named", _BAND],
    "about": ["Heading (h1) with a photo and an order button: only what the person said about the shop", _BAND],
    "order": ["Heading (h1) with one line and an order button", "The steps to order (ol.steps)", _BAND],
    "contact": ["Heading (h1) with the contact buttons the person's details allow",
                "Cards or a photo beside each way to order, with its button"],
}
# Without a contact detail there is no order button to plan.
_SECTIONS_NO_CONTACT = {
    "catalogue": ["Heading (h1) with a photo", "Photo tiles or product cards of only what the person named"],
    "about": ["Heading (h1) with a photo: only what the person said about the shop",
              "Cards or a photo grid of what the person said the shop sells"],
}


def one_page(said: str) -> bool:
    return bool(_ONE_PAGE.search(said))


def _kind(path: str) -> str:
    name = path.rsplit("/", 1)[-1].lower()
    # "how-to-order" before "shop": contact, about, delivery, faq and order win over the catalogue's words.
    for kind in ("contact", "about", "delivery", "faq", "order", "catalogue"):
        if re.search(_KINDS[kind][1], name):
            return kind
    return ""


def plan_shop_pages(plan: MasterPlan, said: str, catalogue: str) -> MasterPlan:
    """The plan with a new shop's pages. `said`: the request and every answer. `catalogue`: "products" when the person
    named products, "kinds" when only kinds of goods, "" when neither."""
    home = next((p for p in plan.pages if p.path == "index.html"), None) or PagePlan(
        path="index.html", title=plan.site_name or "Home", purpose="Home", sections=["Hero", _BAND])
    if one_page(said):
        return plan.model_copy(update={"pages": [home]})
    contact = bool(_CONTACT.search(said))
    wanted = [
        kind for kind, ok in (
            ("catalogue", bool(catalogue)), ("about", bool(catalogue) or contact), ("order", contact),
            ("contact", contact), ("delivery", bool(_DELIVERY.search(said))), ("faq", bool(_FAQ.search(said))),
        ) if ok
    ]
    planned: dict[str, PagePlan] = {}
    others = []
    words = set(structure._words(said))
    for page in plan.pages:
        if page.path == "index.html":
            continue
        kind = _kind(page.path)
        if kind:
            planned.setdefault(kind, page)
        elif set(structure._words(page.title)) & words:  # a page the person asked for by name
            others.append(page)
    titles = _TITLES.get((plan.language or "en").split("-")[0].lower())
    pages = [home]
    for kind in wanted:
        if kind in ("delivery", "faq") and kind not in planned:
            continue  # never added in code: a word like "pay" alone is no page's worth of facts
        which = catalogue if kind == "catalogue" else kind
        page = planned.get(kind)
        if page is None:
            title = (titles or _TITLES["en"])[_TITLE_AT[which]]
            page = PagePlan(path=_KINDS[kind][0], title=title, purpose=title, sections=(_SECTIONS if contact else _SECTIONS_NO_CONTACT)[kind])
        elif kind == "catalogue" and titles:
            page = page.model_copy(update={"title": titles[_TITLE_AT[which]]})
        pages.append(page)
    return plan.model_copy(update={"pages": (pages + others)[:MAX_PAGES]})


# ---- a new site that is no shop ------------------------------------------------------------------------------------

_ITEMS_FOR_A_PAGE, _FEATURES_FOR_A_PAGE = 4, 3
_FIND_US = {"en": "Find us", "fa": "آدرس ما", "ar": "موقعنا", "ru": "Как нас найти", "hy": "Ինչպես գտնել"}
_SELLER_SECTIONS = {
    "catalogue": ["Heading (h1) with one line", "Every item the person named, with its price if given (ul.menu), beside a photo"],
    "about": ["Heading (h1) with a photo", "Only what the person said about the business"],
    "contact": ["Heading (h1)", "Where and when: the address, hours and contact the person gave, as facts in a row (dl.fact-row)"],
}
_SELLER_NOTE = ("Several pages: each fact stands in full on its own page only. The home page leads to each page with a button and may name "
                "a few items, never the whole list, and has no section of hours or address: the first screen and footer are enough.")


def _one(plan: MasterPlan) -> MasterPlan:
    """Everything planned, on one page."""
    home = next((p for p in plan.pages if p.path == "index.html"), None)
    if home is None or len(plan.pages) < 2:
        return plan
    sections = list(dict.fromkeys([*home.sections, *(s for p in plan.pages if p is not home for s in p.sections if s != _BAND)]))
    return plan.model_copy(update={"pages": [home.model_copy(update={"sections": sections})]})


def plan_site_pages(plan: MasterPlan, said: str, guest: bool) -> MasterPlan:
    """A new site's pages, code having the last word. A guest's free try, and anyone who asks for it, gets one page.
    A signed-in business that sells items gets a page for each thing it has real content for: what it sells (four
    items or more), itself (three facts or more), where and when (two of address, hours, contact). With fewer items
    it gets one strong page. A shop's pages are plan_shop_pages'; other sites keep the Planner's."""
    if guest or one_page(said):
        return _one(plan)
    if not plan.sells_items:
        return plan
    kinds = [f.kind for f in plan.owner_facts]
    if plan.style == "shop":  # its own pages, unless there is nearly nothing to put on them
        few = sum(k in ("price", "service") for k in kinds) < _ITEMS_FOR_A_PAGE and kinds.count("feature") < _FEATURES_FOR_A_PAGE
        return _one(plan) if few and not {"address", "hours", "contact"} & set(kinds) and not _CONTACT.search(said) else plan
    if sum(k in ("price", "service") for k in kinds) < _ITEMS_FOR_A_PAGE:
        return _one(plan)
    wanted = ["catalogue"]
    if kinds.count("feature") >= _FEATURES_FOR_A_PAGE:
        wanted.append("about")
    if len({"address", "hours", "contact"} & set(kinds)) >= 2:
        wanted.append("contact")
    home = next((p for p in plan.pages if p.path == "index.html"), None) or PagePlan(
        path="index.html", title=plan.site_name or "Home", purpose="Home", sections=["Hero"])
    lang = (plan.language or "en").split("-")[0].lower()
    titles = _TITLES.get(lang, _TITLES["en"])
    names = {"catalogue": titles[_TITLE_AT["products"]], "about": titles[_TITLE_AT["about"]], "contact": _FIND_US.get(lang, _FIND_US["en"])}
    built = [PagePlan(path="find-us.html" if k == "contact" else _KINDS[k][0], title=names[k], purpose=names[k], sections=_SELLER_SECTIONS[k]) for k in wanted]
    words = set(structure._words(said))
    others = [p for p in plan.pages if p.path != "index.html" and not _kind(p.path) and set(structure._words(p.title)) & words]
    return plan.model_copy(update={"pages": [home, *built, *others][:MAX_PAGES], "content_notes": f"{plan.content_notes}\n{_SELLER_NOTE}".strip()})


_HOME_ITEMS = 4


def short_list(files: list[SiteFile]) -> list[SiteFile]:
    """The home page of a site with a products page names a few items; the whole list stands there once. Only when the
    products page holds every one of them. A heading that then says the same twice goes too."""
    html = _html(files)
    home, products = html.get("index.html"), html.get(_KINDS["catalogue"][0])
    if home is None or products is None:
        return files
    menu = next((n for n in structure.tree(home).walk() if n.tag == "ul" and "menu" in n.classes and len(n.children) > _HOME_ITEMS), None)
    if menu is None:
        return files
    full = products.casefold()
    names = [n for li in menu.children for n in li.walk() if "menu__name" in n.classes]
    if len(names) != len(menu.children) or any(structure.text_of(home, n).strip().casefold() not in full for n in names):
        return files
    edits = [(li.start, li.end, "") for li in menu.children[_HOME_ITEMS:]]
    seen = set()
    for n in structure.tree(home).walk():
        if n.tag == "h2":
            said = structure.text_of(home, n).strip().casefold()
            box = n.parent if n.parent is not None and "section__head" in n.parent.classes and len(n.parent.children) == 1 else n
            if said in seen:
                edits.append((box.start, box.end, ""))
            seen.add(said)
    home = structure.splice(home, sorted(edits))
    return [f.model_copy(update={"content": home}) if f.path == "index.html" else f for f in files]


def lean_home(files: list[SiteFile]) -> list[SiteFile]:
    """The home page of a site with several pages without what it says twice: a short line that only links where a
    button in the same section already goes, and, below the first screen, a section of bare hours and address that
    all stand on the Find us page."""
    html = _html(files)
    home = html.get("index.html")
    if home is None or len(html) < 2:
        return files
    main = structure.tree(home).find("main")
    if main is None:
        return files
    find_us = html.get("find-us.html")
    other = structure.tree(find_us).find("main") if find_us else None
    said = structure.text_of(find_us, other).casefold() if other is not None else ""
    edits = []
    for at, section in enumerate(structure.top_sections(main)):
        nodes = list(section.walk())
        values = [structure.text_of(home, dd).strip().casefold() for dl in nodes if "fact-row" in dl.classes for dd in dl.walk() if dd.tag == "dd"]
        bare = not any(n.tag in ("img", "ul", "ol", "a", "form") for n in nodes)
        if at and find_us and values and bare and all(v in said for v in values):
            edits.append((section.start, section.end, ""))
            continue
        buttons = {n.attrs.get("href") for n in nodes if n.tag == "a" and "button" in n.classes}
        for p in (n for n in nodes if n.tag == "p"):
            links = [n for n in p.walk() if n.tag == "a" and n is not p]
            if links and all("button" not in a.classes and a.attrs.get("href") in buttons for a in links) \
                    and len(structure.text_of(home, p)) <= 140:
                edits.append((p.start, p.end, ""))
    if not edits:
        return files
    home = structure.splice(home, sorted(edits))
    return [f.model_copy(update={"content": home}) if f.path == "index.html" else f for f in files]


def no_repeat_visit(files: list[SiteFile]) -> list[SiteFile]:
    """A later block of bare hours and address that the first screen shows already goes, with the links to it."""
    out = []
    for f in files:
        if f.path == "index.html" and f.encoding == "utf8":
            main = structure.tree(f.content).find("main")
            sections = structure.top_sections(main) if main is not None else []
            for s in sections[1:]:
                nodes = list(s.walk())
                values = [structure.text_of(f.content, n).strip().casefold() for n in nodes if n.tag == "dd"]
                if not values or any(n.tag in ("img", "form") or n.tag == "ul" and "menu" in n.classes for n in nodes):
                    continue
                hero = structure.text_of(f.content, sections[0]).casefold()
                if all(v in hero for v in values):
                    html = structure.splice(f.content, [(s.start, s.end, "")])
                    if anchor := s.attrs.get("id"):
                        root = structure.tree(html)
                        gone = [n.parent if n.parent is not None and n.parent.tag == "li" else n for n in root.walk()
                                if n.tag == "a" and n.attrs.get("href") in (f"#{anchor}", f"index.html#{anchor}")]
                        html = structure.splice(html, sorted((n.start, n.end, "") for n in gone))
                    f = f.model_copy(update={"content": html})
                    break
        out.append(f)
    return out


_ROUTINE = r"(?:each|every) (?:single )?morning"


def no_untold_times(files: list[SiteFile], said: str) -> list[SiteFile]:
    """"Each morning" is a promise when the owner never spoke of mornings: the words go, the sentence stays."""
    if re.search(r"morning|daily|every day", said, re.I):
        return files

    def clean(html: str) -> str:
        html = re.sub(rf"\b(?=E){_ROUTINE.replace('(?:each|every)', '(?:Each|Every)')},? +(\w)", lambda m: m[1].upper(), html)  # opening a sentence
        return re.sub(rf" +{_ROUTINE}\b", "", html)

    return [f.model_copy(update={"content": clean(f.content)}) if f.encoding == "utf8" and f.path.endswith(".html") else f for f in files]


def no_stub_sections(files: list[SiteFile]) -> list[SiteFile]:
    """A section of nothing but a heading and one line says too little to stand alone: it goes. One with a number in
    it may hold a fact and stays. A link to a section that goes leads to the one after it."""
    out, moved = [], {}
    for f in files:
        if f.encoding == "utf8" and f.path.endswith(".html"):
            main = structure.tree(f.content).find("main")
            sections = structure.top_sections(main) if main is not None else []
            edits = []
            for s, after in zip(sections[1:], sections[2:] + [None]):
                nodes = list(s.walk())
                if {"hero", "section--statement", "photo-words"} & set(s.classes) or any(n.tag in ("img", "a", "ul", "ol", "dl", "form", "h1", "button", "table") for n in nodes):
                    continue
                if sum(n.tag == "h2" for n in nodes) != 1 or sum(n.tag == "p" for n in nodes) > 1 or re.search(r"\d", re.sub(r"<[^>]*>", " ", f.content[s.inner:s.close])):
                    continue
                if ident := s.attrs.get("id"):
                    if after is None:
                        continue
                    if other := after.attrs.get("id"):
                        moved[ident] = other
                    else:
                        edits.append((after.start, after.start + len("<section"), f'<section id="{ident}"'))
                edits.append((s.start, s.end, ""))
            if edits:
                f = f.model_copy(update={"content": structure.splice(f.content, sorted(edits))})
        out.append(f)
    for old, new in moved.items():
        out = [f.model_copy(update={"content": re.sub(rf'(href="[^"#]*)#{re.escape(old)}"', rf'\g<1>#{new}"', f.content)})
               if f.encoding == "utf8" and f.path.endswith(".html") else f for f in out]
    return out


def only_planned(files: list[SiteFile], plan: MasterPlan) -> list[SiteFile]:
    """A one-page plan publishes one page, whatever else was written, with no link left to it."""
    if len(plan.pages) != 1:
        return files
    extra = [f.path for f in files if f.encoding == "utf8" and f.path.endswith(".html") and f.path != "index.html"]
    files = [f for f in files if f.path not in extra]
    for page in extra:
        files = [f.model_copy(update={"content": structure.unlink_page(f.content, f.path, page)}) if f.encoding == "utf8" and f.path.endswith(".html") else f for f in files]
    return files


# ---- thin pages ---------------------------------------------------------------------------------------------

def _html(files: list[SiteFile]) -> dict[str, str]:
    return {f.path: f.content for f in files if f.encoding == "utf8" and f.path.endswith(".html")}


def _has_contact_link(root) -> bool:
    return any(n.tag == "a" and structure.contact_key(n.attrs.get("href")) for n in root.walk())


def _reachable(pages: dict[str, str]) -> bool:
    """The site has a contact link somewhere, so each page can offer a way to order or contact."""
    return any(_has_contact_link(structure.tree(h)) for h in pages.values())


def thinness(html: str, path: str, pages: set[str], reachable: bool = True) -> list[str]:
    """What the page at `path` lacks; [] when it is full enough. `pages`: the site's pages. `reachable`: the site has
    a contact link; without one no page is asked for a way to order or contact."""
    root = structure.tree(html)
    main = root.find("main") or root
    missing = []
    if main.find("h1") is None:
        missing.append("a heading (h1)")
    if sum(structure._visual(s) for s in structure.top_sections(main)) < 2:
        missing.append("two sections with something to look at (a photo, a grid, cards, steps or buttons)")

    def to_order_page(a) -> bool:
        target = resolve(path, a.attrs.get("href") or "")
        return "button" in a.classes and target != path and target in pages and _kind(target) in ("contact", "order")

    if reachable and not any(n.tag == "a" and (structure.contact_key(n.attrs.get("href")) or to_order_page(n)) for n in main.walk()) \
            and not any("contact-list" in n.classes and structure.text_of(html, n) for n in main.walk()):
        missing.append("a way to order or contact")
    return missing


def thin_page_problems(files: list[SiteFile]) -> list[Issue]:
    """Quality issues for the Builder's next round. None when the site has no contact link at all: such a site's thin
    pages get no round of their own (drop_thin_pages decides)."""
    pages = _html(files)
    if not _reachable(pages):
        return []
    return [
        Issue(category="quality", path=path, detail=(
            f"this page is too thin: it lacks {'; '.join(missing)}. Fill it with what the person said (never invent) "
            "and the site's own photos and order buttons; a page that stays thin is removed"))
        for path, html in pages.items() if path != "index.html" and (missing := thinness(html, path, set(pages)))
    ]


def drop_thin_pages(files: list[SiteFile]) -> tuple[list[SiteFile], list[str]]:
    """The files without the thin pages (never the home page) and without every link to them. Again until none is
    left: a page whose only way to order was a button to a removed page is thin too."""
    removed: list[str] = []
    reachable = _reachable(_html(files))  # as built: removing a page never lowers what the others are asked for
    while True:
        pages = _html(files)
        gone = [p for p, h in pages.items() if p != "index.html" and thinness(h, p, set(pages), reachable)]
        if not gone:
            return files, removed
        removed += gone
        files = [f for f in files if f.path not in gone]
        for page in gone:
            files = [f.model_copy(update={"content": structure.unlink_page(f.content, f.path, page)})
                     if f.encoding == "utf8" and f.path.endswith(".html") else f for f in files]


def without_pages(summary: str, titles: list[str]) -> str:
    """The Builder's closing summary without the sentences that name a removed page."""
    # "About" only with its capital: "about candles" names no page.
    names = [re.compile(rf"(?<!\w){re.escape(t)}(?!\w)", 0 if t == "About" else re.IGNORECASE) for t in titles if t]
    return " ".join(s for s in re.split(r"(?<=[.!?؟。։۔])\s+|\n+", summary) if not any(n.search(s) for n in names))
