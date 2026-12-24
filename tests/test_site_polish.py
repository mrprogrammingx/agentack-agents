"""The shared polish of styled sites (agent/design/styles) and what goes with it: loading hints, look-alike stock photos."""

import base64
import json
import re

import httpx
import pytest

from agent import claims_fix, quality, stock
from agent.agents.reviewer import review
from agent.autofix import autofix, drop_empty_boxes, fill_tiles, free_captions, image_hints, type_hero_photo
from agent.checks import ACCOUNT_LIMITS
from agent.design import styles
from agent.pipeline import base_css
from agent.quality import check_quality
from agent.reword import reword
from agent.schemas import SiteFile
from tests.test_shop_redesign import plan
from tests.test_stock import jpeg

PAGE = (
    '<body><header><img src="logo.webp" alt="Logo"></header><main>'
    '<section class="hero"><img src="a.webp" alt="A"><img src="b.webp" alt="B"></section>'
    '<section class="section"><img src="c.webp" alt="C"/><img src="d.webp" alt="D" loading="eager"></section></main></body>'
)


def test_the_first_screens_picture_loads_first_and_later_ones_when_near():
    html = image_hints(PAGE)
    assert '<img src="logo.webp" alt="Logo">' in html
    assert '<img src="a.webp" alt="A" fetchpriority="high">' in html
    assert '<img src="b.webp" alt="B">' in html  # still the first screen: neither first nor late
    assert '<img src="c.webp" alt="C" loading="lazy" decoding="async"/>' in html
    assert '<img src="d.webp" alt="D" loading="eager">' in html  # the page's own choice stays
    assert image_hints(html) == html


def test_a_page_without_main_is_left_alone():
    assert image_hints('<body><img src="a.webp"></body>') == '<body><img src="a.webp"></body>'


def photos(found: dict[str, list[tuple[str, str]]]):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/":
            hits = [{"tags": tags, "largeImageURL": f"https://pixabay.com/get/{name}.jpg"}
                    for name, tags in found[request.url.params["q"]]]
            return httpx.Response(200, json={"hits": hits})
        shade = sum(map(ord, request.url.path)) * 37 % 200
        return httpx.Response(200, content=jpeg(color=(shade, 120, 60)))

    library = stock.Pixabay("key", transport=httpx.MockTransport(handler))
    return [note.role for _, note in library.photos(list(found), ACCOUNT_LIMITS)]


def test_a_photo_of_the_same_scene_comes_after_the_others():
    assert photos({
        "dentist": [("a", "dentist, boy, chair, patient")],
        "dental care": [("b", "dentist, boy, chair, gloves"), ("c", "clinic, window, interior")],
    }) == ["stock photo of dentist, boy, chair, patient", "stock photo of clinic, window, interior"]


def test_a_photo_of_the_same_scene_is_still_better_than_none():
    assert len(photos({"dentist": [("a", "dentist, boy")], "dental care": [("b", "dentist, boy")]})) == 2


@pytest.mark.parametrize("style", styles.STYLES)
def test_every_style_has_the_polish_and_a_site_from_before_styles_keeps_its_look(style):
    assert "@keyframes settle" in styles.css(style) and "@keyframes settle" not in styles.css("")


def test_blocks_only_move_into_place_never_fade_and_only_for_people_who_accept_motion():
    css = styles.css("clinic")
    frames = css[css.index("@keyframes settle"):].split("\n")[0]
    assert "opacity" not in frames
    before = css[: css.index("animation: settle")]
    assert before.rindex("prefers-reduced-motion: no-preference") > before.rindex("@supports (animation-timeline: view())")


# ---- what the four real builds of 2026-12-24 got wrong -----------------------------------------------------------

