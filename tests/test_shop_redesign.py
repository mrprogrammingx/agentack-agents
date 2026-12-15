"""The shop redesign and what a shop must know before it is built.

A live shop build passed every check and still looked dated and empty: one laptop photo, three plain lines under "What
we carry", wide pale sections, and the name "Openss" taken from the person's Telegram @openss. Part A: an image-led shop
style (photo hero, a bento grid of photos, cards with depth, step cards, a strong order band, three palettes, up to 8
stock photos, no desk or laptop as a shop's first photo, and a check that every home-page section shows something).
Part B: a vague or missing answer on what the shop sells asks once more; a username is never the shop's name.
Tests named test_real_* draw in Chromium (the server image)."""

import re

import pytest

from agent import render, stock, structure
from agent.agents import planner
from agent.autofix import carry_grid
from agent.design import styles
from agent.pipeline import kinds_named, run_pipeline, shop_queries
from agent.questions import (
    DETAILS, KIND_OPTIONS, KINDS_ID, SKIP, brand_free, chosen_kind, ensure_name_question, from_username, handles,
    kinds_answer, kinds_question, kinds_skipped, resolve_answers, vague_kinds, with_kinds_question,
    without_brand_options,
)
from agent.schemas import MasterPlan, PlanWithQuestions, Question, Option, Review, SiteFiles
from tests import shop_redesign_pages as pages
from tests.fakes import FakeAgenTack, FakeLLM, plan as plan_dict, review
from tests.test_site_fixes_4 import MODELS, en_page, f
from tests.test_site_fixes_6 import contrast, hex_rgb, mix, rule


def plan(**kw) -> MasterPlan:
    return MasterPlan.model_validate(plan_dict(**kw))


SHOP = styles.css("shop").split("/* ---- style: shop")[1]


# ---- Part A: the style ------------------------------------------------------------------------------------------------

def test_the_hero_is_a_full_bleed_split_with_a_large_tight_headline_on_a_tint():
    hero = rule(SHOP, ".hero.hero--split")
    assert "linear-gradient(135deg, color-mix(in srgb, var(--accent) 14%, var(--bg))" in hero and "--accent-2" in hero
    assert "max-width: none; padding: 0" in rule(SHOP, ".hero.hero--split > .container")
    img = rule(SHOP, ".hero.hero--split .hero__media img")
    assert "height: 100% !important" in img and "object-fit: cover" in img and "border-radius: 0 !important" in img
    h1 = rule(SHOP, ".hero--split h1")
    size = re.search(r"clamp\(([\d.]+)rem, ([\d.]+)vw, ([\d.]+)rem\)", h1)
    assert 3.5 <= min(float(size.group(2)) * 12.8 / 16, float(size.group(3))) <= 4.5  # at 1280 px: 3.5 to 4.5rem
    assert "line-height: 1.02" in h1
    phone = SHOP[SHOP.index("@media (max-width: 859px)"):]
    assert ".hero--split .hero__media { order: -1; }" in phone
    assert ".hero.hero--split .actions .button { flex: none !important; width: 100% !important; }" in phone


def test_the_photo_grid_is_a_bento_of_rounded_shadowed_photos_with_caption_chips():
    tile = rule(SHOP, ".tile")
    assert "border-radius: var(--radius)" in tile and "box-shadow: var(--shadow)" in tile
    assert "grid-column: span 2; grid-row: span 2" in rule(SHOP, ".tiles > li:first-child")
    wide = SHOP[SHOP.index("@media (min-width: 900px) {\n  .tiles"):]
    assert "grid-template-columns: repeat(4, minmax(0, 1fr))" in wide and "grid-auto-flow: dense" in rule(SHOP, ".tiles")
    chip = rule(SHOP, ".tile :is(h3, p)")
    assert "background: var(--surface)" in chip  # solid, so the words never sit on the photo itself
    assert "position: absolute; inset: 0" in rule(SHOP, ".tile__media")


