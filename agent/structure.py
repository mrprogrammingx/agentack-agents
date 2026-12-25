"""What a styled site we built must look like, made true in code (agent/autofix.py), because the Builder
does not reliably follow agent/design/styles/<style>.md:

- the header, hero, sections and footer get their .container (without it text touches the screen edges);
- card grids and feature lists become the style's own list (rows, menu, work, steps or products), without icons;
- rules in the site's CSS that restyle those lists are removed, so the style's layer draws them;
- sections about projects, people or equipment the person may never have mentioned are reported, never removed
  (review_unmentioned); the one removal is a portfolio's work list when the person named no work at all
  (drop_unnamed_work, on a new site after its last fix round);
- a list of steps (numbered, or in a section on how to order) is .steps, never .products (products_to_steps);
- a `.products` list of contact cards (each card only a chat, a number or an address, or the list in the contact
  section) is not goods: has_products and drop_unnamed_products skip it, and contact_cards_to_buttons writes it as
  the contact section's buttons;
- a section shows each contact link (a number, a chat, an address) once: the buttons, not a list of the same links
  beside them (one_contact_each; repeated_contacts reports what is left), and the contact section is marked;
- a shop's home page with no products has one section.order-band, with the order buttons, before the contact
  section (order_band_problems; agent/autofix.add_order_band writes it).
"""

import re
from html.parser import HTMLParser

from agent.schemas import MasterPlan

_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class Node:
    def __init__(self, tag: str, attrs: dict, start: int, inner: int, parent):
        self.tag, self.attrs, self.start, self.inner, self.parent = tag, attrs, start, inner, parent
        self.close, self.end = inner, inner
        self.children: list[Node] = []

    @property
    def classes(self) -> list[str]:
        return (self.attrs.get("class") or "").split()

    def walk(self):
        for c in self.children:
            yield c
            yield from c.walk()

    def find(self, *tags):
        return next((n for n in self.walk() if n.tag in tags), None)


class _Tree(HTMLParser):
    def __init__(self, text: str):
        super().__init__(convert_charrefs=False)
        self.text = text
        self.lines = [0, *(m.end() for m in re.finditer("\n", text))]
        self.root = self.top = Node("", {}, 0, 0, None)
        self.feed(text)
        self.close()

    def _at(self) -> int:
        line, col = self.getpos()
        return self.lines[line - 1] + col

    def handle_starttag(self, tag, attrs):
        start = self._at()
        node = Node(tag, {k: v or "" for k, v in attrs}, start, start + len(self.get_starttag_text()), self.top)
        self.top.children.append(node)
        if tag not in _VOID and not self.get_starttag_text().endswith("/>"):
            self.top = node

    def handle_endtag(self, tag):
        node = self.top
        while node.parent and node.tag != tag:
            node = node.parent
        if node.parent:  # a stray end tag closes nothing
            node.close = self._at()
            node.end = self.text.find(">", node.close) + 1
            self.top = node.parent


def tree(html: str) -> Node:
    return _Tree(html).root


def splice(html: str, edits: list[tuple[int, int, str]]) -> str:
    """`html` with each (start, end, replacement) made; an edit inside one already taken is skipped."""
    out, last = [], 0
    for start, end, new in sorted(edits, key=lambda e: (e[0], -e[1])):
        if start < last:
            continue
        out += [html[last:start], new]
        last = end
    return "".join(out) + html[last:]


def _text(html: str, node: Node) -> str:
    return " ".join(re.sub(r"<svg\b.*?</svg>|<[^>]+>", " ", html[node.inner:node.close], flags=re.DOTALL).split())


text_of = _text  # an element's words, without tags or inline icons


# ---- containers -----------------------------------------------------------------------------------------

_BLOCKS = {"site-header", "hero", "section", "site-footer"}


def add_containers(html: str) -> str:
    edits = []
    for n in tree(html).walk():
        if not _BLOCKS & set(n.classes) or n.end <= n.inner or any("container" in c.classes for c in n.children):
            continue
        start, end = n.inner, n.close
        for c in n.children:  # a full-bleed photo stays outside, against the edges
            if "hero__bg" in c.classes:
                if not html[start:c.start].strip():
                    start = c.end
                else:
                    end = c.start
        if html[start:end].strip():
            edits += [(start, start, '<div class="container">'), (end, end, "</div>")]
    # insertions never overlap: apply from the back
    for at, _, new in sorted(edits, reverse=True):
        html = html[:at] + new + html[at:]
    return html


# ---- the style's own lists -------------------------------------------------------------------------------

_LIST = {"clinic": "rows", "local": "menu", "portfolio": "work", "shop": "products", "event": "rows"}
_PRICE = re.compile(r"[$€£֏₽﷼]\s*[\d۰-۹]|[\d۰-۹][\d۰-۹.,٬]*\s*(?:[$€£֏₽﷼]|AMD|USD|EUR|درام|تومان|دلار|руб|драм|դրամ)", re.IGNORECASE)
_ICONS = re.compile(r"""\s*<span\b[^>]*\bclass\s*=\s*["'][^"']*\b(?:icon|badge)\b[^"']*["'][^>]*>(?:\s*<svg\b.*?</svg>)?[^<]*</span>""", re.IGNORECASE | re.DOTALL)
_ICON_ONLY = re.compile(r"""\s*<span\b[^>]*\bclass\s*=\s*["']icon["'][^>]*>(?:\s*<svg\b.*?</svg>)?\s*</span>""", re.IGNORECASE | re.DOTALL)


# A price in full, with the words that belong to it ("from 8,000 AMD per person"), and nothing else.
_AMOUNT = (r"(?:[$€£֏₽﷼]\s?\d[\d.,٬]*(?:\s?[-–—]\s?[$€£֏₽﷼]?\s?\d[\d.,٬]*)?|"
           r"\d[\d.,٬]*(?:\s?[-–—]\s?\d[\d.,٬]*)?\s*(?:[$€£֏₽﷼]|AMD|USD|EUR|درام|درهم|تومان|دلار|руб(?:\.|лей)?|драм(?:ов)?|դրամ)(?:ից)?)(?!\w)")
_PRICE_ONLY = re.compile(
    r"(?:(?:prices? )?(?:from|starting (?:at|from)|starts at|only)\s+|(?:սկսած|от|ابتداءً? من|من|يبدأ من|از|شروع از)\s+)?" + _AMOUNT +
    r"(?:\s*(?:/|per|a|an|each)\s*[a-z]*(?: (?:person|night|hour|piece))?|\s+(?:մեկ )?(?:անձի|մարդու|հատի)(?: համար)?|\s+(?:للشخص|لكل شخص|للفرد|للقطعة)(?: الواحد[ة]?)?|"
    r"\s+(?:برای )?(?:هر نفر|هر عدد)|\s+(?:за|с) (?:человека|штуку|чел\.?))?", re.I)
_SENTENCES = re.compile(r"[^.!?։؟…]+(?:[.!?։؟…]+(?=\d)[^.!?։؟…]+)*(?:[.!?։؟…]+|$)\s*")
_PART = re.compile(r"\s*[,،;:|·]\s+|\s+[–—-]\s+")
# "If you order two, 8,000 AMD": without the price, these words are no sentence.
HALF = re.compile(r"\s*(?:if|when|whenever|once|while|for|to|with|because|since|as|after|before|until|unless|in|on|at|by|եթե|երբ|إذا|عند|عندما|لـ?|اگر|وقتی|برای|если|когда|для|при)(?!\w)", re.I)


def _price_apart(body: str, longest: int = 60) -> tuple[str, str]:
    """An item's text without its price, and the price to show on its own. Only a price that already stands alone moves:
    a line, a sentence or a last part ("cut to order, from 8,000 AMD") that is nothing but the price. One inside a
    sentence stays there, whole ("" for the price): a live page read "Fresh, cut to order, from ."."""
    def alone(text: str) -> bool:
        return len(text) <= longest and bool(_PRICE_ONLY.fullmatch(text))

    root = tree(body)
    bare_text = re.sub(r"\s+", "", splice(body, [(c.start, c.end, "") for c in root.children]))
    for c in root.children:
        text = _text(body, c)
        if (c.tag == "p" or not bare_text) and c.find("a", "img") is None and alone(text.rstrip(" .")):
            return (body[:c.start] + body[c.end:]).strip(), _first_upper(text.rstrip(" ."))
    if len(re.findall(_AMOUNT, re.sub(r"<[^>]+>", " ", body), re.I)) != 1:
        return body, ""
    spots = [(c.inner, c.close) for c in root.children if (c.tag == "p" or not bare_text) and not c.children] or ([(0, len(body))] if not root.children else [])
    for start, end in spots:
        sentences = _SENTENCES.findall(body[start:end])
        for i, sentence in enumerate(sentences):
            words = sentence.strip()
            whole = words.rstrip(" .։")
            # The whole sentence, or its last part after a comma or a dash.
            cuts = [(0, 0), *(m.span() for m in _PART.finditer(whole))]
            cut = next((c for c in cuts if alone(whole[c[1]:]) and not (c[0] and HALF.match(whole))), None)
            if cut is None:
                continue
            left, price = whole[:cut[0]] + words[len(whole):] if cut[0] else "", whole[cut[1]:]
            text = " ".join(filter(None, [*(x.strip() for x in sentences[:i]), left, *(x.strip() for x in sentences[i + 1:])]))
            return re.sub(r"<(p|span)\b[^>]*>\s*</\1>", "", body[:start] + text + body[end:]).strip(), _first_upper(price)
    return body, ""


