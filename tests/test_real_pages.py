"""The four sites the real models built on 2026-12-12 (tests/fixtures/real/<style requested>/; the portfolio
one is its first attempt), and what went wrong with them. Tests named test_real_* draw in Chromium."""

import base64
import io
import pathlib
import re

import pytest
from PIL import Image

from agent import render, structure
from agent.autofix import autofix
from agent.design import styles
from agent.pipeline import base_css
from agent.schemas import MasterPlan, Review, SiteFile, SiteFiles

ROOT = pathlib.Path(__file__).parent / "fixtures" / "real"
REQUESTS = {
    "clinic": "ی لندینگ پیج طراحی کن واسه ی دندون پزشک تو ایروان که قسمت رزرو وقت در واتساپ هم داشته باشه. شماره واتساپ: +374 98765432",
    "shop": "A website for a small ceramics shop called Nila. We sell: blue cup $12, deep bowl $18, teapot $40, small plate. "
            "Orders on WhatsApp +374 98765432.",
    "local": "یک سایت برای نانوایی ساری در ایروان. نان خمیرترش ۱۸۰۰ درام، کروسان کره‌ای ۹۰۰ درام. سفارش در واتساپ: +374 98765432",
    "portfolio": "A portfolio site for Kian Studio, a two-person studio doing brand identity and small websites. "
                 "Contact: hello@kian.example",
}
LANG = {"clinic": "fa", "shop": "en", "local": "fa", "portfolio": "en"}
VIEWPORTS = (("desktop", 1280, 800), ("phone", 375, 812))


def page(name: str) -> str:
    return (ROOT / name / "index.html").read_text(encoding="utf-8")


def photo(path: str) -> SiteFile:
    buf = io.BytesIO()
    Image.new("RGB", (640, 420), "#9aa6a0").save(buf, "WEBP")
    return SiteFile(path=path, content=base64.b64encode(buf.getvalue()).decode(), encoding="base64")


def built(name: str) -> list[SiteFile]:
    """The real page through today's autofix, in the style its request now gets."""
    html = page(name)
    files = [SiteFile(path="index.html", content=html),
             SiteFile(path="styles.css", content=(ROOT / name / "styles.css").read_text(encoding="utf-8")),
             base_css(name), *map(photo, sorted(set(re.findall(r'src="(images/[^"]+)"', html))))]
    return autofix(files, site_name="X", logos=set(), uploaded={f.path for f in files}, language=LANG[name])[0]


def body(name: str) -> str:
    return built(name)[0].content


# ---- the style ------------------------------------------------------------------------------------------

def test_priced_goods_are_a_shop_whatever_the_planner_said():
    for planned in ("local", "clinic", "", "shop"):
        assert styles.choose(planned, REQUESTS["shop"]) == "shop"
    assert styles.choose("local", REQUESTS["local"]) == "local"  # a bakery with prices is not
    for other in ("clinic", "portfolio"):
        assert styles.choose(other, REQUESTS[other]) == other
    assert styles.choose("shop", "فروشگاه سفال. فنجان ۱۲ دلار، کاسه ۱۸ دلار", None) == "shop"
    assert styles.choose("clinic", "a dentist: filling $40, cleaning $30") == "clinic"


# ---- structure ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", REQUESTS)
def test_every_header_hero_section_and_footer_has_a_container(name):
    root = structure.tree(body(name))
    boxes = [n for n in root.walk() if {"site-header", "hero", "section", "site-footer"} & set(n.classes)]
    assert boxes and all(any("container" in c.classes for c in n.children) for n in boxes)
    assert structure.add_containers(body(name)) == body(name)


@pytest.mark.parametrize("name", REQUESTS)
def test_the_styles_css_no_longer_redraws_the_styles_lists(name):
    css = next(f.content for f in built(name) if f.path == "styles.css")
    assert not structure._OWNED.search(re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL))
    assert "--accent" in css and css.count("{") == css.count("}")


def test_card_grids_become_the_styles_lists_without_icons():
    local = body("local")
    assert '<ol class="steps">' in local and 'class="card' not in local and 'class="grid"' not in local
    assert 'data-icon="bread"' not in local and 'class="menu__name"' in local
    clinic = body("clinic")
    assert 'class="grid"' not in clinic  # a feature list inside a column stays that column's bullets
    shop = body("shop")
    assert '<ul class="products">' in shop and 'class="menu"' not in shop
    assert shop.count('<li class="product">') == 4 and shop.count('class="product__price"') == 3