def test_cards_lift_sections_alternate_steps_are_cards_and_the_band_is_strong():
    assert "var(--shadow-lift)" in rule(SHOP, ".product:hover") and "translateY(-4px)" in rule(SHOP, ".product:hover")
    assert "--shadow-lift:" in SHOP and SHOP.count("rgba(0, 0, 0") >= 6  # layered shadows
    assert "background: var(--tint)" in SHOP[SHOP.index("main > .section:not(.section--dark, .order-band):nth-child"):][:200]
    step = rule(SHOP, ".steps > li")
    assert "background: var(--surface)" in step and "box-shadow: var(--shadow)" in step
    assert "font-size: clamp(2.6rem, 4vw, 3.4rem)" in rule(SHOP, ".steps > li::before")
    assert "flex-basis: 100%" in SHOP[SHOP.index("@media (max-width: 640px) { .steps"):][:90]  # stacked on a phone
    assert "flex-wrap: wrap" in rule(SHOP, ".steps")  # a lone last step takes the whole row
    band = rule(SHOP, ".order-band")
    assert "background: var(--accent)" in band and "clamp(3.5rem, 8vw, 6rem)" in band
    assert "min-height: 56px" in rule(SHOP, ".order-band .button")
    assert "font-weight: 800" in rule(SHOP, "h1, h2, h3")


@pytest.mark.parametrize("mood", styles.SHOP_PALETTES)
def test_each_shop_palette_passes_aa_in_light_and_dark_sections(mood):
    p = {k: hex_rgb(v) for k, v in styles.SHOP_PALETTES[mood].items()}
    hero = [mix(p["accent"], p["bg"], .14), mix(p["accent-2"], p["bg"], .22)]
    for name, back in {"bg": p["bg"], "surface": p["surface"], "tint": p["tint"], "hero": hero[0], "hero 2": hero[1]}.items():
        for text in ("ink", "muted", "accent"):
            assert contrast(p[text], back) >= 4.5, (mood, text, name)
    assert contrast(p["ink"], mix(p["accent"], p["surface"], .13)) >= 4.5  # the filled second button
    assert contrast(p["on-accent"], p["accent"]) >= 4.5 and contrast(p["on-accent-2"], p["accent-2"]) >= 4.5
    for text in ("on-dark", "on-dark-muted"):
        assert contrast(p[text], p["dark"]) >= 4.5, (mood, text)
    assert contrast(p["on-dark"], mix(p["on-dark"], p["dark"], .14)) >= 4.5


def test_the_planner_and_builder_are_given_the_three_palettes_and_the_new_structure():
    for text in (planner.PROMPT, styles.prompt("shop")):
        assert "## Shop palettes" in text and all(f"`{m}`" in text for m in ("warm", "fresh", "bold"))
    assert styles.palette_css("bold").startswith(":root { --bg: #f7f6fc;")
    shop = styles.prompt("shop")
    assert "`section.hero.hero--split`" in shop and "4 to 6" in shop and "<ol class=\"steps\">" in shop
    assert "never a heading over only grey text" in shop.lower()


# ---- Part A: every section shows something ---------------------------------------------------------------------------

def test_a_section_of_words_alone_on_a_shops_home_page_is_a_problem():
    words = '<section class="section" id="why"><div class="container"><h2>Why us</h2><p>We care.</p></div></section>'
    steps = '<section class="section"><h2>How</h2><ol class="steps"><li><h3>Ask</h3></li></ol></section>'
    page = en_page(words + steps)
    [issue] = structure.section_visual_problems([f("index.html", page)], "shop")
    assert issue.category == "quality" and '"Why us"' in issue.detail
    assert structure.section_visual_problems([f("index.html", page)], "clinic") == []
    assert structure.section_visual_problems([f("about.html", page)], "shop") == []
    icons = words.replace("<p>We care.</p>", '<ul class="feature-list"><li><span class="icon"><svg></svg></span>A</li></ul>')
    assert structure.plain_sections(en_page(icons)) == ["Why us"]  # icons are not a visual
    contact = '<section class="section section--contact"><h2>Contact</h2><ul class="contact-list"><li>x</li></ul></section>'
    assert structure.plain_sections(en_page(contact)) == []  # drawn as a card


def test_the_check_runs_in_the_pipeline():
    import inspect

    from agent import pipeline
    assert "structure.section_visual_problems(files, style)" in inspect.getsource(pipeline)


# ---- Part A: the photo grid is always there, and full ----------------------------------------------------------------

def photos(*paths):
    return [pages.picture(p, n, (640, 420)) for n, p in enumerate(paths)]