def _first_upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def _is_item(n: Node) -> bool:
    """A card or list item of text: a heading, and no picture of its own."""
    return n.find("h3", "h4") is not None and n.find("img", "picture", "video") is None


def _item(html: str, n: Node, kind: str) -> str:
    head = n.find("h3", "h4")
    badge = any("badge" in c.classes for c in n.walk())
    body = html[n.inner:n.close]
    body = body[: head.start - n.inner] + body[head.end - n.inner:]
    body = _ICONS.sub("", body)
    body = re.sub(r"</?div\b[^>]*>", "", body).strip()
    title = html[head.inner:head.close].strip()
    if kind == "menu" and not badge:
        body, price = _price_apart(body, 28)  # its column never breaks a line
        cost = f'<span class="menu__dots" aria-hidden="true"></span><span class="menu__price">{price}</span>' if price else ""
        body = re.sub(r"<p\b[^>]*>\s*</p>", "", body)
        body = body.replace("<p", '<p class="menu__note"', 1)
        return f'<li><div class="menu__line"><span class="menu__name">{title}</span>{cost}</div>{body}</li>'
    if kind == "products":
        body, price = _price_apart(body)
        if price:
            body = re.sub(r"<p\b[^>]*>\s*</p>", "", body) + f'<p class="product__price">{price}</p>'
        return f'<li class="product"><h3>{title}</h3>{body}</li>'
    return f"<li><h3>{title}</h3>{body}</li>"


def use_style_lists(html: str, style: str) -> str:
    kind = _LIST[style]
    edits = []
    for n in tree(html).walk():
        classes = set(n.classes)
        cards = bool(classes & {"grid", "feature-list"}) or (style == "shop" and "menu" in classes)
        if not cards or len(n.children) < 2 or _inside_a_column(n):
            continue
        if style == "shop" and "menu" in classes:
            items = [(c, next((x for x in c.walk() if "menu__name" in x.classes), None)) for c in n.children]
            if any(name is None for _, name in items):
                continue
            out = []
            for c, name in items:
                price = next((x for x in c.walk() if "menu__price" in x.classes), None)
                note = c.find("p")
                out.append(f'<li class="product"><h3>{_ICONS.sub("", html[name.inner:name.close]).strip()}</h3>'
                           + (f"<p>{html[note.inner:note.close]}</p>" if note else "")
                           + (f'<p class="product__price">{_text(html, price)}</p>' if price else "") + "</li>")
            edits.append((n.start, n.end, f'<ul class="products">{"".join(out)}</ul>'))
            continue
        if not all(_is_item(c) for c in n.children):
            continue
        # A shop's badges say "New" or "Sale", so there a grid is steps only when it reads as steps (is_steps).
        steps = (style != "shop" and all(any("badge" in x.classes for x in c.walk()) for c in n.children)) or (
            style == "shop" and is_steps(html, n))
        name, tag = ("steps", "ol") if steps else (kind, "ol" if kind == "work" else "ul")
        items = "".join(_item(html, c, "steps" if steps else kind) for c in n.children)
        edits.append((n.start, n.end, f'<{tag} class="{name}">{items}</{tag}>'))
    html = splice(html, edits)
    edits = []
    for n in tree(html).walk():  # no icon tiles: in a list, or on top of a card
        if set(n.classes) & {"rows", "steps", "menu", "work", "products"} and n.end > n.inner:
            edits.append((n.inner, n.close, _ICON_ONLY.sub("", html[n.inner:n.close])))
        elif _is_box(n) and n.find("h3", "h4"):
            edits += [(c.start, c.end, "") for c in n.children if _is_icon(c)]
            edits += [(c.start, c.end, "") for w in n.children if w.tag == "div" and len(w.children) == 1
                      for c in [w] if _is_icon(w.children[0])]
    return splice(html, edits)


def unstock_products(html: str) -> str:
    """A shop's product cards without stock photos (images/stock-…): a stock photo is not that product, and a card
    with one stood beside cards without (a live build: two pictured cards and a third, bare, given the whole row).
    A box left holding nothing but the photo goes with it."""
    edits = []
    for card in (n for n in tree(html).walk() if "product" in n.classes):
        for img in (x for x in card.walk() if x.tag == "img" and "stock-" in x.attrs.get("src", "").rsplit("/", 1)[-1]):
            box = img
            while box.parent is not None and box.parent is not card and box.parent.tag in ("div", "figure", "picture", "a") \
                    and not _text(html, box.parent) and len(box.parent.children) == 1:
                box = box.parent
            edits.append((box.start, box.end, ""))
    return splice(html, edits)


def _is_box(n: Node) -> bool:
    return any(c == "card" or c.startswith(("card--", "service-", "feature-")) and c != "feature-list" for c in n.classes)


def _is_icon(n: Node) -> bool:
    return n.tag == "span" and "icon" in n.classes


def _inside_a_column(n: Node) -> bool:
    """A list within a card or a split's column is that column's bullets, not the section's list."""
    p = n.parent
    while p and p.tag not in ("section", "main", ""):
        if _is_box(p) or "split" in p.classes:
            return True
        p = p.parent
    return False


# ---- CSS that redraws the style's lists ------------------------------------------------------------------

_OWNED = re.compile(r"\.(?:rows|steps|menu|menu__[\w-]+|products|product|product__[\w-]+|work|work__[\w-]+|tiles|tile|tile__[\w-]+|order-band)(?![\w-])")
_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")


def strip_css(css: str) -> str:
    """`css` without the rules (inside @media too) whose selectors name a list the style draws."""
    def rule(m: re.Match) -> str:
        head = m.group(1)
        lead = re.match(r"(?:\s|/\*.*?\*/)*", head, re.DOTALL).group(0)
        selectors = head[len(lead):].split(",")
        kept = [s for s in selectors if not _OWNED.search(s)]
        if len(kept) == len(selectors):
            return m.group(0)
        return lead + (f"{','.join(kept).strip()} {{{m.group(2)}}}" if kept else "")

    return _RULE.sub(rule, css)


# ---- what the person never mentioned: reported, never deleted --------------------------------------------
# A word match can't tell an invented team from a requested one, or "Latest technology" in a gadget shop from
# invented equipment. So code never removes a section or an item for a word: a section that shares nothing with
# the person's words goes to the Builder as a non-blocking quality issue, and one that shares something goes to
# the Reviewer to decide. The one removal in code is drop_unnamed_work, below.

_TOPICS = {
    "the team": re.compile(
        r"\bteam\b|\bstaff\b|meet (?:the|our)|our (?:doctors|dentists|specialists|experts|people)|(?<!\w)(?:تیم|متخصص|کادر|پرسنل|پزشکان)|"
        r"команд|сотрудник|(?:наши )?врачи|специалист|فريق|أطباؤنا|թիմ|\bequipo\b|\béquipe\b|\bmitarbeiter|\bekibimiz", re.IGNORECASE),
    "equipment or facilities": re.compile(
        r"\bequipment\b|\btechnology\b|\bfacilit(?:y|ies)\b|(?<!\w)(?:تجهیزات|فناوری|امکانات|محیط)|оборудовани|технологи|"
        r"معدات|أجهزة|تجهيزات|սարքավորում|\bequipamiento\b|\béquipements?\b|ausstattung|ekipman", re.IGNORECASE),
}
# A heading that is nothing but "work" or "projects": not "Work with us", not "How we work".
_WORK_HEAD = re.compile(
    r"^(?:(?:selected|recent|our|featured|some of our|past)\s+)?(?:work|works|projects|portfolio|case studies|clients)$|"
    r"^(?:نمونه ?کار(?:ها|های ما)?|پروژه(?: ?ها)?(?:ی ما)?|کارهای ما)$|^(?:наши )?(?:проекты|работы|портфолио)$|"
    r"^(?:أعمالنا|مشاريعنا|أعمال مختارة)$|^(?:նախագծեր|աշխատանքներ)$", re.IGNORECASE)
# The person speaks of work they did: "projects", "clients", "we designed…", "نمونه کار"…
_SPEAKS_OF_WORK = re.compile(
    r"\bprojects?\b|\bclients?\b|case stud|\bour work\b|\b(?:we|I) (?:did|made|designed|built|created|worked)\b|\bworked (?:with|for|on)\b|"
    r"نمونه ?کار|پروژه|مشتری|طراحی کرد|ساخت(?:یم|م)|проект|клиент|мы (?:сделали|создали|разработали)|مشاريع|مشروع|عملاء|"
    r"նախագծ|հաճախորդ|proyecto|projet|projekt|proje", re.IGNORECASE)
