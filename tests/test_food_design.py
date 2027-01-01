"""The handmade food design (agent/food/): what code writes from a content object."""

import io
import re
from dataclasses import replace
from html.parser import HTMLParser

import pytest
from PIL import Image
from pydantic import ValidationError

from agent import food
from agent.checks import ACCOUNT_LIMITS, check_site
from agent.contrast_fix import ratio
from agent.food import Contact, FoodContent, Group, Hours, Item, Photo, looks, photos, render, shapes
from agent.food.render import _spans, shown_photos

TRIAL = replace(ACCOUNT_LIMITS, max_files=20, max_file_bytes=512 * 1024, max_site_bytes=2_000_000, trial_rules=True)
HOSTILE = '"><script>alert(1)</script><a href="javascript:x">{}</style>'


def photo(name, width=1280, height=850, **more):
    return Photo(path=f"images/{name}.webp", width=width, height=height, **more)


def site(**more):
    items = [Item(name=f"Item {n}", price="$3") for n in range(1, 6)]
    base = {"name": "Mill Lane", "groups": [Group(items=items)], "address": "14 Mill Lane",
            "hours": [Hours(days="Monday", times="8:00–12:00"), Hours(days="Sunday", times="9:00–11:00")],
            "contacts": [Contact(kind="phone", value="+44 117 496 0182"), Contact(kind="email", value="a@mill.example")],
            "about": ["We bake.", "Come early."], "features": ["Dogs welcome", "Coffee"]}
    return FoodContent(**{**base, **more})


def pages(files):
    return {f.path: f.content for f in files if f.path.endswith(".html")}