def test_a_section_of_filler_lines_becomes_a_grid_of_the_spare_stock_photos():
    files = pages.plain_files()
    out, changed = carry_grid(files)
    html = next(x.content for x in out if x.path == "index.html")
    carry = html[html.index('id="what-we-carry"'):]
    carry = carry[:carry.index("</section>")]
    assert changed and carry.count('<li class="tile"><img class="tile__media"') == 5
    assert "feature-list" not in carry and "Wide selection" not in carry and "<h3>" not in carry
    assert "<h2>What we carry</h2>" in carry and "Ask what's in stock</a>" in carry
    assert structure.repeated_pictures(html) == []


def test_a_grid_with_no_words_is_topped_up_to_six_and_a_captioned_or_full_one_is_left():
    tiles = "".join(f'<li class="tile"><img class="tile__media" src="images/stock-{c}.webp" alt=""></li>' for c in "ab")
    page = en_page(f'<section class="section"><h2>What we carry</h2><ul class="tiles">{tiles}</ul></section>')
    spare = photos(*(f"images/stock-{c}.webp" for c in "abcdefgh"))
    out, changed = carry_grid([f("index.html", page), *spare])
    assert changed and out[0].content.count('<li class="tile">') == 6
    captioned = page.replace('alt=""></li>', 'alt=""><h3>Candles</h3></li>')
    assert carry_grid([f("index.html", captioned), *spare])[1] is False
    goods = "".join(f'<li class="product"><h3>{n}</h3><p class="product__price">${p}</p></li>' for n, p in (("Cup", 12), ("Bowl", 18)))
    products = en_page(f'<section class="section"><h2>Products</h2><ul class="products">{goods}</ul></section>' + page)
    assert structure.has_products(products)
    assert carry_grid([f("index.html", products), *spare])[1] is False
    too_few = en_page('<section class="section"><h2>What we carry</h2><p>Ask us.</p></section>')
    assert carry_grid([f("index.html", too_few), *photos("images/stock-a.webp")])[1] is False


# ---- Part A: stock photos --------------------------------------------------------------------------------------------

def test_a_shop_gets_up_to_eight_stock_photos():
    assert stock.MAX_STOCK == 8


@pytest.mark.parametrize("query", ["online shopping laptop", "woman at a desk with a computer", "e-commerce concept",
                                   "keyboard and credit card", ""])
def test_a_shop_heros_search_is_never_a_desk_or_a_laptop(query):
    assert stock.shop_hero_query(query) == stock.SHOP_HERO


def test_a_shop_heros_search_of_a_shop_or_its_goods_is_kept():
    for query in ("flower shop interior", "handmade candles on a shelf", "grocery store shelves"):
        assert stock.shop_hero_query(query) == query
    assert planner.PROMPT.count("never a laptop, a computer, a desk, a keyboard") == 1


def test_the_desk_tags_are_turned_down_for_a_shops_first_photo_only():
    from tests.test_stock import pexels

    results = {"shop": [{"alt": "laptop on a desk", "src": {"large2x": "https://images.pexels.com/1/a.jpeg"}},
                        {"alt": "shelves with jars", "src": {"large2x": "https://images.pexels.com/2/a.jpeg"}}],
               "cases": [{"alt": "phone case on a desk", "src": {"large2x": "https://images.pexels.com/3/a.jpeg"}}]}
    from agent.checks import ACCOUNT_LIMITS
    got = pexels(results=results).photos(["shop", "cases"], ACCOUNT_LIMITS, shop=True)
    assert [n.role for _, n in got] == ["stock photo of shelves with jars", "stock photo of phone case on a desk"]
    plain = pexels(results=results).photos(["shop"], ACCOUNT_LIMITS)  # not a shop: the tags of a desk are fine
    assert [n.role for _, n in plain] == ["stock photo of laptop on a desk"]


def test_a_skip_gives_general_shop_searches_and_the_hero_is_made_safe():
    p = plan(style="shop", photo_queries=["online shopping laptop", "everyday finds", "specialty items"])
    queries = shop_queries(p, "my shop\nSkip", skipped=True)
    assert queries[0] == stock.SHOP_HERO and set(queries[1:]) <= set(stock.GENERAL_SHOP) and len(queries) == 7
    named = plan(style="shop", photo_queries=["candle shop", "handmade candles", "ceramic cups"])
    assert shop_queries(named, "we sell candles and ceramics", skipped=False) == named.photo_queries