# Words that say what any studio makes, not which piece of work it was.
_GENERIC = {"the", "and", "for", "our", "with", "from", "work", "works", "project", "projects", "brand", "branding", "identity",
            "website", "websites", "site", "logo", "logos", "design", "studio", "small", "local", "new", "visual",
            "برند", "سایت", "وبسایت", "طراحی", "لوگو", "لوگوی", "هویت", "پروژه", "برای"}


def _plain(text: str) -> str:
    return re.sub("[ً-ْ]", "", text).replace("‌", "").replace("ي", "ی").replace("ك", "ک").casefold()


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]{3,}", _plain(text))


def _shares(text: str, given: set[str]) -> bool:
    """A word of `text` (4+ letters) that starts, or is started by, a word the person used."""
    return any(len(w) >= 4 and any(g.startswith(w) or (len(g) >= 4 and w.startswith(g)) for g in given)
               for w in _words(text) if w not in _GENERIC)


def _named(title: str, given: set[str], skip: set[str]) -> bool:
    """The person named this piece of work: at least half its own words are theirs."""
    own = [w for w in _words(title) if w not in _GENERIC and w not in skip]
    return bool(own) and 2 * sum(w in given for w in own) >= len(own)


def _sections(html: str):
    root = tree(html)
    for section in (n for n in root.walk() if n.tag == "section" and "hero" not in n.classes):
        head = section.find("h2")
        eyebrow = next((x for x in section.walk() if "eyebrow" in x.classes), None)
        headings = [_text(html, x) for x in (eyebrow, head) if x]
        items = [n for n in section.walk() if (n.tag == "li" or "card" in n.classes) and n.find("h3", "h4")]
        yield root, section, headings, items


def review_unmentioned(files, given: str) -> tuple[list, list[str]]:
    """On a new site: (quality issues for the Builder, doubts for the Reviewer) about sections on the team,
    equipment or a list of work that the person's words (`given`) never mention."""
    from agent.schemas import Issue

    said = set(_words(given))
    issues, doubts = [], []
    for f in files:
        if f.encoding != "utf8" or not f.path.endswith(".html"):
            continue
        for _root, section, headings, items in _sections(f.content):
            heading = " / ".join(headings) or section.attrs.get("id", "")
            text = _text(f.content, section)
            if any(_WORK_HEAD.match(h.strip(" .:!")) for h in headings) and items:
                if _SPEAKS_OF_WORK.search(given) or any(_shares(_text(f.content, i.find("h3", "h4")), said) for i in items):
                    doubts.append(f'{f.path}: the work list "{heading}": keep each piece of work the person named, even in '
                                  "other words; report only pieces nobody mentioned")
                else:
                    issues.append(Issue(category="quality", path=f.path, detail=(
                        f'the section "{heading}" lists work the person never mentioned; remove the whole list and '
                        "every link to it")))
                continue
            for topic, pattern in _TOPICS.items():
                if not pattern.search(" ".join(headings)) or pattern.search(_plain(given)):
                    continue
                if _shares(text, said):
                    doubts.append(f'{f.path}: the section "{heading}" may be about {topic}, which the person did not '
                                  "clearly mention; report it only if their words don't support it")
                else:
                    issues.append(Issue(category="quality", path=f.path, detail=(
                        f'the section "{heading}" is about {topic}, which the person never mentioned; remove it '
                        "unless their words support it")))
                break
    return issues, doubts


def drop_unnamed_work(html: str, given: str, site_name: str = "") -> str:
    """The one removal in code: a portfolio's work list, when the person's words name no work at all. Only for a
    new site, after its last fix round (agent/pipeline.py). The section and the links to it go."""
    if _SPEAKS_OF_WORK.search(given):
        return html
    said, skip = set(_words(given)), set(_words(site_name))
    edits, gone = [], set()
    for root, section, headings, items in _sections(html):
        if not items or not any(_WORK_HEAD.match(h.strip(" .:!")) for h in headings):
            continue
        if any(_named(_text(html, i.find("h3", "h4")), said, skip) for i in items):
            continue
        edits.append((section.start, section.end, ""))
        gone.add(section.attrs.get("id"))
    gone.discard(None)
    for n in tree(html).walk() if gone else ():
        if n.tag == "a" and n.attrs.get("href", "").partition("#")[2] in gone:
            box = n.parent if n.parent.tag == "li" else n
            edits.append((box.start, box.end, ""))
    return splice(html, edits)


def _named_loosely(title: str, given: set[str], skip: set[str]) -> bool:
    """The person named this product, in other forms of their words: at least half its own words share a start of
    four letters or more with a word they used ("soaps" for "Lavender soap" is not enough, "soap" and "lavender" are)."""
    own = [w for w in _words(title) if w not in _GENERIC and w not in skip]
    return bool(own) and 2 * sum(_shares(w, given) for w in own) >= len(own)


# A section heading that says its list is what is sold (not "How to order", "Our focus").
_PRODUCT_HEAD = re.compile(
    r"\b(?:products?|shop|store|collection|catalog(?:ue)?|featured|items|pieces|goods|best ?sellers|what we sell|range)\b|"
    r"(?<!\w)(?:محصول|کالا|فروشگاه)|(?:منتج|متجر)|(?:товар|продукц|каталог|магазин)|(?:ապրանք|խանութ)", re.IGNORECASE)


def _section_of(n: Node) -> Node | None:
    p = n.parent
    while p is not None and p.tag not in ("section", "main", ""):
        p = p.parent
    return p if p is not None and p.tag == "section" else None


def _is_product_list(html: str, lst: Node) -> bool:
    """A `.products` list that is what the shop sells: an item has a picture, a price or a link (an order button), or
    the section's heading says products. A list of steps or kinds in the same class ("How to order") is not."""
    if is_contact_cards(html, lst):
        return False
    items = [c for c in lst.children if c.tag in ("li", "div", "article")]
    if any(x.tag in ("img", "picture", "a", "button") or "product__price" in x.classes for c in items for x in c.walk()):
        return True
    section = _section_of(lst)
    head = section.find("h1", "h2") if section is not None else None
    return head is not None and bool(_PRODUCT_HEAD.search(_text(html, head)))


def drop_unnamed_products(html: str, given: str, site_name: str = "") -> str:
    """A shop's product list (`.products`) when the person's words name none of its products: the Builder made them
    up. The list goes; so does its section, and every link to it, when the list was what the section held (its
    heading and a line or two aside), unless the section holds the page's <h1>: a page keeps its heading. Only for a
    new site, after its last fix round (agent/pipeline.py, through drop_unnamed_products_site); a list with one
    product the person named stays whole, and a list of steps in the same class is not a product list."""
    said, skip = set(_words(given)), set(_words(site_name))
    root = tree(html)
    edits, gone = [], set()
    for lst in (n for n in root.walk() if "products" in n.classes):
        items = [c for c in lst.children if c.tag in ("li", "div", "article")]
        titles = [c.find("h2", "h3", "h4") for c in items]
        if not items or not _is_product_list(html, lst) or any(
                t is not None and _named_loosely(_text(html, t), said, skip) for t in titles):
            continue
        section = _section_of(lst)
        if section is not None and "hero" not in section.classes and section.find("h1") is None:
            rest = (_text(html, section).replace(_text(html, lst), "", 1)) if _text(html, lst) else _text(html, section)
            if len(rest) <= 240 and not any(x is not lst and x.tag in ("ul", "ol", "form") for x in section.walk()
                                            if not _inside(x, lst)):
                edits.append((section.start, section.end, ""))
                gone.add(section.attrs.get("id"))
                continue
        edits.append((lst.start, lst.end, ""))
    gone.discard(None)
    for n in root.walk() if gone else ():
        if n.tag == "a" and n.attrs.get("href", "").partition("#")[2] in gone:
            box = n.parent if n.parent.tag == "li" else n
            edits.append((box.start, box.end, ""))
    return splice(html, edits)


_CONTACT_PART = re.compile(r"""\bhref\s*=\s*["'](?:tel:|mailto:|https?://(?:t\.me|telegram\.me|wa\.me))""", re.IGNORECASE)


def _contact_only(html: str, section: Node) -> bool:
    """A section that only answers questions or says how to get in touch: an FAQ, a contact list, contact links."""
    if any(set(x.classes) & {"products", "grid", "steps", "rows", "menu", "work"} for x in section.walk()):
        return False
    body = html[section.start:section.end]
    return any(x.tag == "details" or set(x.classes) & {"faq", "contact-list"} for x in section.walk()) \
        or bool(_CONTACT_PART.search(body))


def emptied(html: str) -> bool:
    """A page left with nothing of its own once its product list went: no <h1>, or only its heading (with a line or
    two) and sections that answer questions or give contact details."""
    root = tree(html)
    main = root.find("main") or root
    h1 = main.find("h1")
    if h1 is None:
        return True
    top = [n for n in main.walk() if n.tag == "section" and _section_of(n) is None]
    head = next((n for n in top if _inside(h1, n)), None)
    if head is not None and len(_text(html, head)) > 300:
        return False
    return all(_contact_only(html, n) for n in top if n is not head)