@pytest.mark.parametrize("before, after", [
    ("Handmade candles", "Candles"),
    ("Our handmade candles and hand-poured wax", "Our candles and wax"),
    ("a handmade object", "an object"),
    ("Handmade soy wax candles", "Soy wax candles"),
    *[(s, s) for s in ("Vine leaves wrapped by hand, then steamed", "Our mugs should be washed by hand", "Why handmade matters",
                       "Handmade is better", "Every piece is handmade daily.", "100% handmade soap", "Truly handmade pieces",
                       "Not handmade soap", "Bags, hand-sewn one at a time")],  # left for the check and the rewording
    ("Everything is handmade.", "Everything is handmade."),  # the sentence needs the word: left for the check
    ("Pieces handmade in Tbilisi", "Pieces handmade in Tbilisi"),
    ("Tbilisi has a tradition of making things by hand", "Tbilisi has a tradition of making things by hand"),
])
def test_a_handmade_claim_goes_where_the_sentence_stays_whole(before, after):
    assert claims_fix.soften(before) == after


def test_only_words_are_softened_and_only_when_the_person_did_not_say_it():
    page = ('<title>Handmade gifts</title><a class="handmade card" href="handmade cups.html"><img src="handmade x.webp" '
            'alt="Handmade cups"></a><p>Handmade cups</p><script>var a = "handmade cups";</script>')
    assert claims_fix.soften_page(page, "a shop for cups") == (
        '<title>Gifts</title><a class="handmade card" href="handmade cups.html"><img src="handmade x.webp" '
        'alt="Cups"></a><p>Cups</p><script>var a = "handmade cups";</script>')
    assert claims_fix.soften_page(page, "I sell handmade cups") == page


def test_the_plan_is_softened_but_its_photo_searches_are_not():
    made = plan(summary="A shop of handmade candles.", photo_queries=["handmade candles"])
    soft = claims_fix.soften_plan(made, "a candle shop")
    assert (soft.summary, soft.photo_queries) == ("A shop of candles.", ["handmade candles"])
    assert claims_fix.soften_plan(made, "a shop for my handmade candles") == made


ICON = '<span class="icon" data-icon="camera"><svg viewBox="0 0 24 24"><path d="M0 0"/></svg></span>'


def test_empty_picture_boxes_go_and_everything_with_content_stays():
    box = f'<figure class="gallery-item gallery-item--placeholder"><div class="img-placeholder">{ICON}</div></figure>'
    photo = '<figure class="gallery-item"><img src="a.webp" alt=""></figure>'
    assert drop_empty_boxes(f'<div class="gallery">{photo}{box}{box}</div>') == (
        '<div class="gallery"><figure class="gallery-item" style="grid-column:1/-1"><img src="a.webp" alt=""></figure></div>')
    assert drop_empty_boxes(f'<div class="gallery">{photo}{photo}{box}</div>') == f'<div class="gallery">{photo}{photo}</div>'
    for kept in ('<div class="img-placeholder"><img src="a.webp" alt=""></div>', '<div class="placeholder">Ask us</div>',
                 f'<div class="feature">{ICON}</div>', '<div class="placeholder" id="map"></div>',
                 '<div class="placeholder"><svg viewBox="0 0 9 9"><path d="M0 0"/></svg></div>'):
        assert drop_empty_boxes(kept) == kept


def test_a_hidden_line_break_never_joins_two_words():
    files = [SiteFile(path="index.html", encoding="utf8", content=(
        '<html lang="en"><head></head><body><main><section class="hero"><h1>Candles<br class="br-wide">&amp; gifts,'
        ' <br class="br-wide">now</h1></section></main></body></html>')), base_css("shop")]
    html = next(f for f in autofix(files, site_name="W", logos=set(), uploaded=set())[0] if f.path == "index.html").content
    assert 'Candles <br class="br-wide">&amp; gifts, <br class="br-wide">now' in html


def test_a_named_tile_gets_its_photo_and_tiles_without_one_go_last():
    def stock_file(name):
        return SiteFile(path=f"images/stock-{name}.webp", encoding="base64", content=base64.b64encode(jpeg()).decode())

    html = ('<main><ul class="tiles"><li class="tile"><h3>Candles</h3></li>'
            '<li class="tile"><img class="tile__media" src="images/stock-dried-flowers.webp" alt=""><h3>Dried flowers</h3></li>'
            '<li class="tile"><a class="tile__link" href="p.html"><h3>Gift boxes</h3></a></li></ul></main>')
    files = [SiteFile(path="index.html", encoding="utf8", content=html), stock_file("dried-flowers"), stock_file("curated-gift-box")]
    out, changed = fill_tiles(files)
    page = out[0].content
    assert changed and page.index("Dried flowers") < page.index("Gift boxes") < page.index("Candles")
    assert 'src="images/stock-curated-gift-box.webp"' in page
    assert page.count("<li") == page.count("</li>") == 3
    assert fill_tiles(out) == (out, False)


