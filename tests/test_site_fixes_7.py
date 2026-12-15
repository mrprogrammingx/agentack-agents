"""A live product-less shop build after #27, and what was still wrong with it:
1. each step numbered twice (the Builder's badge and the style's number); 2. tile titles drawn as underlined links
(<a class="tile__link"> and a .tile__overlay of its own); 3. the same photo twice on a page; 4. a stock photo whose
subject is the words "Online Shopping"; 5. invented kinds of goods ("Everyday Finds") after a vague answer the Planner
had recommended; 6. a contact section of two small links on an empty background; 7. an About page with no photo;
8. the Reviewer's notes ("index.html: … (line 104)") shown word for word in the chat. Each rule has its unit tests;
the last part runs the live pages (tests/fixtures/real/shop-vague-kinds/, scrubbed) through autofix and the browser."""

import base64
import io
import logging
import re
from pathlib import Path

import pytest
from PIL import Image

from agent import autofix, i18n, render, stock, structure
from agent.checks import ACCOUNT_LIMITS
from agent.design import styles
from agent.pipeline import base_css, plain_words, progress, run_pipeline, technical
from agent.questions import KIND_OPTIONS, SKIP, clean_questions, localize, no_vague_kinds, resolve_answers
from agent.schemas import Issue, MasterPlan, Option, PhotoFit, Question, Review, SiteFile, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, plan, review
from tests.test_site_fixes_3 import scene
from tests.test_site_fixes_4 import MODELS, en_page, f
from tests.test_site_fixes_6 import jpeg_of, library, rule

TG, TEL = "https://t.me/example", "tel:+37410000000"


def photo(path: str, size=(640, 420), colour="#9aa6a0") -> SiteFile:
    buf = io.BytesIO()
    Image.new("RGB", size, colour).save(buf, "WEBP")
    return SiteFile(path=path, content=base64.b64encode(buf.getvalue()).decode(), encoding="base64")


def html_of(files, path="index.html") -> str:
    return next(x.content for x in files if x.path == path)


# ---- 1. one number per step ----------------------------------------------------------------------------------------

LIVE_STEPS = ('<ol class="steps"><li><span class="badge">1</span><div><h3>Browse</h3><p>Look around.</p></div></li>'
              '<li><span class="step-num">2</span><div><h3>Message us</h3><p>On Telegram.</p></div></li>'
              '<li><div class="step__number">3.</div><h3>We confirm</h3><p>And arrange delivery.</p></li></ol>')


def test_number_badges_and_spans_inside_steps_go():
    html = structure.clean_steps(LIVE_STEPS)
    assert "badge" not in html and "step-num" not in html and "step__number" not in html
    assert re.findall(r"<h3>([^<]+)</h3>", html) == ["Browse", "Message us", "We confirm"]
    assert not re.search(r">\s*[123]\.?\s*<", html)
    assert structure.clean_steps(html) == html


def test_a_leading_number_in_the_text_or_heading_goes_and_other_numbers_stay():
    html = structure.clean_steps('<ol class="steps"><li>1. Write to us</li><li><h3>Step 2: Pay</h3><p>Cash.</p></li>'
                                 '<li><h3>3) Collect</h3></li><li><h3>24/7 help</h3></li><li><h3>1-hour delivery</h3>'
                                 '<p>2 kg max.</p></li></ol>')
    assert "<li>Write to us</li>" in html and "<h3>Pay</h3>" in html and "<h3>Collect</h3>" in html
    assert "<h3>24/7 help</h3>" in html and "<h3>1-hour delivery</h3>" in html and "<p>2 kg max.</p>" in html


def test_every_steps_list_is_cleaned_not_only_those_made_from_products():
    files, notes = autofix.autofix([f("index.html", en_page(f'<section class="section"><h2>How to order</h2>{LIVE_STEPS}'
                                                           '</section>')), base_css("shop")],
                                   site_name="Parcel Corner", logos=set(), uploaded=set(), language="en")
    assert "left one number per step" in notes and "badge" not in html_of(files).split('<ol class="steps">')[1]


