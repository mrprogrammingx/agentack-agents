"""Product photo cards: a photo of that product or none, examples marked, no photo shown twice."""

import base64
import io
import random

from PIL import Image

from agent import examples, goods
from agent.schemas import MasterPlan, SiteFile
from tests.fakes import plan


def picture(seed):
    dots = random.Random(seed)
    img = Image.new("L", (8, 6))
    img.putdata([dots.randrange(256) for _ in range(48)])
    img = img.convert("RGB").resize((1280, 900))
    out = io.BytesIO()
    img.save(out, "WEBP")
    return out.getvalue()


def made(**more):
    return MasterPlan.model_validate({**plan(), "style": "local", "language": "en", "sells_items": True, **more})


def menu(*rows):
    items = "".join(f'<li><div class="menu__line"><span class="menu__name">{n}</span><span class="menu__price">{p}</span></div></li>' for n, p in rows)
    return f'<div class="menu-show"><img src="images/stock-side.webp" alt=""><ul class="menu">{items}</ul></div>'


ROWS = (("Sourdough loaf", "$6"), ("Croissant", "$3"), ("Baguette", "$2"), ("Apple tart", "$5"), ("Cinnamon roll", "$4"))
HERO = '<section class="hero"><h1>Bread</h1><p>14 Old Mill Street</p></section>'
FIND = '<section><h2>Come and find us</h2><p>14 Old Mill Street</p><a class="button" href="find-us.html">Directions</a><img src="images/stock-loaf.webp" alt=""></section>'


def page(path, body):
    return SiteFile(path=path, content=f'<html><body><main>{body}</main><footer><p>14 Old Mill Street</p></footer></body></html>')


def image(path):
    return SiteFile(path=path, content=base64.b64encode(picture(1)).decode(), encoding="base64")


def site():
    return [page("index.html", HERO + f'<section><h2>What we bake</h2>{menu(*ROWS)}<a class="button" href="products.html">Full menu</a></section>' + FIND),
            page("products.html", f"<section><h1>Menu</h1>{menu(*ROWS)}</section>"), page("find-us.html", "<section><h1>Find us</h1></section>"),
            image("images/stock-side.webp"), image("images/stock-loaf.webp")]


def find(name, query):
    return None if name == "Baguette" else picture(len(name))


def test_each_product_gets_its_own_photo_or_a_clean_card():
    files = goods.place(site(), made(), "We sell " + ", ".join(n for n, _ in ROWS), find)
    by = {f.path: f.content for f in files}
    home, menu_page = by["index.html"], by["products.html"]
    assert home.count('class="good ') == 4 and menu_page.count('class="good ') == 5  # home names four, with a button
    assert "good--plain" not in home and menu_page.count('class="good good--plain"') == 1 and "$6" in home and 'href="products.html"' in home
    assert "Come and find us" not in home  # the address is in the hero and the footer already
    assert home.count("Example photos") == 1 and menu_page.count("Example photos") == 1 and examples.marked("Example photos")
    for html in (home, menu_page):
        srcs = [s.split('"')[0] for s in html.split('src="')[1:]]
        assert len(srcs) == len(set(srcs))
    pictures = [f for f in files if f.path.startswith("images/item-")]
    assert len(pictures) == 4 and all(len(base64.b64decode(f.content)) <= 60_000 for f in pictures)
    assert {f.path for f in files if f.encoding == "base64"} == {f.path for f in pictures}  # nothing unused is sent
    assert goods.place(files, made(), "x", find) == files


def test_an_owner_who_named_nothing_gets_marked_examples():
    thin = [page("index.html", '<section class="hero"><h1>Flowers</h1></section><section><ul class="tiles"><li class="tile"><img src="images/stock-a.webp" alt=""></li></ul></section>'), image("images/stock-a.webp")]
    p = made(products=[{"name": n, "query": n} for n in ("Rose bouquet", "Tulip bunch", "Sunflowers")])
    out = goods.place(thin, p, "We sell seasonal bouquets.", find)
    home = out[0].content
    assert home.count('class="good ') == 3 and "tiles" not in home and ">$4<" in home
    assert "Example products and photos" in home and examples.marked("Example products and photos")
    assert goods.place(thin, p, "We sell bouquets. Don't invent anything.", find) == thin