def unlink_page(html: str, page: str, gone: str) -> str:
    """`html` (the page at `page`) with every link to the removed page `gone` taken out: a nav or list entry goes with
    its <li>, a button goes (and a box left empty by it), a link in running text keeps its words."""
    from agent.checks import resolve  # checks never imports this module

    root = tree(html)
    links = [n for n in root.walk() if n.tag == "a" and resolve(page, n.attrs.get("href") or "") == gone
             and not (n.attrs.get("href") or "").startswith(("http:", "https:", "//", "#"))]
    removed = []
    edits = []
    for a in links:
        box = a.parent if a.parent is not None and a.parent.tag == "li" else a
        in_nav = any(x.tag == "nav" for x in _ancestors(a))
        if box is a and not in_nav and "button" not in a.classes:
            edits.append((a.start, a.end, html[a.inner:a.close]))  # running text keeps its words
            continue
        removed.append(box)
    for box in removed:
        parent = box.parent
        if parent is not None and parent.tag in ("div", "p", "ul", "ol") and parent.end > parent.inner \
                and all(c in removed for c in parent.children) \
                and not _text(html, parent).replace(" ".join(_text(html, c) for c in parent.children), "", 1).strip():
            edits.append((parent.start, parent.end, ""))
        else:
            edits.append((box.start, box.end, ""))
    return splice(html, edits)


def _ancestors(n: Node):
    p = n.parent
    while p is not None:
        yield p
        p = p.parent


def drop_unnamed_products_site(files: list, given: str, site_name: str = "") -> tuple[list, bool, list[str]]:
    """drop_unnamed_products on every page, then each page (never the home page) it left empty (emptied) removed
    from the site, with every link to it on the other pages (unlink_page). The files, whether a product list went,
    and the pages removed."""
    out, dropped, removed = [], False, []
    for f in files:
        if f.encoding != "utf8" or not f.path.endswith(".html"):
            out.append(f)
            continue
        html = drop_unnamed_products(f.content, given, site_name)
        if html == f.content:
            out.append(f)
            continue
        dropped = True
        if f.path != "index.html" and emptied(html):
            removed.append(f.path)
            continue
        out.append(f.model_copy(update={"content": html}))
    for gone in removed:
        out = [f.model_copy(update={"content": unlink_page(f.content, f.path, gone)})
               if f.encoding == "utf8" and f.path.endswith(".html") else f for f in out]
    return out, dropped, removed


def _inside(n: Node, outer: Node) -> bool:
    while n is not None:
        if n is outer:
            return True
        n = n.parent
    return False


ASK_FOR_WORK = {
    "en": "The list of your work was left out, because you haven't named any projects yet. Send your projects (a name and a line about each) and they'll be added.",
    "fa": "فهرست نمونه‌کارها را نگذاشتیم، چون هنوز پروژه‌ای نام نبرده‌اید. پروژه‌هایتان را (نام و یک خط توضیح برای هرکدام) بفرستید تا اضافه شوند.",
    "ar": "لم نضع قائمة أعمالك لأنك لم تذكر أي مشروع بعد. أرسل مشاريعك (اسمًا وسطرًا عن كل منها) وستُضاف.",
    "ru": "Список работ мы не добавили: вы пока не назвали ни одного проекта. Пришлите проекты (название и строку о каждом) — мы их добавим.",
    "uk": "Список робіт ми не додали: ви ще не назвали жодного проєкту. Надішліть проєкти (назву й рядок про кожен) — ми їх додамо.",
    "hy": "Աշխատանքների ցանկը չենք ավելացրել, քանի որ դեռ ոչ մի նախագիծ չեք նշել։ Ուղարկեք ձեր նախագծերը (անունն ու մեկ տող յուրաքանչյուրի մասին), և դրանք կավելացվեն։",
    "es": "Dejamos fuera la lista de trabajos porque aún no has nombrado ningún proyecto. Envía tus proyectos (nombre y una línea de cada uno) y los añadiremos.",
    "fr": "La liste de vos réalisations n'a pas été ajoutée, car vous n'avez encore cité aucun projet. Envoyez vos projets (un nom et une ligne pour chacun) et ils seront ajoutés.",
    "de": "Die Liste Ihrer Arbeiten fehlt noch, weil Sie noch keine Projekte genannt haben. Schicken Sie Ihre Projekte (Name und eine Zeile dazu), dann kommen sie dazu.",
    "pt": "A lista de trabalhos ficou de fora porque você ainda não citou nenhum projeto. Envie seus projetos (nome e uma linha sobre cada um) e eles serão adicionados.",
    "it": "L'elenco dei lavori è stato lasciato fuori perché non hai ancora indicato progetti. Invia i tuoi progetti (nome e una riga ciascuno) e li aggiungeremo.",
    "tr": "Henüz bir proje belirtmediğiniz için çalışmalar listesini eklemedik. Projelerinizi (adı ve her biri için bir satır) gönderin, eklensin.",
}


def ask_for_work(language: str) -> str:
    return ASK_FOR_WORK.get((language or "").strip().lower().replace("_", "-").split("-")[0], ASK_FOR_WORK["en"])


def scrub_plan(plan: MasterPlan, given: str) -> MasterPlan:
    """The plan without a section or must-have that is only a list of work, when the person's words name no work
    at all: the Builder would invent it and the Reviewer would ask for it again. Nothing else is taken out."""
    if _SPEAKS_OF_WORK.search(given):
        return plan

    def work_list(text: str) -> bool:
        head = text.split(":", 1)[0].strip(" .")
        return bool(_WORK_HEAD.match(head) or re.fullmatch(r"(?:a |the )?(?:selected )?work (?:grid|list)", head, re.IGNORECASE))

    pages = [p.model_copy(update={"sections": [s for s in p.sections if not work_list(s)]}) for p in plan.pages]
    return plan.model_copy(update={"pages": pages, "must_include": [m for m in plan.must_include if not work_list(m)]})


# ---- steps are .steps, never .products ---------------------------------------------------------------------
# A live build drew "How to order" as <ul class="products">: three cards that looked like goods for sale.

_STEPS_HEAD = re.compile(
    r"\bhow\b.{0,24}\b(?:order|buy|works?|shop|get|book|pay|start)\b|\bsteps?\b|\bprocess\b|\bordering\b|\border(?:s)?\b|"
    r"(?<!\w)(?:نحوه|چگونه|مراحل|مرحله|سفارش)|как (?:заказать|купить|это работает|мы работаем)|\bшаг|порядок заказа|"
    r"\bзаказ|як замовити|\bкрок|замовлен|كيف|خطوات|طريقة الطلب|اطلب|ինչպես|քայլ|պատվեր|\bcómo\b|\bpasos\b|\bpedido|"
    r"comment (?:commander|ça marche)|étapes|\bcommande|so funktioniert|schritte|\bbestell|como (?:pedir|funciona)|"
    r"\bpassos\b|encomend|come ordinare|\bpassaggi\b|\bordina(?:re|zione)\b|\bnasıl\b|\badım|sipariş", re.IGNORECASE)
_STEP_NUMBER = re.compile(
    r"^\s*(?:(?:step|шаг|крок|مرحله|خطوة|քայլ|paso|étape|schritt|passo|adım)\s*)?([\d۰-۹٠-٩]+)\s*(?:[.):\-–]\s*|\s)",
    re.IGNORECASE)
# A number written before a step: an element holding only it, or "1." / "Step 1:" in the text.
_NUMBER_EL = r"""<(?P<t>span|div|strong|b|em|p|small)\b[^>]*>\s*(?:step\s*)?[\d۰-۹٠-٩]+\s*[.):]?\s*</(?P=t)>"""
_NUMBER_TEXT = r"(?:step\s*)?[\d۰-۹٠-٩]+\s*[.):\-–]\s*"
_LEADING_NUMBER = re.compile(rf"^\s*(?:{_NUMBER_EL}|{_NUMBER_TEXT})", re.IGNORECASE)


def _items(lst: Node) -> list[Node]:
    return [c for c in lst.children if c.tag in ("li", "div", "article")]


def _numbered(html: str, items: list[Node]) -> bool:
    """Every item starts with its number, 1, 2, 3… in order (a badge, "Step 1", "1.")."""
    found = [_STEP_NUMBER.match(_text(html, c)) for c in items]
    if not all(found):
        return False
    import unicodedata

    numbers = [int("".join(str(unicodedata.decimal(ch)) for ch in m.group(1))) for m in found]
    return numbers == list(range(numbers[0], numbers[0] + len(numbers))) and numbers[0] in (0, 1)


