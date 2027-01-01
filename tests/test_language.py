"""From a live build: an English request ("create a website for my online shop please, …") that the Planner
took for Persian, so the questions, the site and every message came out in Persian; the person's answer asking
for English was ignored; the closing message showed a colour code and a contrast ratio; a picture with words in
it was cropped in the hero. Tests named test_real_* use Chromium (skipped where it can't take a screenshot)."""

import base64
import re

from agent import autofix, details, i18n, render
from agent.agents import builder, planner
from agent.pipeline import Models, base_css, run_pipeline, summary_event
from agent.questions import DETAILS, about_the_questions
from agent.schemas import InterfaceTexts, MasterPlan, Review, SiteFile, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, plan, review, site
from tests.test_site_fixes_3 import scene, title_card

MODELS = Models("m-plan", "m-build", "m-review")
REQUEST = ("create a website for my online shop please, people should be able to order on telegram and "
           "message me")
COMPLAINT = "I don't understand which language it is please ask your questions in english"
PERSIAN = re.compile(r"[؀-ۿ]")

FA_QUESTION = {
    "id": "goal", "text": "هدف اصلی سایت چیست؟", "recommended": "order", "allow_custom": True,
    "options": [{"value": "order", "label": "سفارش در تلگرام", "description": ""},
                {"value": "browse", "label": "دیدن محصولات", "description": ""}],
}
EN_QUESTION = {
    "id": "goal", "text": "What should visitors do first?", "recommended": "order", "allow_custom": True,
    "options": [{"value": "order", "label": "Order on Telegram", "description": ""},
                {"value": "browse", "label": "Browse the products", "description": ""}],
}
# What the Planner returned in the live build, and what it returns once told the person's language.
FA_PLAN = plan(language="fa", request_language="fa", site_name="فروشگاه آنلاین من", summary="یک فروشگاه آنلاین",
               name_suggestions=["فروشگاه نو"], questions=[FA_QUESTION], useful_details=["hours"])
EN_PLAN = plan(language="en", request_language="en", site_name="", summary="An online shop with ordering on Telegram",
               name_suggestions=["Corner Shop", "Daily Goods"], questions=[EN_QUESTION], useful_details=["hours"])


def texts(questions: list[dict]) -> list[str]:
    return [t for q in questions for t in [q["text"], *(o["label"] for o in q["options"])]]


# ---- 1. the request's language from its letters ------------------------------------------------------

def test_clear_english_wins_over_the_planners_code():
    assert i18n.resolve_language(REQUEST, "fa", "fa") == "en"
    assert i18n.resolve_language("Make my shop site in Persian please", "fa", "fa") == "en"


def test_finglish_and_other_latin_languages_keep_the_planners_code():
    assert i18n.resolve_language("salam, ye site baraye shirini forooshi mikham", "fa", "fa") == "fa"
    # Finglish borrows English nouns and "to" (you, in): they are no sign of English.
    assert i18n.resolve_language("salam, ye website baraye shop am mikham ke to telegram order begiran", "fa", "fa") == "fa"
    assert i18n.resolve_language("ye website mikham baraye coffee shop, menu va order online", "fa", "fa") == "fa"
    assert i18n.resolve_language("salam ye site mikham baraye forooshgahم", "fa", "fa") == "fa"
    assert i18n.resolve_language("Quiero una página web para mi tienda de ropa", "es") == "es"
    assert i18n.resolve_language("Ich möchte eine Website für meinen Shop", "de") == "de"
    assert i18n.resolve_language("Je voudrais un site pour ma boutique en ligne", "fr") == "fr"


# ---- 2. the Planner's language checked after every call ----------------------------------------------

def test_the_english_request_planned_as_persian_is_planned_again_in_english():
    llm = FakeLLM([(MasterPlan, FA_PLAN), (MasterPlan, EN_PLAN)])
    result, questions = planner.plan_or_ask(llm, "m", REQUEST)
    assert len(llm.calls) == 2
    assert "The person wrote their request in `en`" in llm.calls[1].prompt
    assert (result.request_language, result.language) == ("en", "en")
    assert questions[0]["id"] == "name" and questions[-1]["text"] == DETAILS["text"]
    assert not any(PERSIAN.search(t) for t in texts(questions))
    assert "What should visitors do first?" in texts(questions)