def test_the_style_draws_one_number_and_no_rule_between_steps_in_a_column():
    shared = styles.css("shop")
    assert shared.count("counter(step)") == 1  # one number, drawn by ::before
    assert "display: none !important" in rule(shared, '.steps > li :is(.badge, [class*="step-num"], [class*="step__num"])')
    column = rule(shared, ".split .steps > li")
    assert "border-top: 0" in column and "grid-template-columns: 2.5rem minmax(0, 1fr)" in column


# ---- 2. tiles in the classes shop.css draws --------------------------------------------------------------------------

LIVE_TILES = ('<ul class="tiles"><li class="tile"><a href="https://t.me/example" class="tile__link" aria-label="Ask">'
              '<img class="tile__media" src="images/stock-a.webp" width="1280" height="857" alt="Shelves" loading="lazy">'
              '<div class="tile__overlay"><h3>Pantry</h3><p>Ask us what\'s in stock</p></div></a></li>'
              '<li class="tile"><div class="tile__body"><img src="images/stock-b.webp" alt=""><h4>Cleaning</h4></div></li></ul>')


def test_tiles_are_written_again_in_the_styles_classes():
    html = structure.normalise_tiles(LIVE_TILES)
    assert "tile__overlay" not in html and "tile__body" not in html and "<h4>" not in html
    assert ('<li class="tile"><a href="https://t.me/example" class="tile__link" aria-label="Ask"><img class="tile__media" '
            'src="images/stock-a.webp" width="1280" height="857" alt="Shelves" loading="lazy"><h3>Pantry</h3>'
            "<p>Ask us what's in stock</p></a></li>") in html
    assert '<li class="tile"><img class="tile__media" src="images/stock-b.webp" alt=""><h3>Cleaning</h3></li>' in html
    assert structure.normalise_tiles(html) == html and structure.tile_class_problems([f("index.html", html)]) == []


def test_tile_classes_the_style_doesnt_own_are_a_quality_issue():
    [issue] = structure.tile_class_problems([f("index.html", en_page(LIVE_TILES))])
    assert issue.category == "quality" and ".tile__overlay, .tile__body" in issue.detail and "tile__link" in issue.detail


def test_a_tile_that_is_a_link_is_a_card_not_underlined_words():
    css = styles.css("shop")
    assert "text-decoration: none" in rule(css, ".tile__link")
    assert "color: var(--ink)" in rule(css, ".tile__link h3")
    assert "color: var(--ink) !important" in rule(css, ".tiles .tile a.tile__link.tile__link")
    assert "translateY(-4px)" in rule(css, ".tile:has(> .tile__link:hover)")
    assert "outline: 3px solid var(--accent)" in rule(css, ".tile__link:focus-visible")


# ---- 3. each picture once per page --------------------------------------------------------------------------------

def twice(extra: str = "") -> str:
    return en_page('<section class="hero hero--split"><div class="container"><h1>Shop</h1><div class="hero__media">'
                   '<img src="images/stock-store.webp" alt="Store" width="1280" height="853"></div></div></section>'
                   '<section class="section"><div class="container"><div class="split"><div><h2>How to order</h2>'
                   '<p>Message us.</p></div><div><img src="images/stock-store.webp" alt="Store again" width="1280" '
                   f'height="853"></div></div></div></section>{extra}')


def test_a_picture_twice_on_a_page_is_a_quality_issue_and_a_logo_is_not():
    [issue] = structure.picture_problems([f("index.html", twice())])
    assert issue.category == "quality" and "images/stock-store.webp is shown 2 times" in issue.detail
    logo = en_page('<p>Hi</p>').replace("Parcel Corner</a>", '<img src="images/logo.png" alt=""></a>')
    logo = logo.replace("</main>", '</main><footer class="site-footer"><img src="images/logo.png" alt=""></footer>')
    assert structure.picture_problems([f("index.html", logo)]) == []


def test_the_second_use_shows_an_unused_stock_photo():
    files = [f("index.html", twice()), photo("images/stock-store.webp"), photo("images/stock-shelf.webp", (800, 600))]
    out, changed = autofix.one_picture_each(files)
    html = html_of(out)
    assert changed and html.count("stock-store.webp") == 1
    assert '<img src="images/stock-shelf.webp" alt="" width="800" height="600">' in html
    assert structure.repeated_pictures(html) == []