def is_steps(html: str, lst: Node) -> bool:
    """A list of steps, whatever its class: no pictures or prices, and its items numbered 1, 2, 3 (or an <ol>), or,
    without an order button on each, in a section whose heading is about ordering or how something is done."""
    items = _items(lst)
    if len(items) < 2:
        return False
    if any(x.tag in ("img", "picture", "video") or "product__price" in x.classes for c in items for x in c.walk()) \
            or any(_PRICE.search(_text(html, c)) for c in items):
        return False
    if is_contact_cards(html, lst):
        return False
    if lst.tag == "ol" or _numbered(html, items):
        return True
    if all(any(x.tag == "button" or x.tag == "a" and "button" in x.classes for x in c.walk()) for c in items):
        return False  # each with its own order button: products
    section = _section_of(lst)
    heads = [x for x in (section.walk() if section is not None else ()) if x.tag in ("h1", "h2") or "eyebrow" in x.classes]
    return any(_STEPS_HEAD.search(_text(html, h)) for h in heads if not _inside(h, lst))


def _steps(html: str) -> list[Node]:
    return [n for n in tree(html).walk() if "products" in n.classes and n.tag in ("ul", "ol", "div") and is_steps(html, n)]


def products_to_steps(html: str) -> str:
    """Each `.products` list that is steps (is_steps) written as base.css's numbered <ol class="steps">: one <li> per
    step with its heading and text, without the number the list now draws, badges or icons. A product list is left
    alone, so agent/structure.drop_unnamed_products still sees it; a list of steps is never removed with it."""
    edits = []
    for lst in [n for n in tree(html).walk() if "products" in n.classes and n.tag in ("ul", "ol", "div")]:
        if not is_steps(html, lst):
            continue
        out = []
        for c in _items(lst):
            if c.find("h3", "h4") is not None:
                item = _item(html, c, "steps")
                item = re.sub(rf"<h3>\s*{_NUMBER_TEXT}", "<h3>", item, count=1, flags=re.IGNORECASE)
                item = re.sub(rf"</h3>\s*(?:{_NUMBER_EL}|{_NUMBER_TEXT}|[\d۰-۹٠-٩]+\s*(?=<|$))", "</h3>", item, count=1,
                              flags=re.IGNORECASE)
                out.append(item)
            else:
                inner = _ICONS.sub("", html[c.inner:c.close])
                out.append(f"<li>{_LEADING_NUMBER.sub('', inner, count=1).strip()}</li>")
        ident = f' id="{lst.attrs["id"]}"' if lst.attrs.get("id") else ""
        edits.append((lst.start, lst.end, f'<ol class="steps"{ident}>{"".join(out)}</ol>'))
    return splice(html, edits)


def steps_as_products(files) -> list:
    """Quality issues for the Builder: a list of steps it wrote as `.products` (agent/autofix rewrites it, so the
    issue only teaches the next round; agent/pipeline.py gives it as a lesson, never as a reason for a round)."""
    from agent.schemas import Issue

    out = []
    for f in files:
        if f.encoding != "utf8" or not f.path.endswith(".html"):
            continue
        for lst in _steps(f.content):
            section = _section_of(lst)
            head = section.find("h2") if section is not None else None
            name = _text(f.content, head) if head is not None else "steps"
            out.append(Issue(category="quality", path=f.path, detail=(
                f'the steps under "{name}" are written as products (.products); a list of steps is '
                '<ol class="steps"> with one <li> per step (an <h3> and a line), never .products or .product')))
    return out


# ---- each contact link once per section ----------------------------------------------------------------------
# A live build showed the same number and chats four times: a contact list, buttons under it, the footer and the
# phone bar. The header button, the footer and the bar are expected; inside one section, one of each is enough.

_CONTACT_HEAD = re.compile(
    r"contact|get in touch|reach us|find us|visit us|questions\??$|talk to us|(?<!\w)(?:تماس|ارتباط)|контакт|связ|"
    r"зв.?язок|اتصل|تواصل|կապ|contacto|kontakt|iletişim|contatt|nous joindre|fale conosco", re.IGNORECASE)


def contact_key(href: str | None) -> str | None:
    """The same contact, however its link is written: tel: digits, a WhatsApp number, a Telegram name, an email."""
    h = (href or "").strip()
    low = h.lower()
    if low.startswith("tel:"):
        digits = re.sub(r"\D", "", h[4:])
        return f"tel:{digits}" if digits else None
    if low.startswith("mailto:"):
        address = low[7:].split("?")[0].strip()
        return f"mailto:{address}" if address else None
    m = re.match(r"^https?://(?:wa\.me/|(?:api|web)\.whatsapp\.com/send/?\?(?:[^#]*&)?phone=)\+?(\d+)", low)
    if m:
        return f"whatsapp:{m.group(1)}"
    m = re.match(r"^https?://(?:t|telegram)\.me/([^/?#\s]+)", low)
    if m:
        return f"telegram:{m.group(1).lstrip('+')}"
    m = re.match(r"^https?://(?:www\.)?(?:instagram\.com|instagr\.am)/([^/?#\s]+)", low)
    if m:
        return f"instagram:{m.group(1)}"
    return None


def top_sections(root: Node) -> list[Node]:
    """The page's sections (a <section>, or the hero), not those inside another one."""
    out = []
    for n in root.walk():
        if (n.tag == "section" or "hero" in n.classes) and not any(
                p.tag == "section" or "hero" in p.classes for p in _ancestors(n)):
            out.append(n)
    return out


_ITEMS = {"product", "products", "card", "tile", "tiles", "grid", "menu", "rows", "work"}


def _in_item(n: Node, section: Node) -> bool:
    """A link on a card or in a list of goods: each card's own order button is not a repeat."""
    return any(_ITEMS & set(p.classes) for p in _ancestors(n) if _inside(p, section) and p is not section)


def _section_contacts(section: Node) -> list[Node]:
    return [n for n in section.walk() if n.tag == "a" and contact_key(n.attrs.get("href")) and not _in_item(n, section)]


def contact_section(html: str, root: Node | None = None) -> Node | None:
    """The section that says how to get in touch: one named so (id, class or heading), else the last one in the page
    with a contact link. Never the hero or the order band."""
    root = root or tree(html)
    tops = [s for s in top_sections(root) if not {"hero", "order-band"} & set(s.classes)]
    for s in tops:
        head = s.find("h2")
        if "contact" in (s.attrs.get("id", "") + " " + s.attrs.get("class", "")).lower() or (
                head is not None and _CONTACT_HEAD.search(_text(html, head))):
            return s
    with_links = [s for s in tops if _section_contacts(s) and not any(_ITEMS & set(n.classes) for n in s.walk())]
    return with_links[-1] if with_links else None


def _section_name(html: str, section: Node) -> str:
    head = section.find("h1", "h2")
    return _text(html, head) if head is not None else section.attrs.get("id", "") or "a section"


def repeated_contacts(html: str) -> list[tuple[str, str, int]]:
    """(section name, link, times) for each contact link shown more than once in one section."""
    out = []
    for s in top_sections(tree(html)):
        counts: dict[str, list[str]] = {}
        for a in _section_contacts(s):
            counts.setdefault(contact_key(a.attrs.get("href")), []).append(a.attrs.get("href", ""))
        out += [(_section_name(html, s), hrefs[0], len(hrefs)) for hrefs in counts.values() if len(hrefs) > 1]
    return out


def contact_problems(files) -> list:
    """Quality issues: a contact link shown twice in one section (the header button, the footer and the phone bar
    are outside the sections and don't count)."""
    from agent.schemas import Issue

    out = []
    for f in files:
        if f.encoding != "utf8" or not f.path.endswith(".html"):
            continue
        for name, href, times in repeated_contacts(f.content):
            out.append(Issue(category="quality", path=f.path, detail=(
                f'the section "{name}" shows the contact link "{href}" {times} times; show each contact link once '
                "per section: keep the buttons, without a list of the same links beside them")))
    return out


def _is_contact_list(html: str, n: Node) -> bool:
    if n.tag not in ("ul", "ol", "dl"):
        return False
    if "contact-list" in n.classes:
        return True
    items = [c for c in n.children if c.tag in ("li", "div")]
    return bool(items) and all(any(x.tag == "a" and contact_key(x.attrs.get("href")) for x in c.walk()) for c in items)


def one_contact_each(html: str) -> str:
    """In a section with contact buttons and a contact list beside them, the buttons stay: a list entry whose link a
    button already has goes, one with a link no button has becomes a button beside the others, and one without a
    link (an address, the hours) stays. A list left empty goes. The panel beside a headline (.hero__panel) is there
    to show the contact: its entries stay in it, except those a button already has, and a panel left with only its
    heading goes too."""
    edits = []
    for s in top_sections(tree(html)):
        lists = [n for n in s.walk() if _is_contact_list(html, n) and not _in_item(n, s)]
        buttons = [a for a in _section_contacts(s) if "button" in a.classes and not any(_inside(a, lst) for lst in lists)]
        if not lists or not buttons:
            continue
        keys = {contact_key(a.attrs.get("href")) for a in buttons}
        added: list[str] = []
        for lst in lists:
            entries = [c for c in lst.children if c.tag in ("li", "div", "dt", "dd")]
            gone = []
            panel = next((p for p in _ancestors(lst) if "hero__panel" in p.classes), None)
            for c in entries:
                links = [x for x in c.walk() if x.tag == "a" and contact_key(x.attrs.get("href"))]
                if not links or panel is not None and any(contact_key(a.attrs.get("href")) not in keys for a in links):
                    continue
                for a in links:
                    key = contact_key(a.attrs.get("href"))
                    if key not in keys:
                        keys.add(key)
                        label = _ICON_ONLY.sub("", html[a.inner:a.close]).strip()
                        added.append(f'<a class="button button--ghost" href="{a.attrs["href"]}">{label}</a>')
                gone.append(c)
            if len(gone) == len(entries):
                n = panel if panel is not None and all(c is lst or c.tag in ("h2", "h3") for c in panel.children) else lst
                edits.append((n.start, n.end, ""))
            else:
                edits += [(c.start, c.end, "") for c in gone]
        if added:
            last = buttons[-1]
            edits.append((last.end, last.end, "".join(added)))
    return splice(html, edits)


