"""A food site's pages, written by code from a FoodContent. No model writes any of this HTML or CSS.

Files: base.css (the design, food.css), styles.css (this site's colours and fonts, the part a change of colour
edits), index.html, and for a signed-in owner with enough to say menu.html, about.html and find-us.html.
The owner's logo stands in the header and the footer, and every photo of theirs is shown: those with no place of their own
in the gallery.
A section with nothing to say is left out."""

import math
import re
from html import escape
from pathlib import Path
from urllib.parse import quote, urlsplit

from agent import look as shape
from agent.food import logo, looks, shapes
from agent.food.content import Contact, FoodContent, Item, Logo, Photo
from agent.food.words import RTL, code, words
from agent.schemas import SiteFile

CSS = (Path(__file__).parent / "food.css").read_text(encoding="utf-8")
MARK = "/* agentack-style: food */"
MIN_WIDE, MIN_SIDE, MIN_CUT = 1100, 640, 700  # px: a full-width photo, a large shape, a cut-out
DISC = 1.05  # the disc behind a cut-out: a circle around the whole picture, and a little more
MIN_LIGHT = 0.3  # a darker photo never opens the page, in any look: the food must be clearly seen
HYPHENATES, LONG_WORD = ("de", "ru", "uk"), 13  # headline words this long may break at a syllable
HOME_ITEMS, ITEMS_FOR_A_PAGE, FACTS_FOR_A_PAGE, MAX_ITEM_PHOTOS = 5, 4, 4, 8


def t(text: str) -> str:
    """Text as HTML: escaped, never markup."""
    return escape(" ".join(str(text).split()), quote=True)


def _money(text: str) -> str:
    return f'<bdi class="price">{t(text)}</bdi>'


def _ltr(text: str) -> str:
    return f'<bdi dir="ltr">{t(text)}</bdi>'


def _times(text: str) -> str:
    """"7:00–18:00" keeps its order and one line on a right-to-left page too."""
    return _ltr(text) if re.fullmatch(r"[\d۰-۹\s:.\-–—,apm]+", text.strip(), re.I) else f"<bdi>{t(text)}</bdi>"


def _long(*texts: str) -> str:
    """The longest word's width in em (agent/look.py), which the CSS sizes big words by."""
    return f"{max(3.0, *(shape.word_width(escape(x)) for x in texts if x)):.1f}"


def _fit(text: str, language: str = "en") -> str:
    """How wide a big headline is in em: its longest word, and a line of it set on two or on three lines. In a language
    of long words one of them may break at a syllable (the browser hyphenates by the page's language), so it counts
    as its larger part and the headline stays large."""
    breaks = code(language) in HYPHENATES
    widths = [shape.word_width(escape(w)) * (_part(w) if breaks else 1) for w in text.split()] or [3.0]
    total, longest = sum(shape.word_width(escape(w)) for w in text.split()) + .25 * (len(widths) - 1), max(3.0, *widths) * 1.12  # room for a wider font
    return f"--long:{longest:.1f};--two:{max(longest, total * .56):.1f};--three:{max(longest, total * .4):.1f}"


def _part(word: str) -> float:
    """The share of a word that stays on one line once it may break at a syllable."""
    return .54 if len(word) >= 18 else .62 if len(word) >= LONG_WORD else 1


def _hyphens(text: str, language: str) -> str:
    """Marks a heading whose long word may break, for the drawn-page check (agent/render.py)."""
    return " data-hyphens" if code(language) in HYPHENATES and any(_part(w) < 1 for w in text.split()) else ""


def _length(text: str) -> str:
    n = len(text)
    return "s" if n <= 22 else "m" if n <= 40 else "l"


# ---- links, built by code -----------------------------------------------------------------------------------------