def test_bullets_inside_a_card_stay_bullets_and_cards_lose_their_icons():
    card = ('<div class="card"><span class="icon" data-icon="code"></span><h3>Web</h3>'
            '<ul class="feature-list"><li><h4>Design</h4></li><li><h4>Build</h4></li></ul></div>')
    out = structure.use_style_lists(f'<section class="section"><div class="split">{card}{card}</div></section>', "portfolio")
    assert out.count('<ul class="feature-list">') == 2 and 'class="work"' not in out and "data-icon" not in out


# ---- nothing the person never mentioned: reported, never deleted ------------------------------------------

def section(heading: str, *titles: str, id_: str = "s") -> str:
    items = "".join(f"<li><h3>{t}</h3><p>Text.</p></li>" for t in titles)
    return (f'<header class="site-header"><nav><ul><li><a href="#{id_}">Go</a></li></ul></nav></header>'
            f'<main><section class="section" id="{id_}"><div class="container"><h2>{heading}</h2><ul>{items}</ul></div></section></main>')


def wrap(html: str) -> list[SiteFile]:
    return [SiteFile(path="index.html", content=f"<!doctype html><html><body>{html}</body></html>"),
            SiteFile(path="styles.css", content=":root{--accent:#000}"), base_css("clinic")]


# What the person asked for, and the page that holds it: each is kept by every step in code, and none is sent to
# the Builder to remove (a doubtful one may go to the Reviewer, who reads the request).
KEEP = {
    "team they asked for": ("دکتر آنا و دکتر بن را اضافه کن", section("تیم ما", "دکتر آنا", "دکتر بن"), "دکتر آنا"),
    "work they named": ("سایت نمونه کار من. لوگوی کافه آنی را هم بگذار", section("نمونه کارها", "لوگوی کافه آنی"), "کافه آنی"),
    "technology in a gadget shop": ("A tech gadget shop: wireless earbuds $40, phone stand $15",
                                    section("Latest technology", "Wireless earbuds", "Phone stand"), "Wireless earbuds"),
    "a café's room": ("یک سایت برای کافه رز در ایروان. فضای دنج و قهوه دمی", section("محیط کافه", "فضای دنج"), "فضای دنج"),
    "work with us": ("A design studio site. We are hiring a junior designer.",
                     section("Work with us", "Junior designer"), "Junior designer"),
    "work named in other words": ("Portfolio for Lena. I designed the Ani café logo and built the Tumo center's site.",
                                  section("Selected work", "Brand for Ani Coffee House", "Website for Tumo Center"),
                                  "Website for Tumo Center"),
}


@pytest.mark.parametrize("case", KEEP)
def test_requested_content_is_kept_and_never_sent_for_removal(case):
    given, html, words = KEEP[case]
    files = wrap(html)
    for style in styles.STYLES:  # autofix, in every style, on a new site and a follow-up
        marked = [f.model_copy(update={"content": base_css(style).content}) if f.path == "base.css" else f for f in files]
        out = autofix(marked, site_name="X", logos=set(), uploaded=set(), language="en")[0]
        assert words in out[0].content and html.count("<h3>") == out[0].content.count("<h3>"), (style, case)
    issues, _doubts = structure.review_unmentioned(files, given)
    assert issues == [], issues
    assert structure.drop_unnamed_work(files[0].content, given) == files[0].content


def test_doubtful_sections_go_to_the_reviewer():
    _issues, doubts = structure.review_unmentioned(wrap(KEEP["technology in a gadget shop"][1]), KEEP["technology in a gadget shop"][0])
    assert doubts and "Latest technology" in doubts[0]
    _issues, doubts = structure.review_unmentioned(wrap(KEEP["work named in other words"][1]), KEEP["work named in other words"][0])
    assert doubts and "Selected work" in doubts[0]


def test_invented_team_and_equipment_are_reported_not_removed():
    files = built("clinic")
    for words in ('id="team"', "تجهیزات"):
        assert words in files[0].content  # autofix removes nothing
    issues, doubts = structure.review_unmentioned(files, REQUESTS["clinic"])
    found = " ".join(i.detail for i in issues) + " ".join(doubts)
    assert "the team" in found and "equipment" in found
    assert all(i.category == "quality" for i in issues)