def test_a_planner_that_says_persian_twice_still_asks_nothing_in_persian():
    llm = FakeLLM([(MasterPlan, FA_PLAN), (MasterPlan, FA_PLAN)])
    result, questions = planner.plan_or_ask(llm, "m", REQUEST)
    assert (result.request_language, result.language) == ("en", "en")
    assert not any(PERSIAN.search(t) for t in texts(questions))


def test_finglish_stays_persian_in_one_call():
    llm = FakeLLM([(MasterPlan, plan(language="fa", request_language="fa"))])
    result = planner.plan(llm, "m", "salam, ye site baraye shirini forooshi mikham")
    assert len(llm.calls) == 1
    assert (result.request_language, result.language) == ("fa", "fa")


def test_a_site_asked_for_in_persian_is_persian_and_its_messages_english():
    request = "Make my shop site in Persian please"
    llm = FakeLLM([(MasterPlan, plan(language="fa", request_language="en"))])
    result = planner.plan(llm, "m", request)
    assert (result.request_language, result.language) == ("en", "fa")
    # The Planner wrong about the person: asked again, and the site's language is still the one named.
    llm = FakeLLM([(MasterPlan, plan(language="fa", request_language="fa"))] * 2)
    result = planner.plan(llm, "m", request)
    assert len(llm.calls) == 2 and (result.request_language, result.language) == ("en", "fa")
    assert "`en`" in builder.person_part(result) and "`fa`" in builder.person_part(result)


def test_the_site_follows_the_person_unless_the_request_names_a_language():
    english = MasterPlan.model_validate(plan(language="fa", request_language="en"))
    assert planner.settle_language(english, REQUEST).language == "en"
    assert planner.settle_language(english, "Make my shop site in Persian please").language == "fa"
    assert i18n.requested_languages("لطفا سایت را به فارسی بساز") == ["fa"]
    assert i18n.requested_languages("Сделайте сайт на русском") == ["ru"]


def test_naming_a_language_is_not_asking_for_it():
    for request, said in [("We sell Persian rugs, make a website for my store with the prices", "fa"),
                          ("Armenian restaurant in Glendale, I want a website for it with our menu", "hy")]:
        assert i18n.requested_languages(request) == []
        llm = FakeLLM([(MasterPlan, plan(language=said, request_language="en"))])
        result = planner.plan(llm, "m", request)
        assert (result.request_language, result.language) == ("en", "en"), request
    # "<language> language" names a subject (the classes, the school), not the site's language.
    for request, said in [("I teach Persian language classes online, I want a website for my students", "fa"),
                          ("Website for my Armenian language school please, with the class times", "hy")]:
        assert i18n.requested_languages(request) == []
        llm = FakeLLM([(MasterPlan, plan(language=said, request_language="en"))])
        result = planner.plan(llm, "m", request)
        assert (result.request_language, result.language) == ("en", "en"), request
    for request, code in [("Make my shop site in Persian please", "fa"), ("سایت فارسی باشه", "fa"),
                          ("لطفا سایت به فارسی باشد", "fa"), ("quiero el sitio en español", "es"),
                          ("Persian website please", "fa"), ("հայերենով", "hy"), ("بالعربية من فضلك", "ar")]:
        assert i18n.requested_languages(request) == [code], request


def test_the_whole_build_talks_english_to_the_english_request():
    built = {**site(), "summary": "A two-page shop site. The accent was darkened to #8c3e28 for 4.5:1 contrast."}
    llm = FakeLLM([(MasterPlan, {**FA_PLAN, "questions": []}), (MasterPlan, {**EN_PLAN, "questions": []}),
                   (SiteFiles, built), (Review, review())])
    events = list(run_pipeline(REQUEST, llm=llm, agentack=FakeAgenTack().client(), models=MODELS))
    assert events[-1].type == "published"
    shown = next(e.data for e in events if e.type == "plan")
    text = next(e.data["text"] for e in events if e.type == "summary")
    assert not PERSIAN.search(str(shown)) and not PERSIAN.search(text)
    assert text.startswith("A two-page shop site.") and "Details you can add: your Telegram username or number, opening hours." in text
    assert "#8c3e28" not in text and "4.5:1" not in text
    assert "## The person's language\n`en`" in llm.calls[2].prompt