def test_with_no_photo_left_the_second_use_goes_and_its_column_with_it():
    out, changed = autofix.one_picture_each([f("index.html", twice()), photo("images/stock-store.webp")])
    html = html_of(out)
    assert changed and html.count("stock-store.webp") == 1 and "Store again" not in html
    assert 'class="split"' not in html and "<h2>How to order</h2>" in html  # one column left: a plain block


def test_another_page_may_show_the_same_photo_once():
    files = [f("index.html", twice()), f("about.html", en_page('<img src="images/stock-shelf.webp" alt="">')),
             photo("images/stock-store.webp"), photo("images/stock-shelf.webp")]
    html = html_of(autofix.one_picture_each(files)[0])
    assert "stock-shelf.webp" in html and structure.repeated_pictures(html) == []


# ---- 4. no written words as a stock photo's subject -------------------------------------------------------------

@pytest.mark.parametrize("tags", ["online shopping, box, cart", "e-commerce, laptop", "words, letters, wood",
                                  "sign, open, shop", "quote, motivation", "concept, delivery"])
def test_a_candidate_tagged_as_words_is_skipped(tags):
    asked = []
    found = library([(tags, jpeg_of(scene())), ("parcels on a table", jpeg_of(scene()))]).photos(
        ["parcels"], ACCOUNT_LIMITS, fits=lambda data, q: asked.append(q) or True)
    assert [n.role for _, n in found] == ["stock photo of parcels on a table"] and len(asked) == 1


def test_the_vision_question_turns_down_words_in_any_language():
    import inspect

    source = inspect.getsource(stock.photo_checker)
    for words in ("written words are", "in any language, the site's own included", "Online Shopping", "slogan"):
        assert words in source


# ---- 5. no invented kinds of goods --------------------------------------------------------------------------------

def kinds_question(recommended="mix", text="What kinds of items do you sell?") -> Question:
    return Question(id="kinds", text=text, recommended=recommended, allow_custom=False, options=[
        Option(value="mix", label="A mix of things", description="A bit of everything."),
        Option(value="home", label="Home goods", description=""),
        Option(value="gifts", label="Gifts", description=""),
        Option(value="food", label="Food", description="")])


def test_a_vague_option_is_never_recommended_for_the_kinds_question():
    [q, _details] = clean_questions([kinds_question()])
    # Ours in its place: concrete kinds, "Skip" recommended, own words allowed; no "Write your own" option.
    assert q["id"] == "kinds" and q["recommended"] == SKIP and q["allow_custom"]
    assert [o["value"] for o in q["options"]] == [*KIND_OPTIONS, SKIP] and len(q["options"]) == 4
    assert all(o["label"] != "Write your own" for o in q["options"])
    [kept, _] = clean_questions([kinds_question("home")])
    assert kept["recommended"] == "home" and kept["options"][0]["value"] == "mix"  # a named kind: left as written


def test_the_rule_is_for_the_kinds_question_and_speaks_the_persons_language():
    style = {"id": "look", "text": "What look do you like?", "recommended": "mixed",
             "options": [{"value": "mixed", "label": "Mixed styles", "description": ""},
                         {"value": "calm", "label": "Calm", "description": ""}], "allow_custom": False}
    assert no_vague_kinds(style)["recommended"] == SKIP  # a vague answer, whatever the question
    plain_q = {**style, "recommended": "calm"}
    assert no_vague_kinds(plain_q) == plain_q
    fa = no_vague_kinds({"id": "kinds", "text": "چه نوع کالاهایی می‌فروشید؟", "recommended": "all", "allow_custom": False,
                         "options": [{"value": "all", "label": "همه‌چیز", "description": ""},
                                     {"value": "food", "label": "خوراکی", "description": ""}]})
    [shown] = localize([fa], "fa")
    assert shown["recommended"] == SKIP and shown["options"][0]["label"] == i18n.TEXTS["fa"]["kinds.home"]
    assert shown["text"] == i18n.TEXTS["fa"]["kinds.again"] and shown["id"] == "kinds"


def test_skipping_the_question_gives_no_kinds():
    questions = clean_questions([kinds_question()])
    answers = resolve_answers(questions, "skip")
    assert answers[0]["answer"] == "Skip" and answers[0]["value"] == SKIP and not answers[0]["own"]