def mark_contact_section(html: str) -> str:
    """The contact section gets the class section--contact (the shop style centres it)."""
    s = contact_section(html)
    if s is None or "section--contact" in s.classes:
        return html
    start = html[s.start:s.inner]
    cls = re.search(r"""\bclass\s*=\s*(["'])(.*?)\1""", start, re.IGNORECASE | re.DOTALL)
    new = (start[:cls.start(2)] + (cls.group(2) + " section--contact").strip() + start[cls.end(2):] if cls
           else re.sub(r"^<(\w+)", r'<\1 class="section--contact"', start))
    return html[:s.start] + new + html[s.inner:]


# ---- contact cards are not products ----------------------------------------------------------------------------
# A live build drew "Get in touch" as <ul class="products">: a Telegram card and a Phone card, each with its button.
# It read as two goods for sale, and as products it kept the page from getting its order band.

# A way to reach someone, by name, in the languages we build in.
_CHANNEL = re.compile(
    r"\b(?:telegram|whats\s?app|viber|signal|messenger|instagram|phone|telephone|call(?: us)?|mobile|e-?mail|mail|"
    r"chat|message us|write to us|dm)\b|(?<!\w)(?:تلگرام|واتس\s?اپ|واتساپ|اینستاگرام|تلفن|تماس|موبایل|ایمیل|"
    r"تيليجرام|تلغرام|واتساب|انستغرام|هاتف|اتصل|بريد)|телеграм|ватсап|вотсап|инстаграм|телефон|звон|почт|вайбер|"
    r"հեռախոս|զանգ|տելեգրամ|վաթսափ|teléfono|llámanos|correo|téléphone|appelez|courriel|telefon|anruf|e-posta|"
    r"arayın|telefono|chiamaci|ligue", re.IGNORECASE)
# The contact itself: a number, @name or an email address.
_CONTACT_ITSELF = re.compile(r"^\s*(?:\+?\d[\d\s().-]{6,}\d|@\w[\w.]*|[\w.+-]+@[\w-]+(?:\.[\w-]+)+)\s*$")


def _names_a_channel(html: str, card: Node) -> bool:
    """A card about a way to reach the shop, not a thing for sale with an order button: its heading names the channel
    ("Telegram", "Phone"), a link shows the contact itself (a number, @name, an email), or, without a heading, the
    card is only a few words naming the channel. "Rice" with "Order on Telegram" is a product."""
    head = card.find("h2", "h3", "h4")
    if head is not None and _CHANNEL.search(_text(html, head)):
        return True
    if any(_CONTACT_ITSELF.match(_text(html, a)) for a in card.walk() if a.tag == "a"):
        return True
    return head is None and len(_text(html, card).split()) <= 4 and bool(_CHANNEL.search(_text(html, card)))


def is_contact_cards(html: str, lst: Node) -> bool:
    """A card list that says how to reach the shop, not what it sells: no pictures or prices, and either every card's
    links are contact links (a chat, a number, an email, Instagram; at least one in all) and every card names its
    channel or shows the contact (_names_a_channel), or the list is in the contact section."""
    items = _items(lst)
    if not items or any(x.tag in ("img", "picture", "video") or "product__price" in x.classes
                        for c in items for x in c.walk()) or any(_PRICE.search(_text(html, c)) for c in items):
        return False
    links = [x for c in items for x in c.walk() if x.tag == "a"]
    if links and all(contact_key(a.attrs.get("href")) for a in links) and all(_names_a_channel(html, c) for c in items):
        return True
    section = _section_of(lst)
    contact = contact_section(html)
    return section is not None and contact is not None and section.start == contact.start


def contact_cards_to_buttons(html: str) -> str:
    """Each `.products` list of contact cards (is_contact_cards) written as the contact section's buttons in a
    <div class="actions">: each card's contact link once (a link the section already shows elsewhere is left out),
    the first filled and the rest the second button. A card with no link (an address, the hours) stays as a line."""
    root = tree(html)
    edits = []
    for lst in [n for n in root.walk() if "products" in n.classes and n.tag in ("ul", "ol", "div")]:
        if not is_contact_cards(html, lst):
            continue
        section = _section_of(lst)
        seen = {contact_key(a.attrs.get("href")) for a in (_section_contacts(section) if section is not None else ())
                if not _inside(a, lst)}
        lines, buttons = [], []
        for c in _items(lst):
            links = [x for x in c.walk() if x.tag == "a" and contact_key(x.attrs.get("href"))]
            if not links:
                words = _text(html, c)
                if words:
                    lines.append(f"<p>{words}</p>")
                continue
            a = next((x for x in links if "button" in x.classes), links[0])
            key = contact_key(a.attrs.get("href"))
            if key in seen:
                continue
            seen.add(key)
            label = html[a.inner:a.close].strip() or _text(html, c.find("h3", "h4") or a)
            start = html[a.start:a.inner]
            cls = "button" if not buttons else "button button--ghost"
            start = (re.sub(r"""\bclass\s*=\s*(["']).*?\1""", f'class="{cls}"', start, count=1, flags=re.I | re.S)
                     if re.search(r"\bclass\s*=", start, re.I) else re.sub(r"^<a\b", f'<a class="{cls}"', start))
            buttons.append(f"{start}{label}</a>")
        out = "".join(lines) + (f'<div class="actions">{"".join(buttons)}</div>' if buttons else "")
        edits.append((lst.start, lst.end, out))
    return splice(html, edits)


# ---- a shop without products: one order band before the contact section ------------------------------------

def has_products(html: str) -> bool:
    """A product list (`.products` that is what the shop sells, not steps or kinds)."""
    return any(_is_product_list(html, n) and not is_steps(html, n)
               for n in tree(html).walk() if "products" in n.classes)


_ORDER_HREF = re.compile(r"^https?://(?:wa\.me/\+?\d|(?:api|web)\.whatsapp\.com/send/?\?(?:[^#]*&)?phone=\d|(?:t|telegram)\.me/[^/?#\s]+)", re.IGNORECASE)


def _page_body(root: Node) -> list[Node]:
    """Links outside the header, the footer and our phone bar."""
    return [n for n in root.walk() if n.tag == "a" and not any(
        p.tag in ("header", "footer") or "site-header" in p.classes or "site-footer" in p.classes
        or "action-bar" in p.classes for p in _ancestors(n))]


def order_links(html: str) -> list[Node]:
    """The page's order links, each once, in page order: its WhatsApp and Telegram links, else its phone (tel:)."""
    root = tree(html)
    links = _page_body(root) or [n for n in root.walk() if n.tag == "a"]
    chats, calls, seen = [], [], set()
    for a in links:
        href = a.attrs.get("href") or ""
        key = contact_key(href)
        if key is None or key in seen:
            continue
        if _ORDER_HREF.match(href):
            chats.append(a)
            seen.add(key)
        elif key.startswith("tel:"):
            calls.append(a)
            seen.add(key)
    return chats or calls[:1]


def needs_order_band(html: str, path: str, style: str) -> bool:
    """The home page of a shop with no products and a way to order."""
    return style == "shop" and path == "index.html" and not has_products(html) and bool(order_links(html))


def order_band_problems(files, style: str) -> list:
    """Quality issues: a shop's home page with no products needs exactly one section.order-band, before the contact
    section, holding the order buttons. A section of other words and a stock photo is not one."""
    from agent.schemas import Issue

    out = []
    for f in files:
        if f.encoding != "utf8" or f.path != "index.html" or not needs_order_band(f.content, f.path, style):
            continue
        root = tree(f.content)
        bands = [n for n in top_sections(root) if "order-band" in n.classes]
        contact = contact_section(f.content, root)
        keys = {contact_key(a.attrs.get("href")) for a in order_links(f.content)}
        if len(bands) != 1:
            out.append(Issue(category="quality", path=f.path, detail=(
                f"the page has {len(bands)} order bands; a shop with no products shows one <section "
                'class="order-band"> (an <h2> on how to order, one line and <div class="actions"> with the order '
                "buttons) before the contact section")))
            continue
        band = bands[0]
        if not any(contact_key(a.attrs.get("href")) in keys for a in band.walk() if a.tag == "a"):
            out.append(Issue(category="quality", path=f.path, detail=(
                'the order band (section.order-band) has no order button; put the order links in its <div class="actions">')))
        if contact is not None and band.start > contact.start:
            out.append(Issue(category="quality", path=f.path, detail=(
                "the order band (section.order-band) comes after the contact section; put it before")))
    return out