def test_a_persian_site_for_an_english_person_ends_with_english_messages():
    fa_plan = plan(language="fa", request_language="fa", useful_details=["hours"])
    llm = FakeLLM([(MasterPlan, fa_plan), (MasterPlan, fa_plan), (SiteFiles, site()), (Review, review())])
    events = list(run_pipeline("Make my shop site in Persian please", llm=llm, agentack=FakeAgenTack().client(),
                               models=MODELS))
    text = next(e.data["text"] for e in events if e.type == "summary")
    assert "Most useful to add: a phone number, WhatsApp or email, your street address, and opening hours. For example, send: “Our phone is" in text
    assert "(the site itself is in `fa`)" in llm.calls[2].prompt


# ---- 3. answers can change the language ---------------------------------------------------------------

def answers(own_answer: str) -> list[dict]:
    return [
        {"id": "goal", "question": "هدف اصلی سایت چیست؟", "answer": "سفارش در تلگرام", "own": False},
        {"id": "details", "question": "چه اطلاعاتی در سایت نمایش داده شود؟", "answer": own_answer, "own": True},
    ]


def test_an_answer_asking_for_english_makes_the_plan_english_and_is_no_detail():
    draft = MasterPlan.model_validate(FA_PLAN)
    noted = f"Orders on Telegram. {COMPLAINT}."
    llm = FakeLLM([(MasterPlan, plan(language="en", request_language="en", content_notes=noted))])
    result = planner.revise(llm, "m", REQUEST, draft, answers(COMPLAINT))
    assert (result.request_language, result.language) == ("en", "en")
    assert COMPLAINT not in result.content_notes and "Orders on Telegram." in result.content_notes
    assert result.interface_texts == InterfaceTexts()  # English: the service's own texts
    prompt = llm.calls[0].prompt
    assert "In their answers the person asked for `en`" in prompt
    assert f"-> {COMPLAINT}" not in prompt and "no answer: the person wrote about the questions" in prompt


def test_an_answer_written_in_english_is_not_a_request_for_english():
    draft = MasterPlan.model_validate(plan(language="fa", request_language="fa"))
    detail = "Instagram: @shop, we are open from 9 to 5 every day"
    assert planner.answered_language(answers(detail), "fa") == ""
    llm = FakeLLM([(MasterPlan, plan(language="fa", request_language="fa"))])
    result = planner.revise(llm, "m", "سایت فروشگاه", draft, answers(detail))
    assert (result.request_language, result.language) == ("fa", "fa")
    assert f"{detail} (the person's own words)" in llm.calls[0].prompt


def test_a_complaint_without_a_language_name_switches_to_the_language_it_is_written_in():
    assert planner.answered_language(answers("I don't understand these questions"), "fa") == "en"


def test_ordinary_answers_keep_the_language_of_the_first_call():
    draft = MasterPlan.model_validate(plan(language="fa", request_language="fa",
                                           interface_texts={"name_question": "نام؟"}))
    llm = FakeLLM([(MasterPlan, plan(language="fa", request_language="fa"))])
    result = planner.revise(llm, "m", "سایت فروشگاه", draft, answers("واتساپ ۰۹۱۲۰۰۰۰۰۰۰"))
    assert (result.request_language, result.language) == ("fa", "fa")
    assert result.interface_texts.name_question == "نام؟"
    assert "واتساپ ۰۹۱۲۰۰۰۰۰۰۰ (the person's own words)" in llm.calls[0].prompt


