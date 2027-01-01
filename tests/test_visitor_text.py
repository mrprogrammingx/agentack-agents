"""What visitors read on a finished site: whole sentences beside a price, no notes about missing details, a first screen
that holds together, and photos described as they are. The texts are a live florist's (2026-12-26)."""

import base64
import io

import httpx
import pytest
from PIL import Image

from agent import autofix, dead_ends
from agent.checks import ACCOUNT_LIMITS
from agent.pipeline import Models, base_css, run_pipeline
from agent.schemas import MasterPlan, PhotoFit, Review, SiteFile, SiteFiles
from agent.stock import Pixabay, photo_checker
from agent.structure import _price_apart, use_style_lists
from tests.fakes import FakeAgenTack, FakeLLM, plan, review, site

SAID = ("A website for Green Window, a flower shop in Yerevan. Fresh bouquets from 8,000 AMD, wedding flowers by arrangement, plants for "
        "the home. Every Saturday at 13:00 a bouquet-making class, 15,000 AMD per person. Open Tuesday to Sunday, 10:00 to 19:00.")
FOOTER = '<footer class="site-footer"><ul><li>Tuesday – Sunday, 10:00 – 19:00</li></ul></footer>'


def page(body: str, path: str = "index.html", lang: str = "en") -> SiteFile:
    rtl = ' dir="rtl"' if lang == "ar" else ""
    return SiteFile(path=path, content=f'<!doctype html><html lang="{lang}"{rtl}><head><meta charset="utf-8"><title>Green Window</title>'
                    f'<link rel="stylesheet" href="base.css"></head><body><main>{body}</main>{FOOTER}</body></html>')


def section(body: str, kind: str = "section") -> str:
    return f'<section class="{kind}"><div class="container">{body}</div></section>'


# ---- 1. a price that moves leaves a whole sentence -------------------------------------------------------------------

@pytest.mark.parametrize("text, left, price", [
    ("Fresh, cut to order, from 8,000 AMD.", "Fresh, cut to order.", "From 8,000 AMD"),
    ("Every Saturday at 13:00, 15,000 AMD per person.", "Every Saturday at 13:00.", "15,000 AMD per person"),
    ("Arranged to order from seasonal stems. From 8,000 AMD.", "Arranged to order from seasonal stems.", "From 8,000 AMD"),
    ("Թարմ ծաղկեփնջեր, սկսած 8,000 դրամից։", "Թարմ ծաղկեփնջեր։", "Սկսած 8,000 դրամից"),
    ("كل سبت الساعة 13:00، 15,000 درام للشخص.", "كل سبت الساعة 13:00.", "15,000 درام للشخص"),
])
def test_a_price_moves_with_its_own_words(text, left, price):
    assert _price_apart(f"<p>{text}</p>") == (f"<p>{left}</p>", price)


@pytest.mark.parametrize("text", [
    "Bouquets start from 8,000 AMD and are cut to order.", "A bouquet, cut fresh, costs 8,000 AMD.", "If you order two, 8,000 AMD.",
    "Small 5,000 AMD, large 9,000 AMD.", "Փունջն արժե 8,000 դրամ։", "تبدأ الباقات من 8,000 درام حسب الموسم."])
def test_a_price_inside_a_sentence_stays_there(text):
    assert _price_apart(f"<p>{text}</p>") == (f"<p>{text}</p>", "")


def test_a_price_alone_moves_whole():
    assert _price_apart("<p>A mug.</p><p><strong>$45.50</strong></p>") == ("<p>A mug.</p>", "$45.50")
    assert _price_apart("Nice <span>$4</span> each") == ("Nice <span>$4</span> each", "")


@pytest.mark.parametrize("style", ["shop", "local"])
def test_the_cards_of_the_about_page_read_well(style):
    html = use_style_lists(page(section(
        '<div class="grid"><div class="card"><h3>Bouquets</h3><p>Fresh, cut to order, from 8,000 AMD.</p></div>'
        '<div class="card"><h3>Saturday bouquet class</h3><p>Every Saturday at 13:00, 15,000 AMD per person.</p></div></div>')).content, style)
    assert "from ." not in html and ", per person" not in html
    assert ">Fresh, cut to order.</p>" in html and "From 8,000 AMD<" in html and "15,000 AMD per person<" in html


# ---- 2. no note to visitors about what is missing --------------------------------------------------------------------

FLOWERS = page(
    section("<h2>Wedding flowers</h2><p>Planning a wedding? Everything is discussed and priced by arrangement, so get in touch once contact "
            "details are on the site.</p>")
    + section('<h2>Come in or get in touch</h2><p>Contact details will be added to the site shortly.</p><div class="actions">'
              '<a class="button" href="class.html">Saturday class</a></div>', "order-band"), "flowers.html")
