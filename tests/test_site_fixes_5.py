"""1. a picture that is mostly text never sits in the hero; 2. the person's picture that doesn't fit the business is
kept and named, not shown; 3. a shop with no products named still looks like a shop (category photo tiles)."""

import base64
import inspect
import io

import pytest
from PIL import Image

from agent import autofix, details, quality, render, structure
from agent.design import styles
from agent.images import ImageNote
from agent.pipeline import Models, run_pipeline
from agent.schemas import MasterPlan, PhotoFit, Review, SiteFile, SiteFiles
from tests import style_pages
from tests.fakes import FakeAgenTack, FakeLLM, plan, review
from tests.test_site_fixes_3 import fa_page, scene, title_card

MODELS = Models("m-plan", "m-build", "m-review")
WA = "https://wa.me/37410000000"  # +374 10 000000


def upload(path: str, data: bytes) -> tuple[SiteFile, ImageNote]:
    return (SiteFile(path=path, content=base64.b64encode(data).decode(), encoding="base64"),
            ImageNote(path=path, width=1600, height=900, bytes=len(data), role="photo"))


def built(body: str) -> dict:
    return {"files": [{"path": "index.html", "content": fa_page(body), "encoding": "utf8"}], "summary": "یک صفحه."}


def main_of(files, path: str = "index.html") -> str:
    return next(x.content for x in files if x.path == path).split("<main>", 1)[1]


def hero_of(files, path: str = "index.html") -> str:
    return main_of(files, path).split("</section>", 1)[0]


# ---- 1. a text-heavy picture is never in the hero -------------------------------------------------------

BESIDE_H1 = ('<section class="hero hero--split"><div class="container"><div class="hero__content"><h1>سلام</h1></div>'
             '<div class="hero__media"><img src="images/ad.webp" width="1600" height="900" alt="آگهی"></div></div></section>'
             '<section class="section"><div class="container"><h2>خدمات</h2><p>متن</p></div></section>')


def test_a_text_heavy_upload_beside_the_headline_ends_up_outside_the_hero():
    """The real case: the Builder put the title card as an <img> beside the h1. Nothing stopped it before."""
    found = quality.text_heroes([SiteFile(path="index.html", content=fa_page(BESIDE_H1))], {"images/ad.webp"})
    assert [i.category for i in found] == [quality.BROKEN]

    card, note = upload("images/ad.webp", title_card())
    llm = FakeLLM([(MasterPlan, plan(language="fa")), (SiteFiles, built(BESIDE_H1)), (Review, review())])
    events = list(run_pipeline("سایت فروشگاه", llm=llm, agentack=FakeAgenTack().client(), models=MODELS,
                               images=[(card, note)]))
    assert events[-1].type == "published"
    assert "never in the hero" in llm.calls[1].prompt and "never a hero background" not in llm.calls[1].prompt
    files = events[-1].files
    assert "ad.webp" not in hero_of(files) and 'src="images/ad.webp"' in main_of(files)
    assert "hero--split" not in hero_of(files) and "hero__media" not in hero_of(files)  # no empty picture box left
    assert "images/ad.webp" in {f.path for f in files}
    assert quality.text_heroes(files, {"images/ad.webp"}) == []


def stock_file(name: str = "images/stock-grocery-store.webp") -> SiteFile:
    return SiteFile(path=name, content=base64.b64encode(scene()).decode(), encoding="base64")


def test_the_hero_gets_a_stock_photo_in_place_of_the_text_heavy_one():
    files = [SiteFile(path="index.html", content=fa_page(BESIDE_H1)), stock_file()]
    out, moved = autofix.out_of_hero(files, {"images/ad.webp"}, set())
    assert moved
    hero = hero_of(out)
    assert 'src="images/stock-grocery-store.webp" alt=""' in hero and "ad.webp" not in hero and "hero__media" in hero
    assert main_of(out).count("images/ad.webp") == 1  # moved, as it was, into a section of its own


@pytest.mark.parametrize("inner", [
    '<picture><source srcset="images/ad.webp"><img src="images/ad.webp" alt=""></picture>',
    '<img class="hero__bg" src="images/ad.webp" alt="">',
])
def test_a_picture_element_or_background_image_leaves_the_hero_too(inner):
    page = fa_page(f'<section class="hero hero--photo">{inner}<div class="container"><h1>سلام</h1></div></section>')
    out, moved = autofix.out_of_hero([SiteFile(path="index.html", content=page)], {"images/ad.webp"}, set())
    assert moved and "ad.webp" not in hero_of(out) and "ad.webp" in main_of(out)
    assert "hero--photo" not in hero_of(out) and "hero__bg" not in main_of(out)
    assert quality.text_heroes(out, {"images/ad.webp"}) == []