def test_what_counts_as_words_about_the_questions():
    for text in (COMPLAINT, "english please", "in English", "به فارسی", "لطفا سوال‌ها را به فارسی بپرس"):
        assert about_the_questions(text), text
    for text in ("We sell Persian rugs", "Please send orders in Telegram", "WhatsApp +98 912 000 0000"):
        assert not about_the_questions(text), text


# ---- 4. the details line names no one business --------------------------------------------------------

def test_the_details_line_has_no_doctor_in_any_language():
    assert "دکتر" not in details.line(["person", "reviews"], "fa")
    assert "نام و سمت" in details.line(["person"], "fa")
    doctor = re.compile(r"دکتر|مراجع|doctor|médico|m[ée]decin|arzt|dottore|doktor|доктор|лікар|բժիշկ|طبيب|patient",
                        re.IGNORECASE)
    for language in details._TEXTS:
        assert not doctor.search(details.line(list(details.KINDS), language)), language


# ---- 5. no colour codes in what the person reads -----------------------------------------------------

def test_colour_codes_and_ratios_never_reach_the_person():
    built = SiteFiles(
        files=[], summary=("A one-page shop with Telegram ordering. Text on the accent button now uses #8c3e28, "
                           "which meets 4.5:1 contrast. Prices are placeholders."),
        made_up=[{"what": "Accent colour", "value": "#8c3e28"}, {"what": "Opening hours", "value": "9:00–18:00"}],
        suggestions=[{"label": "Darker buttons", "message": "Change styles.css to use #5a1e10"},
                     {"label": "Add real details", "message": "Here are my real details: hours …"}],
    )
    event = summary_event(built, MasterPlan.model_validate(plan()), [])
    shown = str(event)
    assert "#8c3e28" not in shown and "4.5:1" not in shown and "styles.css" not in shown
    assert event["text"] == "A one-page shop with Telegram ordering. Prices are placeholders."
    assert [m["what"] for m in event["made_up"]] == ["Opening hours"]
    assert [s["label"] for s in event["suggestions"]] == ["Add real details"]
    assert "never write colour codes" in builder.PROMPT


# ---- 6. a picture with words in it is never cropped -------------------------------------------------

def card_files(picture: bytes = b"") -> list[SiteFile]:
    html = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
            'content="width=device-width, initial-scale=1"><title>Shop</title><link rel="stylesheet" href="base.css">'
            '<link rel="stylesheet" href="styles.css"></head><body><main><section class="hero hero--split">'
            '<div class="container"><div><h1>Fresh goods, delivered</h1><p class="lead">Order on Telegram.</p></div>'
            '<div class="hero__media"><img src="images/card.png" width="1600" height="900" alt="Sale"></div>'
            '</div></section></main></body></html>')
    data = base64.b64encode(picture or title_card()).decode()
    return [SiteFile(path="index.html", content=html), SiteFile(path="styles.css", content=":root{--radius:8px}\n"),
            base_css("shop"), SiteFile(path="images/card.png", content=data, encoding="base64")]


def fix(files: list[SiteFile]) -> list[SiteFile]:
    out, _ = autofix.autofix(files, site_name="Shop", logos=set(), uploaded={"images/card.png"})
    return out


def test_a_text_picture_in_the_hero_is_shown_whole_in_the_sites_own_css():
    out = fix(card_files())
    css = next(f.content for f in out if f.path == "styles.css")
    assert 'img[src$="images/card.png"] { object-fit: contain !important;' in css
    assert next(f.content for f in out if f.path == "base.css") == base_css("shop").content
    again = next(f.content for f in fix(out) if f.path == "styles.css")
    assert again.count(autofix.WHOLE_START) == 1  # written again, never twice
    photo = next(f.content for f in fix(card_files(scene())) if f.path == "styles.css")
    assert autofix.WHOLE_START not in photo  # a photo keeps cover


