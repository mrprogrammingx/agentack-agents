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