def link_of(c: Contact) -> tuple[str, str] | None:
    """(address, words) of one way to reach the place; None when the value isn't one."""
    value = c.value.strip()
    digits = re.sub(r"[^\d]", "", value.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")))
    if c.kind in ("phone", "whatsapp"):
        if not 5 <= len(digits) <= 15:
            return None
        if c.kind == "whatsapp":
            return f"https://wa.me/{digits}", "WhatsApp"
        return f"tel:{'+' if value.lstrip().startswith('+') else ''}{digits}", value
    if c.kind == "email":
        return (f"mailto:{quote(value, safe='@.+-_')}", value) if re.fullmatch(r"[^\s@<>\"']+@[^\s@<>\"']+\.\w{2,}", value) else None
    if c.kind in ("instagram", "telegram"):
        handle = re.sub(r"^(?:https?://)?(?:www\.)?(?:instagram\.com|t\.me|telegram\.me)/|^@", "", value).strip("/")
        if not re.fullmatch(r"[A-Za-z0-9_.]{2,40}", handle):
            return None
        host, name = ("instagram.com", "Instagram") if c.kind == "instagram" else ("t.me", "Telegram")
        return f"https://{host}/{handle}", name
    return (value, urlsplit(value).netloc) if _https(value) else None


def _https(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and bool(parts.netloc) and not re.search(r"[\s\"'<>`\\]", url)


def map_of(c: FoodContent) -> str:
    if c.map_url and _https(c.map_url):
        return c.map_url
    return f"https://www.google.com/maps/search/?api=1&query={quote(c.address, safe='')}" if c.address else ""


def _a(href: str, words_: str, cls: str = "") -> str:
    out = ' target="_blank" rel="noopener"' if href.startswith("https://") else ""
    return f'<a{f" class={chr(34)}{cls}{chr(34)}" if cls else ""} href="{escape(href, quote=True)}"{out}>{words_}</a>'


# ---- what the site has --------------------------------------------------------------------------------------------

class Site:
    """The content with code's decisions about it: which photos show where, and which pages there are."""

    def __init__(self, c: FoodContent, guest: bool):
        self.c, self.w = c, words(c.language)
        self.photos = {p.path: p for p in c.photos}
        self.items = [i for g in c.groups for i in g.items]
        self.item_photo = self._item_photos()
        # The item the owner's first-screen photo shows: its card has that photo on the menu's own page, not again on this one.
        self.opener = next((i for i in self.items if i.photo and i.photo == c.hero_photo and self.photos[i.photo].owner), None) if c.hero_photo in self.photos else None
        used = set(self.item_photo.values())
        self.hero, self.hero_shape = self._hero(used)
        if self.hero:
            used.add(self.hero.path)
        self.moment = self._wide(c.moment_photo, used) if c.moment else None
        if self.moment:
            used.add(self.moment.path)
        self.has_about = bool(c.about or c.features)
        self.place = self._spare(c.place_photo, used)
        if self.place and not (self.place.owner and not self.has_about):  # without words beside it, it belongs to the others
            used.add(self.place.path)
        else:
            self.place = None
        contacts = [x for x in (link_of(k) and (k.kind, *link_of(k)) for k in c.contacts) if x]
        self.contacts = list(dict.fromkeys(contacts))
        self.has_visit = bool(c.address or c.hours or self.contacts)
        self.colours = looks.palette(c.look, c.colour, c.tone)
        self.pages = ["index.html"]
        if not guest and len(self.items) >= ITEMS_FOR_A_PAGE:
            self.pages.append("menu.html")
            # A page of its own only with enough to fill it: a thin page is worse than none.
            if len(c.about) >= 2 and len(c.about) + len(c.features) >= FACTS_FOR_A_PAGE:
                self.pages.append("about.html")
            if c.address and c.hours and self.contacts and len(c.hours) + len(self.contacts) >= FACTS_FOR_A_PAGE:
                self.pages.append("find-us.html")
        self.place_shown = self._place_shown()
        if self.place and self.place.owner and not self.place_shown:
            used.discard(self.place.path)
        self.gallery = [p for p in self._ranked() if p.owner and p.path not in used] + self._other_logos()

    def _place_shown(self) -> bool:
        """Whether a section has room for the photo beside the words about the place."""
        if not self.place:
            return False
        return "about.html" in self.pages or not self.has_about or not self.c.moment or bool(_fresh(self)) or not _fresh_features(self)

    def logo_on(self, ground: str) -> Logo | None:
        """The logo for a part of the page: of two, the one that reads there."""
        return next((x for x in self.c.logos if not logo.plate(x, ground)), self.c.logos[0] if self.c.logos else None)

    def head_ground(self, page: str) -> str:
        """The header's colour: the page's own, or the strong one it shares with what is under it."""
        strong = self.hero_shape == "type" if page == "index.html" else page in ("about.html", "find-us.html")
        return self.colours["field"] if strong else self.colours["bg"]

    def _other_logos(self) -> list[Photo]:
        used = {x.path for x in [*(self.logo_on(self.head_ground(p)) for p in self.pages), self.logo_on(self.colours["deep"])] if x}
        return [Photo(path=x.path, alt=self.c.name, width=x.width, height=x.height, owner=True, whole=True) for x in self.c.logos if x.path not in used]

    def _ranked(self) -> list[Photo]:
        """The owner's first, then the strong ones."""
        return sorted(self.c.photos, key=lambda p: (not p.owner, p.strong is not True, p.strong is False))

    def _item_photos(self) -> dict[str, str]:
        """item name -> photo path. The main item (the first) is never the only one of its group left without a photo:
        then that group has none. At most MAX_ITEM_PHOTOS, each once."""
        out: dict[str, str] = {}
        seen: set[str] = set()
        main = self.c.groups[0].items[0] if self.c.groups else None
        for g in self.c.groups:
            found = {}
            for i in g.items:
                if i.photo == self.c.hero_photo and i.photo in self.photos and self.photos[i.photo].owner:
                    continue
                if i.photo in self.photos and i.photo not in seen and len(out) + len(found) < MAX_ITEM_PHOTOS:
                    found[i.name] = i.photo
                    seen.add(i.photo)
            if main in g.items and main.name not in found and len(g.items) - len(found) == 1:
                found = {}
            out.update(found)
        return out

    def _hero(self, used: set[str]) -> tuple[Photo | None, str]:
        """The first screen's photo and how it shows. In this order: the owner's own good photo, large ("shape"); the
        product the headline names, cut out of its white ("cut"); a stock photo of exactly that product ("shape");
        none, a poster ("type"). A general stock photo never opens the page."""
        def good(p: Photo) -> bool:
            return p.path not in used and not p.whole and p.strong is not False and (p.light is None or p.light >= MIN_LIGHT)

        cuts = self.c.look != "evening"  # white can't be blended into a dark page
        own = [p for p in self.c.photos if p.owner and good(p)]
        own.sort(key=lambda p: (p.path != self.c.hero_photo, p.strong is not True))
        stock = self.photos.get(self.c.hero_photo)
        for p in [*own, *([stock] if stock and not stock.owner and stock.names_headline and good(stock) else [])]:
            if cuts and p.plain and p.width >= MIN_CUT:
                return p, "cut"
            if not p.plain and min(p.width, p.height) >= MIN_SIDE:
                return p, "shape"
        return None, "type"

    def _wide(self, path: str, used: set[str]) -> Photo | None:
        p = self.photos.get(path)
        fits = p and p.path not in used and not p.whole and p.strong is not False and not p.plain
        return p if fits and p.width >= MIN_WIDE and p.width >= 1.25 * p.height else None

    def _spare(self, path: str, used: set[str]) -> Photo | None:
        chosen = self.photos.get(path)
        if chosen and chosen.path not in used and (chosen.owner or not any(p.owner and p.path not in used for p in self.c.photos)):
            return chosen
        return next((p for p in self._ranked() if p.path not in used and not p.whole and p.width >= 400), None)

    def href(self, page: str, anchor: str) -> str:
        """The page of its own when there is one, else the section of the home page."""
        return page if page in self.pages else f"index.html#{anchor}"

    def nav(self) -> list[tuple[str, str, str]]:
        """(page, anchor, words) of the header's links."""
        out = []
        if self.items:
            out.append(("menu.html", "menu", self.w["menu"]))
        if "about.html" in self.pages:
            out.append(("about.html", "about", self.w["about"]))
        if self.has_visit:
            out.append(("find-us.html", "visit", self.w["visit"]))
        return out


# ---- pieces -------------------------------------------------------------------------------------------------------

def _img(p: Photo, cls: str = "", lazy: bool = True) -> str:
    return (f'<img{f" class={chr(34)}{cls}{chr(34)}" if cls else ""} src="{p.path}" width="{p.width}" height="{p.height}" '
            f'alt="{t(p.alt)}"{" loading=" + chr(34) + "lazy" + chr(34) if lazy else " fetchpriority=" + chr(34) + "high" + chr(34)} decoding="async">')


def _spans(n: int, most: int) -> list[int]:
    """Columns of 12 for each of `n` cards, so that no row has an empty place: 5 is 2 and 3, 7 is 3 and 4."""
    rows = -(-n // most)
    out = []
    for r in range(rows):
        size = n // rows + (r >= rows - n % rows)
        out += [12 // size] * size
    return out


def _row(i: Item) -> str:
    price = f'<span class="dots" aria-hidden="true"></span>{_money(i.price)}' if i.price else ""
    text = f"<p>{t(i.text)}</p>" if i.text else ""
    word = shape.word_width(escape(i.name))
    fit = f' row--word" style="--long:{word:.1f}' if word > 9 else ""
    return f'<li class="row{fit}"><div class="row__line"><h3>{t(i.name)}</h3>{price}</div>{text}</li>'


def _card(site: Site, i: Item, span: int) -> str:
    p = site.photos[site.item_photo[i.name]]
    price = _money(i.price) if i.price else ""
    text = f"<p>{t(i.text)}</p>" if i.text else ""
    return (f'<li class="card" style="--span:{span}">{_img(p)}<div class="card__words"><div class="card__line">'
            f'<h3 style="--long:{_long(i.name)}">{t(i.name)}</h3>{price}</div>{text}</div></li>')


def _items(site: Site, items: list[Item], most: int = 4, feature: bool = False) -> str:
    """Cards for the items with a photo of their own, a list for the rest. One photo alone lies wide over the list,
    so no item stands large beside plain rows. `feature`: one large card among smaller ones (the home page)."""
    pictured = [i for i in items if i.name in site.item_photo]
    rest = [i for i in items if i.name not in site.item_photo]
    stock = any(not site.photos[site.item_photo[i.name]].owner for i in pictured)
    note = f'<p class="note">{t(site.w["photos"])}</p>' if stock else ""
    out = []
    if len(pictured) == 1 and rest:
        out.append(f'<figure class="wide-pick">{_img(site.photos[site.item_photo[pictured[0].name]])}</figure>{note}')
        rest = items
    elif pictured:
        cls = f"cards cards--feature cards--{len(pictured)}" if feature and 2 <= len(pictured) <= 5 else "cards"
        cards = [_card(site, i, span) for i, span in zip(pictured, _spans(len(pictured), most))]
        out.append(f'<ul class="{cls}">\n' + "\n".join(cards) + "\n</ul>" + note)
    if rest:
        wide = "rows rows--large" if not pictured and len(rest) <= 8 else "rows"
        out.append(f'<ul class="{wide}">\n' + "\n".join(map(_row, rest)) + "\n</ul>")
    return "\n".join(out)


def _actions(site: Site) -> str:
    out = []
    if site.items:
        out.append(_a(site.href("menu.html", "menu"), t(site.w["see_menu"]), "button"))
    if site.has_visit:
        out.append(_a(site.href("find-us.html", "visit"), t(site.w["visit"]), "button button--quiet" if out else "button"))
    return f'<p class="actions">{"".join(out)}</p>' if out else ""


def _facts_strip(site: Site) -> str:
    """Hours and address as the owner gave them, on the first screen."""
    c = site.c
    parts = [f"<li><span>{t(h.days)}</span> <b>{_times(h.times)}</b></li>" for h in c.hours[:2]]
    if c.address:
        parts.append(f'<li><span>{t(site.w["address"])}</span> <b>{t(c.address)}</b></li>')
    return f'<ul class="today">{"".join(parts)}</ul>' if parts else ""


def _hero(site: Site) -> str:
    c = site.c
    head = c.headline or c.kind or c.name  # the name stands in the header already
    kind = f'<p class="eyebrow">{t(c.kind)}</p>' if c.kind and c.headline and _plain(c.kind) != _plain(c.name) else ""
    intro = f'<p class="lead">{t(c.intro)}</p>' if c.intro else ""
    words_ = (f'<div class="hero__words">\n{kind}\n<h1 class="size-{_length(head)}" style="{_fit(head, c.language)}"{_hyphens(head, c.language)}>{t(head)}</h1>\n'
              f'<div class="hero__more">{intro}{_actions(site)}</div>\n</div>')
    if site.hero_shape == "type":
        media = f'<div class="hero__art">{shapes.svg(c.shape or shapes.BY_LOOK[c.look])}</div>'
    else:
        note = "" if site.hero.owner else f'<figcaption class="sr">{t(site.w["photos"])}</figcaption>'
        disc = f' style="--r:{site.hero.width / site.hero.height:.3f};--k:{DISC * math.hypot(1, site.hero.height / site.hero.width):.3f}"' if site.hero_shape == "cut" else ""
        media = f'<figure class="hero__media"{disc}>{_img(site.hero, lazy=False)}{note}</figure>'
    whose = " hero--own" if site.hero and site.hero.owner else ""
    return (f'<section class="hero hero--{site.hero_shape}{whose}">\n<div class="hero__inner">\n{words_}\n{media}\n'
            f'{_facts_strip(site)}\n</div>\n</section>')


def _highlights(site: Site) -> str:
    pictured = [i for i in site.items if i.name in site.item_photo]
    if len(pictured) >= 4:
        chosen, rest = pictured[:HOME_ITEMS], [i for i in site.items if i not in pictured]
        if len(pictured) <= HOME_ITEMS and len(rest) <= 3:  # a few names under the photos are better than a dish nobody finds here
            chosen = [*chosen, *rest]
    elif len(pictured) >= 2:  # and names under them
        chosen = [*pictured, *[i for i in site.items if i not in pictured][:6 - len(pictured)]]
    else:  # in the menu's own order, the pictured one among them
        chosen = site.items[:6]
        if pictured and pictured[0] not in chosen:
            chosen = [pictured[0], *chosen[:5]]
    if site.opener and site.opener not in chosen:  # never the main thing left out
        chosen = [*chosen[:HOME_ITEMS - 1], site.opener]
    more = _a("menu.html", t(site.w["full_menu"]), "button button--line") if len(site.items) > len(chosen) else ""
    title = site.c.items_title or site.w["highlights"]
    plain = "" if pictured else " picks--list"
    return (f'<section class="section picks{plain}" id="menu">\n<div class="wrap">\n<div class="head"><h2 style="--long:{_long(title)}">{t(title)}</h2>{more}</div>\n'
            f'\n{_items(site, chosen, feature=True)}\n</div>\n</section>')


def _moment(site: Site) -> str:
    """One full-width moment: the owner's own fact in very large words, over a wide photo or a field of colour."""
    c = site.c
    if not c.moment:
        return ""
    photo, note = "", ""
    if site.moment:
        photo = _img(site.moment, "moment__photo")
        note = "" if site.moment.owner else f'<p class="moment__note">{t(site.w["photos"])}</p>'
    if "about.html" not in site.pages and not _fresh(site):
        note = _features(_fresh_features(site)) + note
    link = f'<p class="actions">{_a("about.html", t(site.w["about"]), "button button--line")}</p>' if "about.html" in site.pages else ""
    return (f'<section class="moment moment--{"photo" if photo else "field"}">\n{photo}\n<div class="wrap">\n'
            f'<p class="moment__words" style="{_fit(c.moment, c.language)}">{t(c.moment)}</p>\n{link}\n{note}\n</div>\n</section>')


def _menu(site: Site, level: str = "h2") -> str:
    """The whole menu, group by group."""
    groups = site.c.groups
    jump = ""
    if len(groups) >= 3 and all(g.title for g in groups):
        jump = '<p class="jump">' + "".join(f'<a href="#group-{n}">{t(g.title)}</a>' for n, g in enumerate(groups, 1)) + "</p>"
    blocks = []
    for n, g in enumerate(groups, 1):
        title = g.title or site.c.items_title or site.w["menu"]
        plain = level == "h1" and len(groups) == 1 and title == site.w["menu"]  # the page's heading says it already
        blocks.append(f'<div class="group{" group--plain" if plain else ""}" id="group-{n}">\n<h2{" class=" + chr(34) + "sr" + chr(34) if plain else ""}>{t(title)}</h2>\n'
                      f'<div class="group__items">\n{_items(site, g.items, 4 if plain else 3)}\n</div>\n</div>')
    if level == "h1":
        top = f'<div class="title"><h1 style="--long:{_long(site.w["menu"])}">{t(site.w["menu"])}</h1></div>'
    else:
        top = ""
    return (f'<section class="section menu{" menu--page" if level == "h1" else ""}" id="menu">\n<div class="wrap">\n{top}{jump}\n\n'
            + "\n".join(blocks) + "\n</div>\n</section>")


def _rows(shapes_: list[float], best: float = 3.0) -> list[int]:
    """How many photos stand in each row, in their order: rows of about one height, and no photo alone under the others."""
    n = len(shapes_)
    cost, back = [0.0] + [float("inf")] * n, [0] * (n + 1)
    for end in range(1, n + 1):
        for start in range(max(0, end - 5), end):
            total = sum(shapes_[start:end])
            c = cost[start] + (total / best - 1) ** 2 + (1 if total < .6 * best else 0) + (.4 if end - start == 1 and n > 1 else 0)
            if c < cost[end]:
                cost[end], back[end] = c, start
    out = []
    while n:
        out.append(n - back[n])
        n = back[n]
    return out[::-1]


def _gallery(site: Site) -> str:
    """The owner's photos that have no other place, each whole or nearly so."""
    photos = site.gallery
    if not photos:
        return ""
    ratios = [max(.5, min(3.2, p.width / p.height)) for p in photos]
    # On a phone: pairs, with about every third photo across the whole width (the widest ones), and nobody left alone.
    across = max(-(-len(photos) // 3), sum(p.whole for p in photos))
    across += 0 if (len(photos) - across) % 2 == 0 else 1 if across == sum(p.whole for p in photos) else -1
    widest = sorted(range(len(photos)), key=lambda n: (not photos[n].whole, -ratios[n]))[:across]
    wide = [n in widest for n in range(len(photos))]
    rows, at = [], 0
    for n in _rows(ratios):
        figures = "".join(f'<figure{_cls(w and "wide", p.whole and "whole")} style="--r:{r:.3f}">{_img(p)}</figure>'
                          for p, w, r in list(zip(photos, wide, ratios))[at:at + n])
        rows.append(f'<div class="gallery__row">{figures}</div>')
        at += n
    title = site.w["gallery"]
    one = " gallery--one" if len(photos) == 1 else ""
    head = f'<div class="head"><h2 style="--long:{_long(title)}">{t(title)}</h2></div>\n' if not one else ""  # one photo needs no title
    return (f'<section class="section gallery{one}" id="gallery" aria-label="{t(title)}">\n<div class="wrap">\n{head}'
            f'<div class="gallery__rows">' + "\n".join(rows) + "</div>\n</div>\n</section>")


def _cls(*names) -> str:
    found = " ".join(x for x in names if x)
    return f' class="{found}"' if found else ""


def _mark(x: Logo, ground: str, area: float, tallest: int, widest: int, alt: str) -> str:
    """The logo's picture in its own proportions, on its plate when it needs one there."""
    w, h = logo.size(x, area, tallest, widest)
    img = f'<img class="brand__mark" src="{x.path}" width="{x.width}" height="{x.height}" style="--w:{w}px;--h:{h}px" alt="{t(alt)}" decoding="async">'
    under = logo.plate(x, ground)
    return f'<span class="brand__plate" style="--plate:{under}">{img}</span>' if under else img


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text).split()).casefold()


def _note(site: Site, p: Photo | None) -> str:
    return f'<p class="note">{t(site.w["photos"])}</p>' if p and not p.owner else ""


def _features(features: list[str]) -> str:
    return '<ul class="features">' + "".join(f"<li>{t(f)}</li>" for f in features) + "</ul>" if features else ""


def _place(site: Site, paragraphs: list[str], features: list[str], title: str, action: str = "") -> str:
    """The section about the place: its photo beside the words, or the words large on their own."""
    photo = f'<figure class="place__photo">{_img(site.place)}</figure>' if site.place else ""
    return (f'<section class="section place {"place--photo" if photo else "place--words"}" id="about">\n<div class="wrap place__grid">\n{photo}\n'
            f'<div class="place__words">\n<h2 style="--long:{_long(title)}">{t(title)}</h2>\n'
            + "".join(f"<p>{t(p)}</p>" for p in paragraphs)
            + f'\n{_features(features)}{action}\n{_note(site, site.place)}\n</div>\n</div>\n</section>')


def _fresh(site: Site) -> list[str]:
    """The paragraphs that add something to the moment's words: one that mostly repeats them is left out."""
    said = set(_plain(site.c.moment).split())
    return [p for p in site.c.about if len(said & set(_plain(p).split())) < .6 * len(set(_plain(p).split()))]


def _fresh_features(site: Site) -> list[str]:
    """The short facts the moment doesn't say already, in any order of words."""
    said = _stems(site.c.moment)
    return [f for f in site.c.features if not _stems(f) <= said] if said else site.c.features


def _stems(text: str) -> set[str]:
    """The words by their first letters: "երեկոներին" and "երեկո" are one."""
    return {w[:4] if len(w) > 4 else w for w in _plain(text).split()}


def _about_home(site: Site) -> str:
    """The home page's part about the place. What the moment already says is not said again."""
    c = site.c
    fresh = _fresh(site)
    title = c.about_title or site.w["about"]
    if "about.html" in site.pages:  # the page says it all; here one thing and the way there
        if c.moment:
            return ""
        return _place(site, fresh[:1], [], title, f'<p class="actions">{_a("about.html", t(site.w["about"]), "button button--line")}</p>')
    if c.moment and not fresh:  # the moment carries the short facts: a title over two labels is a thin section
        return _place(site, [], [], title) if site.place_shown and not _fresh_features(site) else ""
    return _place(site, fresh, _fresh_features(site), title) if fresh or _fresh_features(site) else ""


def _about(site: Site) -> str:
    """The About page: a strong opening, the story, and the short facts as large tiles."""
    c = site.c
    title = c.about_title or site.w["about"]
    opening = (f'<section class="opening">\n<div class="wrap">\n<h1 style="{_fit(title, c.language)}"{_hyphens(title, c.language)}>{t(title)}</h1>\n'
               f'<p class="lead">{t(c.about[0])}</p>\n</div>\n</section>')
    photo = f'<figure class="place__photo">{_img(site.place)}</figure>' if site.place else ""
    story = (f'<section class="section place {"place--photo" if photo else "place--words"}">\n<div class="wrap place__grid">\n{photo}\n'
             f'<div class="place__words">' + "".join(f"<p>{t(p)}</p>" for p in c.about[1:])
             + f"{_actions(site)}{_note(site, site.place)}</div>\n</div>\n</section>")
    tiles = f'<section class="section facts">\n<div class="wrap">{_features(c.features)}</div>\n</section>' if c.features else ""
    return "\n".join(x for x in (opening, story, tiles) if x)


def _hours(site: Site) -> str:
    rows = "".join(f"<div><dt>{t(h.days)}</dt><dd>{_times(h.times)}</dd></div>" for h in site.c.hours)
    return f'<dl class="hours">{rows}</dl>'


def _contacts(site: Site) -> str:
    rows = []
    for kind, href, text in site.contacts:
        said = _ltr(text) if kind == "phone" else t(text)
        label = {"phone": site.w["call"], "email": site.w["email"]}.get(kind, "")
        rows.append(f'<li>{_a(href, (f"<span>{t(label)}</span> " if label else "") + said)}</li>')
    return f'<ul class="contacts">{"".join(rows)}</ul>'


def _visit(site: Site) -> str:
    """Address, hours and contact on the home page."""
    c, w = site.c, site.w
    heading = c.address or w["visit"]
    blocks = []
    if c.hours:
        blocks.append(f'<div class="visit__hours"><h3>{t(w["hours"])}</h3>{_hours(site)}</div>')
    if site.contacts:
        blocks.append(f'<div class="visit__contact"><h3>{t(w["contact"])}</h3>{_contacts(site)}</div>')
    go = f'<p class="actions">{_a(map_of(c), t(w["map"]), "button")}</p>' if c.address else ""
    address = f'<p class="eyebrow">{t(w["address"])}</p>\n' if c.address else ""
    return (f'<section class="section visit" id="visit">\n<div class="wrap">\n<div class="visit__card">\n<div class="visit__where">\n{address}'
            f'<h2 class="size-{_length(heading)}" style="--long:{_long(heading)}">{t(heading)}</h2>\n{go}\n</div>\n'
            + (f'<div class="visit__facts">{"".join(blocks)}</div>\n' if blocks else "") + "</div>\n</div>\n</section>")


def _visit_page(site: Site) -> str:
    """The Visit page: the address as its opening, then the hours, then the ways to reach the place."""
    c, w = site.c, site.w
    return (f'<section class="opening opening--address">\n<div class="wrap">\n<p class="eyebrow">{t(w["address"])}</p>\n'
            f'<h1 style="{_fit(c.address)}">{t(c.address)}</h1>\n<p class="actions">{_a(map_of(c), t(w["map"]), "button")}</p>\n</div>\n</section>\n'
            f'<section class="section times">\n<div class="wrap split">\n<h2 style="--long:{_long(w["hours"])}">{t(w["hours"])}</h2>\n{_hours(site)}\n</div>\n</section>\n'
            f'<section class="section reach">\n<div class="wrap">\n<h2 style="--long:{_long(w["contact"])}">{t(w["contact"])}</h2>\n{_contacts(site)}\n</div>\n</section>')


def _header(site: Site, page: str) -> str:
    c, w = site.c, site.w
    links = "".join(
        f'<li><a href="{escape(site.href(p, a))}"{" aria-current=" + chr(34) + "page" + chr(34) if p == page else ""}>{t(x)}</a></li>'
        for p, a, x in site.nav())
    call = next((h for k, h, _ in site.contacts if k == "phone"), "")
    button = _a(call, t(w["call"]), "button button--header") if call else ""
    # One or two short links stay beside the name on a phone; more of them go behind a button.
    mark = site.logo_on(site.head_ground(page))
    shown = "" if mark and mark.says_name else c.name
    short = len(site.nav()) <= 2 and (9 if mark else 0) + len(shown) + sum(len(x) for _, _, x in site.nav()) <= 22
    nav = ""
    if links and short:
        nav = f'<nav class="nav nav--row" aria-label="{t(w["pages"])}"><ul>{links}</ul></nav>'
    elif links:
        if call:
            links += f'<li class="nav__call">{_a(call, t(w["call"]))}</li>'
        nav = (f'<nav class="nav" aria-label="{t(w["pages"])}"><button type="button" class="nav__button" popovertarget="site-menu" '
               f'aria-label="{t(w["pages"])}"><span aria-hidden="true"></span></button><ul id="site-menu" popover>{links}</ul></nav>')
    long = " brand--long" if len(shown) > (16 if mark else 22) else ""
    if shape.word_width(escape(shown)) > 9:  # one very long word
        long += " brand--word"
    name = t(shown)
    if mark:
        long += " brand--logo" + (" brand--stack" if name and mark.width > 2 * mark.height else "")
        name = _mark(mark, site.head_ground(page), 9800, 84, 250, "" if shown else c.name) + (f"<span>{name}</span>" if name else "")
    return (f'<a class="skip" href="#main">{t(w["skip"])}</a>\n<header class="site-header{" site-header--row" if short else ""}">\n<div class="wrap">\n'
            f'<a class="brand{long}" style="--long:{_long(c.name)}" href="index.html">{name}</a>\n{nav}\n{button}\n</div>\n</header>')


def _footer(site: Site) -> str:
    c = site.c
    lines = []
    if c.address:
        lines.append(f"<li>{t(c.address)}</li>")
    lines += [f"<li>{t(h.days)}: {_times(h.times)}</li>" for h in c.hours]
    lines += [f"<li>{_a(h, _ltr(x) if k == 'phone' else t(x))}</li>" for k, h, x in site.contacts]
    facts = f'<ul>{"".join(lines)}</ul>' if lines else ""
    pages = "".join(f'<li><a href="{escape(site.href(p, a))}">{t(x)}</a></li>' for p, a, x in site.nav())
    nav = f"<ul>{pages}</ul>" if pages else ""
    mark, ground = site.logo_on(site.colours["deep"]), site.colours["deep"]
    small = f'<p class="foot__logo">{_mark(mark, ground, 21000, 130, 340, "")}</p>\n' if mark and not mark.says_name else ""
    end = (f'<p class="foot__logo foot__logo--name">{_mark(mark, ground, 90000, 240, 620, c.name)}</p>' if mark and mark.says_name else
           f'<p class="wordmark" style="--long:{_long(c.name)};--chars:{max(6, len(c.name))}">{t(c.name)}</p>')
    return f'<footer class="site-footer">\n<div class="wrap">\n{small}<div class="foot">{facts}{nav}</div>\n{end}\n</div>\n</footer>'


def _page(site: Site, page: str, title: str, body: str) -> str:
    c = site.c
    lang = code(c.language)
    *_, fonts = looks.fonts(c.look, c.language)
    about = c.intro or ". ".join(x.strip(" .") for x in (c.headline, c.kind) if x)
    meta = f'<meta name="description" content="{t(about)}">\n' if about else ""
    return (f'<!DOCTYPE html>\n<html lang="{t(c.language)}" dir="{"rtl" if lang in RTL else "ltr"}">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f"<title>{t(title)}</title>\n{meta}"
            '<link rel="preconnect" href="https://fonts.googleapis.com">\n'
            f'<link rel="stylesheet" href="{escape(fonts)}">\n'
            '<link rel="stylesheet" href="base.css">\n<link rel="stylesheet" href="styles.css">\n</head>\n'
            f'<body class="look-{c.look} page-{page.removesuffix(".html")}">\n{_header(site, page)}\n<main id="main">\n{body}\n</main>\n{_footer(site)}\n</body>\n</html>\n')


def _styles(c: FoodContent) -> str:
    head, body, weight, spacing, _ = looks.fonts(c.look, c.language)
    colours = "".join(f"  --{k}: {v};\n" for k, v in looks.palette(c.look, c.colour, c.tone).items() if "field" not in k)  # the field follows the accent (food.css)
    generic = "serif" if head in ("Fraunces", "Cormorant Garamond", "Lora", "Playfair Display", "Noto Serif Armenian", "Markazi Text") else "sans-serif"
    return (f'/* This site\'s colours and fonts. */\n:root {{\n{colours}  --font-heading: "{head}", {generic};\n'
            f'  --font-body: "{body}", system-ui, sans-serif;\n  --heading-weight: {weight};\n  --heading-spacing: {spacing};\n}}\n')


def render(content: FoodContent, *, guest: bool = False) -> list[SiteFile]:
    """The site's text files. Its pictures are the ones `content.photos` names; `shown_photos` says which are used."""
    site = Site(content, guest)
    several = len(site.pages) > 1
    home = [_hero(site)]
    if site.items:
        home.append(_highlights(site) if "menu.html" in site.pages else _menu(site))
    home.append(_moment(site))
    if site.has_about:
        home.append(_about_home(site))
    elif site.place:
        home.append(f'<section class="section photo-only"><div class="wrap"><figure>{_img(site.place)}</figure>'
                    f'{_note(site, site.place)}</div></section>')
    home.append(_gallery(site))
    if site.has_visit:
        home.append(_visit(site))
    home = [x for x in home if x]
    files = {"index.html": _page(site, "index.html", content.name, "\n".join(home))}
    if several:
        if "menu.html" in site.pages:
            if site.opener:
                site.item_photo[site.opener.name] = site.opener.photo
            files["menu.html"] = _page(site, "menu.html", f"{site.w['menu']} — {content.name}", _menu(site, "h1"))
        if "about.html" in site.pages:
            files["about.html"] = _page(site, "about.html", f"{site.w['about']} — {content.name}", _about(site))
        if "find-us.html" in site.pages:
            files["find-us.html"] = _page(site, "find-us.html", f"{site.w['visit']} — {content.name}", _visit_page(site))
    files["base.css"] = f"{MARK}\n{CSS}"
    files["styles.css"] = _styles(content)
    return [SiteFile(path=p, content=c) for p, c in files.items()]


def shown_photos(files: list[SiteFile], content: FoodContent) -> list[str]:
    """The pictures the pages show: only these are sent with the site."""
    written = "".join(f.content for f in files if f.path.endswith(".html"))
    return [p.path for p in [*content.photos, *content.logos] if f'src="{p.path}"' in written]