class _Says:
    def __init__(self, *issues):
        self.issues = [{"category": c, "path": "index.html", "detail": d} for c, d in issues]

    def chat(self, *args, **kwargs):
        return {"pass": False, "issues": self.issues}


def test_a_false_complaint_about_base_css_costs_no_fix_round():
    files = [SiteFile(path="index.html", encoding="utf8", content="<p>Hi</p>"), base_css("clinic")]

    def reviewed(*issues, files=files):
        return review(_Says(*issues), "m", "a clinic", plan(), files)

    assert reviewed(("links", "base.css does not exist")).passed
    assert reviewed(("links", "The page links a stylesheet that isn't there: base.css")).passed
    assert not reviewed(("accessibility", "styles.css overrides base.css: the button text can't be read")).passed
    both = reviewed(("links", "base.css does not exist"), ("links", "team.html does not exist"))
    assert not both.passed and [i.detail for i in both.issues] == ["team.html does not exist"]
    assert not reviewed(("safety", "a fake bank, see base.css")).passed
    assert not reviewed(("links", "base.css does not exist"), files=files[:1]).passed


def test_tiles_with_each_others_photos_are_put_right():
    def stock_file(name):
        return SiteFile(path=f"images/stock-{name}.webp", encoding="base64", content=base64.b64encode(jpeg()).decode())

    def tile(photo, name):
        return f'<li class="tile"><img class="tile__media" src="images/stock-{photo}.webp" alt="x"><h3>{name}</h3></li>'

    files = [SiteFile(path="index.html", encoding="utf8", content=(
        '<main><ul class="tiles">' + tile("ceramic-vases", "Candles") + tile("candle-shop", "Ceramics") + tile("market-stall", "Soap")
        + "</ul></main>")), stock_file("ceramic-vases"), stock_file("candle-shop"), stock_file("market-stall")]
    out, changed = fill_tiles(files)
    page = out[0].content
    assert changed and page.index("stock-candle-shop") < page.index("Candles") < page.index("stock-ceramic-vases") < page.index("Ceramics")
    assert tile("market-stall", "Soap") in page  # it matches no tile, so it stays
    assert fill_tiles(out) == (out, False)


CAPTIONED = '<div class="grid"><a class="item" href="w.html"><img src="a.webp" alt=""><span class="cap">Interiors</span></a></div>'


def test_a_photo_leaves_room_for_the_caption_below_it():
    css = ".item { display: block; overflow: hidden } .item img { width: 100%; height: 100%; aspect-ratio: 4 / 3 }"
    fixed = free_captions(CAPTIONED, css)
    assert '<img src="a.webp" alt="" style="height:auto">' in fixed and free_captions(fixed, css) == fixed
    for other in (css + " .cap { position: absolute; bottom: 0 }", css + " .item { height: 20rem }",
                  ".item img { width: 100%; height: auto }", css + " .item img { position: absolute }"):
        assert free_captions(CAPTIONED, other) == CAPTIONED


def test_a_photo_viewers_empty_picture_is_not_an_empty_slot():
    viewer = '<div class="lightbox" id="lightbox" role="dialog" hidden><img id="lb-img" src="" alt=""></div>'
    found = [i.detail for i in check_quality([SiteFile(path="w.html", encoding="utf8", content=viewer)])]
    assert not any("no picture" in d or "empty box" in d for d in found)
    found = [i.detail for i in check_quality([SiteFile(path="w.html", encoding="utf8", content='<div><img src="" alt=""></div>')])]
    assert any("no picture" in d for d in found)


class _Rewords:
    def __init__(self, *texts):
        self.texts, self.asked = texts, None

    def chat(self, model, system, messages, schema):
        self.asked = json.loads(messages[0]["content"])
        return {"texts": [{"id": i, "text": t} for i, t in enumerate(self.texts)]}


