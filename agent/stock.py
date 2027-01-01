"""Stock photos from Pixabay (or Pexels), for a new site whose person sent no photos of their own.

Both licences allow free use, commercial included, without attribution (not selling the photos
unaltered, not implying endorsement). Pixabay's API terms ask apps to download images rather than
hotlink them, which is what happens here: the code picks real photos from the API (the model never
guesses an address); each is downloaded, stripped of metadata, resized and saved as WebP in the site
like the person's own images, so nothing loads from the stock site at visit time.
Before a photo is used, a vision model (the Reviewer's) is asked whether it fits the business and the
search (a dentist site once got a photo of makeup brushes): one that doesn't is skipped for the next
candidate, and with none that fit the site gets fewer photos, never a wrong one. The same question asks for the
season, the hour and the mood (a Christmas party once opened on pink roses in daylight); off_season turns down the
plain cases by their tags first. At most MAX_FIT_CHECKS per build and MAX_PER_SEARCH per search. A photo nobody looked
at (the model errored, or the checks ran out) is used only when its tags name what was searched for, and never as a
first screen: a site whose first search finds nothing gets a drawn first screen instead (NOT_FIRST).
Two cheap filters in code come first, before any vision question: a picture that is mostly text or signs
(agent/images.text_heavy) is skipped, and so is one whose library tags name lettering, a sign or a brand, or, for a
shop, goods of a kind it doesn't sell (a clothes rack on a grocery's site; off_kind). The vision question itself
says the same: no readable brands, labels, shop signs or foreign text as the main subject, no written words as a main
subject in any language ("Online Shopping" on a box), and only the kinds of goods the plan names (`categories`); a mood
shot of no particular goods fits. A shop with an About page gets one more search for it, within MAX_STOCK
(agent/pipeline.py, `roles`). A shop's first photo is its first screen: a shop or goods scene, never a laptop, a desk or
an "online shopping" concept (shop_hero_query rewrites such a search; DESK turns down photos tagged so).
Off when no key is set. Any failure means fewer photos, never a failed build.
"""

import base64
import contextvars
import hashlib
import logging
import io
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from urllib.parse import urlparse

import httpx
from PIL import Image

from agent.checks import Limits, extension, file_bytes
from agent.images import ImageError, ImageNote, _encode, _safe_name, text_heavy, too_dark
from agent.llm import image_block
from agent.schemas import PhotoFit, SiteFile

log = logging.getLogger(__name__)

MAX_STOCK = 8  # a shop with no products named: the store, then the photo grid (one per kind, or general shop photos)
MAX_DOWNLOAD_BYTES = 8 * 1024 * 1024
MAX_SITE = 6  # any other new site: the first screen and its sections
MAX_FIT_CHECKS = 18  # photos shown to the vision model per build; after that no more photos are taken
MAX_PER_SEARCH = 5  # of those, for one search: a hard one never uses up the checks of the others
NOT_FIRST = "; for a section, not the first screen"  # in a photo's role, when the first screen's own search found none
CHECK_PX = 512  # the photo is shown to the vision model this large (longest side)
Fits = Callable[[bytes, str], bool | None]  # (encoded photo, search) -> does it fit the site? None: nobody looked
# Never a stock logo, a brand or a person's likeness standing in for the business's own.
_BLOCKED = re.compile(r"\b(logo|brand|trademark|selfie|portrait of)\b", re.I)
# Library tags that say the picture is about its lettering: a sign, a label, a brand, an advert.
_LETTERING = re.compile(
    r"\b(?:logo|logos|brand|brands|branded|trademark|signage|signboard|shop sign|store sign|neon sign|lettering|"
    r"label|labels|text|texts|typography|font|advertis\w*|billboard|poster|packaging|newspaper|menu board|"
    r"words?|letters?|alphabet|inscription|slogan|quotes?|quotation|headline|caption|message|writing|written|"
    r"handwriting|calligraphy|chalkboard|blackboard|letterboard|lightbox|scrabble|sign|signs|"
    r"online shopping|e-?commerce|concept)\b", re.I)