CLASS = page(section("<h1>Bouquet-making class</h1><p>A hands-on afternoon.</p>") + section(
    "<h2>Join a Saturday class</h2><p>Every Saturday at 13:00, 15,000 AMD per person. Contact details will be added to the site shortly — "
    "check back to book your place.</p>", "order-band"), "class.html")


def fix(files, **more):
    said = more.pop("said", SAID)
    out, notes = autofix.autofix([*files, base_css("shop")], site_name="Green Window", logos=set(), uploaded=set(), given=SAID, said=said, **more)
    return {f.path: f.content for f in out}, notes


def test_visitors_read_something_true_instead():
    out, notes = fix([page(section("<h1>Green Window</h1><p>Flowers.</p>")), FLOWERS, CLASS])
    html = out["flowers.html"] + out["class.html"]
    for gone in ("get in touch", "ontact details", "check back", "shortly"):
        assert gone not in html, gone
    assert "Everything is discussed and priced by arrangement.</p>" in html and "<h2>Come in</h2>" in html
    assert "Visit us Tuesday to Sunday, 10:00 to 19:00." in html and "Saturday class</a>" in html
    assert "Every Saturday at 13:00, 15,000 AMD per person.</p>" in html
    assert autofix.NOTES_OUT in notes


def test_a_change_to_the_live_site_takes_the_note_out_too():
    out, _ = fix([CLASS], said=None)
    assert "ontact details" not in out["class.html"] and "15,000 AMD per person.</p>" in out["class.html"]


@pytest.mark.parametrize("text, note", [
    ("Contact details coming soon.", True), ("Our phone number will be added soon.", True), ("The address will be announced.", True),
    ("Կոնտակտային տվյալները շուտով կավելացվեն։", True), ("ستضاف معلومات الاتصال قريبًا.", True),
    ("Prices will be discussed with you.", False), ("Opening hours are listed below.", False), ("New stems arrive weekly, come back often.", False),
    ("The phone will be ready tomorrow.", False), ("Շուտով նոր ծաղիկներ։", False), ("العنوان في وسط يريفان.", False)])
def test_what_is_a_note(text, note):
    assert dead_ends.is_note(text) is note


def test_the_owners_own_words_and_a_shop_people_walk_into_are_kept():
    assert not dead_ends.is_note("The address will be announced.", "A party. The address will be announced.")
    assert not dead_ends.asks_from_afar("Ask us about the season's flowers.") and dead_ends.asks_from_afar("Get in touch.")


@pytest.mark.parametrize("lang, days, line", [
    ("hy", "Երեքշաբթի – կիրակի", "Այցելեք մեզ՝ Երեքշաբթի – կիրակի, 10:00 – 19:00։"), ("ar", "الثلاثاء – الأحد", "زورونا: الثلاثاء – الأحد, 10:00 – 19:00.")])
def test_the_hours_in_the_sites_language(lang, days, line):
    html = page("", lang=lang).content.replace("Tuesday – Sunday", days)
    assert dead_ends.visit_line(html, SAID) == line
    assert dead_ends.visit_line(html, SAID + " By appointment only.") == ""


def test_only_the_owner_is_told_what_is_missing():
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site("Fresh bread daily. Contact details will be added to the site shortly.")), (Review, review())])
    events = list(run_pipeline("a bakery", llm=llm, agentack=FakeAgenTack().client(), models=Models("p", "b", "r")))
    done = next(e for e in events if e.type == "published")
    assert "ontact details" not in next(f.content for f in done.files if f.path == "index.html")
    assert any("Visitors can't reach you through the site yet" in str(e.data.get("text", "")) for e in events)


# ---- 3. the first screen holds together ------------------------------------------------------------------------------

HERO = ('<section class="hero hero--wide"><div class="container"><div class="hero__content"><p class="eyebrow">Flower shop</p><h1>{}</h1>'
        '<p class="lead">Bouquets from 8,000 AMD. Wedding flowers by arrangement.</p><dl class="fact-row"><div><dt>Open</dt><dd>Tuesday – Sunday'
        '</dd></div></dl><div class="actions"><a class="button" href="#a">See what we carry</a></div></div></div></section>')


def test_a_break_that_leaves_a_word_alone_goes():
    html = page(HERO.format('Bouquets cut fresh<br class="br-wide"> and plants for your home')).content
    assert "<h1>Bouquets cut fresh and plants for your home</h1>" in autofix.even_headline(html)
    kept = page(HERO.format("Eat well.<br>Live well.")).content
    assert autofix.even_headline(kept) == kept
    assert "<br" not in autofix.even_headline(page(HERO.format("Fresh<br>flowers for you")).content)


