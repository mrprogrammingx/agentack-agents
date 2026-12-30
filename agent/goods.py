"""Product cards with photos on a new site of a business that sells items. Code writes them, after every check.

Each product has its own photo that shows that product, or a clean card without one, never a stand-in. What the owner
didn't give (the products, their prices, the photos) is marked in one plain line that the Edit tool can change.
A photo of the site is shown once: only a product's own photo comes back, on the home page and the menu."""

import base64
import html as html_lib
import io
import re

from PIL import Image, ImageOps

from agent import examples, quality, structure
from agent.checks import extension
from agent.schemas import SiteFile

MAX_PHOTOS, ON_HOME, MAX_EXAMPLES, MAX_BYTES, SIZE = 8, 4, 4, 60_000, (640, 480)
# language -> the line over cards with stock photos; over cards the owner named nothing of
NOTES = {
    "en": ("Example photos", "Example products and photos"),
    "fa": ("عکس‌ها نمونه‌اند", "محصولات و عکس‌ها نمونه‌اند"),
    "ar": ("الصور أمثلة", "منتجات وصور للتوضيح"),
    "ru": ("Фото для примера", "Примеры товаров и фото"),
    "hy": ("Լուսանկարներն օրինակ են", "Ապրանքների և լուսանկարների օրինակներ"),
    "es": ("Fotos de ejemplo", "Productos y fotos de ejemplo"),
    "fr": ("Photos d’exemple", "Produits et photos d’exemple"),
    "de": ("Beispielfotos", "Beispiele für Produkte und Fotos"),
}
examples._LINES.update({" ".join(words.split()).casefold(): kind for pair in NOTES.values() for words, kind in zip(pair, ("photos", "photos"))})


def thumb(data: bytes) -> bytes:
    """One size and shape for every card, small enough for a phone."""
    with Image.open(io.BytesIO(data)) as img:
        small = ImageOps.fit(img.convert("RGB"), SIZE, Image.Resampling.LANCZOS)
    for quality in (72, 62, 52, 42, 32):
        out = io.BytesIO()
        small.save(out, "WEBP", quality=quality, method=4)
        if out.tell() <= MAX_BYTES:
            break
    return out.getvalue()


def _look(data: bytes) -> int:
    """A photo's rough picture, to tell the same one saved twice (a site photo found again for a product)."""
    with Image.open(io.BytesIO(data)) as img:
        small = list(ImageOps.fit(img.convert("L"), (8, 8), Image.Resampling.LANCZOS).getdata())
    mean = sum(small) / len(small)
    return sum(1 << i for i, v in enumerate(small) if v > mean)


def _pages(files):
    """The pages, the home page first, then the menu."""
    order = {"index.html": 0, "products.html": 1}
    return sorted((f for f in files if f.encoding == "utf8" and extension(f.path) == "html"), key=lambda f: order.get(f.path, 2))


def _lists(html, names=frozenset()):
    """The lists of things for sale: with a price, or mostly of the plan's products. A list of features is neither."""
    out = []
    for lst in structure.tree(html).walk():
        if lst.tag != "ul" or "menu" not in lst.classes or "goods" in lst.classes:
            continue
        rows = _rows(html, lst)
        if rows and (any(price for _, price in rows) or 2 * sum(_plain(name) in names for name, _ in rows) >= len(rows)):
            out.append(lst)
    return out


def _rows(html, lst):
    """(name, price) of each item, as written."""
    out = []
    for li in lst.children:
        name, price = (next((n for n in li.walk() if c in n.classes), None) for c in ("menu__name", "menu__price"))
        if name is not None:
            out.append((html[name.inner:name.close].strip(), html[price.inner:price.close].strip() if price is not None else ""))
    return out


def _plain(text):
    return " ".join(html_lib.unescape(re.sub(r"<[^>]*>", " ", text)).split()).casefold()