VAGUE = "I want a shop site, order on Telegram @example\nA mix of things"
NAMED = "My shop sells pantry goods, cleaning supplies and toiletries. Order on Telegram"
TILES = ('<section class="section section--tint"><div class="container"><div class="section__head center">'
         '<h2>What we carry</h2><p class="muted">A carefully chosen mix.</p></div><ul class="tiles">'
         '<li class="tile"><img class="tile__media" src="images/stock-a.webp" alt=""><h3>{a}</h3></li>'
         '<li class="tile"><img class="tile__media" src="images/stock-b.webp" alt=""><h3>{b}</h3></li>'
         '<li class="tile"><img class="tile__media" src="images/stock-c.webp" alt=""><h3>{c}</h3></li></ul></div></section>')
ORDER = f'<section class="hero"><h1>Shop</h1><a class="button" href="{TG}">Order on Telegram</a></section>'


def test_tile_headings_must_come_from_the_persons_words():
    html = en_page(TILES.format(a="Everyday Finds", b="Specialty Items", c="Fresh Picks"))
    assert structure.unnamed_tiles(html, VAGUE) == ["Everyday Finds", "Specialty Items", "Fresh Picks"]
    [issue] = structure.unnamed_tile_problems([f("index.html", html)], VAGUE)
    assert issue.category == "quality" and "Everyday Finds" in issue.detail
    named = en_page(TILES.format(a="Pantry", b="Cleaning supplies", c="Toiletries"))
    assert structure.unnamed_tiles(named, NAMED) == []


def test_invented_tiles_become_the_general_photo_grid():
    # Since the shop redesign: the invented words go, the photos stay as a grid with no words on them (it was one
    # photo beside the heading).
    html = autofix.carry_block(en_page(ORDER + TILES.format(a="Everyday Finds", b="Specialty Items", c="Fresh Picks")),
                               VAGUE, "Parcel Corner", "en")
    assert "Everyday Finds" not in html and "<h3>" not in html
    block = html[html.index('section--tint'):]
    assert '<div class="section__head"><h2>What we carry</h2><p>A carefully chosen mix.</p></div><ul class="tiles">' in block
    assert '<li class="tile"><img class="tile__media" src="images/stock-a.webp" alt=""></li>' in block
    assert f'</ul><div class="actions"><a class="button" href="{TG}"><span class="icon" data-icon="chat">' in block
    assert "Message us to ask what's in stock</a>" in block


def test_named_kinds_stay_and_an_invented_one_among_them_goes():
    page = en_page(ORDER + TILES.format(a="Pantry", b="Cleaning supplies", c="Fresh Picks"))
    html = autofix.carry_block(page, NAMED, "Parcel Corner", "en")
    assert html.count('<li class="tile">') == 2 and "Fresh Picks" not in html and "<h3>Pantry</h3>" in html
    named = en_page(ORDER + TILES.format(a="Pantry", b="Cleaning supplies", c="Toiletries"))
    assert autofix.carry_block(named, NAMED, "Parcel Corner", "en") == named


def test_the_block_speaks_the_pages_language_and_calls_when_there_is_only_a_phone():
    body = ('<section class="hero"><h1>فروشگاه</h1><a class="button" href="tel:+37410000000">تماس</a></section>'
            '<section class="section"><ul class="tiles"><li class="tile"><h3>چیزهای روزمره</h3></li></ul></section>')
    html = autofix.carry_block(en_page(body), "یک فروشگاه", "", "fa")
    assert "<h2>چه چیزهایی داریم</h2>" in html and "تماس بگیرید و بپرسید چه موجود است" in html


def test_autofix_on_a_follow_up_leaves_the_tiles_alone():
    page = en_page(TILES.format(a="Everyday Finds", b="Specialty Items", c="Fresh Picks"))
    files, _ = autofix.autofix([f("index.html", page), base_css("shop")], site_name="Parcel Corner", logos=set(),
                               uploaded=set(), language="en")  # said=None: a follow-up
    assert "Everyday Finds" in html_of(files)


# ---- 6. a contact list on its own is a card ------------------------------------------------------------------------

def test_a_contact_list_on_its_own_is_a_centred_card_of_large_rows():
    css = styles.css("shop")
    card = rule(css, ".section--contact .contact-list")
    for part in ("width: min(100%, 26rem)", "margin: var(--space-3) auto 0", "background: var(--surface)",
                 "box-shadow: var(--shadow)", "border: 1px solid var(--line)"):
        assert part in card
    assert "min-height: 4.25rem" in rule(css, ".section--contact .contact-list li")
    assert "border-top: 1px solid var(--line)" in rule(css, ".section--contact .contact-list li + li")
    assert "transparent" in rule(css, ".section--contact.section--dark .contact-list")