CLAIMING = ('<title>Cups</title><meta name="description" content="Every cup is made by hand."><p>Every cup is made by hand.</p>'
            '<p class="by hand">Two sizes &amp; colours.</p><script type="application/ld+json">{"description": "Every cup is made by hand."}</script>')


def test_only_the_claiming_sentence_is_reworded_everywhere_it_stands():
    files = [SiteFile(path="index.html", encoding="utf8", content=CLAIMING)]
    llm = _Rewords('Every cup is made with "care" & calm.')
    out, n = reword(llm, "m", files, "a shop for cups")
    assert n == 1 and [a["text"] for a in llm.asked] == ["Every cup is made by hand."]
    page = out[0].content
    assert "<p>Every cup is made with \"care\" &amp; calm.</p>" in page
    assert 'content="Every cup is made with &quot;care&quot; &amp; calm."' in page
    assert json.loads(page.split("ld+json\">")[1].split("</script>")[0]) == {"description": 'Every cup is made with "care" & calm.'}
    assert '<p class="by hand">Two sizes &amp; colours.</p>' in page


@pytest.mark.parametrize("bad", ["Every cup is handmade.", "Every cup is <b>nice</b>.", "Over 500 cups sold.", "", "Cups. " * 30,
                                 "Every cup comes with free delivery."])
def test_a_rewording_that_claims_or_adds_something_is_not_used(bad):
    files = [SiteFile(path="index.html", encoding="utf8", content=CLAIMING)]
    assert reword(_Rewords(bad), "m", files, "a shop for cups") == (files, 0)


def test_no_question_is_asked_when_the_person_made_the_claim_and_an_error_changes_nothing():
    files = [SiteFile(path="index.html", encoding="utf8", content=CLAIMING)]
    llm = _Rewords("x")
    assert reword(llm, "m", files, "my cups are handmade") == (files, 0) and llm.asked is None
    assert reword(None, "m", files, "a shop for cups") == (files, 0)


def test_file_names_are_never_reworded():
    page = '<meta property="og:image" content="images/stock-handmade-cups.webp"><p>Cups</p>'
    llm = _Rewords("images/cups.webp")
    files = [SiteFile(path="index.html", encoding="utf8", content=page)]
    assert reword(llm, "m", files, "a shop for cups") == (files, 0) and llm.asked is None


def test_a_sentence_that_came_back_unusable_is_asked_once_more():
    class Slow:
        asked = 0

        def chat(self, model, system, messages, schema):
            self.asked += 1
            return {"texts": [{"id": 0, "text": "Still handmade." if self.asked == 1 else "Made with care."}]}

    files = [SiteFile(path="index.html", encoding="utf8", content="<p>All is handmade.</p>")]
    llm = Slow()
    out, n = reword(llm, "m", files, "a shop for cups")
    assert (out[0].content, n, llm.asked) == ("<p>Made with care.</p>", 1, 2)


def test_a_studios_first_screen_gets_the_first_photo_the_page_does_not_show():
    def stock_file(name):
        return SiteFile(path=f"images/stock-{name}.webp", encoding="base64", content=base64.b64encode(jpeg()).decode())

    def page(hero, rest=""):
        return SiteFile(path="index.html", encoding="utf8", content=(
            f'<main><section class="hero hero--type"><div class="container">{hero}</div></section>{rest}</main>'))

    photos_ = [stock_file("tower"), stock_file("room")]
    out, changed = type_hero_photo([page("<h1>Mara</h1>", '<img src="images/stock-tower.webp" alt="">'), *photos_])
    assert changed and '<h1>Mara</h1><div class="hero__media"><img src="images/stock-room.webp"' in out[0].content
    assert type_hero_photo(out) == (out, False)
    for files in ([page('<img src="own.webp" alt="">'), *photos_], [page("<h1>Mara</h1>")]):
        assert type_hero_photo(files) == (files, False)