# Tags of a picture that shows a named work of someone else's: on an illustrator's page it reads as theirs.
_OTHERS_WORK = re.compile(r"\b(?:book covers?|magazines?|novels?|exhibition|art gallery|museum|mural|comics?|masterpiece)\b", re.I)
# Kinds of goods a stock photo can show. A photo tagged with one is about those goods, and on a shop that names
# other kinds it suggests something the shop doesn't sell. Each kind: the words that name it in tags, and the
# words in the plan that say the shop does sell it.
_KINDS = {
    "clothes": r"cloth(?:es|ing)|fashion|apparel|garments?|dress(?:es)?|shirts?|t-shirts?|jeans|jackets?|coats?|clothes ?rack|hangers?|boutique|wardrobe",
    "shoes": r"shoes?|sneakers?|boots|footwear|heels",
    "jewellery": r"jewel(?:le)?ry|necklaces?|earrings?|bracelets?",
    "cosmetics": r"cosmetics?|make-?up|lipsticks?|perfumes?|nail polish",
    "alcohol": r"wine|beer|liquor|whiske?y|vodka|alcohol|cocktails?",
    "tobacco": r"cigarettes?|tobacco|cigars?",
    "electronics": r"electronics?|laptops?|smartphones?|computers?|headphones?|televisions?",
    "furniture": r"furniture|sofas?|armchairs?|couch",
    "toys": r"toys?|teddy",
    "books": r"books?|bookshop|bookstore|library",
    "flowers": r"flowers?|bouquets?|florist",
}
# Trades a photo's tags can name that look alike to a search and never to a customer: a hair salon for women opened with a
# comb in close-up and a dark barber shop. Each: the words in the tags, and the words of a business that is one.
_TRADES = {
    "barber": (r"barbers?|barber ?shop|beards?|shav(?:e|es|ing)|razors?|mustaches?", r"barbers?|barber ?shops?|beards?|shav(?:e|es|ing)|m[ea]n['’]?s|gentlem[ea]n"),
    "tattoo": (r"tattoos?|tattooing|tattooist", r"tattoos?|tattooing"),
    "surgery": (r"surgery|surgeons?|surgical|operating (?:room|theatre)", r"surgery|surgeons?|surgical|hospital"),
    "electrician": (r"electricians?|electrical wiring|fuse ?box", r"electric\w*"),
    "mechanic": (r"mechanics?|car repair|auto repair|engine repair", r"mechanics?|cars?|autos?|garage|motor\w*|bikes?|bicycles?"),
    "butcher": (r"butchers?|butchery|slaughter\w*", r"butchers?|butchery|meat"),
    "nightclub": (r"night ?clubs?|disco|rave|festival crowd", r"night ?clubs?|disco|clubs?|festivals?|dj"),
    "pole dance": (r"striptease|lingerie|bikini", r"lingerie|bikinis?|swimwear"),
}
# A shop's first screen shows the shop or its goods: never a computer, a desk or an online-shopping concept.
DESK = re.compile(
    r"\b(?:laptops?|notebook computers?|computers?|pc|desks?|desktops?|keyboards?|mouse|monitors?|screens?|workspaces?|"
    r"workplaces?|workstations?|office|home office|typing|online|internet|e-?commerce|web ?shop|webshop|credit cards?|"
    r"technology|digital|website)\b", re.I)
SHOP_HERO = "shop shelves with goods"
# A shop whose person named no kinds of goods: its grid shows the shop itself, never invented kinds.
GENERAL_SHOP = ("store shelves with goods", "wrapped gift packaging", "shop counter", "small shop interior",
                "paper shopping bags", "goods on display table")


# What a photo of a common kind of goods is tagged with, and the plain search that finds one. A live shop's search
# "handmade candle making workshop" found only pottery, guitars and a forge; the pottery fitted the shop, was saved as
# "candle-making" and stood on the Candles tile.
_GOODS = {
    "candles": r"candles?|candlelight|tea ?lights?|tealights?|candle[- ]making",
    "ceramics": r"ceramics?|pottery|potters?|clay|earthenware|stoneware|porcelain|mugs?",
    "flowers": r"flowers?|floral|bouquets?|blossoms?|florist",
    "gift boxes": r"gifts?(?![- ]?cards?)|gift[- ]?box(?:es)?|presents?|gift[- ]wrap\w*",
    "soap": r"soaps?", "jewellery": r"jewel(?:le)?ry|necklaces?|earrings?|bracelets?|rings?",
    "bread": r"bread|loaf|loaves|baguettes?|sourdough", "cakes": r"cakes?|cupcakes?", "cheese": r"cheeses?",
    "coffee": r"coffee(?! ?tables?)|espresso", "tea": r"tea(?![- ]?(?:lights?|candles?|towels?))|teapot", "honey": r"honey|honeycomb|beekeep\w*",
    "leather bags": r"leather|handbags?|bags?|purses?|wallets?", "rugs": r"rugs?|carpets?|kilims?",
    "toys": r"toys?|teddy|dolls?", "books": r"books|bookshop|bookstore", "plants": r"houseplants?|potted plants?|succulents?",
}
# A photo for one occasion: after the others, unless the search is for it.
_OCCASION = re.compile(r"\b(?:christmas|xmas|advent|easter|halloween|valentines?|birthday|wedding|church|memorial|vigil|funeral)\b", re.I)
# Times of the year a photo's tags or a site's words can name. A photo tagged with one the site is not about, and with
# none it is about, is the wrong picture for it.
_SEASONS = {
    "winter": r"christmas|xmas|advent|santa|new year'?s?(?: eve)?|winter|snow\w*|frost\w*|fir tree|mistletoe|gingerbread",
    "spring": r"spring|easter|blossoms?|tulips?|daffodils?|cherry blossom",
    "summer": r"summer|beach|sunbath\w*|sunflowers?|swimming|tropical",
    "autumn": r"autumn|fall leaves|halloween|pumpkins?|harvest|thanksgiving",
}
_SEASON_RE = {k: re.compile(rf"\b(?:{v})\b", re.I) for k, v in _SEASONS.items()}