# ---- 7. a shop's About page gets a photo ------------------------------------------------------------------------

ABOUT = ('<section class="section"><div class="container"><div class="section__head"><span class="eyebrow">About</span>'
         '<h1>Personal service</h1></div><p>We choose with care.</p></div></section>')


def test_an_about_page_with_no_picture_gets_an_unused_stock_photo_under_its_heading():
    files = [f("index.html", en_page('<img src="images/stock-store.webp" alt="">')), f("about.html", en_page(ABOUT)),
             photo("images/stock-store.webp"), photo("images/stock-store-2.webp", (900, 600))]
    out, changed = autofix.about_photo(files)
    html = html_of(out, "about.html")
    assert changed and ('</h1></div><img class="section__photo" src="images/stock-store-2.webp" alt="" width="900" '
                        'height="600" loading="lazy"><p>') in html


def test_no_spare_photo_or_a_pictured_about_page_is_left_alone():
    used = [f("index.html", en_page('<img src="images/stock-store.webp" alt="">')), f("about.html", en_page(ABOUT)),
            photo("images/stock-store.webp")]
    assert autofix.about_photo(used) == (used, False)
    pictured = [f("about.html", en_page(ABOUT + '<img src="images/stock-a.webp" alt="">')), photo("images/stock-a.webp"),
                photo("images/stock-b.webp")]
    assert autofix.about_photo(pictured)[1] is False
    css = styles.css("shop")
    assert "aspect-ratio: 16 / 7" in rule(css, ".section__photo")


def hits_for(queries, seen=None):
    """A library where each search finds two photos of its own: a second search for the same words finds the next."""
    from tests.test_stock import pexels

    return pexels(seen=seen, results={q: [{"alt": f"{q} {n}", "src": {"large2x": f"https://images.pexels.com/photos/"
                                                                          f"{q.replace(' ', '-')}-{n}/a.jpeg"}}
                                          for n in (1, 2)] for q in queries})


def test_a_shop_with_an_about_page_searches_one_more_photo_within_the_limit():
    seen = []
    queries = ["corner shop interior", "pantry jars", "cleaning supplies"]
    page = {"files": [{"path": "index.html", "content": en_page("<p>Hi</p>")},
                      {"path": "about.html", "content": en_page(ABOUT)}], "summary": "A shop."}
    llm = FakeLLM([(MasterPlan, plan(style="shop", summary="A small shop", photo_queries=queries)),
                   *[(PhotoFit, {"fits": True})] * 4, (SiteFiles, page), (Review, review())])
    events = list(run_pipeline("a small shop, order on telegram +374 10 000000", llm=llm,
                               agentack=FakeAgenTack().client(), models=MODELS, stock=hits_for(queries, seen)))
    searched = [r.url.params["query"] for r in seen if r.url.host == "api.pexels.com"]
    assert searched == [*queries, "corner shop interior"]
    builder = next(c for c in llm.calls if c.schema == "SiteFiles").prompt
    assert "stock photo for the About page's first section" in builder
    assert events[-1].type == "published"
    eight = [*queries, "toiletries", "drinks", "snacks", "spices", "bread"]  # the limit is 8 since the shop redesign
    seen.clear()
    llm = FakeLLM([(MasterPlan, plan(style="shop", summary="A small shop", photo_queries=eight)),
                   *[(PhotoFit, {"fits": True})] * 8, (SiteFiles, page), (Review, review())])
    list(run_pipeline("a small shop, order on telegram +374 10 000000", llm=llm, agentack=FakeAgenTack().client(),
                      models=MODELS, stock=hits_for(eight, seen)))
    assert [r.url.params["query"] for r in seen if r.url.host == "api.pexels.com"] == eight  # already at the limit


def test_a_stock_role_can_be_given_per_search():
    found = hits_for(["shop"]).photos(["shop", "shop"], ACCOUNT_LIMITS, roles=["", "stock photo for the About page"])
    assert [n.role for _, n in found] == ["stock photo of shop 1", "stock photo for the About page: shop 2"]