def test_the_saved_portfolio_still_publishes_without_the_six_invented_projects():
    files = built("portfolio")
    assert "coffee roaster" in files[0].content  # autofix leaves it; the Builder is told to remove it
    issues, _ = structure.review_unmentioned(files, REQUESTS["portfolio"])
    assert any("lists work the person never mentioned" in i.detail for i in issues)
    out = structure.drop_unnamed_work(files[0].content, REQUESTS["portfolio"], "Kian Studio")  # after the last round
    for project in ("coffee roaster", "bookshop", "architecture practice", "ceramics studio", "nutrition", "landscape"):
        assert project not in out
    assert 'id="work"' not in out and 'href="#work"' not in out
    assert 'id="services"' in out and 'id="studio"' in out and "hello@kian.example" in out
    assert "Send your projects" in structure.ask_for_work("en") and structure.ask_for_work("xx") == structure.ask_for_work("en")


def test_the_plan_loses_only_a_work_list_and_only_when_no_work_was_named():
    plan = MasterPlan(pages=[{"path": "index.html", "title": "t", "purpose": "p", "sections": [
        "Hero: the name", "Work: 4–6 numbered project cards, each with a title", "Services: two columns",
        "Our team: three people", "Work with us: hiring", "Latest technology: the gadgets"]}],
        must_include=["Email", "Selected work"])
    out = structure.scrub_plan(plan, REQUESTS["portfolio"])
    assert out.pages[0].sections == ["Hero: the name", "Services: two columns", "Our team: three people",
                                     "Work with us: hiring", "Latest technology: the gadgets"]
    assert out.must_include == ["Email"]
    for given in ("my projects are A and B", KEEP["work named in other words"][0], KEEP["work they named"][0]):
        assert structure.scrub_plan(plan, given) == plan


# ---- drawn ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", REQUESTS)
def test_real_the_real_pages_draw_clean(real_browser, monkeypatch, name):
    monkeypatch.setattr(render, "VIEWPORTS", VIEWPORTS)
    drawn = render.check_and_fix_pages(built(name))
    assert [i.detail for i in drawn.issues if i.category == "broken"] == []


def simple(body_: str, css: str = "", lang: str = "en", style: str = "clinic") -> list[SiteFile]:
    head = ('<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>T</title>'
            '<link rel="stylesheet" href="base.css"><link rel="stylesheet" href="styles.css">')
    return [SiteFile(path="index.html", content=f'<!doctype html><html lang="{lang}"><head>{head}</head><body>{body_}</body></html>'),
            SiteFile(path="styles.css", content=css), base_css(style)]


def test_real_text_without_a_container_touches_the_edge_at_both_widths(real_browser, monkeypatch):
    monkeypatch.setattr(render, "VIEWPORTS", VIEWPORTS)
    bare = '<main><section class="hero"><h1>Hello there</h1><p>Text against the side.</p></section></main>'
    found = [i for i in render.check_pages(simple(bare)) if "touches the side" in i.detail]
    assert {("desktop" in i.detail, "phone" in i.detail) for i in found} == {(True, False), (False, True)}
    assert not [i for i in render.check_pages(simple(structure.add_containers(bare))) if "touches the side" in i.detail]
    # a site from before styles is not blocked for it: a follow-up there could not be repaired in code
    assert not [i for i in render.check_pages(simple(bare, style="")) if "touches the side" in i.detail]


@pytest.mark.parametrize("lang, word", [
    ("en", "remembering"), ("de", "Kraftfahrzeughaftpflicht"), ("ru", "достопримечательности"), ("fa", "دندان‌پزشکی‌هایشان")])
def test_real_a_word_broken_across_lines_is_found_and_made_to_fit(real_browser, monkeypatch, lang, word):
    monkeypatch.setattr(render, "VIEWPORTS", VIEWPORTS)
    css = "h1 { font-size: 110px !important; overflow-wrap: anywhere; } .hero h1 { max-width: none }"
    css = css.replace("110px", "150px" if lang == "fa" else "110px")
    files = simple(f'<main><section class="section"><div class="container"><h1>{word}</h1></div></section></main>', css, lang)
    assert any("broken across two lines" in i.detail for i in render.check_pages(files))
    # the Builder's own rule is !important here, so the fit needs the stronger selector it writes
    drawn = render.check_and_fix_pages(files)
    assert not [i for i in drawn.issues if "broken across" in i.detail], drawn.issues