def seasons(words: str) -> set[str]:
    return {k for k, pattern in _SEASON_RE.items() if pattern.search(words)}


# Shown only when the owner spoke of the holiday: a flower stall's page got a poinsettia in any season.
_HOLIDAY = re.compile(r"\b(?:christmas|xmas|advent|santa|poinsettia\w*|mistletoe|easter|halloween|jack[- ]o[- ]lantern|valentines?(?:'s)?(?: day)?)\b", re.IGNORECASE)


def holiday(tags: str, asked: str) -> bool:
    """The photo shows a holiday the owner's words (`asked`) never named."""
    named = {m.group(0).lower()[:5] for m in _HOLIDAY.finditer(asked)}
    return any(m.group(0).lower()[:5] not in named and not (m.group(0).lower().startswith(("poins", "santa", "mistl", "adven", "xmas")) and "chris" in named)
               for m in _HOLIDAY.finditer(tags))


def off_season(tags: str, wanted: str) -> bool:
    """The site's words (`wanted`) name a season and the photo's tags name only others."""
    own, seen = seasons(wanted), seasons(tags)
    return bool(own and seen) and not own & seen


def tags_name(query: str, tags: str) -> bool:
    """At least half the words of a search are among a photo's tags."""
    words = {w[:5] for w in re.findall(r"[a-z]{4,}", query.lower())}
    return bool(words) and 2 * len(words & {w[:5] for w in re.findall(r"[a-z]{4,}", tags.lower())}) >= len(words)


_GOODS_RE = {k: re.compile(rf"\b(?:{v})\b", re.I) for k, v in _GOODS.items()}


def goods(words: str) -> list[str]:
    """The common kinds of goods these words (a search, a tile's name, a photo's tags) name."""
    return [k for k, pattern in _GOODS_RE.items() if pattern.search(words)]


def missing_goods(queries: list[str], words: str) -> list[str]:
    """A plain search for each kind of goods in the shop's `words` that no search but the first screen's is for."""
    return [k for k in goods(words) if not any(k in goods(q) for q in queries[1:])]


def _other_goods(query: str, tags: str) -> bool:
    """The search is for a kind of goods and the photo's tags don't name it."""
    named = goods(query)
    return bool(named) and not set(named) & set(goods(tags))


def shop_hero_query(query: str) -> str:
    """A shop's first-screen search: the Planner's, unless it names a computer, a desk or online shopping."""
    query = (query or "").strip()
    return SHOP_HERO if not query or DESK.search(query) else query


_KIND_RE = {k: re.compile(rf"\b(?:{v})\b", re.I) for k, v in _KINDS.items()}


def off_kind(tags: str, categories: list[str] | tuple[str, ...], summary: str = "") -> str | None:
    """The kind of goods a photo's library tags name that the shop doesn't sell, or None. Only when the plan names
    the kinds it sells (`categories`): a kind counts as sold when those or the business's summary name it. A photo
    whose tags name no kind (a mood shot of a street or a counter) is never off."""
    if not categories:
        return None
    sold = " ".join([*categories, summary])
    for kind, pattern in _KIND_RE.items():
        if pattern.search(tags) and not pattern.search(sold):
            return kind
    return None


def other_trade(tags: str, business: str) -> str | None:
    """The trade a photo's tags name that this business is not, or None."""
    for trade, (named, own) in _TRADES.items():
        if re.search(rf"\b(?:{named})\b", tags, re.I) and not re.search(rf"\b(?:{own})\b", business, re.I):
            return trade
    return None


# One particular dish or snack: beside a business it says "this is what you get here".
_DISH = re.compile(
    r"\b(?:sandwich(?:es)?|burgers?|hamburgers?|pizzas?|sushi|steaks?|hot ?dogs?|french fries|tacos?|burritos?|kebabs?|pasta|spaghetti|lasagn[ae]|noodles|ramen|salads?|soups?|omelett?es?|"
    r"pancakes?|waffles?|croissants?|doughnuts?|donuts?|muffins?|cupcakes?|cakes?|pies?|cookies?|biscuits?|ice cream|toasts?|bagels?|curry|dumplings?|ribs|sausages?|ham|bacon|salmon|shrimps?|lobster|oysters?)\b", re.I)
_FACE = re.compile(r"\b(?:faces?|portraits?|headshots?|eyes?|smil(?:e|es|ing)|selfies?|model|beauty|freckles|lips|girl|boy|young woman|pretty woman|handsome)\b", re.I)
_SOMEBODY = re.compile(r"\b(?:wom[ae]n|m[ae]n|girls?|boys?|person|lady|guy|child(?:ren)?|couple|she|he|friends)\b(?:\W+\w+){0,4}?\W+(?:drink|sip|smil|look|laugh|eat|bit|tast|smell|gaz|enjoy)\w*", re.I)