# ---- 8. the person reads a plain progress line, never the Reviewer's notes ----------------------------------------

NOTES = [
    Issue(category="quality", path="index.html", detail="The 'How to order' section uses class 'products' for the "
          "steps list (line 104)…"),
    Issue(category="quality", path="", detail="…rules overriding colors. This is builder-generated repair code…"),
]


def test_the_reviewers_two_notes_reach_the_person_as_one_plain_line(caplog):
    caplog.set_level(logging.INFO, logger="agent.pipeline")
    shown = progress("issues", NOTES, "en")
    assert shown == {"issues": ["Fixing a few details…"]}
    assert all(not technical(line) and plain_words(line) == line for line in shown["issues"])
    assert "(line 104)" in caplog.text and "builder-generated repair code" in caplog.text  # the notes go to the log
    assert progress("issues", [], "en") == {"issues": []}
    assert progress("issues", NOTES, "fa") == {"issues": [i18n.TEXTS["fa"]["progress.fixing"]]}


def test_in_a_build_the_notes_go_to_the_builder_and_the_log_not_the_chat(caplog):
    caplog.set_level(logging.INFO, logger="agent.pipeline")
    one = {"files": [{"path": "index.html", "content": en_page("<p>Hi</p>")}], "summary": "A shop."}
    notes = [{"category": i.category, "path": i.path, "detail": i.detail} for i in NOTES]
    llm = FakeLLM([(MasterPlan, plan(language="en")), (SiteFiles, one), (Review, review(False, notes)),
                   (SiteFiles, one), (Review, review())])
    events = list(run_pipeline("a small shop", llm=llm, agentack=FakeAgenTack().client(), models=MODELS))
    reviews = [e.data["issues"] for e in events if e.type == "review"]
    assert reviews == [["Fixing a few details…"], []]
    shown = " ".join(str(e.data) for e in events if e.type in ("checks", "review", "summary"))
    for leak in ("index.html", "line 104", "products", "builder-generated", "colors"):
        assert leak not in shown, leak
    assert "(line 104)" in llm.calls[3].prompt and "builder-generated repair code" in llm.calls[3].prompt
    assert "builder-generated repair code" in caplog.text


# ---- the generated colour block survives the dead-CSS pass -------------------------------------------------------

def test_the_first_rule_of_the_colour_block_keeps_its_body():
    from agent import dead_css

    css = ("a { color: red; }\n/* agentack:contrast */\nbody.ac-page--about span.eyebrow { color: #2c2c2c !important; }\n"
           "body.ac-page--about p.lead { color: #ffffff !important; }\n/* end agentack:contrast */\n")
    assert dead_css.prune(css, set(), "") == css  # a live build lost "{ color: … }" here, and its two fixes with it
    out, _ = dead_css.remove_dead_css([f("index.html", "<p>x</p>"), f("styles.css", css)])
    assert out[1].content == css


# ---- the live pages, start to finish -------------------------------------------------------------------------------
# The live product-less shop after #27, scrubbed: its address, Telegram name and number replaced. The person kept the
# Planner's "A mix of things"; the Builder numbered its steps itself, invented three tiles in its own overlay markup,
# showed the shelf photo twice on the home page and gave the About page no photo.

REAL = Path(__file__).parent / "fixtures" / "real" / "shop-vague-kinds"
SAID = ("I want a website for my online shop Handpicked Goods, people order on Telegram @example or call "
        "+374 10 000000\nA mix of things")
VIEWPORTS = (("desktop", 1280, 800), ("tablet", 768, 1024), ("phone", 390, 844), ("small", 360, 740))
SPARE = "images/stock-online-shop-packages-delivery-2.webp"  # the About page's extra search


def real_files() -> list[SiteFile]:
    pages = {p: (REAL / p).read_text(encoding="utf-8") for p in ("index.html", "about.html")}
    srcs = sorted({s for h in pages.values() for s in re.findall(r'src="(images/[^"]+)"', h)})
    colours = ["#9aa6a0", "#a0869a", "#86a09a", "#9a9a86", "#8686a0"]
    pictures = [photo(p, colour=colours[n % len(colours)]) for n, p in enumerate([*srcs, SPARE])]
    return [f(p, h) for p, h in pages.items()] + [f("styles.css", (REAL / "styles.css").read_text(encoding="utf-8")),
                                                  base_css("shop"), *pictures]