def test_a_subfolder_page_gets_the_stock_photo_by_its_relative_path():
    page = fa_page('<section class="hero"><div class="container"><h1>سلام</h1>'
                   '<img src="../images/ad.webp" alt=""></div></section><section class="section"></section>')
    out, _ = autofix.out_of_hero([SiteFile(path="shop/index.html", content=page), stock_file()], {"images/ad.webp"}, set())
    assert 'src="../images/stock-grocery-store.webp"' in hero_of(out, "shop/index.html")


# ---- 2. the person's picture that doesn't fit the business --------------------------------------------------

def test_an_off_topic_upload_is_kept_named_and_out_of_the_hero():
    ad, note = upload("images/saas.webp", scene())  # a photo, not text-heavy: only the vision check says no
    page = ('<section class="hero hero--split"><div class="container"><div class="hero__content"><h1>Groceries</h1></div>'
            '<div class="hero__media"><img src="images/saas.webp" alt=""></div></div></section>'
            '<section class="section"><div class="container"><h2>Order</h2><p>Send a message.</p></div></section>')
    llm = FakeLLM([
        (MasterPlan, plan(summary="A small grocery shop", useful_details=[])),
        (PhotoFit, {"fits": False}),
        (SiteFiles, built(page)),
        (Review, review()),
    ])
    events = list(run_pipeline("a grocery shop", llm=llm, agentack=FakeAgenTack().client(), models=MODELS,
                               images=[(ad, note)]))
    assert events[-1].type == "published"
    assert llm.calls[1].schema == "PhotoFit" and "A small grocery shop" in llm.calls[1].prompt[0]["text"]
    assert "build no section around it" in llm.calls[2].prompt and "never in the hero" in llm.calls[2].prompt
    files = events[-1].files
    assert "images/saas.webp" in {f.path for f in files}  # never deleted
    assert "saas.webp" not in main_of(files)  # not in the hero, and no section built around it
    text = next(e.data["text"] for e in events if e.type == "summary")
    assert ("The picture you attached doesn't seem to be about your business, so it isn't shown on the site. "
            "Send a photo of your shop or products to use instead.") in text


def test_a_fitting_upload_gets_no_line():
    photo, note = upload("images/shop.webp", scene())
    page = ('<section class="hero hero--split"><div class="container"><div class="hero__content"><h1>Groceries</h1></div>'
            '<div class="hero__media"><img src="images/shop.webp" alt=""></div></div></section>')
    llm = FakeLLM([(MasterPlan, plan()), (PhotoFit, {"fits": True}), (SiteFiles, built(page)), (Review, review())])
    events = list(run_pipeline("a grocery shop", llm=llm, agentack=FakeAgenTack().client(), models=MODELS,
                               images=[(photo, note)]))
    text = next(e.data["text"] for e in events if e.type == "summary")
    assert "about your business" not in text and "shop.webp" in hero_of(events[-1].files)


def test_the_picture_line_in_other_languages_and_plural():
    assert details.picture_line(0, "en") == ""
    assert details.picture_line(2, "en") == (
        "The pictures you attached don't seem to be about your business, so they aren't shown on the site. "
        "Send photos of your shop or products to use instead.")
    assert details.picture_line(3, "en") == details.picture_line(2, "en")
    assert "کسب‌وکار" in details.picture_line(1, "fa") and "نمایش داده نمی‌شوند" in details.picture_line(2, "fa")
    for language in details._PICTURE:  # every language has both forms, and none calls the picture an advert
        one, several = (details.picture_line(n, language) for n in (1, 2))
        assert one and several and one != several
    words = ("advert", "تبلیغ", "إعلان", "реклам", "գովազդ", "anuncio", "publicité", "Werbung", "pubblicità", "reklam")
    assert not any(w in t for texts in details._PICTURE.values() for t in texts for w in words)
    assert details.picture_line(1, "xx").startswith("The picture you attached")  # never silent