def _cards(rows, photos, texts):
    out, bare = [], []
    for name, price in rows:
        path = photos.get(_plain(name))
        image = (f'<img src="{path}" width="{SIZE[0]}" height="{SIZE[1]}" alt="{html_lib.escape(html_lib.unescape(re.sub(r"<[^>]*>", "", name)))}" '
                 'loading="lazy" decoding="async">') if path else ""
        cost = f'<span class="menu__price">{price}</span>' if price else ""
        text = texts.get(_plain(name), "")
        about = f'<span class="menu__desc">{html_lib.escape(text)}</span>' if text and not path else ""
        (out if path else bare).append(f'<li class="good {"good--photo" if path else "good--plain"}">{image}<div class="menu__line"><span class="menu__name">{name}</span>{about}{cost}</div></li>')
    lists = (('menu goods', out), ('menu goods goods--plain', bare))  # those without a photo: a list below the cards
    return "".join(f'<ul class="{names}">{"".join(items)}</ul>' for names, items in lists if items)


def _example_price(at, said, lang):
    t = examples._T.get(lang, examples._T["en"])
    form = next((f for pattern, f in examples._CURRENCY if pattern.search(said)), t[8]) if lang == "en" else t[8]
    return form.format((4, 6, 8, 12)[at % 4])


def place(files: list[SiteFile], plan, said: str, find) -> list[SiteFile]:
    """The site with product cards. `find(name, query)` gives a photo of that product, or None. Unchanged when there is
    nothing to show, or when they are there already."""
    pages = _pages(files)
    if not pages or any('class="menu goods' in f.content for f in pages):
        return files
    lang = (plan.language or "en").split("-")[0].lower()
    notes = NOTES.get(lang, NOTES["en"])
    queries = {p.name.casefold(): p.query for p in plan.products}
    texts = {p.name.casefold(): p.text.strip() for p in plan.products if p.text.strip() and not quality.unprovided_claims(
        [SiteFile(path="index.html", content=f"<p>{html_lib.escape(p.text)}</p>")], quality.plain(said))}
    named: dict[str, tuple[str, str]] = {}
    for f in pages:
        for lst in _lists(f.content, queries):
            for name, price in _rows(f.content, lst):
                named.setdefault(_plain(name), (name, price))
    made_up = not named
    if made_up:
        if any('class="products"' in f.content for f in pages) or not plan.products or examples.refused(said) or plan.style == "event":
            return files
        named = {p.name.casefold(): (html_lib.escape(p.name), _example_price(i, said, lang))
                 for i, p in enumerate(plan.products[:MAX_EXAMPLES])}
    keys = list(named)[:MAX_PHOTOS]
    shown = [_look(thumb(base64.b64decode(f.content))) for f in files if f.encoding == "base64" and f.path.startswith("images/stock-")]

    def repeats(data: bytes) -> bool:
        look = _look(thumb(data))
        return any(bin(look ^ other).count("1") <= 6 for other in shown)

    found = find.many([(named[k][0], queries.get(k, named[k][0])) for k in keys], repeats) if hasattr(find, "many") else [
        find(html_lib.unescape(named[k][0]), queries.get(k, named[k][0])) for k in keys]
    photos, added = {}, []
    for key, data in zip(keys, found):
        if data and not repeats(data):
            shown.append(_look(thumb(data)))
            path = f"images/item-{len(added) + 1}.webp"
            added.append(SiteFile(path=path, content=base64.b64encode(thumb(data)).decode(), encoding="base64"))
            photos[key] = path
    if 2 * len(photos) < len(keys):  # mostly without: a clean price list, as built, beats a few pictures
        photos, added = {}, []
        if not made_up:
            return files
    note = notes[1] if made_up else notes[0]
    line = f'<p class="example-note">{note}</p>\n' if note else ""
    if made_up:  # the prices are examples too, under the line the rest of the site already knows
        line += f'<p class="example-note">{examples._T.get(lang, examples._T["en"])[6]}</p>\n'
    out = {}
    several = any(f.path == "products.html" for f in pages)
    for f in pages:
        html, home = f.content, f.path == "index.html" and several
        if made_up:
            if f.path == "index.html":
                out[f.path] = _insert(html, line + _cards(list(named.values()), photos, texts))
            continue
        edits, done = [], False
        for lst in _lists(html, queries):
            rows = _rows(html, lst)
            if home:  # a few, the ones with a photo first
                rows = sorted(rows + [v for v in named.values() if _plain(v[0]) not in {_plain(n) for n, _ in rows}], key=lambda r: _plain(r[0]) not in photos)[:ON_HOME]
            box = next((p for p in structure._ancestors(lst) if "menu-show" in p.classes), lst)
            # The list's own heading and notes stay; the photo beside it goes, so no picture stands twice.
            keep = "".join(html[n.start:n.end] for n in box.walk() if n is not box and ("example-note" in n.classes or "section__head" in n.classes))
            edits.append((box.start, box.end, keep + ("" if done else line) + _cards(rows, photos, texts)))
            done = True
        if edits:
            out[f.path] = structure.splice(html, sorted(edits))
    if not out:
        return files
    files = [f.model_copy(update={"content": out[f.path]}) if f.path in out else f for f in files]
    return distinct(_without_find_us_block(files) + added)