def real_site() -> list[SiteFile]:
    files = real_files()
    return autofix.autofix(files, site_name="Handpicked Goods", logos=set(),
                           uploaded={x.path for x in files if x.encoding == "base64"}, language="en", given=SAID,
                           said=SAID)[0]


def test_the_real_pages_are_scrubbed():
    for name in ("index.html", "about.html", "styles.css"):
        text = (REAL / name).read_text(encoding="utf-8")
        assert "agentack.site" not in text and "openss" not in text and "88 445" not in text and "88445" not in text
        assert set(re.findall(r"tel:[^\"]+", text)) <= {TEL}
        assert set(re.findall(r"https://t\.me/[^\"]+", text)) <= {TG}


def test_the_real_pages_before_autofix_have_every_problem():
    files = real_files()
    index, about = html_of(files), html_of(files, "about.html")
    assert index.count('<span class="badge">') == 3  # numbered steps, on top of the style's numbers
    assert [i.detail.split(",")[0] for i in structure.tile_class_problems(files)] == [
        "the tiles use .tile__overlay"]
    assert structure.unnamed_tiles(index, SAID, "Handpicked Goods") == ["Everyday Finds", "Specialty Items", "Fresh Picks"]
    assert structure.repeated_pictures(index) == [("images/stock-curated-product-shelf-lifestyle.webp", 2)]
    assert structure.page_pictures(about) == []
    contact = index[index.index('id="contact"'):]
    assert 'class="contact-list"' in contact and 'class="button' not in contact  # the order band holds the buttons


def test_the_real_pages_after_autofix():
    files = real_site()
    index, about = html_of(files), html_of(files, "about.html")
    steps = index.split('<ol class="steps">')[1].split("</ol>")[0]
    assert "badge" not in steps and not re.search(r">\s*\d\.?\s*<", steps)
    assert re.findall(r"<h3>([^<]+)</h3>", steps) == ["Browse", "Message @example", "We confirm &amp; arrange"]
    for made_up in ("Everyday Finds", "Specialty Items", "Fresh Picks"):
        assert made_up not in index
    carry = index[index.index("<h2>What we carry</h2>"):]
    carry = carry[:carry.index("</section>")]
    assert "Message us to ask what's in stock</a>" in carry and f'href="{TG}" target="_blank" rel="noopener"' in carry
    # Since the shop redesign: the tiles' photos stay as a grid with no words on them.
    assert carry.count('<li class="tile"><img class="tile__media"') == 3 and "<h3>" not in carry
    assert '<img class="tile__media" src="images/stock-curated-product-shelf-lifestyle.webp"' in carry
    assert structure.plain_sections(index) == []
    for page in (index, about):
        assert structure.repeated_pictures(page) == []
    assert re.search(r'</h1>\s*</div><img class="section__photo" src="images/stock-[\w-]+\.webp" alt="" width="640" '
                     r'height="420" loading="lazy">', about)
    assert index.count('<section class="order-band') == 1 and "section--contact" in index
    assert structure.contact_problems(files) == [] and structure.order_band_problems(files, "shop") == []
    assert structure.picture_problems(files) == [] and structure.tile_class_problems(files) == []
    assert structure.unnamed_tile_problems(files, SAID, "Handpicked Goods") == []


def test_real_the_live_shop_passes_the_drawn_check(real_browser, monkeypatch):
    monkeypatch.setattr(render, "VIEWPORTS", VIEWPORTS)
    found = render.check_pages(real_site())
    assert [f"{i.category}: {i.detail}" for i in found] == []