def test_an_erroring_picture_check_keeps_the_picture_as_fitting():
    from agent.stock import picture_checker

    llm = FakeLLM([(PhotoFit, RuntimeError("no vision"))])
    fits = picture_checker(llm, "r", "a grocery shop")
    assert fits(scene()) is True and fits(scene()) is True and len(llm.calls) == 1


# ---- 3. a shop with no products named ------------------------------------------------------------------------

def photos(n: int) -> list[SiteFile]:
    out = []
    for i in range(n):
        buf = io.BytesIO()
        Image.new("RGB", (900, 600), (40 + 35 * i, 150, 200 - 25 * i)).save(buf, "PNG")
        out.append(SiteFile(path=f"images/stock-photo{i}.png", content=base64.b64encode(buf.getvalue()).decode(),
                            encoding="base64"))
    return out


def test_category_tiles_are_not_products():
    files = style_pages.shop_without_products("en", photos(5))
    index = next(f.content for f in files if f.path == "index.html")
    assert index.count('class="tile"') == 4 and 'class="tiles"' in index and "products" not in index
    assert index.count("tile__media") == 4  # stock photos stay on tiles (unstock_products is for products only)
    same, dropped, removed = structure.drop_unnamed_products_site(files, "a grocery shop, order on WhatsApp")
    assert not dropped and same == files
    assert structure.strip_css(".tiles{display:block}.tile__media{height:9px}.order-band{color:red}.x{a:b}") == ".x{a:b}"


def test_the_shop_layer_draws_the_tiles_as_a_bento_grid_on_a_phone():
    # Since the shop redesign the tiles are a photo grid: two columns on a phone, the first photo across both (they
    # were one to a row under 480 px).
    css = styles.css("shop")
    assert "grid-template-columns: repeat(2, minmax(0, 1fr)); grid-auto-rows: 9rem" in css
    assert ".tiles > li:first-child { grid-column: span 2; grid-row: span 2; }" in css
    assert ".order-band {" in css and "background: var(--accent)" in css
    # the drawn orphan and short-line checks measure the tiles like the other lists
    assert "g.matches('.grid, .products, .tiles," in inspect.getsource(render)


def test_a_product_less_shop_gets_category_photo_queries_and_keeps_its_tiles(monkeypatch):
    from tests.test_stock import pexels

    queries = ["grocery store shelves", "pantry jars", "cleaning supplies shelf", "toiletries", "drinks"]
    files = style_pages.shop_without_products("en", photos(5))
    page = next(f.content for f in files if f.path == "index.html")
    for n, q in enumerate(queries):  # the Builder uses the stock photos it was given
        page = page.replace(f"images/stock-photo{n}.png", f"images/stock-{q.replace(' ', '-')}.webp")
    page = page.replace(style_pages.TILES_WA, WA)
    llm = FakeLLM([
        (MasterPlan, plan(style="shop", summary="A small grocery shop", photo_queries=queries, useful_details=[])),
        (SiteFiles, {"files": [{"path": "index.html", "content": page, "encoding": "utf8"}], "summary": "A shop."}),
        (Review, review()),
    ])
    events = list(run_pipeline("a grocery shop: pantry, cleaning, toiletries, drinks. Order on WhatsApp +374 10 000000",
                               llm=llm, agentack=FakeAgenTack().client(), models=MODELS, stock=pexels()))
    assert events[-1].type == "published", [e.data for e in events if e.type in ("checks", "failed")]
    published = events[-1].files
    assert {f"images/stock-{q.replace(' ', '-')}.webp" for q in queries} <= {f.path for f in published}
    index = next(f.content for f in published if f.path == "index.html")
    assert index.count('class="tile"') == 4 and "tile__media" in index and "products" not in index
    assert "stock-grocery-store-shelves.webp" in hero_of(published) and "order-band" in index
    assert "stock photo of A pantry jars" in llm.calls[1].prompt


VIEWPORTS = (("desktop", 1280, 800), ("tablet", 768, 1024), ("phone", 390, 844), ("small", 360, 740))


@pytest.mark.parametrize("kinds", [3, 4, 5])
@pytest.mark.parametrize("lang", ["en", "fa"])
def test_real_a_product_less_shop_passes_the_drawn_check(real_browser, monkeypatch, lang, kinds):
    monkeypatch.setattr(render, "VIEWPORTS", VIEWPORTS)
    found = render.check_pages(style_pages.shop_without_products(lang, photos(kinds + 1), kinds))
    assert [f"{i.category}: {i.detail}" for i in found] == []