def test_a_cropped_text_picture_is_found():
    box = {"path": "images/card.png", "where": "div.hero__media", "w": 400, "h": 500}
    sizes = {"images/card.png": (1600, 900)}
    assert render.cropped([{**box, "fit": "cover"}], sizes)[0]["share"] > 50
    assert render.cropped([{**box, "fit": "contain"}], sizes) == []
    assert render.cropped([{**box, "fit": "cover", "w": 1600, "h": 900}], sizes) == []
    assert render.cropped([{**box, "fit": "cover"}], {}) == []  # not a picture with text in it


def test_real_a_text_picture_is_cropped_until_autofix_shows_it_whole(real_browser):
    def cropped(files: list[SiteFile]) -> list[str]:
        return [i.detail for i in render.check_pages(files) if "is cropped" in i.detail]

    assert cropped(card_files())
    assert cropped(fix(card_files())) == []


def test_an_address_number_is_not_a_colour_code():
    built = SiteFiles(files=[], summary="A shop page with the address Suite #101, Main Street. Prices are placeholders.")
    assert summary_event(built, MasterPlan.model_validate(plan()), [])["text"] == built.summary


def test_a_follow_up_in_english_keeps_the_persian_site_persian():
    current = [SiteFile(path="index.html", content='<html lang="fa" dir="rtl"><body>فروشگاه</body></html>')]
    llm = FakeLLM([(MasterPlan, plan(language="fa", request_language="en"))])
    result = planner.plan(llm, "m", "please make the order button bigger and add my phone number", current)
    assert (result.request_language, result.language) == ("en", "fa")


def card_page_files(picture: bytes = b"") -> list[SiteFile]:
    """The heavy picture in a product card, cropped by the page's own cover."""
    files = card_files(picture)
    html = files[0].content.replace(
        '<div class="hero__media"><img src="images/card.png" width="1600" height="900" alt="Sale"></div>',
        "").replace("</section></main>", '</section><section class="section"><div class="container"><div class="grid">'
                    '<div class="card"><img class="card__img" src="images/card.png" width="1600" height="900" '
                    'alt="Sale"><h3>Weekly sale</h3></div></div></div></section></main>')
    css = ":root{--radius:8px}\n.card__img{width:100%;aspect-ratio:1/1;object-fit:cover}\n"
    return [files[0].model_copy(update={"content": html}), files[1].model_copy(update={"content": css}), *files[2:]]


def test_a_text_picture_in_a_card_is_shown_whole_too():
    css = next(f.content for f in fix(card_page_files()) if f.path == "styles.css")
    assert css.index('img[src$="images/card.png"] { object-fit: contain !important;') > css.index(".card__img{")


def test_a_cropped_text_picture_never_blocks_publishing():
    data = {"width": 390, "icons": [], "covers": [], "wide": [], "scroll_width": 390, "fixed": [],
            "cropped": [{"path": "images/card.png", "where": "div.card", "fit": "cover", "share": 44}]}
    found = render._issues([("index.html", "phone", data)])
    assert [i.category for i in found] == [render.QUALITY] and "is cropped" in found[0].detail


def test_real_a_text_picture_in_a_card_is_whole_after_autofix(real_browser):
    def cropped(files: list[SiteFile]) -> list:
        return [i for i in render.check_pages(files) if "is cropped" in i.detail]

    before = cropped(card_page_files())
    assert before and {i.category for i in before} == {render.QUALITY}
    assert cropped(fix(card_page_files())) == []


def test_hashtags_are_not_colour_codes():
    built = SiteFiles(files=[], summary="A café page with the menu. Follow us #cafe #bad #face. Prices are placeholders.")
    assert summary_event(built, MasterPlan.model_validate(plan()), [])["text"] == built.summary
    colour = SiteFiles(files=[], summary="A café page. The button colour is now #8c3e28. Text uses rgb(140, 62, 40).")
    assert summary_event(colour, MasterPlan.model_validate(plan()), [])["text"] == "A café page."



def test_a_six_digit_colour_code_needs_no_colour_word():
    built = SiteFiles(files=[], summary="A café page with the menu. Buttons use #8c3e28 now. Follow us #cafe #decade.")
    assert summary_event(built, MasterPlan.model_validate(plan()), [])["text"] == (
        "A café page with the menu. Follow us #cafe #decade.")