def _insert(html, block):
    """Where the home page is thinnest: in place of a section of one lonely tile, else after the first screen."""
    root = structure.tree(html)
    main = root.find("main")
    if main is None:
        return html
    sections = structure.top_sections(main)
    if not sections:
        return html
    section = f'<section class="section"><div class="container">{block}</div></section>\n'
    lonely = next((s for s in sections[1:] if any("tiles" in n.classes and len(n.children) < 2 for n in s.walk())), None)
    at = (sections[0].end, sections[0].end)
    if lonely is not None:  # its heading stays over the cards
        head = next((n for n in lonely.walk() if "section__head" in n.classes), None)
        if head is not None:
            section = f'<section class="section"><div class="container">{html[head.start:head.end]}\n{block}</div></section>\n'
        at = (lonely.start, lonely.end)
    return structure.splice(html, [(*at, section)])


def _without_find_us_block(files):
    """The home page's "come and find us" block goes when the first screen and the footer give the address already."""
    out = []
    for f in files:
        if f.path == "index.html" and any(x.path == "find-us.html" for x in files):
            root = structure.tree(f.content)
            main, footer = root.find("main"), root.find("footer")
            sections = structure.top_sections(main) if main is not None else []
            for s in sections[1:]:
                nodes = list(s.walk())
                if not any(n.tag == "a" and n.attrs.get("href") == "find-us.html" for n in nodes) or any(n.tag == "ul" and "menu" in n.classes for n in nodes):
                    continue
                hero = _plain(f.content[sections[0].start:sections[0].end])
                foot = _plain(f.content[footer.start:footer.end]) if footer is not None else ""
                said = _plain(f.content[s.start:s.end])
                street = re.findall(r"\d+ (?:[^\W\d_]+ ){1,3}(?:street|road|avenue|lane|square)", said)
                if street and all(x in hero and x in foot for x in street):
                    f = f.model_copy(update={"content": structure.splice(f.content, [(s.start, s.end, "")])})
                break
        out.append(f)
    return out


def distinct(files: list[SiteFile]) -> list[SiteFile]:
    """Each photo of the site once: a second showing takes a photo not shown yet, else its place closes up. Product
    photos are their product's and stay. Pictures no page shows are not sent."""
    pages = _pages(files)
    written = " ".join(f.content for f in files if f.encoding == "utf8")
    spare = [f.path for f in files if f.encoding == "base64" and f.path.startswith("images/stock-") and f.path not in written]
    seen: set[str] = set()
    out = {}
    for f in pages:
        html, edits = f.content, []
        for img in [n for n in structure.tree(html).walk() if n.tag == "img"]:
            src = img.attrs.get("src") or ""
            if not src.startswith("images/stock-"):
                continue
            if src not in seen:
                seen.add(src)
                continue
            if spare:
                path = spare.pop(0)
                seen.add(path)
                edits.append((img.start, img.end, re.sub(r'\balt="[^"]*"', 'alt=""', html[img.start:img.end]).replace(src, path)))
                continue
            box = img
            while box.parent is not None and box.parent.tag in ("figure", "picture", "div", "section") and "container" not in box.parent.classes \
                    and len(box.parent.children) == 1 and not _plain(html[box.parent.inner:box.parent.close]):
                box = box.parent
            edits.append((box.start, box.end, ""))
            split = box.parent
            if split is not None and any(c.startswith("split") for c in split.classes):
                tag = html[split.start:split.inner]
                edits.append((split.start, split.inner, re.sub(r"\s*\bsplit(?:--\w+)?\b", "", tag)))
        if edits:
            out[f.path] = structure.splice(html, sorted(edits))
    files = [f.model_copy(update={"content": out[f.path]}) if f.path in out else f for f in files]
    written = " ".join(f.content for f in files if f.encoding == "utf8")
    return [f for f in files if not (f.encoding == "base64" and f.path.startswith("images/") and f.path not in written)]