DARK = (":root{--bg:#050505;--surface:#0a0a0a;--tint:#000000;--ink:#f4f4f4;--muted:#c9c9c9;--accent:#f4f4f4;--on-accent:#000;"
        "--dark:#000000;--on-dark:#f4f4f4}")
TEXT = ('<main><section class="section"><div class="container"><h1>Dark studio</h1><p>Readable light text.</p></div></section>'
        '<section class="section section--dark" style="min-height:900px"><div class="container"><h2>More</h2></div></section></main>')


def test_real_a_readable_dark_page_is_not_a_black_screen(real_browser):
    found = render.check_pages(simple(TEXT, DARK))
    assert [i.detail for i in found if "mostly empty" not in i.detail] == []  # its 900 px section holds one word


def test_real_an_unstyled_black_shape_is_still_caught_on_light_and_dark_pages(real_browser):
    blob = '<svg viewBox="0 0 10 10" width="1200" height="700"><rect width="10" height="10"/></svg>'
    for css in ("", DARK):
        found = render.check_pages(simple(TEXT.replace("<h1>", blob + "<h1>"), css))
        assert any("solid black" in i.detail for i in found), css


# ---- in the pipeline ------------------------------------------------------------------------------------

def run_portfolio(request: str, *, site_id=None, current=None):
    from agent.pipeline import Models, run_pipeline
    from tests.fakes import FakeAgenTack, FakeLLM, plan, review, site
    from tests.fakes import page as fake_page

    work = section("Selected work", "Brand for a coffee roaster", "Website for a bookshop", id_="work")
    files = site()
    files["files"][0]["content"] = fake_page("Kian Studio", work.replace("<header", "<div").replace("</header>", "</div>")
                                             + "<p>Contact: hello@kian.example</p>")
    class BySchema(FakeLLM):  # each call answered by what it asks for, however many rounds there are
        def chat(self, model, system, messages, schema, on_text=None):
            answer = [(MasterPlan, plan(style="portfolio")), (SiteFiles, files), (Review, review())]
            self.script = [(schema, next(v for k, v in answer if issubclass(schema, k)))]
            return super().chat(model, system, messages, schema, on_text)

    llm = BySchema([])
    agentack = FakeAgenTack()
    if site_id:
        agentack.sites[site_id] = {"files": [], "version": 1, "slug": site_id}
    events = list(run_pipeline(request, llm=llm, agentack=agentack.client(), models=Models("p", "b", "r"),
                               site_id=site_id, current_files=current))
    published = next(e for e in events if e.type == "published")
    summary = next(e for e in events if e.type == "summary")
    return next(f.content for f in published.files if f.path == "index.html"), summary.data["text"], llm



def test_a_new_portfolio_with_no_work_named_is_published_without_the_list_and_the_person_is_asked():
    html, text, llm = run_portfolio(REQUESTS["portfolio"])
    assert "coffee roaster" not in html and 'href="#work"' not in html and "hello@kian.example" in html
    assert "Send your projects" in text
    builder_prompts = [c.prompt for c in llm.calls if c.schema == "SiteFiles"][1:]
    assert any("lists work the person never mentioned" in p for p in builder_prompts)  # the Builder was told first


def test_a_new_portfolio_whose_work_was_named_keeps_it_and_the_reviewer_decides():
    html, text, llm = run_portfolio("Portfolio for Kian Studio. Our projects: a coffee roaster's brand, a bookshop site.")
    assert "Brand for a coffee roaster" in html and "Website for a bookshop" in html and "Send your projects" not in text
    assert any("Sections code could not judge" in c.prompt for c in llm.calls if c.schema == "Review")


def test_a_follow_up_never_loses_anything_and_questions_nothing():
    from agent.pipeline import base_css as css
    from tests.fakes import site
    current = [*(SiteFile(**f) for f in site()["files"]), css("portfolio")]
    html, text, llm = run_portfolio("add a phone number", site_id="s1", current=current)
    assert "Brand for a coffee roaster" in html and "Send your projects" not in text
    assert not any("never mentioned" in c.prompt or "could not judge" in c.prompt for c in llm.calls)
