"""Faults from live test builds: photos refused as repeats, broken-looking cards, holiday photos, claims, repeats."""

import re
from pathlib import Path

from agent import goods, pages, quality, stock, wording
from agent.schemas import SiteFile
from tests.test_goods import HERO, ROWS, find, image, made, menu, page, picture

SAID = "We sell bread."


class Pictures(stock.Stock):
    """Three results per search, the first being the picture the site already shows."""

    PHOTO_HOSTS = ("p.test",)

    def __init__(self, tags=("bread loaf",) * 3, found=None):
        self.tags, self.found, self.searched = tags, found, []

    def _one(self, query, max_bytes, used_urls, used_data, fits=None, *a, **k):
        self.searched.append(query)
        for seed in self.found.get(query, []) if self.found is not None else (1, 2, 3):
            if fits(picture(seed), query):
                return picture(seed), (1280, 900), query
        return None


def test_a_photo_the_site_shows_is_passed_over_for_the_next_one():
    finder = lambda wanted, skip: Pictures().products(wanted, lambda name: lambda data, q="": True, skip=skip)  # noqa: E731
    find_ = type("F", (), {"many": staticmethod(finder)})()
    out = goods.place([page("index.html", HERO + f'<section><img src="images/stock-side.webp" alt="">{menu(*ROWS[:1])}</section>'), image("images/stock-side.webp")], made(), SAID, find_)
    assert "item-1.webp" in out[0].content  # the site's photo is picture(1): the card takes picture(2)


def test_simpler_words_are_tried_and_a_wrong_product_is_still_refused():
    s = Pictures(found={"loaf": [2]})
    assert s.products([("Sourdough loaf", "sourdough loaf")], lambda name: lambda data, q="": True)[0]
    assert s.searched == ["sourdough loaf", "loaf"]
    assert s.products([("Sourdough loaf", "sourdough loaf")], lambda name: lambda data, q="": False) == [None]


def test_fewer_than_half_with_a_photo_leaves_a_price_list():
    files = [page("index.html", HERO + f"<section>{menu(*ROWS)}</section>"), image("images/stock-side.webp")]
    out = goods.place(files, made(), SAID, lambda name, query: picture(7) if name == "Croissant" else None)
    assert out == files


def test_a_card_without_a_photo_has_words_and_no_picture_area():
    p = made(products=[{"name": "Baguette", "query": "baguette", "text": "A long crusty loaf"}])
    home = goods.place([page("index.html", HERO + f"<section>{menu(*ROWS)}</section>")], p, SAID, find)[0].content
    plain = re.search(r'<li class="good good--plain">(.*?)</li>', home)[1]
    assert "<img" not in plain and "A long crusty loaf" in plain and "$2" in plain
    assert home.index("good--plain") > home.rindex("good--photo") and "goods--plain" in home
    css = Path("agent/design/styles/look3.css").read_text()
    assert not re.search(r"good--plain \{[^}]*min-height", css)


def test_holiday_photos_only_when_the_owner_asked():
    for tags in ("christmas, poinsettia, bouquet", "easter eggs", "halloween pumpkin", "valentine roses", "poinsettia plant"):
        assert stock.holiday(tags, "We sell seasonal bouquets."), tags
        assert not stock.holiday(tags, "Bouquets for Christmas, Easter, Halloween and Valentine's Day."), tags
    assert not stock.holiday("winter bouquet", "We sell seasonal bouquets.")


def test_benefits_nobody_promised_leave_every_page():
    text = "<p>A small stall. Selling what grows now means less waste and a better bouquet.</p><p>Fresher and more fragrant flowers.</p>"
    files = [SiteFile(path=p, content=f"<html><body><main><section><h1>Us</h1>{text}</section></main></body></html>") for p in ("index.html", "about.html")]
    out, _ = wording.strip_claims(files, "We sell seasonal bouquets.", headings=True)
    for f in out:
        assert "waste" not in f.content and "Organic" not in f.content and "A small stall." in f.content
    assert not quality.unprovided_claims(files, "Our flowers mean less waste, a better bouquet, organic and locally grown.")


def test_a_block_that_repeats_the_first_screen_goes_on_one_page_too():
    hero = ('<section class="hero"><h1>Bread</h1><dl class="fact-row"><div><dd>14 Old Mill Street</dd></div><div><dd>Mon–Fri <span class="nowrap">7:00–18:00</span></dd></div></dl>'
            '<a class="button" href="#visit">Visit us</a></section>')
    block = '<section id="visit"><h2>Come and find us</h2><dl class="fact-row"><div><dd>14 Old Mill Street</dd></div><div><dd><span class="nowrap">7:00–18:00</span></dd></div></dl></section>'
    html = f'<html><body><nav><ul><li><a href="#visit">Visit us</a></li></ul></nav><main>{hero}{block}</main></body></html>'
    out = pages.no_repeat_visit([SiteFile(path="index.html", content=html)])[0].content
    assert "Come and find us" not in out and "#visit" not in out and "14 Old Mill Street" in out
    more = html.replace("7:00–18:00</span></dd></div></dl></section>", "9:00–12:00</span></dd></div></dl></section>")
    assert pages.no_repeat_visit([SiteFile(path="index.html", content=more)])[0].content == more


def test_a_one_page_plan_publishes_one_page():
    two = [page("index.html", '<section><h1>Flowers</h1><a class="button" href="about.html">About</a></section>'), page("about.html", "<section><h1>About</h1></section>")]
    out = pages.only_planned(two, made(pages=[made().pages[0]]))
    assert pages.only_planned(two, made()) == two
    assert [f.path for f in out] == ["index.html"] and "about.html" not in out[0].content


def test_warm_words_stay_and_checkable_promises_go():
    text = "<p>Flowers at their best, fresher by the day.</p><p>Organic stems.</p><p>Locally grown.</p><p>Here since 1990.</p>"
    out, _ = wording.strip_claims([SiteFile(path="index.html", content=f"<html><body><main><section><h1>Us</h1>{text}</section></main></body></html>")],
                                  "We sell seasonal bouquets.", headings=True)
    html = out[0].content
    assert "at their best, fresher" in html and "Organic" not in html and "Locally" not in html and "1990" not in html


def test_a_section_of_a_heading_and_one_line_goes():
    html = ('<main><section class="hero"><h1>A</h1></section><section><h2>What\'s in season</h2><p>One line.</p></section>'
            '<section class="section section--statement"><h2>By hand.</h2></section><section><h2>B</h2><p>x</p><p>y</p></section></main>')
    out = pages.no_stub_sections([SiteFile(path="index.html", content=html)])[0].content
    assert "in season" not in out and "By hand." in out and "<h2>B</h2>" in out


def test_cards_without_a_photo_stand_in_a_list_below():
    home = goods.place([page("index.html", HERO + f"<section>{menu(*ROWS)}</section>")], made(), SAID, find)[0].content
    photos, plain = home.split('<ul class="menu goods goods--plain">')
    assert "good--plain" not in photos and "Baguette" in plain.split("</ul>")[0]


def test_a_morning_routine_nobody_told_goes_and_the_rest_of_the_sentence_stays():
    html = "<main><p>Each morning we shape the dough. Rolled every morning, baked well.</p></main>"
    f = [SiteFile(path="index.html", content=html)]
    assert pages.no_untold_times(f, "We make everything by hand.")[0].content == "<main><p>We shape the dough. Rolled, baked well.</p></main>"
    assert pages.no_untold_times(f, "We bake every morning.") == f