class Seen(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.links, self.handlers = [], [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.handlers += [k for k, _ in attrs if k.startswith("on")]
        self.links += [v for k, v in attrs if k in ("href", "src")]


def test_every_text_is_escaped_and_no_link_takes_another_scheme():
    c = site(
        name=HOSTILE[:90], kind=HOSTILE[:60], headline=HOSTILE[:90], intro=HOSTILE, items_title=HOSTILE[:60],
        groups=[Group(title=HOSTILE[:60], items=[Item(name=HOSTILE[:90], price=HOSTILE[:30], text=HOSTILE, photo="images/a.webp")])],
        about_title=HOSTILE[:80], about=[HOSTILE], features=[HOSTILE], address=HOSTILE, examples_note=HOSTILE,
        hours=[Hours(days=HOSTILE[:60], times=HOSTILE[:60])], map_url="javascript:alert(1)", photos=[photo("a", alt=HOSTILE)],
        contacts=[Contact(kind=k, value=v) for k, v in (("website", "javascript:alert(1)"), ("email", '"><b>@x.com'),
                  ("instagram", "../../evil?x=<"), ("phone", "javascript:1"), ("whatsapp", "call me"), ("telegram", 'a" onclick="x'))],
    )
    for html in pages(render(c)).values():
        seen = Seen()
        seen.feed(html)
        assert "script" not in seen.tags and "style" not in seen.tags and not seen.handlers
        for link in seen.links:
            assert not re.match(r"[a-z]+:", link) or link.startswith(("https://", "tel:", "mailto:")), link


@pytest.mark.parametrize("url", ["http://maps.example/x", "javascript:alert(1)", "https://x.example/ a", 'https://x.example/"'])
def test_a_map_link_that_is_not_plain_https_gives_way_to_a_search(url):
    html = pages(render(site(map_url=url)))["index.html"]
    assert "https://www.google.com/maps/search/?api=1&amp;query=14%20Mill%20Lane" in html and url not in html


@pytest.mark.parametrize("field, value", [("colour", "red"), ("colour", "#000000;}body{x"), ("language", "en\" x"), ("look", "neon")])
def test_nothing_but_the_allowed_values_reaches_the_styles(field, value):
    with pytest.raises(ValidationError):
        site(**{field: value})


def test_a_photo_path_stays_inside_the_site():
    for path in ("https://x.example/a.jpg", "images/../a.jpg", 'images/a".jpg', "a.jpg"):
        with pytest.raises(ValidationError):
            Photo(path=path, width=10, height=10)


def test_a_guest_and_a_short_list_get_one_page():
    assert list(pages(render(site(), guest=True))) == ["index.html"]
    assert list(pages(render(site(groups=[Group(items=[Item(name="Bread")])])))) == ["index.html"]
    assert set(pages(render(site()))) == {"index.html", "menu.html", "about.html", "find-us.html"}


def test_a_section_without_facts_is_not_there():
    html = pages(render(FoodContent(name="Juniper")))["index.html"]
    assert 'id="visit"' not in html and 'id="about"' not in html and 'id="menu"' not in html and "<nav" not in html
    assert "<ul></ul>" not in html and "<h1" in html


@pytest.mark.parametrize("n", range(1, 25))
def test_no_row_of_cards_has_an_empty_place(n):
    for most in (3, 4):
        spans, row = _spans(n, most), 0
        assert len(spans) == n
        for span in spans:
            row += span
            assert row <= 12
            row %= 12
        assert row == 0


def test_the_main_item_is_never_the_only_one_without_a_photo():
    items = [Item(name="Bread"), Item(name="Roll", photo="images/a.webp"), Item(name="Cake", photo="images/b.webp")]
    files = render(site(groups=[Group(items=items)], photos=[photo("a"), photo("b")]))
    assert not any('class="card"' in h for h in pages(files).values())


def test_the_owners_photo_comes_first_and_a_weak_one_never_fills_the_screen():
    c = site(photos=[photo("stock", strong=True), photo("mine", owner=True)], hero_photo="images/stock.webp")
    assert 'src="images/mine.webp"' in pages(render(c))["index.html"].split("</section>")[0]
    weak = site(photos=[photo("weak", strong=False)])
    files = render(weak)
    assert "hero--type" in pages(files)["index.html"] and shown_photos(files, weak) == ["images/weak.webp"]


def test_stock_photos_are_marked_once_per_group_and_the_owners_are_not():
    def menu(owner):
        items = [Item(name=f"Item {n}", photo=f"images/p{n}.webp") for n in range(4)]
        return pages(render(site(groups=[Group(items=items)], photos=[photo(f"p{n}", owner=owner) for n in range(4)])))["menu.html"]

    assert menu(False).count("Example photos") == 1 and "Example photos" not in menu(True)


def test_dark_only_where_dark_is_allowed():
    assert looks.pick_look("evening", "a bakery in town") == "morning"
    for said in ("a wine bar", "an open grill", "a steakhouse", "fine dining", "a cocktail bar", "гриль-бар"):
        assert looks.pick_look("evening", said) == "evening", said
    for said in ("a restaurant", "a family pizzeria", "a juice bar", "a coffee bar", "our bakery sells chocolate bars"):
        assert looks.pick_look("evening", said) == "morning", said
    assert looks.pick_look("evening", "a café, please make it dark") == "evening"
    assert looks.pick_look("garden", "anything") == "garden"


@pytest.mark.parametrize("look", list(looks.PALETTES))
@pytest.mark.parametrize("colour", ["", "#ffffff", "#000000", "#ffe100", "#7f7f7f", "#2b6cff", "#e53935"])
def test_every_colour_stays_readable(look, colour):
    p = looks.palette(look, colour)
    assert ratio(p["on-accent"], p["accent"]) >= 4.5
    for ground in ("bg", "surface", "tint"):
        assert ratio(p["ink"], p[ground]) >= 4.5 and ratio(p["muted"], p[ground]) >= 4.5, ground
        assert ratio(p["accent-ink"], p[ground]) >= 4.5, ground


@pytest.mark.parametrize("language, family", [("en", "Fraunces"), ("ru", "Lora"), ("hy", "Noto+Serif+Armenian"), ("fa", "Lalezar")])
def test_fonts_have_the_languages_letters_and_persian_reads_from_the_right(language, family):
    html = pages(render(site(language=language)))["index.html"]
    assert family in html and ('dir="rtl"' in html) == (language == "fa")


def test_a_language_without_texts_or_fonts_is_not_built_this_way():
    assert food.supports("de-AT") and not food.supports("ja") and not food.supports("he")


def test_the_files_pass_the_trial_upload_rules():
    files = render(site())
    assert not check_site(files, TRIAL), check_site(files, TRIAL)


def hero(files):
    return pages(files)["index.html"].split("</section>")[0]


def opens(**more):
    """The first screen with one stock photo that shows what the headline names."""
    return hero(render(site(photos=[photo("a", **{"light": .6, "names_headline": True, **more.pop("of", {})})], hero_photo="images/a.webp", **more)))


def test_the_first_screen_is_chosen_from_the_photos():
    assert "hero--cut" in opens(of={"plain": True})
    assert "hero--shape" in opens()
    assert "hero--type" in opens(of={"names_headline": False}), "a general photo never opens a page"
    assert "hero--type" in opens(of={"light": .2}) and "hero--type" in hero(render(site()))
    assert "hero--type" in hero(render(site(photos=[photo("a", light=.6)]))), "nor one nobody chose for it"
    mine = hero(render(site(photos=[photo("a", light=.6, names_headline=True), photo("mine", owner=True, light=.6)], hero_photo="images/a.webp")))
    assert "hero--shape hero--own" in mine and "images/mine.webp" in mine
    assert "hero--type" in hero(render(site(photos=[photo("a", owner=True, light=.2)])))


@pytest.mark.parametrize("kind, shape", [
    ("Neighbourhood bakery", "wheat"), ("Café", "cup"), ("Bakery and café", "wheat"), ("Restaurant", "bowl"), ("Steakhouse", "flame"), ("Wine bar", "glass"),
    ("Salad bar", "leaf"), ("Пекарня", "wheat"), ("Սրճարան", "cup"), ("رستوران", "bowl")])
def test_the_poster_has_a_shape_for_the_kind_of_place(kind, shape):
    assert shapes.pick(kind) == shape
    assert f"motif--{shape}" in hero(render(site(shape=shape)))


def test_every_shape_is_a_drawing_of_its_own():
    assert len(shapes.SHAPES) >= 4 and len({shapes.svg(s) for s in shapes.SHAPES}) == len(shapes.SHAPES)
    assert {shapes.pick("", "", look) for look in looks.PALETTES} == set(shapes.BY_LOOK.values())


@pytest.mark.parametrize("language, word, breaks", [("de", "Frühstücksspezialitäten", True), ("ru", "Достопримечательность", True), ("de", "Brot", False), ("en", "Extraordinarily", False)])
def test_a_long_word_may_break_by_its_language(language, word, breaks):
    html = pages(render(site(language=language, headline=word)))["index.html"]
    assert ("data-hyphens" in html) == breaks and f'lang="{language}"' in html


def test_a_cut_out_is_never_multiplied_into_a_dark_page():
    assert "hero--cut" not in opens(of={"plain": True}, look="evening")


def test_the_moment_is_there_only_with_a_fact_and_does_not_repeat_the_words_under_it():
    assert 'class="moment ' not in pages(render(site()))["index.html"]
    html = pages(render(site(moment="We bake every day", about=["We bake here every day."], features=[])))["index.html"]
    assert "moment--field" in html and "We bake here every day." not in html
    wide = pages(render(site(moment="Twelve tables", moment_photo="images/w.webp", photos=[photo("h"), photo("w")], hero_photo="images/h.webp")))
    assert "moment--photo" in wide["index.html"]


def test_about_and_visit_pages_only_with_enough_to_fill_them():
    thin = site(about=["We bake."], hours=[Hours(days="Daily", times="8–12")], contacts=[Contact(kind="phone", value="+44 117 496 0182")])
    files = pages(render(thin))
    assert set(files) == {"index.html", "menu.html"}
    assert "We bake." in files["index.html"] and 'id="visit"' in files["index.html"] and "Dogs welcome" in files["index.html"]


@pytest.mark.parametrize("n, cards", [(2, 2), (3, 3), (4, 4), (5, 5), (8, 5)])
def test_the_home_page_has_one_large_item_and_no_more_than_five(n, cards):
    items = [Item(name=f"Item {i}", photo=f"images/p{i}.webp") for i in range(n)]
    html = pages(render(site(groups=[Group(items=items)], photos=[photo(f"p{i}", owner=True, light=.1) for i in range(n)])))["index.html"]
    if n >= 4:
        assert f"cards--feature cards--{cards}" in html
    assert html.count('class="card"') == cards


def test_one_pictured_item_lies_wide_over_the_list():
    items = [Item(name="Bread", photo="images/a.webp"), Item(name="Roll"), Item(name="Cake"), Item(name="Tart")]
    html = pages(render(site(groups=[Group(items=items)], photos=[photo("a", owner=True, light=.1)])))["menu.html"]
    assert 'class="wide-pick"' in html and 'class="card"' not in html and html.count('class="row"') == 4


def test_the_phone_menu_needs_no_script_and_short_links_stay_in_the_row():
    html = pages(render(site()))["index.html"]
    assert 'popovertarget="site-menu"' in html and 'id="site-menu" popover' in html and "<script" not in html
    short = pages(render(FoodContent(name="Juniper", address="1 Quay")))["index.html"]
    assert "nav--row" in short and "popovertarget" not in short


def test_code_measures_whether_a_photo_is_dark_or_on_plain_white():
    def png(background, subject):
        im = Image.new("RGB", (400, 300), background)
        im.paste(subject, (100, 80, 300, 220))
        out = io.BytesIO()
        im.save(out, "PNG")
        return out.getvalue()

    on_white = png((236, 236, 236), (150, 80, 30))
    assert photos.facts(on_white)["plain"] and not photos.facts(png((60, 40, 30), (150, 80, 30)))["plain"]
    assert photos.facts(png((10, 10, 10), (30, 20, 10)))["light"] < .15
    cut = photos.cut_out(on_white)
    assert cut.getpixel((0, 0)) == (255, 255, 255) and cut.width < 240 and cut.height < 180
