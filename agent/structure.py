"""What a styled site we built must look like, made true in code (agent/autofix.py), because the Builder
does not reliably follow agent/design/styles/<style>.md:

- the header, hero, sections and footer get their .container (without it text touches the screen edges);
- card grids and feature lists become the style's own list (rows, menu, work, steps or products), without icons;
- rules in the site's CSS that restyle those lists are removed, so the style's layer draws them;
- sections about projects, people or equipment the person may never have mentioned are reported, never removed
  (review_unmentioned); the one removal is a portfolio's work list when the person named no work at all
  (drop_unnamed_work, on a new site after its last fix round).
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


def _splice(html: str, edits: list[tuple[int, int, str]]) -> str:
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

_LIST = {"clinic": "rows", "local": "menu", "portfolio": "work", "shop": "products"}
_PRICE = re.compile(r"[$€£֏₽﷼]\s*[\d۰-۹]|[\d۰-۹][\d۰-۹.,٬]*\s*(?:[$€£֏₽﷼]|AMD|USD|EUR|درام|تومان|دلار|руб|драм|դրամ)", re.IGNORECASE)
_ICONS = re.compile(r"""\s*<span\b[^>]*\bclass\s*=\s*["'][^"']*\b(?:icon|badge)\b[^"']*["'][^>]*>(?:\s*<svg\b.*?</svg>)?[^<]*</span>""", re.IGNORECASE | re.DOTALL)
_ICON_ONLY = re.compile(r"""\s*<span\b[^>]*\bclass\s*=\s*["']icon["'][^>]*>(?:\s*<svg\b.*?</svg>)?\s*</span>""", re.IGNORECASE | re.DOTALL)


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
        price = _PRICE.search(body)
        cost = (f'<span class="menu__dots" aria-hidden="true"></span><span class="menu__price">{price.group(0)}</span>') if price else ""
        body = re.sub(r"<p\b[^>]*>\s*</p>", "", body.replace(price.group(0), "") if price else body)
        body = body.replace("<p", '<p class="menu__note"', 1)
        return f'<li><div class="menu__line"><span class="menu__name">{title}</span>{cost}</div>{body}</li>'
    if kind == "products":
        price = _PRICE.search(body)
        if price:
            body = re.sub(r"<p\b[^>]*>\s*</p>", "", body.replace(price.group(0), ""))
            body += f'<p class="product__price">{price.group(0)}</p>'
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
        steps = style != "shop" and all(any("badge" in x.classes for x in c.walk()) for c in n.children)
        name, tag = ("steps", "ol") if steps else (kind, "ol" if kind == "work" else "ul")
        items = "".join(_item(html, c, "steps" if steps else kind) for c in n.children)
        edits.append((n.start, n.end, f'<{tag} class="{name}">{items}</{tag}>'))
    html = _splice(html, edits)
    edits = []
    for n in tree(html).walk():  # no icon tiles: in a list, or on top of a card
        if set(n.classes) & {"rows", "steps", "menu", "work", "products"} and n.end > n.inner:
            edits.append((n.inner, n.close, _ICON_ONLY.sub("", html[n.inner:n.close])))
        elif _is_box(n) and n.find("h3", "h4"):
            edits += [(c.start, c.end, "") for c in n.children if _is_icon(c)]
            edits += [(c.start, c.end, "") for w in n.children if w.tag == "div" and len(w.children) == 1
                      for c in [w] if _is_icon(w.children[0])]
    return _splice(html, edits)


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

_OWNED = re.compile(r"\.(?:rows|steps|menu|menu__[\w-]+|products|product|product__[\w-]+|work|work__[\w-]+)(?![\w-])")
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
    return _splice(html, edits)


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