# ---- one number per step ---------------------------------------------------------------------------------------
# A live build wrote <ol class="steps"> with its own <span class="badge">1</span> in each step; base.css numbers the
# steps too, so each showed its number twice. Inside any .steps list, only the style's number is left.

# An element that holds only a step's number (or nothing), by its class: a badge, step-num, step__number, …
_STEP_MARK = re.compile(
    r"""\s*<(?P<t>span|div|strong|b|em|i|p|small)\b[^>]*\bclass\s*=\s*["'][^"']*\b(?:badge|step-?num\w*|step__\w+|"""
    r"""\w+__num\w*|num|number|count|counter|step)\b[^"']*["'][^>]*>\s*(?:(?:step|шаг|крок|مرحله|خطوة|քայլ)\s*)?"""
    r"""[\d۰-۹٠-٩]*\s*[.):]?\s*</(?P=t)>""", re.IGNORECASE)
# "1. ", "2) ", "Step 3: ", "4 – " before a step's words (never "1-hour" or "24/7": a mark and a space must follow).
_STEP_TEXT_NUMBER = r"(?:(?:step|шаг|крок|مرحله|خطوة|քայլ)\s*)?[\d۰-۹٠-٩]+\s*(?:[.):]|\s[-–])\s+"
_STEP_LEAD = re.compile(rf"^\s*(?:{_NUMBER_EL}|{_STEP_TEXT_NUMBER})", re.IGNORECASE)
_STEP_HEAD = re.compile(rf"(<h[2-4]\b[^>]*>)\s*{_STEP_TEXT_NUMBER}", re.IGNORECASE)


def clean_steps(html: str) -> str:
    """Every `.steps` list with only the style's own number: each step's number badges, number spans and a leading
    "1." or "Step 1:" (before the step, or at the start of its heading) taken out. Any `.steps`, whoever wrote it."""
    edits = []
    for lst in (n for n in tree(html).walk() if "steps" in n.classes and n.end > n.inner):
        for li in (c for c in lst.children if c.tag == "li" and c.end > c.inner):
            inner = html[li.inner:li.close]
            new = _STEP_MARK.sub("", inner)
            new = _STEP_LEAD.sub("", new, count=1)
            new = _STEP_HEAD.sub(r"\1", new, count=1)
            if new != inner:
                edits.append((li.inner, li.close, new.strip()))
    return splice(html, edits)


# ---- tiles in the classes shop.css draws -------------------------------------------------------------------------
# A live build wrapped each tile in <a class="tile__link"> and put its words in its own .tile__overlay: the titles
# were drawn as underlined links. The tiles are written again in the classes the style owns.

TILE_CLASSES = {"tiles", "tile", "tile__media", "tile__link"}


def _tile_lists(root: Node) -> list[Node]:
    return [n for n in root.walk() if "tiles" in n.classes and n.end > n.inner]


def _foreign_tile_classes(lst: Node) -> list[str]:
    return list(dict.fromkeys(c for n in lst.walk() for c in n.classes if c.startswith("tile") and c not in TILE_CLASSES))


def _with_class(start_tag: str, cls: str) -> str:
    if re.search(r"""\bclass\s*=""", start_tag, re.IGNORECASE):
        return re.sub(r"""\bclass\s*=\s*(["']).*?\1""", f'class="{cls}"', start_tag, count=1, flags=re.IGNORECASE | re.DOTALL)
    return re.sub(r"^<(\w+)", rf'<\1 class="{cls}"', start_tag)


def normalise_tiles(html: str) -> str:
    """Each `.tiles` list written in shop.css's own classes: <li class="tile">, an optional <a class="tile__link">
    around the tile (its href and other attributes kept), <img class="tile__media">, the <h3> and at most one line.
    A wrapper of the Builder's own (.tile__overlay, .tile__body) goes, its words kept. A list already in those
    classes is left as it is."""
    edits = []
    for lst in _tile_lists(tree(html)):
        items = [c for c in lst.children if c.tag in ("li", "div", "article", "a")]
        links = [next((x for x in ([c] if c.tag == "a" else c.walk()) if x.tag == "a"), None) for c in items]
        if not _foreign_tile_classes(lst) and all(a is None or "tile__link" in a.classes for a in links) \
                and all(c.tag == "li" for c in items):
            continue
        out = []
        for c, a in zip(items, links):
            img = c.find("img") if c.tag != "img" else c
            head = c.find("h2", "h3", "h4")
            line = next((x for x in c.walk() if x.tag == "p" and _text(html, x)), None)
            body = ""
            if img is not None:
                body += _with_class(html[img.start:img.inner], "tile__media")
            if head is not None:
                body += f"<h3>{html[head.inner:head.close].strip()}</h3>"
            if line is not None:
                body += f"<p>{html[line.inner:line.close].strip()}</p>"
            if a is not None and a.attrs.get("href"):
                body = _with_class(html[a.start:a.inner], "tile__link") + body + "</a>"
            out.append(f'<li class="tile">{body}</li>')
        start = _with_class(html[lst.start:lst.inner], "tiles") if lst.tag in ("ul", "ol") else '<ul class="tiles">'
        tag = lst.tag if lst.tag in ("ul", "ol") else "ul"
        edits.append((lst.start, lst.end, f"{start}{''.join(out)}</{tag}>"))
    return splice(html, edits)


def tile_class_problems(files) -> list:
    """Quality issues: tiles in classes the shop style doesn't draw (.tile__overlay): autofix writes them again, so
    this only teaches the next round."""
    from agent.schemas import Issue

    out = []
    for f in files:
        if f.encoding != "utf8" or not f.path.endswith(".html"):
            continue
        for lst in _tile_lists(tree(f.content)):
            if foreign := _foreign_tile_classes(lst):
                out.append(Issue(category="quality", path=f.path, detail=(
                    f"the tiles use {', '.join('.' + c for c in foreign)}, which the style doesn't draw; write each tile "
                    'as <li class="tile"> with <img class="tile__media">, an <h3> and at most one <p> (a link around '
                    'them is <a class="tile__link">), and no classes of your own')))
    return out


# ---- tiles name only the kinds of goods the person named --------------------------------------------------------
# A live build was asked "What kinds of items do you sell?", kept "A mix of things", and invented "Everyday Finds",
# "Specialty Items" and "Fresh Picks". A tile's heading must come from the person's own words or answers.

def tile_headings(html: str) -> list[str]:
    root = tree(html)
    return [_text(html, h) for lst in _tile_lists(root) for c in lst.children
            if (h := c.find("h2", "h3", "h4")) is not None]


def unnamed_tiles(html: str, said: str, site_name: str = "") -> list[str]:
    """The tile headings that don't come from the person's words (`said`: the request and every answer): fewer than
    half of a heading's own words share a start of four letters with a word the person used."""
    words, skip = set(_words(said)), set(_words(site_name))
    return [h for h in tile_headings(html) if not _named_loosely(h, words, skip)]


def unnamed_tile_problems(files, said: str, site_name: str = "") -> list:
    """Quality issues: tiles naming kinds of goods the person never named (autofix replaces them; a lesson only)."""
    from agent.schemas import Issue

    out = []
    for f in files:
        if f.encoding != "utf8" or not f.path.endswith(".html"):
            continue
        if made_up := unnamed_tiles(f.content, said, site_name):
            out.append(Issue(category="quality", path=f.path, detail=(
                f"the tiles name kinds of goods the person never named ({', '.join(made_up[:4])}); a tile's heading is "
                "a kind of goods in the person's own words; with none named, write no tiles: one section on what the "
                "shop carries, with a store photo and a button to ask what is in stock")))
    return out


# ---- each picture once per page ----------------------------------------------------------------------------------
# A live build showed the same shelf photo in its first tile and beside "How to order".

def _src(n: Node) -> str:
    return (n.attrs.get("src") or "").strip().split("#")[0].split("?")[0].removeprefix("./")


def page_pictures(html: str, root: Node | None = None) -> list[Node]:
    """The page's pictures (<img> with a file), the hero's included; not in the header, the footer or the phone bar,
    not a logo (the same logo in the header and the footer is right) and not an inline data: picture."""
    from agent.quality import _LOGO_WORD  # quality imports this module

    root = root or tree(html)
    out = []
    for n in root.walk():
        src = _src(n)
        if n.tag != "img" or not src or src.startswith("data:") or _LOGO_WORD.search(src.rsplit("/", 1)[-1]):
            continue
        if any(p.tag in ("header", "footer") or {"site-header", "site-footer", "action-bar"} & set(p.classes)
               for p in _ancestors(n)):
            continue
        out.append(n)
    return out


def repeated_pictures(html: str) -> list[tuple[str, int]]:
    """(picture, times) for each picture shown more than once on the page."""
    counts: dict[str, int] = {}
    for n in page_pictures(html):
        counts[_src(n)] = counts.get(_src(n), 0) + 1
    return [(src, times) for src, times in counts.items() if times > 1]