# ---- Part B: what the person sells -----------------------------------------------------------------------------------

@pytest.mark.parametrize("answer", ["A mix of things", "Various", "everything", "", "  ", "Write your own", "Skip",
                                    "All kinds of stuff", "همه چیز", "رد شدن"])
def test_a_vague_answer_names_no_goods(answer):
    assert vague_kinds(answer)


@pytest.mark.parametrize("answer", ["candles, ceramics", "A mix of candles and soap", "phone accessories", "شمع و سفال"])
def test_an_answer_naming_goods_is_not_vague(answer):
    assert not vague_kinds(answer)


def kinds_q(label="A mix of things", own=False):
    return {"id": "kinds", "question": "What kinds of items do you sell?", "answer": label, "own": own}


def test_what_the_kinds_answer_says():
    skip = {"id": KINDS_ID, "question": "Which things do you sell?", "answer": "Skip", "own": False, "value": SKIP}
    kind = {**skip, "answer": "Home decor & gifts", "value": "home_gifts"}
    assert kinds_answer([]) is None and not kinds_skipped([])  # never asked
    assert kinds_skipped([kinds_q()]) and kinds_skipped([skip])  # vague, or skipped: general shop photos
    assert kinds_answer([kind]) == "Home decor & gifts" and not kinds_skipped([kind]) and chosen_kind(kind)
    assert not kinds_skipped([kinds_q("Candles", own=True)]) and not chosen_kind(kinds_q("Candles", own=True))


@pytest.mark.parametrize("lang, words", [("en", "For example: candles, ceramics, phone accessories, kids' clothes."),
                                         ("fa", "مثلاً: شمع، سفال"), ("ru", "Например: свечи"), ("hy", "Օրինակ՝ մոմեր")])
def test_the_question_is_in_the_persons_language_with_concrete_kinds_and_skip(lang, words):
    q = kinds_question(lang)
    assert words in q["text"] and len(q["text"]) <= 120 and q["allow_custom"] and q["recommended"] == SKIP
    assert [o["value"] for o in q["options"]] == [*KIND_OPTIONS, SKIP]  # no "Write your own": allow_custom is that
    from agent import events
    assert events.validate("questions", {"questions": [q]}) == []
    resolved = resolve_answers([q], {KINDS_ID: "candles and soap"})
    assert resolved[0]["own"] and resolved[0]["answer"] == "candles and soap"
    [chosen] = resolve_answers([q], {KINDS_ID: "clothes"})
    assert chosen["value"] == "clothes" and chosen_kind(chosen) and not kinds_skipped([chosen])
    assert kinds_skipped(resolve_answers([q], "skip"))  # keeping the recommendation is a skip


def test_the_kinds_are_written_in_every_language():
    from agent import i18n
    assert len(i18n.TEXTS) == 12
    for code, texts in i18n.TEXTS.items():
        labels = [texts[key] for key in KIND_OPTIONS.values()]
        assert all(0 < len(label) <= 60 and not vague_kinds(label) for label in labels), code
        assert len(set(labels)) == len(labels) and "kinds.own" not in texts, code
    assert [o["label"] for o in kinds_question("en")["options"]] == [
        "Home decor & gifts", "Clothes & accessories", "Beauty & personal care", "Skip"]


def test_another_language_uses_the_planners_translation():
    from agent.schemas import InterfaceTexts
    texts = InterfaceTexts(kinds_question="Mitä myytte? Esimerkiksi: kynttilöitä, keramiikkaa.", kinds_skip="Ohita")
    q = kinds_question("fi", texts)
    assert q["text"].startswith("Mitä myytte?") and q["options"][-1]["label"] == "Ohita"


def test_kinds_are_named_from_the_persons_words_not_the_planners():
    candles = plan(style="shop", photo_queries=["candle shop", "handmade candles", "ceramic cups"])
    assert kinds_named(candles, "we sell candles and ceramics")
    made_up = plan(style="shop", photo_queries=["online shop products", "everyday finds", "home decor"])
    assert not kinds_named(made_up, "my online shop, order on Telegram @example")
    general = plan(style="shop", photo_queries=["shop", "store shelves", "gift packaging"])
    assert not kinds_named(general, "my online shop, order on Telegram")
    assert kinds_named(made_up, "cups $12, bowls $18, we sell in our shop")  # two prices: products named