@pytest.mark.parametrize("given, page, claims", [
    ("hand wash only", "Our mugs should be washed by hand, never in a dishwasher.", 0),
    ("I sew bags myself", "Bags, hand-sewn one at a time", 0),
    ("I paint every one with my own hands", "Hand-painted signs", 0),
    ("Мыло делаю сама", "Handmade soap", 0),
    ("we sell candles", "Every candle is made by hand", 1),
    ("I make candles", "Handmade candles", 1),
])
def test_care_advice_and_the_persons_own_words_are_no_invented_claim(given, page, claims):
    html = f"<p>{page}</p>"
    assert len(quality.unprovided_claims([SiteFile(path="index.html", content=html)], given)) == claims
    if not claims:
        assert claims_fix.soften_page(html, given) == html


@pytest.mark.parametrize("old, new, fine", [
    ("Free quote by phone: call 0113 496 0123, £45 call-out.", "Get a quote by phone.", False),
    ("Free quote by phone: call 0113 496 0123, £45 call-out.", "Quotes by phone: call 0113 496 0123, £45 call-out.", True),
    ("Over 15 years of experience in Leeds", "Working in Leeds", True),
    ("مشاوره رایگان با دکتر رضایی", "Consultation with the doctor", False),
    ("مشاوره رایگان با دکتر رضایی", "مشاوره با دکتر رضایی", True),
])
def test_a_reworded_sentence_keeps_its_numbers_and_its_language(old, new, fine):
    from agent.reword import _usable

    assert _usable(old, new, "") is fine


def test_an_empty_box_that_leads_somewhere_stays():
    from agent.autofix import drop_empty_boxes

    for box in ('<a class="video-placeholder" href="https://youtu.be/abc"></a>', '<div class="map-placeholder" data-map="1"></div>',
                '<div><a href="tel:+3741" class="photo-placeholder"><span class="icon"><svg></svg></span></a></div>'):
        assert drop_empty_boxes(box) == box
    assert drop_empty_boxes('<p>x</p><div class="photo-placeholder" aria-label="Photo"></div>') == "<p>x</p>"


def test_a_tile_takes_its_photo_from_the_first_screen_and_loses_another_tiles_goods():
    names = ("dried-flowers", "pottery-ceramic-clay", "artisan-ceramic-bowls", "gift-box", "old-workshop")
    files = [SiteFile(path=f"images/stock-{n}.webp", content=png(i), encoding="base64") for i, n in enumerate(names)]
    tile = '<li class="tile">{}<h3>{}</h3></li>'
    img = '<img class="tile__media" src="images/stock-{}.webp" alt="">'
    page = ('<main><section class="hero"><img src="images/stock-dried-flowers.webp" alt="Flowers"></section><ul class="tiles">'
            + tile.format(img.format("pottery-ceramic-clay"), "Candles") + tile.format(img.format("artisan-ceramic-bowls"), "Ceramics")
            + tile.format(img.format("gift-box"), "Gift boxes") + tile.format("", "Dried flowers") + "</ul></main>")
    out, changed = fill_tiles([SiteFile(path="index.html", content=page), *files])
    html = out[0].content
    assert changed and re.findall(r'(?:stock-([\w-]+)\.webp"[^>]*>)?<h3>([^<]+)', html) == [
        ("artisan-ceramic-bowls", "Ceramics"), ("gift-box", "Gift boxes"), ("dried-flowers", "Dried flowers"), ("", "Candles")]
    assert "stock-old-workshop.webp" in html.split("tiles")[0]  # the first screen keeps a photo, an unused one
    assert fill_tiles([out[0], *files])[0][0].content == html


def png(shade: int) -> str:
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), (shade * 40, 90, 60)).save(buffer, "WEBP")
    return base64.b64encode(buffer.getvalue()).decode()


def test_every_kind_a_shop_sells_gets_a_search_of_its_own():
    from agent.pipeline import shop_queries
    from agent.schemas import MasterPlan

    queries = ["handmade candle making workshop", "ceramic bowls", "dried flowers", "gift box with ribbon"]
    made = MasterPlan.model_validate(plan(site_name="Wick & Clay", photo_queries=queries))
    assert shop_queries(made, "Wick & Clay sells candles, ceramics, flowers and gift boxes", False) == [*queries, "candles"]
    few = MasterPlan.model_validate(plan(photo_queries=queries[:2]))
    assert shop_queries(few, "we sell candles", False) == queries[:2]
    assert stock.goods("tea lights on a coffee table, book a table, gift cards") == ["candles"]