LINES = """() => { const h = document.querySelector('h1'), r = document.createRange(), lines = {};
  const w = document.createTreeWalker(h, 4); let n;
  while (n = w.nextNode()) for (const m of n.data.matchAll(/\\S+/g)) {
    r.setStart(n, m.index); r.setEnd(n, m.index + m[0].length);
    const y = Math.round(r.getClientRects()[0].top); lines[y] = (lines[y] || 0) + 1; }
  const box = (s) => document.querySelector(s).getBoundingClientRect();
  return { lines: Object.values(lines), gap: box('.actions').top - box('.lead').bottom, over: document.documentElement.scrollWidth - innerWidth }; }"""


def test_real_the_words_and_buttons_of_the_first_screen_stay_together(real_browser, tmp_path):
    from playwright.sync_api import sync_playwright

    heads = {"en": 'Bouquets cut fresh<br class="br-wide"> and plants for your home', "hy": "Թարմ փնջեր և բույսեր ձեր տան համար",
             "ar": "باقات طازجة ونباتات جميلة تزين بيتك كل يوم"}
    (tmp_path / "base.css").write_text(base_css("shop").content)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            for lang, head in heads.items():
                (tmp_path / "index.html").write_text(autofix.even_headline(page(HERO.format(head), lang=lang).content))
                for width in (1440, 390):
                    tab = browser.new_page(viewport={"width": width, "height": 900})
                    tab.goto((tmp_path / "index.html").as_uri())
                    seen = tab.evaluate(LINES)
                    assert min(seen["lines"]) >= 2 and seen["over"] <= 0, (lang, width, seen)
                    if width == 1440:
                        assert 0 <= seen["gap"] <= 64, (lang, seen)
                    tab.close()
        finally:
            browser.close()


# ---- 4. photos ---------------------------------------------------------------------------------------------------------

def photo(name: str, color: int) -> SiteFile:
    buffer = io.BytesIO()
    Image.new("RGB", (600, 400), (240, color, 90)).save(buffer, "WEBP")
    return SiteFile(path=f"images/stock-{name}.webp", content=base64.b64encode(buffer.getvalue()).decode(), encoding="base64")


TULIPS, FLORIST, PLANTS = photo("bright-flower-shop-interior", 140), photo("florist-arranging-bouquet", 90), photo("houseplants-on-shelf", 200)


def tile(f: SiteFile | None, name: str, alt: str = "The flower shop interior") -> str:
    img = f'<img class="tile__media" src="{f.path}" alt="{alt}" width="600" height="400">' if f else ""
    return f'<li class="tile">{img}<h3>{name}</h3></li>'


HOME = page(f'<section class="hero hero--wide"><div class="container"><div class="hero__content"><h1>Green flowers</h1></div><div class="hero__media">'
            f'<img src="{TULIPS.path}" alt="Inside Green Window — colourful tulips fill the shop"></div></div></section>')
TILES = page(section("<h1>Flowers</h1><ul class=\"tiles\">" + tile(FLORIST, "Bouquets") + tile(TULIPS, "Wedding flowers") + "</ul>"), "flowers.html")


def test_the_first_photo_never_stands_for_another_service():
    out, _ = fix([HOME, TILES, TULIPS, FLORIST])
    assert TULIPS.path in out["index.html"] and TULIPS.path not in out["flowers.html"] and "Wedding flowers" in out["flowers.html"]
    out, _ = fix([HOME, TILES, TULIPS, FLORIST, PLANTS])  # one no page uses takes its place
    assert TULIPS.path not in out["flowers.html"] and PLANTS.path in out["flowers.html"]


def test_the_alt_text_is_what_the_photo_shows():
    out, _ = fix([HOME, TULIPS], alts={TULIPS.path: "Orange tulips in a garden"})
    assert 'alt="Orange tulips in a garden"' in out["index.html"] and "Inside Green Window" not in out["index.html"]


def test_the_photo_check_describes_the_photo_in_the_same_answer():
    buffer = io.BytesIO()
    Image.new("RGB", (1200, 800), (240, 140, 40)).save(buffer, "JPEG")

    def handler(request):
        if request.url.host == "pixabay.com":
            return httpx.Response(200, json={"hits": [{"tags": "tulips, flowers, garden, orange", "largeImageURL": "https://cdn.pixabay.com/a.jpg"}]})
        return httpx.Response(200, content=buffer.getvalue())

    llm = FakeLLM([(PhotoFit, {"fits": True, "alt": "Orange tulips in a garden."})])
    [(f, note)] = Pixabay("k", transport=httpx.MockTransport(handler)).photos(
        ["bright flower shop interior with green plants"], ACCOUNT_LIMITS, shop=True, fits=photo_checker(llm, "r", "a flower shop"))
    assert note.alt == "Orange tulips in a garden" and len(llm.calls) == 1
    assert f.path == "images/stock-tulips-flowers-garden.webp"  # not the search it didn't answer