def name_q():
    return {"id": "name", "text": "Name?", "recommended": "name_1", "allow_custom": True,
            "options": [{"value": "name_1", "label": "Parcel Corner", "description": ""},
                        {"value": "no_name", "label": "No name", "description": ""}]}


def goal_q(qid="goal", text="What is the goal?"):
    return {"id": qid, "text": text, "recommended": "a", "allow_custom": False,
            "options": [{"value": "a", "label": "Sell", "description": ""}, {"value": "b", "label": "Show", "description": ""}]}


def test_the_kinds_question_joins_the_first_questions():
    details = {**DETAILS}
    assert [q["id"] for q in with_kinds_question([], "en")] == [KINDS_ID, "details"]
    assert [q["id"] for q in with_kinds_question([name_q(), details], "en")] == ["name", KINDS_ID, "details"]
    # A full set: the Planner's own question gives way, the name stays first and the details last.
    assert [q["id"] for q in with_kinds_question([name_q(), goal_q(), details], "en")] == ["name", KINDS_ID, "details"]
    theirs = [goal_q("what_sell", "What kinds of items do you sell?"), details]
    assert with_kinds_question(theirs, "en") == theirs  # the Planner asked it: not twice
    fa = with_kinds_question([], "fa")
    assert fa[0]["options"][0]["label"] == "دکوراسیون خانه و هدیه" and fa[1]["text"] != DETAILS["text"]


SAID = "I want a website for my online shop Parcel Corner, people order on Telegram @example or call +374 10 000000"
VAGUE_PLAN = dict(style="shop", site_name="Parcel Corner", summary="A small shop", request_language="en",
                  photo_queries=["online shopping laptop", "everyday finds"])


def run(llm, request=SAID, **kw):
    return list(run_pipeline(request, llm=llm, agentack=FakeAgenTack().client(), models=MODELS, **kw))


def test_a_detailed_request_naming_no_goods_asks_what_it_sells_in_the_first_questions():
    llm = FakeLLM([(MasterPlan, plan_dict(**VAGUE_PLAN))])
    events = run(llm, ask=True)
    assert [e.type for e in events] == ["planning", "questions"]
    [kinds, details] = events[-1].data["questions"]
    assert kinds["id"] == KINDS_ID and "candles, ceramics" in kinds["text"] and details["id"] == "details"
    assert "answers" not in events[-1].internal


def test_a_request_naming_its_goods_is_not_asked_about_them():
    named = {**VAGUE_PLAN, "photo_queries": ["candle shop", "handmade candles"]}
    llm = FakeLLM([(MasterPlan, plan_dict(**named)), (SiteFiles, PAGE), (Review, review())])
    events = run(llm, request=SAID.replace("online shop", "online shop of handmade candles"), ask=True)
    assert "questions" not in [e.type for e in events]


PAGE = {"files": [{"path": "index.html", "content": en_page("<p>Hi</p>")}], "summary": "A shop."}


@pytest.mark.parametrize("answers", [
    [kinds_q(), {"id": "details", "question": "Anything to show?", "answer": "Open 9 to 5", "own": True}],
    [{"id": KINDS_ID, "question": "Which things do you sell?", "answer": "Skip", "own": False, "value": SKIP}],
    [{"id": KINDS_ID, "question": "Which things do you sell?", "answer": "Home decor & gifts", "own": False,
      "value": "home_gifts"}],
    [],
])
def test_an_answers_stream_never_ends_in_questions(answers):
    llm = FakeLLM([(MasterPlan, plan_dict(**VAGUE_PLAN)), (SiteFiles, PAGE), (Review, review())])
    events = run(llm, draft_plan=plan(**VAGUE_PLAN), answers=answers)
    assert "questions" not in [e.type for e in events] and events[-1].type != "questions"
    assert events[-1].type in ("published", "renamed")