def test_a_site_photo_is_shown_once():
    two = [page("index.html", '<figure class="photo-band"><img src="images/stock-a.webp" alt="A"></figure>'),
           page("about.html", '<section><div class="split"><div><p>Us</p></div><div><img src="images/stock-a.webp" alt="A"></div></div></section>'), image("images/stock-a.webp")]
    out = goods.distinct(two)
    assert 'src="images/stock-a.webp"' in out[0].content and "<img" not in out[1].content and "Us" in out[1].content


def test_the_build_gets_the_cards():
    """A guest's one page too: the photos come from the stock searches, one check each."""
    from agent.pipeline import Models, run_pipeline
    from agent.schemas import Review, SiteFiles
    from tests.fakes import FakeAgenTack, FakeLLM, site as built_site

    class Stock:
        def photos(self, *a, **k):
            return []

        def products(self, wanted, checker, **more):
            return [picture(i) for i in range(len(wanted))]

    built = built_site()
    built["files"][0]["content"] = built["files"][0]["content"].replace("</main>", menu(*ROWS) + "</main>") if "</main>" in built["files"][0]["content"] else built["files"][0]["content"].replace("</body>", f"<main>{menu(*ROWS)}</main></body>")
    llm = FakeLLM([(MasterPlan, made().model_dump()), (SiteFiles, built)] + [(Review, Review(passed=True, issues=[]).model_dump()), (SiteFiles, built)] * 3)
    events = list(run_pipeline("A website for a bakery. We sell " + ", ".join(f"{n} {p}" for n, p in ROWS), llm=llm, agentack=FakeAgenTack().client(),
                               models=Models("p", "b", "r"), stock=Stock()))
    files = {f.path: f.content for f in events[-1].files}
    assert 'class="menu goods"' in files["index.html"] and "images/item-1.webp" in files, events[-1].type


def test_a_list_of_features_is_no_product_list():
    feats = '<ul class="menu"><li><span class="menu__name">Our own starter</span></li><li><span class="menu__name">Dogs welcome</span></li></ul>'
    pages_ = [page("index.html", HERO + f"<section>{feats}{menu(*ROWS)}</section>"), image("images/stock-side.webp")]
    home = goods.place(pages_, made(), "x", find)[0].content
    assert feats in home and home.count('class="good ') == 5
    named = [page("index.html", HERO + '<section><ul class="menu"><li><span class="menu__name">Rye</span></li></ul></section>')]
    assert 'class="menu goods"' in goods.place(named, made(products=[{"name": "Rye", "query": "rye bread"}]), "x", find)[0].content


def test_example_prices_are_settled_like_any_other():
    thin = [page("index.html", '<section class="hero"><h1>Flowers</h1></section>')]
    out = goods.place(thin, made(products=[{"name": "Roses", "query": "rose bouquet"}]), "We sell bouquets.", find)[0].content
    assert "Example prices" in out and ">$4<" in out and "Example: " not in out
    assert examples.on_site([SiteFile(path="index.html", content=out)]) == ["prices"]


def test_a_photo_the_site_already_shows_is_not_a_products_too():
    pages_ = [page("index.html", HERO + f'<section><img src="images/stock-side.webp" alt="">{menu(*ROWS[:1]).replace('<img src="images/stock-side.webp" alt="">', "")}</section>'), image("images/stock-side.webp")]
    home = goods.place(pages_, made(), "x", lambda name, query: picture(1))[0].content
    assert "item-" not in home and "goods" not in home  # the only result is shown already: the list stays a list


def test_the_home_page_shows_cards_with_photos_first_and_small_words():
    home = goods.place(site(), made(), "x", lambda name, query: None if name == "Sourdough loaf" else picture(len(name)))[0].content
    assert "Sourdough loaf" not in home and "good--plain" not in home and home.count('class="good ') == 4
    from pathlib import Path
    css = Path("agent/design/styles/look3.css").read_text()
    assert "main ul.menu.goods.goods > li .menu__line span.menu__name" in css  # outranks the style's large menu type


def test_a_shop_page_without_products_gets_examples_and_one_with_a_grid_does_not():
    p = made(style="shop", products=[{"name": "Roses", "query": "rose bouquet"}])
    bare = [page("index.html", '<section class="hero"><h1>Flowers</h1></section>')]
    assert 'class="menu goods"' in goods.place(bare, p, "We sell bouquets.", find)[0].content
    grid = [page("index.html", HERO + '<section><ul class="products"><li class="product"><h3>Vase</h3></li></ul></section>')]
    assert goods.place(grid, p, "We sell a vase.", find) == grid