def foreign_dish(words: str, said: str) -> str | None:
    """The dish these words (a photo's tags, or what the check saw) name and the owner (`said`) never did."""
    def stem(w: str) -> str:
        return re.sub(r"(?:es|s)$", "", w.lower())

    told = {stem(w) for w in re.findall(r"[a-z]+", said.lower())}
    return next((m[0] for m in _DISH.finditer(words) if not {stem(w) for w in m[0].split()} & told), None)


def near_face(words: str) -> bool:
    """A description or tags of somebody's face close up ("Woman drinking from a white cup")."""
    return bool(_FACE.search(words) or _SOMEBODY.search(words))


def _alike(one: str, other: str) -> bool:
    """Two photos with mostly the same library tags."""
    a, b = (set(re.findall(r"\w+", t.lower())) for t in (one, other))
    return bool(a and b) and len(a & b) >= 0.6 * min(len(a), len(b))


def _colours(data: bytes) -> list[float]:
    """How much of a picture each of 216 colours fills; nothing for one that is mostly a single colour (a cup on white), which
    says little of the scene, or that doesn't open."""
    try:
        small = Image.open(io.BytesIO(data)).convert("RGB").resize((96, 96))
    except (OSError, ValueError):
        return []
    out = [0] * 216
    for n, (r, g, b) in small.getcolors(96 * 96):
        out[r * 6 // 256 * 36 + g * 6 // 256 * 6 + b * 6 // 256] += n
    return [n / 9216 for n in out] if max(out) <= 9216 // 2 else []


SAME_SHOOT = .9  # two pictures of one shoot share .95 and more of their colours, different ones of our sites at most .87


def same_shoot(one: list[float], other: list[float]) -> bool:
    """The same cup on the same table, once from the left and once from the right (a live café showed it twice)."""
    return sum(map(min, one, other)) >= SAME_SHOOT


class Stock:
    """Base: `_find(query)` returns candidate (photo URL, alt text) pairs, best first; the rest is shared.
    A photo already used for another query is skipped, so a site never shows the same picture twice."""

    PHOTO_HOSTS: tuple[str, ...] = ()

    def __init__(self, api_key: str, *, timeout: float = 10.0, transport: httpx.BaseTransport | None = None):
        self._http = httpx.Client(timeout=timeout, transport=transport, follow_redirects=False)
        self._key = api_key

    def _find(self, query: str) -> list[tuple[str, str]]:
        raise NotImplementedError

    def photos(
        self, queries: list[str], limits: Limits, existing: list[SiteFile] | None = None, fits: Fits | None = None,
        categories: list[str] | None = None, summary: str = "", roles: list[str] | None = None, shop: bool = False,
        workers: int = 1, bright: bool = False, asked: str | None = None,
    ) -> list[tuple[SiteFile, ImageNote]]:
        """Up to MAX_STOCK photos, one per query, as images/stock-<query>.webp within the images budget.
        With `fits`, a photo it turns down is skipped for the query's next candidate. Before that, in code: a
        candidate that is mostly text, tagged as lettering or a brand, or (with `categories`, a shop's kinds of
        goods) tagged as goods it doesn't sell is skipped too (off_kind). `shop`: the first query is a shop's first
        screen, so a photo tagged as a computer, a desk or online shopping (DESK) is skipped for it. A photo whose
        tags don't name the goods searched for is skipped; only a shop's first screen may show it, and then its file is
        named after its tags, since the Builder and autofix.fill_tiles go by that name. `roles`: the role a query's photo is given
        instead of "stock photo of …" (the About page's extra search), by position; empty keeps the default. `bright`: a light site, where no photo may be dark, not only the first."""
        roles = roles or []
        kept = [(q.strip()[:60], roles[n] if n < len(roles) else "") for n, q in enumerate(queries)
                if q.strip() and not _BLOCKED.search(q)][:MAX_STOCK]
        queries = [q for q, _ in kept]
        budget = limits.max_images_bytes - sum(file_bytes(f) for f in existing or [] if f.encoding == "base64")
        out: list[tuple[SiteFile, ImageNote]] = []
        taken: set[str] = {f.path for f in existing or []}
        used_urls: set[str] = set()
        used_alts: list[str] = []
        used_data: set[str] = set()  # the same picture can sit at two addresses
        used_looks = [_colours(base64.b64decode(f.content)) for f in existing or [] if f.encoding == "base64" and extension(f.path) in ("webp", "jpg", "jpeg", "png")]
        first_found = False
        lock = Lock()

        def look(i: int, share: int):
            try:
                return self._one(queries[i], share, used_urls, used_data, fits, categories or [], summary,
                                 hero=shop and i == 0, used_alts=used_alts, first=i == 0, lock=lock, bright=bright, asked=asked, used_looks=used_looks)
            except (httpx.HTTPError, ImageError, ValueError, KeyError, TypeError) as exc:
                log.info("stock.skip reason=%s", type(exc).__name__)
                return None

        # The first screen's photo first, on its own: it has the pick. The others are looked for side by side (`workers`).
        ahead: dict[int, object] = {}
        if workers > 1 and len(queries) > 2 and budget // len(queries) >= 10_000:
            share = min(limits.max_image_bytes, budget // len(queries))
            ahead[0] = look(0, share)
            if ahead[0]:
                used_alts.append(ahead[0][2])
            with ThreadPoolExecutor(max_workers=workers) as pool:
                jobs = {i: pool.submit(contextvars.copy_context().run, look, i, share) for i in range(1, len(queries))}
                ahead.update({i: job.result() for i, job in jobs.items()})
        for i, query in enumerate(queries):
            share = min(limits.max_image_bytes, budget // (len(queries) - i)) if budget > 0 else 0
            if share < 10_000:
                break
            found = ahead[i] if ahead else look(i, share)
            if found is None:
                continue
            if ahead and not shop and i and len(out) >= 2 and any(_alike(found[2], used) for used in (n.role for _, n in out)):
                log.info("stock.alike")  # one scene twice: fewer photos are better
                continue
            data, (width, height), alt = found
            first_found = first_found or i == 0
            used_alts.append(alt)
            seen = getattr(fits, "seen", {}).get(hashlib.sha256(data).hexdigest(), "")
            # Named after its search only when it shows that: "flower shop interior" was a field of tulips, and the
            # Builder described the file's name, not the photo.
            named = not _other_goods(query, alt) and (tags_name(query, alt) or not re.search(r"[a-z]{4,}", alt.lower()))
            name = query if named else " ".join(re.split(r"\s*,\s*", alt)[:3])
            path, n = f"images/stock-{_safe_name(name) or i + 1}.webp", 2
            while path in taken:
                path, n = f"images/stock-{_safe_name(name)}-{n}.webp", n + 1
            taken.add(path)
            budget -= len(data)
            role = (f"{kept[i][1]}: {alt or query}" if kept[i][1] else f"stock photo of {alt or query}")[:80]
            out.append(
                (
                    SiteFile(path=path, content=base64.b64encode(data).decode(), encoding="base64"),
                    ImageNote(path=path, width=width, height=height, bytes=len(data), role=role, alt=seen,
                              strong=getattr(fits, "strong", {}).get(hashlib.sha256(data).hexdigest())),
                )
            )
        if out and not first_found and not shop:
            for _f, note in out:
                note.role += NOT_FIRST
        return out

    def products(self, wanted: list[tuple[str, str]], checker: Callable[[str], Fits], skip=None, asked: str = "") -> list[bytes | None]:
        """A photo of each (name, query) product, or None: no two the same picture. `skip(data)`: a picture the site
        shows already, passed over for the next one. A search that finds none is tried again in fewer words."""
        used_urls: set[str] = set()
        used_data: set[str] = set()
        lock = Lock()

        def one(item: tuple[str, str]) -> bytes | None:
            name, query = item
            check = checker(name)

            def fits(data: bytes, q: str = "") -> bool:
                return False if skip is not None and skip(data) else check(data, q)

            words = query.split()
            for again in dict.fromkeys(q[:60] for q in (query, words[-1] if len(words) > 1 else query)):
                try:
                    found = self._one(again, 300_000, used_urls, used_data, fits, [], "", lock=lock, bright=True, asked=asked)
                except (httpx.HTTPError, ImageError, ValueError, KeyError, TypeError) as exc:
                    log.info("stock.skip reason=%s", type(exc).__name__)
                    return None
                if found:
                    return found[0]
            return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [pool.submit(contextvars.copy_context().run, one, item) for item in wanted]
            return [job.result() for job in jobs]

    def _one(self, query: str, max_bytes: int, used_urls: set[str], used_data: set[str], fits: Fits | None = None,
             categories: list[str] | None = None, summary: str = "", hero: bool = False,
             used_alts: list[str] | None = None, first: bool = False, lock=None, bright: bool = False,
             asked: str | None = None, used_looks: list | None = None):
        if asked is not None and holiday(query, asked):
            query = " ".join(_HOLIDAY.sub(" ", query).split()) or query
        wanted, looked = f"{query} {summary}", 0
        # A photographer's series shares its tags: a photo tagged like one already used comes after the others, so
        # two sections don't show the same scene. Only the order changes: with nothing else it is still used.
        found = sorted(self._find(query), key=lambda c: (
            _other_goods(query, c[1]), bool(_OCCASION.search(c[1])) != bool(_OCCASION.search(query)), any(_alike(c[1], used) for used in used_alts or ())))
        for url, alt in found:
            if url in used_urls:
                continue
            if lock is None:
                lock = Lock()
            if _LETTERING.search(alt) or off_kind(alt, categories or [], summary) or (hero and DESK.search(alt)):
                log.info("stock.off_tags")
                continue
            if _OTHERS_WORK.search(alt) and not _OTHERS_WORK.search(query):
                log.info("stock.others_work")
                continue
            if trade := other_trade(alt, wanted):
                log.info("stock.other_trade trade=%s", trade.replace(" ", "_"))
                continue
            if asked is not None and holiday(alt, asked):
                log.info("stock.holiday")
                continue
            if (off := getattr(fits, "off_tags", None)) and off(alt):
                log.info("stock.face_or_dish")
                continue
            if off_season(alt, wanted):
                log.info("stock.off_season")
                continue
            if not hero and _other_goods(query, alt):
                log.info("stock.other_goods")
                continue
            if urlparse(url).scheme != "https" or urlparse(url).hostname not in self.PHOTO_HOSTS:
                continue
            with lock:
                if url in used_urls:  # another search took it meanwhile
                    continue
                used_urls.add(url)
            with self._http.stream("GET", url) as img:
                img.raise_for_status()
                chunks, size = [], 0
                for chunk in img.iter_bytes():
                    size += len(chunk)
                    if size > MAX_DOWNLOAD_BYTES:
                        break
                    chunks.append(chunk)
                else:
                    raw = b"".join(chunks)
                    digest = hashlib.sha256(raw).hexdigest()
                    with lock:
                        if digest in used_data:
                            continue
                        used_data.add(digest)
                    data, dims = _encode(raw, "photo", max_bytes)
                    if text_heavy(data):  # signs, labels, a poster: cheap, so before the vision question
                        log.info("stock.text_heavy")
                        continue
                    colours = _colours(data)
                    if any(same_shoot(colours, used) for used in list(used_looks or ())):
                        log.info("stock.same_shoot")
                        continue
                    if (first or bright) and too_dark(data):
                        log.info("stock.too_dark")
                        continue
                    if fits is not None:
                        if looked >= MAX_PER_SEARCH:  # so many refused: this search finds nothing good, and none is taken unseen
                            return None
                        answer = fits(data, query)
                        looked += 1
                        if answer is None:  # nobody looked at it: its tags decide, and never for a first screen
                            answer = not first and tags_name(query, alt)
                        if not answer:
                            log.info("stock.unfit")
                            continue
                    with lock:  # the searches run side by side
                        if any(same_shoot(colours, used) for used in used_looks or ()):
                            log.info("stock.same_shoot")
                            continue
                        if used_looks is not None:
                            used_looks.append(colours)
                    return data, dims, re.sub(r"\s+", " ", alt).strip()[:60]
        return None


def photo_checker(llm, model: str, summary: str, categories: list[str] | None = None, language: str = "",
                  mood: str = "", owner_said: str | None = None, no_faces: bool = False) -> Fits:
    """A `fits` for Stock.photos, made once per build: asks `llm` (a vision model) one yes/no question per
    photo, at most MAX_FIT_CHECKS times. A "no" on any part (subject, season, mood) skips the photo. After the first
    error (the model can't see images, a timeout, a bad answer) the check is off for the rest of the build and the
    answer is None: nobody looked, so the caller goes by the photo's tags. The same answer describes the photo (`fits.seen`). `mood`: the site's tone. `categories`: the kinds of
    goods a shop sells (the plan's), so a photo of other goods doesn't fit; `language`: the site's language, so a
    photo whose subject is text in another one doesn't fit. `owner_said`: everything the owner told (a business that is no food
    place): a photo of one dish they never named is refused, for a ham sandwich beside a guest house's restaurant says that it
    serves ham sandwiches. `no_faces`: no stranger's face close up (a food place shows food, hands, a table or the room)."""
    system = (
        "You check stock photos for a small business's website. Answer whether the photo fits: it must "
        "plainly show something this business and the search are about. A photo of an unrelated trade or "
        "product (makeup brushes on a dentist's site, a pizza on a bakery's) does not fit; nor does a "
        "logo, a brand or text. A photo does not fit when its main subject is readable brand names, product "
        "labels or packaging, shop signs, or writing in a language other than the site's: a shelf of branded "
        "goods, a shop front with its sign, a street of foreign signs. Nor does a photo where written words are "
        "a main subject, in any language, the site's own included: a box, bag, card, screen or sign with a word "
        "or slogan on it (\"Online Shopping\", \"Sale\"), letters spelling a message, a quote or a headline. Small, blurred or unreadable lettering in "
        "the background is fine. When the business sells only some kinds of goods, a photo whose main subject is "
        "goods of another kind (a clothes rack for a grocery shop) does not fit; a general photo of a shop, a "
        "counter or a scene without a particular kind of goods does. "
        "First say what the photo shows. Then judge three things on their own. subject: is its main subject what the "
        "search and the site are about? season: do its season, occasion and time of day agree with the site's? Pink "
        "roses in daylight, a beach or green summer leaves do not agree with a Christmas evening; when the site names "
        "no season or hour, any will do. mood: would its mood and colours feel right beside the site's words? A sad, "
        "cold or clinical picture does not suit a celebration. On the site of a person or studio who makes things, a photo that "
        "shows someone else's finished work (book covers with titles, a named artwork) does not fit: visitors would take it for "
        "theirs. Someone who sees only this photo must be able to tell the trade: a room or lamp that could be any bar or "
        "restaurant does not show a hair salon (subject: false). An empty room, an office, a wardrobe or a bridge does not show a plumber or any other trade (subject: false). A cafe, a salon or a home needs warm light: a cold blue-grey or very dark picture works against it. "
        "trade: what kind of business a passer-by would take this photo for, and same_trade: is that this business? A barber's (men, beards, razors, dark leather "
        "chairs) is not a hair salon for women or everybody; a mechanic or a plasterer is not a plumber; a massage or spa chair is not a hair salon; an office, a dining room or a flat is no practice at all; a hospital's operating room is not a family dentist. "
        "welcoming: would a new customer feel invited by it? People at ease, a bright tidy room, good food, hands at careful work: yes. Pain, blood, needles, dirt, "
        "gloom, an empty or shabby room: no. harsh: is it a hard close-up of a tool, an instrument or a machine (a comb pulled through hair, scissors, a drill, a needle), or of a "
        "body part, with neither a face nor the place to be seen? Hands with dough, food or flowers are not harsh. "
        "A photo with Christmas, Easter, Valentine's or Halloween things (a poinsettia included) does not fit unless the search or the business names that holiday. "
        "near_face: is somebody's face the main subject or a good part of the picture? one_dish: the single dish or snack it is about, if it is about one. "
        "others_work, for any site: is a book cover or magazine with its title, somebody's painting or illustration, or a "
        "product with its brand plainly to be seen? fits is true only when the three are true and others_work is false. "
        "look: judge the photo itself as an art director who must show it very large. strong: sharp, well lit, natural colours, one "
        "clear subject, looks current, and at once tells the trade (people at work, the place, the thing itself; an extreme close-up of a detail is fine at most). weak: blurred, washed out, a heavy yellow, sepia or neon filter, harsh flash, so dark that little is seen, cluttered, a person who looks bored, sad or annoyed, plainly "
        "staged, dated, or a cliche that says nothing of this business (an alarm clock beside a cup, a couple as a silhouette at "
        "sunset, a festival crowd with raised hands, a handshake). fine: anything between. Be strict: a page is better without a weak photo."
    )
    state = {"asked": 0, "off": False}

    def fits(data: bytes, query: str) -> bool:
        if state["off"]:
            return None
        if state["asked"] >= MAX_FIT_CHECKS:
            return False
        state["asked"] += 1
        try:
            from PIL import Image

            with Image.open(io.BytesIO(data)) as img:
                small = img.convert("RGB")
                small.thumbnail((CHECK_PX, CHECK_PX))
                buffer = io.BytesIO()
                small.save(buffer, "JPEG", quality=80)
            kinds = ", ".join(c.strip() for c in categories or [] if c.strip())[:300]
            question = "\n".join(filter(None, [
                f"The business: {summary.strip()[:400] or 'a small business'}",
                f"The kinds of goods it sells (only these): {kinds}" if kinds else "",
                f"The site's mood: {mood.strip()[:200]}" if mood.strip() else "",
                f"The site's language: {language}" if language else "",
                f"The photo was found by searching: {query}",
                "Does this photo fit this business's website and this topic?",
            ]))
            content = [{"text": question}, image_block(buffer.getvalue(), "jpeg")]
            answer = llm.chat(model, system, [{"role": "user", "content": content}], PhotoFit)
            fits.seen[hashlib.sha256(data).hexdigest()] = " ".join(str(answer.get("alt") or "").split()).strip(" .")[:120]
            look = str(answer.get("look") or "fine").strip().lower()
            fits.strong[hashlib.sha256(data).hexdigest()] = look == "strong"
            if look == "weak":
                log.info("stock.weak")
                return False
            if answer.get("harsh") or not answer.get("welcoming", True) or not answer.get("same_trade", True):
                log.info("stock.not_welcoming harsh=%s same_trade=%s", bool(answer.get("harsh")), bool(answer.get("same_trade", True)))
                return False
            seen = f"{answer.get('shows') or ''} . {answer.get('alt') or ''}"
            if no_faces and (answer.get("near_face") or near_face(seen)):
                log.info("stock.face")
                return False
            if owner_said is not None and (dish := str(answer.get("one_dish") or "").strip()) and not _told(dish):
                log.info("stock.unnamed_dish")
                return False
            return all(answer.get(k, True) for k in ("subject", "season", "mood")) and not answer.get("others_work") \
                and bool(answer.get("fits"))
        except Exception as exc:  # never a failed build, never a site without photos
            state["off"] = True
            log.warning("stock.fit_error error=%s", type(exc).__name__)
            log.warning("stock.fit_off")
            return None

    def _told(dish: str) -> bool:
        """The owner named this dish, or a food of its kind; without letters of its language to compare, its kinds decide."""
        told = {w[:5] for w in re.findall(r"[a-z]{3,}", f"{owner_said} {' '.join(categories or [])}".lower())}
        return any(w[:5] in told for w in re.findall(r"[a-z]{3,}", dish.lower()))

    fits.off_tags = lambda tags: no_faces and near_face(tags) or owner_said is not None and bool(foreign_dish(tags, f"{owner_said} {' '.join(categories or [])}"))
    fits.strong = {}  # photo -> good enough to fill a screen
    fits.seen = {}  # photo -> its alt text, from the same answer
    return fits


def product_checker(llm, model: str, name: str) -> Callable[[bytes], bool]:
    """Does this photo show this one product? An error is a "no": a card without a photo beats a wrong one."""
    system = ("You check a stock photo for one product card in a small shop. fits is true only if a customer would take the "
              "photo's main subject for exactly the named product: the same kind of thing, not a relative of it, not a mixed "
              "display where it is one of many, no brand or text. Be strict: no photo is better than a wrong one.")

    def fits(data: bytes, query: str = "") -> bool:
        try:
            content = [{"text": f"The product: {name} ({query}). Does the photo show it?"}, image_block(_small_jpeg(data), "jpeg")]
            return bool(llm.chat(model, system, [{"role": "user", "content": content}], PhotoFit).get("fits"))
        except Exception as exc:
            log.warning("stock.product_error error=%s", type(exc).__name__)
            return False

    return fits


def picture_checker(llm, model: str, summary: str) -> Callable[[bytes], bool]:
    """photo_checker's question for the person's own pictures: is this picture about this business at all (a
    software advert sent for a grocery shop is not)? A "no" never removes the picture: the pipeline keeps the
    file, keeps it out of the hero and tells the person (agent/details.picture_line). Same failure rule: after
    the first error every picture counts as fitting."""
    system = (
        "You check a picture the owner of a small business sent for its website. Answer whether it fits: it must "
        "be about this business, such as its shop, its products, its work, its place or its people. A picture of "
        "something else does not fit: an advert for another product or service (a software advert sent for a "
        "grocery shop), another trade, or an unrelated poster. A logo or sign of this business fits."
    )
    state = {"asked": 0, "off": False}

    def fits(data: bytes) -> bool:
        if state["off"] or state["asked"] >= MAX_FIT_CHECKS:
            return True
        state["asked"] += 1
        try:
            question = (
                f"The business: {summary.strip()[:400] or 'a small business'}\n"
                "Is this picture about this business, so that it fits its website?"
            )
            content = [{"text": question}, image_block(_small_jpeg(data), "jpeg")]
            answer = llm.chat(model, system, [{"role": "user", "content": content}], PhotoFit)
            return bool(answer.get("fits"))
        except Exception as exc:  # never a failed build
            state["off"] = True
            log.warning("upload.fit_error error=%s", type(exc).__name__)
            return True

    return fits


def _small_jpeg(data: bytes) -> bytes:
    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        small = img.convert("RGB")
        small.thumbnail((CHECK_PX, CHECK_PX))
        buffer = io.BytesIO()
        small.save(buffer, "JPEG", quality=80)
    return buffer.getvalue()


class Pixabay(Stock):
    """pixabay.com/api/docs: key as a query parameter; largeImageURL is at most 1280 px."""

    PHOTO_HOSTS = ("pixabay.com", "cdn.pixabay.com")

    def _find(self, query: str):
        resp = self._http.get(
            "https://pixabay.com/api/",
            params={
                "key": self._key, "q": query[:100], "image_type": "photo", "orientation": "horizontal",
                "safesearch": "true", "per_page": 15, "min_width": 1600,
            },
        )
        resp.raise_for_status()
        hits = resp.json().get("hits") or []
        return [(h["largeImageURL"], str(h.get("tags") or query)) for h in hits]


class Pexels(Stock):
    """pexels.com/api/documentation (new keys were paused in December 2026; existing keys work)."""

    PHOTO_HOSTS = ("images.pexels.com",)

    def _find(self, query: str):
        resp = self._http.get(
            "https://api.pexels.com/v1/search",
            params={"query": query, "per_page": 5, "orientation": "landscape"},
            headers={"Authorization": self._key},
        )
        resp.raise_for_status()
        photos = resp.json().get("photos") or []
        return [(p["src"]["large2x"], str(p.get("alt") or query)) for p in photos]


def from_settings(settings) -> Stock | None:
    """Pixabay if its key is set, else Pexels if its key is set, else None (no stock photos)."""
    if key := settings.pixabay_api_key.get_secret_value().strip():
        return Pixabay(key)
    if key := settings.pexels_api_key.get_secret_value().strip():
        return Pexels(key)
    return None