def test_after_a_vague_answer_or_a_skip_the_shop_is_built_with_general_shop_photos():
    from tests.test_stock import pexels

    for answers in ([kinds_q()], [{"id": KINDS_ID, "question": "Which things do you sell?", "answer": "Skip",
                                   "own": False, "value": SKIP}]):
        seen = []
        llm = FakeLLM([(MasterPlan, plan_dict(**VAGUE_PLAN)), (SiteFiles, PAGE), (Review, review())])
        events = run(llm, draft_plan=plan(**VAGUE_PLAN), answers=answers, stock=pexels(seen=seen))
        assert "questions" not in [e.type for e in events]
        searched = [r.url.params["query"] for r in seen if r.url.host == "api.pexels.com"]
        assert searched[0] == stock.SHOP_HERO and len(searched) >= 5
        assert set(searched[1:]) <= {*stock.GENERAL_SHOP, stock.SHOP_HERO}  # the About page's extra search is the hero's


def test_a_chosen_kind_is_named_and_captions_a_tile():
    chosen = {"id": KINDS_ID, "question": "Which things do you sell?", "answer": "Clothes & accessories", "own": False,
              "value": "clothes"}
    llm = FakeLLM([(MasterPlan, plan_dict(**VAGUE_PLAN))])
    planner.revise(llm, "m", SAID, plan(**VAGUE_PLAN), [chosen])
    assert "Clothes & accessories (a kind of goods the person chose: it is named, and a photo tile" in llm.calls[0].prompt
    said = "\n".join([SAID, chosen["answer"]])
    tile = ('<section><ul class="tiles"><li class="tile"><img class="tile__media" src="images/stock-a.webp" alt="">'
            '<h3>Clothes &amp; accessories</h3></li></ul></section>')
    assert structure.unnamed_tiles(en_page(tile), said) == []
    assert not kinds_skipped([chosen])


def test_the_service_has_no_second_round():
    import inspect

    from agent import service
    source = inspect.getsource(service)
    assert '"answers": resolved,' in source and 'pending.get("answers")' not in source
    assert 'event.internal.get("answers")' not in source


# ---- Part B: never a username as the name ----------------------------------------------------------------------------

def test_usernames_are_found_and_a_name_made_from_one_is_not_the_persons():
    assert handles("Telegram @openss, insta instagram.com/nila.shop, mail hello@kian.example") >= {"openss", "nila"}
    assert from_username("Openss", SAID.replace("example", "openss"))
    assert from_username("OpenSS Shop", "order at t.me/openss_shop")
    assert not from_username("Openss", "my shop Openss, Telegram @openss")  # they wrote it as a name too
    assert not from_username("Nila Ceramics", "@openss")
    assert brand_free(["Openss", "Parcel Corner"], "Telegram @openss") == ["Parcel Corner"]


def test_the_plan_never_takes_the_username_as_its_name():
    said = "my online shop, order on Telegram @openss"
    swapped = planner.without_brand_name(plan(site_name="Openss"), said, ["Openss", "Parcel Corner"])
    assert swapped.site_name == "Parcel Corner"
    assert planner.without_brand_name(plan(site_name="Openss"), said).site_name == ""
    own = "my shop Openss, order on Telegram @openss"
    assert planner.without_brand_name(plan(site_name="Openss"), own).site_name == "Openss"


def test_the_name_question_never_recommends_the_username():
    said = "my online shop, order on Telegram @openss"
    asked = ensure_name_question([], said, "Openss", [])  # "openss" in the request is a username, not a name given
    assert asked and asked[0]["id"] == "name"
    question = {"id": "name", "text": "Name?", "recommended": "openss", "allow_custom": True,
                "options": [{"value": "openss", "label": "Openss", "description": ""},
                            {"value": "corner", "label": "Parcel Corner", "description": ""}]}
    [kept] = without_brand_options([question], said)
    assert [o["label"] for o in kept["options"]] == ["Parcel Corner", "No name"] and kept["recommended"] == "corner"