MEASURE = """() => {
  const box = (el) => { const r = el.getBoundingClientRect(); return {left: r.left, right: r.right, top: r.top,
                                                                    width: r.width, height: r.height}; };
  const steps = [...document.querySelectorAll('.steps > li')].map((li) => {
    const before = getComputedStyle(li, '::before');
    const shown = [...li.querySelectorAll('*')].filter((x) => x.getBoundingClientRect().height > 0
      && /^[\\d.\\s]+$/.test(x.textContent.trim()));
    const lines = [li, ...li.querySelectorAll('*')].filter((x) => {
      const s = getComputedStyle(x); return ['Top', 'Bottom'].some((side) => parseFloat(s['border' + side + 'Width']) > 0
        && s['border' + side + 'Style'] !== 'none'); });
    return {counter: before.content, numbers: shown.length, lines: lines.length};
  });
  const list = document.querySelector('.section--contact .contact-list');
  const s = list && getComputedStyle(list);
  const rows = list ? [...list.children].map((li) => ({...box(li), icon: box(li.querySelector('.icon')).width})) : [];
  const tile = document.querySelector('.tile__link');
  const about = document.querySelector('.section__photo');
  return {width: document.documentElement.clientWidth, steps,
          list: list && {...box(list), background: s.backgroundColor, shadow: s.boxShadow, rows},
          about: about && box(about)};
}"""


def measure(files, page: str, width: int) -> dict:
    from playwright.sync_api import sync_playwright

    served = {x.path: x for x in files}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=render.BROWSER_ARGS)
        try:
            tab = browser.new_page(viewport={"width": width, "height": 800})
            tab.route("**/*", lambda route: render._serve(route, served))
            tab.goto(render._ORIGIN + page, wait_until="load")
            return tab.evaluate(MEASURE)
        finally:
            browser.close()


@pytest.mark.parametrize("width", [1280, 390])
def test_real_each_step_shows_one_number_and_no_stray_lines(real_browser, width):
    data = measure(real_site(), "index.html", width)
    assert len(data["steps"]) == 3
    for step in data["steps"]:
        assert step["counter"] == "counter(step)" and step["numbers"] == 0, step  # the style's number, nothing else
        assert step["lines"] == 0, step  # beside a photo: one under another, no rule between them


@pytest.mark.parametrize("width", [1280, 390])
def test_real_the_contact_list_is_a_centred_card_of_large_rows(real_browser, width):
    data = measure(real_site(), "index.html", width)
    card = data["list"]
    assert card["background"] not in ("rgba(0, 0, 0, 0)", "transparent") and card["shadow"] != "none"
    assert abs((card["left"] + card["right"]) / 2 - data["width"] / 2) <= 2  # centred
    assert card["width"] >= min(380, data["width"] - 40)
    assert len(card["rows"]) == 2
    for row in card["rows"]:
        assert row["height"] >= 64 and row["icon"] >= 40, row
    first, second = card["rows"]
    assert second["top"] >= first["top"] + first["height"] - 1  # one under another, never squeezed together


@pytest.mark.parametrize("width", [1280, 390])
def test_real_the_about_page_shows_its_photo_under_the_heading(real_browser, width):
    data = measure(real_site(), "about.html", width)
    assert data["about"] is not None and data["about"]["width"] >= data["width"] * .6 and data["about"]["height"] >= 150


def test_real_a_tile_that_is_a_link_lifts_and_is_not_underlined(real_browser):
    from playwright.sync_api import sync_playwright

    page = en_page(f'<section class="section section--dark"><div class="container">{LIVE_TILES}</div></section>')
    files = [f("index.html", structure.normalise_tiles(page)), base_css("shop"), photo("images/stock-a.webp"),
             photo("images/stock-b.webp")]
    served = {x.path: x for x in files}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=render.BROWSER_ARGS)
        try:
            tab = browser.new_page(viewport={"width": 1280, "height": 800})
            tab.route("**/*", lambda route: render._serve(route, served))
            tab.goto(render._ORIGIN + "index.html", wait_until="load")
            look = tab.evaluate("""() => { const a = document.querySelector('.tile__link'), h = a.querySelector('h3');
              const ink = getComputedStyle(document.documentElement).getPropertyValue('--ink').trim();
              const probe = document.createElement('i'); probe.style.color = ink; document.body.append(probe);
              return {line: getComputedStyle(h).textDecorationLine, colour: getComputedStyle(h).color,
                      ink: getComputedStyle(probe).color}; }""")
            assert look["line"] == "none" and look["colour"] == look["ink"], look
            before = tab.evaluate("document.querySelector('.tile').getBoundingClientRect().top")
            tab.hover(".tile__link")
            tab.wait_for_timeout(400)
            after = tab.evaluate("document.querySelector('.tile').getBoundingClientRect().top")
            assert after <= before - 3
        finally:
            browser.close()