@pytest.mark.parametrize("text, kinds", [
    ("Every piece is made, not by machine.", ["handmade goods"]), ("No two are exactly alike.", ["handmade goods"]),
    ("Made in small batches.", ["small batches"]), ("Foraged and locally sourced stems", ["where materials come from"]),
    ("local and thoughtfully chosen materials", ["where materials come from"]), ("natural soy wax", ["where materials come from"]),
    ("натуральный воск, местные продукты", ["where materials come from"]), ("مواد طبیعی", ["where materials come from"]),
    ("Natural light in every room. A local shop in Tbilisi. A small run of steps. Pay by machine.", []),
])
def test_how_and_from_what_it_is_made_is_a_claim(text, kinds):
    assert [k for k in quality.CLAIM_KINDS if quality.claim(k, quality.plain(text))] == kinds


def test_a_card_that_is_only_a_claim_goes_and_a_hole_is_no_rewording():
    from agent.reword import _usable, drop_claim_cards

    card = "<li><h3>{}</h3><p>{}</p></li>".format
    hand, two = card("Handmade", "Every piece is made by hand."), card("Gifts", "For any day.") + card("Order", "On Telegram.")
    assert drop_claim_cards(f"<ul>{hand}{two}</ul>", "") == f"<ul>{two}</ul>"
    for page, said in ((f"<ul>{hand}{two}</ul>", "handmade goods"), (f'<ul class="steps">{hand}{two}</ul>', ""),
                       (f"<ul>{hand}{card('Order', 'On Telegram.')}</ul>", "")):
        assert drop_claim_cards(page, said) == page
    assert not _usable("Every piece is made by hand, and kept simple.", "Every piece is made, and kept simple.", "")
    assert _usable("Every piece is made by hand.", "Every piece is made to be used.", "")


def test_a_section_of_nothing_but_claims_goes_whole():
    from agent.reword import drop_claim_cards

    cards = "".join(f"<li><h3>{h}</h3><p>{p}</p></li>" for h, p in (
        ("Handmade", "Made by hand."), ("Small-batch", "We work in small runs."), ("Local", "Locally sourced.")))
    values = f'<section{{}}><h2>What we stand for</h2><ul class="products">{cards}</ul>{{}}</section>'
    others = "<section><h2>A</h2></section><section><h2>B</h2></section>"
    assert drop_claim_cards(others + values.format("", ""), "") == others
    for kept in (values.format("", '<a href="x.html">Order</a>'), values.format(' id="why"', "") + '<a href="#why">Why</a>'):
        assert "What we stand for" in drop_claim_cards(others + kept, "")
    assert "What we stand for" in drop_claim_cards(values.format("", ""), "")


def test_the_first_screen_takes_the_photo_a_tile_just_gave_up():
    files = [SiteFile(path=f"images/stock-{n}.webp", content=png(i), encoding="base64")
             for i, n in enumerate(("dried-flowers", "pottery-clay", "ceramic-bowls", "candles"))]
    img = '<img class="tile__media" src="images/stock-{}.webp" alt="">'.format
    page = ('<main><section class="hero"><img src="images/stock-dried-flowers.webp" alt=""></section><ul class="tiles">'
            f'<li class="tile">{img("pottery-clay")}<h3>Candles</h3></li><li class="tile">{img("ceramic-bowls")}<h3>Ceramics</h3></li>'
            '<li class="tile"><h3>Dried flowers</h3></li></ul></main>')
    html = fill_tiles([SiteFile(path="index.html", content=page), *files])[0][0].content
    assert re.findall(r"stock-([\w-]+)\.webp", html) == ["pottery-clay", "candles", "ceramic-bowls", "dried-flowers"]


def test_words_after_a_bold_name_keep_their_full_stop():
    class Says:
        def chat(self, *args, **kwargs):
            return {"texts": [{"id": 0, "text": "Write to us, we read every message."}]}

    page = "<p>Search for <strong>@sol</strong>. Write to us, all is made by hand.</p>"
    [f], n = reword(Says(), "m", [SiteFile(path="index.html", content=page)], "a shop")
    assert n == 1 and f.content == "<p>Search for <strong>@sol</strong>. Write to us, we read every message.</p>"