def test_names_near_a_username_or_explained_by_one_are_dropped():
    said = "create a website for my online shop, order on Telegram: @openss"
    question = {"id": "name", "text": "Name?", "recommended": "open", "allow_custom": True, "options": [
        {"value": "open", "label": "Open Shop", "description": "matches your Telegram handle"},
        {"value": "openss", "label": "Openss Store", "description": "based on your Telegram username"}]}
    assert without_brand_options([question], said) == []  # none left: the name question is ours again
    assert from_username("Open Shop", said) and from_username("Openss Store", said)  # a start of 4+ letters; equal
    assert not from_username("Ope Shop", said)  # a start of fewer than 4 letters is no match
    assert not from_username("Open Shop", "my shop Open Shop, order on Telegram: @openss")  # written as a name
    # The person wrote the name themselves: it stays, whatever the Planner's note says.
    own = "my shop Openss Store, order on Telegram: @openss"
    assert [o["value"] for o in without_brand_options([question], own)[0]["options"]] == ["openss", "no_name"]
    # Through the Planner: neither is offered nor becomes the plan's name.
    q = Question(id="name", text="What should your shop be called?", recommended="open", allow_custom=True,
                 options=[Option(value=o["value"], label=o["label"], description=o["description"])
                          for o in question["options"]])
    result = {**plan_dict(site_name="Open Shop", style="shop", request_language="en"),
              "name_suggestions": ["Openss Store", "Parcel Corner"], "questions": [q.model_dump()]}
    got, questions = planner.plan_or_ask(FakeLLM([(PlanWithQuestions, result)]), "m", said)
    labels = [o["label"] for q in questions if q["id"] == "name" for o in q["options"]]
    assert got.site_name == "Parcel Corner" and labels and not {"Open Shop", "Openss Store"} & set(labels)
    plain = {**question, "options": [{"value": "a", "label": "Parcel Corner", "description": "short and warm"},
                                     {"value": "b", "label": "Lamp Lane", "description": "easy to say"}]}
    assert without_brand_options([plain], said) == [plain]


def test_plan_or_ask_drops_the_username_name_everywhere():
    result = {**plan_dict(site_name="Openss", style="shop", request_language="en"), "name_suggestions": ["Openss", "Parcel Corner"],
              "questions": [Question(id="goal", text="What is the goal?", recommended="a", allow_custom=False,
                                     options=[Option(value="a", label="Sell", description=""),
                                              Option(value="b", label="Show", description="")]).model_dump()]}
    llm = FakeLLM([(PlanWithQuestions, result)])
    got, questions = planner.plan_or_ask(llm, "m", "my online shop, order on Telegram @openss")
    assert got.site_name == "Parcel Corner"
    name = next(q for q in questions if q["id"] == "name")
    assert all(o["label"] != "Openss" for o in name["options"])


# ---- the live plain page and a generated shop of four kinds ----------------------------------------------------------

def test_the_plain_fixture_is_scrubbed():
    for name in ("index.html", "styles.css"):
        text = (pages.PLAIN / name).read_text(encoding="utf-8")
        assert "openss" not in text.lower() and "agentack.site" not in text and "332156" not in text
        assert set(re.findall(r"tel:[^\"]+", text)) <= {pages.TEL}
        assert set(re.findall(r"https://t\.me/[^\"]+", text)) <= {pages.TG}


def test_both_pages_after_autofix_pass_the_structure_checks():
    for files, said in ((pages.plain_site(), pages.PLAIN_SAID), (pages.kinds_site(), pages.KINDS_SAID)):
        html = next(x.content for x in files if x.path == "index.html")
        assert structure.plain_sections(html) == [] and structure.repeated_pictures(html) == []
        assert structure.order_band_problems(files, "shop") == [] and structure.unnamed_tile_problems(files, said) == []
        assert 4 <= html.count('<li class="tile">') <= 6
    kinds = next(x.content for x in pages.kinds_site() if x.path == "index.html")
    assert structure.tile_headings(kinds) == [name for name, _ in pages.KINDS]