def picture_problems(files) -> list:
    """Quality issues: a picture shown twice on one page, the hero included (autofix swaps or removes the second)."""
    from agent.schemas import Issue

    out = []
    for f in files:
        if f.encoding != "utf8" or not f.path.endswith(".html"):
            continue
        for src, times in repeated_pictures(f.content):
            out.append(Issue(category="quality", path=f.path, detail=(
                f"the picture {src} is shown {times} times on this page; show each picture at most once per page, the "
                "first screen included: use another photo or none")))
    return out


# ---- every section of a shop's home page shows something to look at -----------------------------------------------
# A live shop showed "What we carry" as three plain text lines under a heading, on a pale empty band. Each section of a
# shop's home page holds at least one visual: a photo, the tiles, a card grid (products, cards), the steps or buttons.

_VISUAL = {"tiles", "tile", "products", "product", "steps", "grid", "card", "gallery", "button", "order-band"}


def _visual(section: Node) -> bool:
    if "order-band" in section.classes:
        return True
    for n in section.walk():
        if n.tag in ("img", "picture", "video") and not any("icon" in p.classes for p in _ancestors(n)):
            return True
        if _VISUAL & set(n.classes):
            return True
        if "contact-list" in n.classes and "section--contact" in section.classes:  # drawn as a card of large rows
            return True
    return False


def plain_sections(html: str) -> list[str]:
    """The headings (or ids) of the home page's sections that hold nothing but words."""
    root = tree(html)
    main = root.find("main") or root
    out = []
    for section in top_sections(main):
        if not _visual(section):
            head = section.find("h1", "h2", "h3")
            out.append(_text(html, head) if head is not None else section.attrs.get("id") or "a section")
    return out


def section_visual_problems(files, style: str) -> list:
    """Quality issues: a section of a shop's home page with nothing but words."""
    from agent.schemas import Issue

    if style != "shop":
        return []
    out = []
    for f in files:
        if f.encoding != "utf8" or f.path != "index.html":
            continue
        for name in plain_sections(f.content):
            out.append(Issue(category="quality", path=f.path, detail=(
                f"the section \"{name}\" holds only words; every section of a shop's home page shows something to "
                "look at: a photo, the photo tiles (ul.tiles), the products, the steps (ol.steps) or buttons, never a "
                "heading over grey text alone")))
    return out


# ---- the footer lists the same pages as the menu -----------------------------------------------------------------
# A shop's footer listed "Pages: Home" under a menu of Home, What we carry, How to order and Contact. The footer's
# list of pages holds every link of the top menu (its own extra links, a privacy page, stay after them).

_OTHER_PLACE = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//)", re.IGNORECASE)
_ARIA_CURRENT = re.compile(r"""\s+aria-current(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?""", re.IGNORECASE)
_CLASS_ATTR = re.compile(r"""\s+class\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.IGNORECASE)


def _page_link(href: str | None) -> bool:
    """A link to a page or a part of this site (not tel:, mailto:, another site)."""
    h = (href or "").strip()
    return bool(h) and not _OTHER_PLACE.match(h)


def _same_place(href: str, page: str) -> str:
    """One spelling for a link within the site: "./about.html", "/about.html" and "about.html" are one page, and on
    the page itself "index.html#how" is "#how"."""
    h = href.strip()
    path, _, part = h.partition("#")
    path = re.sub(r"^(?:\./|/)+", "", path)
    if not path:
        path = page if h.startswith("#") else "index.html"
    return f"{path}#{part}" if part else path


def menu_links(root: Node) -> list[Node]:
    """The top menu's links to the site's pages, in order: the header's nav, not its buttons."""
    header = next((n for n in root.walk() if n.tag == "header" or "site-header" in n.classes), None)
    if header is None:
        return []
    nav = next((n for n in header.walk() if n.tag == "nav" or "site-nav" in n.classes), None)
    if nav is None:
        return []
    return [a for a in nav.walk() if a.tag == "a" and "button" not in a.classes and _page_link(a.attrs.get("href"))]


def footer_pages(html: str, root: Node | None = None) -> Node | None:
    """The footer's list of the site's pages: a list in the footer whose links all go to pages of the site (never
    the contact list); of several, the longest."""
    root = root or tree(html)
    footer = next((n for n in root.walk() if n.tag == "footer" or "site-footer" in n.classes), None)
    if footer is None:
        return None
    lists = []
    for n in footer.walk():
        if n.tag not in ("ul", "ol") or _is_contact_list(html, n):
            continue
        links = [a for a in n.walk() if a.tag == "a"]
        if links and all(_page_link(a.attrs.get("href")) for a in links):
            lists.append((len(links), n))
    return max(lists, key=lambda x: x[0])[1] if lists else None


def missing_footer_pages(html: str, page: str) -> tuple[list[Node], Node | None]:
    """The menu's links the footer's list of pages leaves out, and that list (None when the footer has none)."""
    root = tree(html)
    pages = footer_pages(html, root)
    if pages is None:
        return [], None
    have = {_same_place(a.attrs.get("href", ""), page) for a in pages.walk() if a.tag == "a"}
    missing, seen = [], set()
    for a in menu_links(root):
        place = _same_place(a.attrs.get("href", ""), page)
        if place not in have and place not in seen:
            seen.add(place)
            missing.append(a)
    return missing, pages


def same_footer_pages(html: str, page: str) -> str:
    """The footer's list of pages given every link of the top menu, in the menu's order, with the footer's own
    extra links after them. A footer with no list of pages is left as it is."""
    missing, pages = missing_footer_pages(html, page)
    if not missing or pages is None:
        return html
    root = tree(html)
    pages = footer_pages(html, root)
    own = {_same_place(a.attrs.get("href", ""), page): a for a in pages.walk() if a.tag == "a"}
    items, used = [], set()
    for a in menu_links(root):
        place = _same_place(a.attrs.get("href", ""), page)
        if place in used:
            continue
        used.add(place)
        if place in own:
            mine = own[place]
            items.append(f"<li>{html[mine.start:mine.end]}</li>")
        else:
            start = _CLASS_ATTR.sub("", _ARIA_CURRENT.sub("", html[a.start:a.inner]))
            words = _ICON_ONLY.sub("", html[a.inner:a.close]).strip()
            items.append(f"<li>{start}{words}</a></li>")
    items += [f"<li>{html[a.start:a.end]}</li>" for place, a in own.items() if place not in used]
    return html[:pages.inner] + "".join(items) + html[pages.close:]


def footer_pages_problems(files) -> list:
    """Quality issues: a footer list of pages without every link of the top menu."""
    from agent.schemas import Issue

    out = []
    for f in files:
        if f.encoding != "utf8" or not f.path.endswith(".html"):
            continue
        missing, _ = missing_footer_pages(f.content, f.path)
        if missing:
            names = ", ".join(f'"{_text(f.content, a)}"' for a in missing)
            out.append(Issue(category="quality", path=f.path, detail=(
                f"the footer's list of pages leaves out {names} from the top menu; the footer's list of pages holds "
                "every link of the menu, in the same order")))
    return out


# ---- after the order band, the contact card ----------------------------------------------------------------------
# A shop showed "Order on Telegram" and "Call us" in its order band and, right under it, the same two links again as
# buttons in "Get in touch". Right after the band, the contact section shows the contact card (a contact list with
# the handle and the number written out), not a second row of the same buttons.

def band_then_contact(html: str, root: Node | None = None) -> tuple[Node, Node] | None:
    """(order band, contact section) when the contact section is the very next section after the band."""
    root = root or tree(html)
    tops = top_sections(root)
    contact = contact_section(html, root)
    for band, after in zip(tops, tops[1:]):
        if "order-band" in band.classes and after is contact:
            return band, after
    return None


def repeated_band_buttons(html: str, root: Node | None = None) -> list[Node]:
    """The contact section's buttons that repeat the order band's links right above them."""
    root = root or tree(html)
    pair = band_then_contact(html, root)
    if pair is None:
        return []
    band, contact = pair
    keys = {contact_key(a.attrs.get("href")) for a in band.walk() if a.tag == "a"} - {None}
    lists = [n for n in contact.walk() if _is_contact_list(html, n)]
    return [a for a in _section_contacts(contact) if "button" in a.classes and contact_key(a.attrs.get("href")) in keys
            and not any(_inside(a, lst) for lst in lists)]


def band_repeat_problems(files) -> list:
    """Quality issues: the contact section repeating the order band's buttons right under it."""
    from agent.schemas import Issue

    out = []
    for f in files:
        if f.encoding != "utf8" or not f.path.endswith(".html"):
            continue
        again = repeated_band_buttons(f.content)
        if again:
            out.append(Issue(category="quality", path=f.path, detail=(
                f"the contact section repeats {len(again)} of the order band's buttons right under it; after the order "
                'band the contact section shows the contact card (<ul class="contact-list">, the number and the '
                "handle written out), not the same buttons again")))
    return out