VIEWPORTS = (("desktop", 1280, 800), ("phone", 390, 844))
VISUALS = """() => [...document.querySelectorAll('main > section, main > .hero')].map((s) => {
  const seen = [...s.querySelectorAll('img, .tile, .product, .steps > li, .card, .button, .contact-list')]
    .filter((e) => { const r = e.getBoundingClientRect(); return r.width > 20 && r.height > 20
      && getComputedStyle(e).visibility !== 'hidden'; });
  return {name: (s.querySelector('h1, h2') || s).textContent.trim().slice(0, 30), visuals: seen.length
          + (s.classList.contains('order-band') ? 1 : 0)};
})"""
LOOK = """() => { const h = document.querySelector('.hero'), img = h.querySelector('.hero__media img'),
  h1 = h.querySelector('h1'), r = img.getBoundingClientRect(), hr = h.getBoundingClientRect();
  return {img: [r.left, r.right, r.top, r.bottom], hero: [hr.left, hr.right, hr.top, hr.bottom],
    h1: parseFloat(getComputedStyle(h1).fontSize), h1top: h1.getBoundingClientRect().top,
    buttons: [...h.querySelectorAll('.actions .button')].map((b) => b.getBoundingClientRect().width),
    width: document.documentElement.clientWidth,
    tiles: [...document.querySelectorAll('.tile')].map((t) => [Math.round(t.getBoundingClientRect().width),
      Math.round(t.getBoundingClientRect().height), getComputedStyle(t).borderRadius])}; }"""


def drawn(files, width: int, script: str):
    from playwright.sync_api import sync_playwright

    served = {x.path: x for x in files}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=render.BROWSER_ARGS)
        try:
            tab = browser.new_page(viewport={"width": width, "height": 844})
            tab.route("**/*", lambda route: render._serve(route, served))
            tab.goto(render._ORIGIN + "index.html", wait_until="load")
            return tab.evaluate(script)
        finally:
            browser.close()


SITES = {"plain": pages.plain_site, "four-kinds": pages.kinds_site}


@pytest.mark.parametrize("name", SITES)
def test_real_both_pages_pass_the_drawn_check_at_1280_and_390(real_browser, monkeypatch, name):
    monkeypatch.setattr(render, "VIEWPORTS", VIEWPORTS)
    # as the pipeline draws a page: faint text recoloured in code first (the plain page's own contrast block
    # was written for its old layout), then every other drawn check
    found = render.check_and_fix_pages(SITES[name]()).issues
    assert [f"{i.category}: {i.detail}" for i in found] == []


@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("name", SITES)
def test_real_every_section_shows_a_visual(real_browser, name, width):
    sections = drawn(SITES[name](), width, VISUALS)
    assert len(sections) >= 4 and all(s["visuals"] >= 1 for s in sections), sections


@pytest.mark.parametrize("name", SITES)
def test_real_the_hero_photo_fills_its_half_and_comes_first_on_a_phone(real_browser, name):
    wide = drawn(SITES[name](), 1280, LOOK)
    left, right, top, bottom = wide["img"]
    assert abs(right - wide["width"]) <= 1 and abs(left - wide["width"] / 2) <= 2  # its half, edge to edge
    assert abs(top - wide["hero"][2]) <= 1 and abs(bottom - wide["hero"][3]) <= 1
    assert 52 <= wide["h1"] <= 72  # 3.25 to 4.5rem at 1280
    assert len({t[0] for t in wide["tiles"]}) >= 2 and len({t[2] for t in wide["tiles"]}) == 1 and wide["tiles"][0][2] not in ("0px", "")  # sizes differ, one radius
    phone = drawn(SITES[name](), 390, LOOK)
    assert phone["img"][3] <= phone["h1top"] and phone["img"][1] - phone["img"][0] >= 389  # above, screen-wide
    assert all(w >= 340 for w in phone["buttons"])  # full width


def test_real_a_bento_tile_beside_a_taller_tile_is_not_an_orphan(real_browser):
    from tests.test_site_fixes_4 import base_css, pictures

    tiles = "".join(f'<li class="tile"><img class="tile__media" src="images/p{i}.webp" alt=""><h3>Kind {i}</h3></li>'
                    for i in range(3))
    page = en_page(f'<section class="section"><div class="container"><ul class="tiles">{tiles}</ul></div></section>')
    found = render.check_pages([f("index.html", page), base_css("shop"), *pictures()])
    assert not [i for i in found if "sits alone" in i.detail]
    # three equal cards in two columns still leave the third alone
    flat = page.replace("</head>", "<style>.tiles.tiles>li{grid-row:auto!important;grid-column:auto!important}"
                        ".tiles.tiles{grid-template-columns:repeat(2,1fr)!important}</style></head>")
    found = render.check_pages([f("index.html", flat), base_css("shop"), *pictures()])
    assert [i for i in found if "sits alone" in i.detail]
