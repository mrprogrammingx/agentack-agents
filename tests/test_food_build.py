"""The food design in the pipeline: when it is used, what the model may answer, every check still on, changes later."""

import io
import json
import re

import pytest
from PIL import Image, ImageDraw
from pydantic import ValidationError

from agent import mood, owner_edits
from agent.checks import ACCOUNT_LIMITS, limits_from
from agent.config import Settings
from agent.contrast_fix import ratio
from agent.food import build as food_build
from agent.food import logo, looks, pictures, write
from agent.food.render import MARK
from agent.images import ImageNote
from agent.llm import LimitReached, LLMError
from agent.pipeline import Models, run_pipeline
from agent.schemas import Issue, MasterPlan, Review, SafetyCheck, SiteChanges, SiteFile, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, issue, plan, review, site

MODELS = Models(planner="m-plan", builder="m-build", reviewer="m-review")
SAID = ("A website for Mill Lane Bakery, a neighbourhood bakery. Sourdough loaf $6, rye bread $5.50, baguette $2.50, butter croissant $3, "
        "cinnamon roll $4. Open Monday to Friday 7:00-18:00. 14 Mill Lane, Bristol. Phone +44 117 496 0182. Dogs are welcome.")
PLAN = {**plan(), "site_name": "Mill Lane Bakery", "summary": "A neighbourhood bakery in Bristol.", "style": "local", "sells_items": True, "owner_facts": [],
        "main_business": "food_place"}


def draft(**changes) -> dict:
    items = [("Sourdough loaf", "$6", "sourdough loaf"), ("Rye bread", "$5.50", "rye bread"), ("Baguette", "$2.50", "baguette"),
             ("Butter croissant", "$3", "butter croissant"), ("Cinnamon roll", "$4", "cinnamon roll")]
    return {"cannot": "", "cannot_words": "", "kind": "Neighbourhood bakery", "look": "morning", "colour": "", "headline": "Warm bread on Mill Lane", "headline_food": "bread",
            "headline_photo": "bread loaf", "intro": "Sourdough, rye bread and croissants on Mill Lane.", "items_title": "From the oven",
            "groups": [{"title": "", "items": [{"name": n, "price": p, "text": "", "photo": q} for n, p, q in items]}], "about_title": "", "about": [],
            "features": ["Dogs welcome"], "moment": "", "moment_photo": "", "place_photo": "", "address": "14 Mill Lane, Bristol", "map_url": "",
            "hours": [{"days": "Monday to Friday", "times": "7:00–18:00"}], "contacts": [{"kind": "phone", "value": "+44 117 496 0182"}],
            "summary": "A site with your menu, hours and address.", **changes}


def run(script, request=SAID, agentack=None, **kwargs):
    llm, agentack = FakeLLM(script), agentack or FakeAgenTack()
    events = list(run_pipeline(request, llm=llm, agentack=agentack.client(), models=MODELS, **{"food_design": True, **kwargs}))
    return events, llm, agentack


def published(events) -> dict[str, str]:
    assert events[-1].type == "published", (events[-1].type, events[-1].data)
    return {f.path: f.content for f in events[-1].files}


def built(**kwargs):
    return run([(MasterPlan, PLAN), (write.FoodDraft, draft()), (Review, review())], **kwargs)


def test_a_bakery_gets_the_design_and_the_model_writes_no_page():
    events, llm, _ = built()
    files = published(events)
    assert files["base.css"].startswith(MARK) and {"index.html", "menu.html", "styles.css"} <= set(files)
    assert "SiteFiles" not in llm.schemas and llm.schemas == ["MasterPlan", "FoodDraft", "Review"]
    for fact in ("$5.50", "14 Mill Lane, Bristol", "7:00–18:00", "+44 117 496 0182", "Dogs welcome"):
        assert fact in files["index.html"]
    assert [e.type for e in events].count("building") == 1


# ---- when it is used ---------------------------------------------------------------------------------------------

def is_food(files) -> bool:
    return files.get("base.css", "").startswith(MARK)


OLD_WAY = (SiteFiles, site("Sourdough loaf $6, rye bread $5.50, baguette $2.50, butter croissant $3, cinnamon roll $4. 14 Mill Lane, Bristol. "
                           "Monday to Friday 7:00-18:00. +44 117 496 0182. Dogs are welcome."))


def test_the_setting_turns_it_off_and_is_on_by_default(monkeypatch):
    events, llm, _ = run([(MasterPlan, PLAN), OLD_WAY, (Review, review())], food_design=False)
    assert "FoodDraft" not in llm.schemas and not is_food(published(events))
    monkeypatch.delenv("AGENT_FOOD_DESIGN", raising=False)
    assert Settings(_env_file=None).agent_food_design is True
    monkeypatch.setenv("AGENT_FOOD_DESIGN", "false")
    assert Settings(_env_file=None).agent_food_design is False


# What the Planner answers about each is scripted here: these tests prove what code does with the answer, not the answer.
OTHERS = {
    "en": ["A website for my guest house in Dilijan with 8 rooms and a small restaurant", "Website for my hotel, 20 rooms, restaurant and spa",
           "Website for my B&B, near many cafes and restaurants", "Apartment for rent, 5 minutes from the beach and restaurants",
           "Website for our winery, wine tasting and a restaurant for groups", "I am an interior designer, I designed a restaurant and two cafes",
           "Portfolio of a chef who worked in a restaurant in Paris", "Food tours in Rome, we visit a bakery and a trattoria", "A museum with a cafe"],
    "hy": ["Կայք Դիլիջանի իմ հյուրատան համար՝ 8 սենյակ և փոքր ռեստորան", "Կայք իմ հյուրանոցի համար՝ 20 սենյակ, ռեստորան և սպա",
           "Կայք իմ մինի հյուրանոցի համար, մոտակայքում շատ սրճարաններ և ռեստորաններ կան", "Վարձով բնակարան, լողափից և ռեստորաններից 5 րոպե հեռու",
           "Կայք մեր գինեգործարանի համար՝ գինու համտես և ռեստորան խմբերի համար", "Ես ինտերիերի դիզայներ եմ, նախագծել եմ մեկ ռեստորան և երկու սրճարան",
           "Խոհարարի պորտֆոլիո, ով աշխատել է Փարիզի ռեստորանում", "Գաստրոտուրեր Հռոմում, այցելում ենք հացատուն և տրատորիա", "Թանգարան՝ սրճարանով"],
    "ru": ["Сайт для моего гостевого дома в Дилижане: 8 номеров и небольшой ресторан", "Сайт для моего отеля: 20 номеров, ресторан и спа",
           "Сайт для моего мини-отеля, рядом много кафе и ресторанов", "Квартира в аренду, 5 минут до пляжа и ресторанов",
           "Сайт для нашей винодельни: дегустации и ресторан для групп", "Я дизайнер интерьеров, оформила ресторан и два кафе",
           "Портфолио повара, который работал в ресторане в Париже", "Гастрономические туры по Риму, заходим в пекарню и тратторию", "Музей с кафе"],
    "fa": ["سایت برای مهمان‌خانه‌ی من در دیلیجان با ۸ اتاق و یک رستوران کوچک", "سایت برای هتل من، ۲۰ اتاق، رستوران و اسپا",
           "سایت برای اقامتگاه من، نزدیک کافه‌ها و رستوران‌های زیاد", "آپارتمان اجاره‌ای، ۵ دقیقه تا ساحل و رستوران‌ها",
           "سایت برای شراب‌سازی ما، مزه کردن شراب و یک رستوران برای گروه‌ها", "من طراح داخلی هستم، یک رستوران و دو کافه طراحی کرده‌ام",
           "نمونه‌کارهای آشپزی که در رستورانی در پاریس کار کرده", "تور غذا در رم، به یک نانوایی و یک تراتوریا می‌رویم", "موزه‌ای با یک کافه"],
    "de": ["Eine Website für mein Gästehaus in Dilijan mit 8 Zimmern und einem kleinen Restaurant", "Website für mein Hotel, 20 Zimmer, Restaurant und Spa",
           "Website für meine Pension, in der Nähe vieler Cafés und Restaurants", "Ferienwohnung zu vermieten, 5 Minuten zum Strand und zu Restaurants",
           "Website für unser Weingut, Weinprobe und ein Restaurant für Gruppen", "Ich bin Innenarchitektin und habe ein Restaurant und zwei Cafés gestaltet",
           "Portfolio eines Kochs, der in einem Restaurant in Paris gearbeitet hat", "Food-Touren in Rom, wir besuchen eine Bäckerei und eine Trattoria", "Ein Museum mit Café"]}
FOOD_PLACES = {
    "en": ["A website for my small café in Dubai", "Website for my restaurant near the Grand Hotel", "Bakery next to the museum",
           "Our café has a small gallery with paintings", "Restaurant with live music, we also cater weddings"],
    "hy": ["Կայք Դուբայի իմ փոքր սրճարանի համար", "Կայք Գրանդ հյուրանոցի մոտ գտնվող իմ ռեստորանի համար", "Հացատուն թանգարանի կողքին",
           "Մեր սրճարանն ունի փոքր պատկերասրահ՝ նկարներով", "Ռեստորան կենդանի երաժշտությամբ, սպասարկում ենք նաև հարսանիքներ"],
    "ru": ["Сайт для моего маленького кафе в Дубае", "Сайт для моего ресторана рядом с Гранд Отелем", "Пекарня рядом с музеем",
           "В нашем кафе есть маленькая галерея с картинами", "Ресторан с живой музыкой, также обслуживаем свадьбы"],
    "fa": ["سایت برای کافه‌ی کوچک من در دبی", "سایت برای رستوران من نزدیک گرند هتل", "نانوایی کنار موزه",
           "کافه‌ی ما یک گالری کوچک نقاشی دارد", "رستوران با موسیقی زنده، برای عروسی هم غذا می‌دهیم"],
    "de": ["Eine Website für mein kleines Café in Dubai", "Website für mein Restaurant in der Nähe des Grand Hotels", "Bäckerei neben dem Museum",
           "Unser Café hat eine kleine Galerie mit Gemälden", "Restaurant mit Live-Musik, wir beliefern auch Hochzeiten"]}


class Stop(BaseException):
    """The road is chosen: the rest of the build is not this test's matter."""


def stop():
    raise Stop


def road(said, answer=None, language="en", **changes) -> list[str]:
    """The model calls up to the one that shows which way the site is built. `answer`: the Planner's main_business; None: no such field."""
    p = {**plan(), "site_name": "Nur", "summary": said, "style": "local", "language": language, "request_language": language, "owner_facts": [], **changes}
    llm = FakeLLM([(MasterPlan, p if answer is None else {**p, "main_business": answer}), (object, stop)])
    with pytest.raises(Stop):
        list(run_pipeline(said, llm=llm, agentack=FakeAgenTack().client(), models=MODELS, food_design=True))
    return llm.schemas


NEW, OLD = ["MasterPlan", "FoodDraft"], ["MasterPlan", "SiteFiles"]


def each(places):
    return [pytest.param(said, language, id=f"{language}-{n}") for language, all_of in places.items() for n, said in enumerate(all_of, 1)]


@pytest.mark.parametrize("said, language", each(OTHERS))
def test_a_business_that_only_names_food_places_is_built_as_before(said, language):
    assert road(said, "something_else", language) == OLD  # and no further call was needed to decide
    assert road(said, None, language) == OLD


@pytest.mark.parametrize("said, language", each(FOOD_PLACES))
def test_a_food_place_gets_the_design_whatever_else_it_names(said, language):
    assert road(said, "food_place", language) == NEW
    assert road(said, None, language) == OLD  # the words alone never decide


@pytest.mark.parametrize("answer", ["", " ", "unclear", "food", "restaurant", "not a food_place", "food_place or something_else", "hotel, food_place", "something_else", 1, True, ["food_place"], {"kind": "food_place"}])
def test_a_missing_or_unclear_answer_is_built_as_before_and_never_costs_the_plan(answer):
    assert road("A website for my small café in Dubai", answer) == OLD


def test_null_is_an_unclear_answer_too():
    assert MasterPlan.model_validate({**plan(), "main_business": None}).main_business == ""


@pytest.mark.parametrize("answer", ["food_place", "Food place", "food-place", " FOOD_PLACE. ", "`food_place`"])
def test_the_same_answer_written_another_way_counts(answer):
    assert road("A website for my small café in Dubai", answer) == NEW


def test_an_event_or_a_language_without_labels_is_built_as_before():
    assert road("A wine night at our restaurant", "food_place", style="event") == OLD
    assert road("カフェのサイト", "food_place", "ja") == OLD


@pytest.mark.parametrize("before, after, used", [("food_place", "food_place", True), ("", "food_place", True), ("food_place", "something_else", False), ("food_place", "", False)])
def test_after_the_questions_the_answer_of_the_last_plan_counts(before, after, used):
    """A first plan may have been saved by the version before this field."""
    said = "A website for my small café in Dubai"
    first = MasterPlan.model_validate({**PLAN, "summary": said, "main_business": before})
    llm = FakeLLM([(MasterPlan, {**PLAN, "summary": said, "main_business": after}), (object, stop)])
    with pytest.raises(Stop):
        list(run_pipeline(said, llm=llm, agentack=FakeAgenTack().client(), models=MODELS, food_design=True, draft_plan=first,
                          answers=[{"id": "name", "question": "What is it called?", "answer": "Nur", "own": True}]))
    assert llm.schemas == (NEW if used else OLD)


def test_the_planner_is_asked_what_the_business_mainly_is_and_the_other_agents_are_not_told():
    from agent.agents import planner
    from agent.schemas import PlanWithQuestions
    assert "- `main_business`:" in planner.PROMPT and all("main_business" in s.model_json_schema()["properties"] for s in (MasterPlan, PlanWithQuestions))
    p = {**PLAN, "main_business": "something_else"}
    events, llm, _ = run([(MasterPlan, p), OLD_WAY, (Review, review())])
    assert not is_food(published(events)) and llm.schemas == ["MasterPlan", "SiteFiles", "Review"]
    assert not any("main_business" in c.prompt for c in llm.calls)


def test_another_business_makes_no_call_for_content():
    p = {**plan(), "site_name": "North Chair", "summary": "A barber shop", "style": "local", "owner_facts": []}
    events, llm, _ = run([(MasterPlan, p), (SiteFiles, site("Haircut")), (Review, review())], request="A website for North Chair, a barber shop.")
    assert "FoodDraft" not in llm.schemas and not is_food(published(events))


@pytest.mark.parametrize("answer", [LLMError("llm_invalid_output"), draft(cannot="booking_form", cannot_words="a booking form")])
def test_no_valid_content_or_a_wish_it_cant_hold_is_built_the_old_way(answer):
    events, llm, _ = run([(MasterPlan, PLAN), (write.FoodDraft, answer), OLD_WAY, (Review, review())], request=SAID + " We want a booking form.")
    assert not is_food(published(events)) and llm.schemas == ["MasterPlan", "FoodDraft", "SiteFiles", "Review"]
    assert [e.type for e in events].count("building") == 1


def test_an_invalid_answer_is_asked_for_once_more_then_given_up():
    import httpx
    from agent.llm import LLMClient
    asked = []

    def reply(request):
        asked.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"html": "<b>no</b>"}'}, "finish_reason": "stop"}]})

    llm = LLMClient("http://llm.example.com", "k", transport=httpx.MockTransport(reply))
    with pytest.raises(LLMError) as exc:
        write.ask(llm, "m", MasterPlan.model_validate(PLAN), SAID, SAID)
    assert exc.value.code == "llm_invalid_output" and len(asked) == 2


# ---- what the model may answer -----------------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [
    {"html": "<p>x</p>"}, {"look": "neon"}, {"headline": ""}, {"headline": "x" * 91}, {"colour": "red"}, {"intro": "<script>alert(1)</script>"},
    {"about": ["<b>bold</b>"]}, {"contacts": [{"kind": "url", "value": "x"}]}, {"features": ["x"] * 9}, {"intro": "see javascript:alert(1)"}])
def test_the_schema_is_strict(bad):
    with pytest.raises(ValidationError):
        write.FoodDraft.model_validate(draft(**bad))


def test_every_field_is_required():
    d = draft()
    d.pop("summary")
    with pytest.raises(ValidationError):
        write.FoodDraft.model_validate(d)


def grounded(said=SAID, same=True, **changes):
    return write.grounded(write.FoodDraft.model_validate(draft(**changes)), said, same)


def item(name, price="", text="", photo=""):
    return {"name": name, "price": price, "text": text, "photo": photo}


def test_only_the_owners_prices_items_hours_address_and_contacts_stay():
    d = grounded(groups=[{"title": "", "items": [item("Rye bread", "$5.50"), item("Baguette", "$9"), item("Oyster platter", "$6")]}],
                 hours=[{"days": "Monday to Friday", "times": "7:00–18:00"}, {"days": "Sunday", "times": "9:30–13:00"}],
                 address="99 Mill Lane, Bristol", map_url="https://maps.example.com/x", colour="#ff0000",
                 contacts=[{"kind": "phone", "value": "+44 117 496 0182"}, {"kind": "phone", "value": "+44 20 7946 0000"}, {"kind": "email", "value": "hi@mill.example"}])
    assert [(i.name, i.price) for g in d.groups for i in g.items] == [("Rye bread", "$5.50"), ("Baguette", "")]
    assert [h.days for h in d.hours] == ["Monday to Friday"] and d.address == d.map_url == d.colour == ""
    assert [c.value for c in d.contacts] == ["+44 117 496 0182"]


def test_numbers_agree_across_ways_of_writing_them():
    said = "نانوایی ما. نان بربری ۷۰٬۰۰۰ تومان. Open 7am to 6pm. Rye 3,50 €"
    d = grounded(said, groups=[{"title": "", "items": [item("نان بربری", "70,000 تومان"), item("Rye", "€3.50")]}], hours=[{"days": "Daily", "times": "7:00–18:00"}],
                 address="", contacts=[])
    assert [i.price for i in d.groups[0].items] == ["70,000 تومان", "€3.50"] and len(d.hours) == 1


def test_a_colour_the_owner_named_is_used():
    assert grounded(SAID + " Use dark green as the main colour.", colour="#1f5a3a").colour == "#1f5a3a"


def test_the_headline_photo_shows_what_the_headline_says_or_there_is_none():
    assert grounded().headline_photo == "bread loaf"
    other = grounded(headline="Come in from the cold")  # names no bread
    assert other.headline_food == other.headline_photo == ""


def test_invented_sentences_go_before_anything_is_drawn():
    from agent.invented import FactCheck
    told = {"about": ["We bake here.", "Founded in 1952 by two sisters."], "about_title": "About the bakery", "features": ["Dogs welcome"]}

    def judge():
        texts = [(t["id"], t["text"]) for t in json.loads(seen[-1][seen[-1].rindex('[{"id"'):])]
        return {"texts": [{"id": n, "kind": "number", "adds": "Founded in 1952 by two sisters"} if "1952" in text else {"id": n, "kind": "ok"} for n, text in texts]}

    seen = []

    class Reader(FakeLLM):
        def chat(self, model, system, messages, schema, on_text=None):
            if schema is FactCheck:
                seen.append(messages[-1]["content"])
                return judge()
            return super().chat(model, system, messages, schema, on_text)

    llm, agentack = Reader([(MasterPlan, PLAN), (write.FoodDraft, draft(**told)), (Review, review())]), FakeAgenTack()
    files = published(list(run_pipeline(SAID, llm=llm, agentack=agentack.client(), models=MODELS, food_design=True)))
    assert is_food(files) and seen and "1952" in seen[0]
    assert "1952" not in "".join(files.values())


def test_claims_the_owner_never_made_are_cut_by_code():
    events, *_ = run([(MasterPlan, PLAN), (write.FoodDraft, draft(intro="The best award-winning bakery in Bristol.")), (Review, review())])
    html = published(events)["index.html"]
    assert "award" not in html and "best" not in html.casefold()


def test_a_fact_the_model_left_out_is_put_in_by_code():
    d = draft(hours=[], contacts=[], groups=[{"title": "", "items": draft()["groups"][0]["items"][:3]}])
    html = published(run([(MasterPlan, PLAN), (write.FoodDraft, d), (Review, review())])[0])
    everything = html["index.html"] + html["menu.html"]
    for fact in ("croissant", "$3", "roll", "$4", "18:00", "+44 117 496 0182"):
        assert fact in everything, fact
    assert "fact-row" not in everything


def test_hostile_words_are_escaped():
    d = draft(headline='Bread & "butter" on Mill Lane', intro="Fish & chips > bread on Mill Lane")
    html = published(run([(MasterPlan, PLAN), (write.FoodDraft, d), (Review, review())])[0])["index.html"]
    assert "Bread &amp; " in html and "&gt; bread" in html and "<script" not in html.split("<main")[1].split("</main>")[0]


# ---- the checks after it -----------------------------------------------------------------------------------------

def test_an_unsafe_site_is_never_published():
    bad = review(False, [issue("It sells stolen cards", "safety")])
    script = [(MasterPlan, PLAN), (write.FoodDraft, draft()), (Review, bad)] + [(SafetyCheck, {"unsafe": True, "reason": "stolen cards"})]
    events, _, agentack = run(script)
    assert events[-1].type in ("refused", "failed") and not agentack.sites


def test_the_reviewers_finding_corrects_the_content_once():
    llm_script = [(MasterPlan, PLAN), (write.FoodDraft, draft()), (Review, review(False, [issue("The intro leaves out the baguette")])),
                  (write.FoodDraft, draft(intro="Sourdough, rye bread and baguettes on Mill Lane.")), (Review, review())]
    events, llm, _ = run(llm_script)
    assert "baguettes on Mill Lane" in published(events)["index.html"] and "SiteFiles" not in llm.schemas
    asked = [c.prompt for c in llm.calls if c.schema == "FoodDraft"][1]
    assert "leaves out the baguette" in asked and "Your previous content" in asked


@pytest.mark.parametrize("stop", [LimitReached(), LLMError("llm_invalid_output")])
def test_a_limit_or_a_bad_correction_publishes_the_first_version(stop):
    events, *_ = run([(MasterPlan, PLAN), (write.FoodDraft, draft()), (Review, review(False, [issue("The intro leaves out the baguette")])),
                      (write.FoodDraft, stop), (Review, review()), (Review, review())])
    assert "croissants on Mill Lane" in published(events)["index.html"]


def test_a_guest_gets_one_page():
    trial = limits_from({"kind": "trial", "uploads": {"max_files": 20, "max_file_bytes": 500_000, "max_site_bytes": 2_000_000, "file_types": ["html", "css", "webp", "svg", "txt"]}})
    assert trial.kind == "trial"
    d = {"about": ["Dogs are welcome."], "about_title": "About"}
    site_ = food_build.FoodSite(FakeLLM([(write.FoodDraft, draft(**d))]), "m", MasterPlan.model_validate(PLAN), SAID, SAID, guest=trial.kind == "trial",
                                limits=trial, clean=lambda f: f, owner=[], images=[], leave_out=set())
    assert [f.path for f in site_.first().files if f.path.endswith(".html")] == ["index.html"]


# ---- pictures ----------------------------------------------------------------------------------------------------

def jpg(background, subject=(150, 80, 30), size=(1600, 1100)) -> bytes:
    im = Image.new("RGB", size, background)
    im.paste(subject, (size[0] // 5, size[1] // 5, size[0] * 4 // 5, size[1] * 4 // 5))
    out = io.BytesIO()
    im.save(out, "WEBP", quality=80)
    return out.getvalue()


WHITE, WARM, COOL = jpg((246, 246, 246)), jpg((200, 170, 140)), jpg((150, 170, 190))


class Stock:
    """`has(query)` gives the picture a search finds."""

    def __init__(self, has):
        self.has, self.searched = has, []

    def products(self, wanted, checker, skip=None, asked=""):
        out = []
        for name, query in wanted:
            self.searched.append(query)
            data = self.has(query)
            out.append(data if data and checker(name)(data, query) and not (skip and skip(data)) else None)
        return out

    def photos(self, queries, limits, existing=None, fits=None, **kwargs):
        self.searched += queries
        return []


def pictured(stock, **changes):
    events, *_ = run([(MasterPlan, PLAN), (write.FoodDraft, draft(**changes)), (Review, review())], stock=stock)
    return published(events)["index.html"].split("</section>")[0]


def test_the_first_screen_cut_out_then_exact_photo_then_drawn_shape():
    assert "hero--cut" in pictured(Stock(lambda q: WHITE))
    assert "hero--shape" in pictured(Stock(lambda q: WARM))
    assert "hero--type" in pictured(Stock(lambda q: None))


def test_no_photo_when_the_headline_names_no_food():
    stock = Stock(lambda q: WARM)
    assert "hero--type" in pictured(stock, headline="Come in from the cold") and "bread loaf" not in stock.searched


def test_a_photo_the_checker_turns_down_is_not_shown():
    class No(FakeLLM):
        def chat(self, model, system, messages, schema, on_text=None):
            return {"fits": False, "same": "no"} if schema.__name__ in ("PhotoFit", "DishFit") else super().chat(model, system, messages, schema, on_text)

    llm = No([(MasterPlan, PLAN), (write.FoodDraft, draft()), (Review, review())])
    events = list(run_pipeline(SAID, llm=llm, agentack=FakeAgenTack().client(), models=MODELS, food_design=True, stock=Stock(lambda q: WARM)))
    files = published(events)
    assert "hero--type" in files["index.html"] and not [p for p in files if p.startswith("images/")]


def test_a_limit_while_looking_for_photos_keeps_the_words():
    def limit(_):
        raise LimitReached()
    assert "hero--type" in pictured(Stock(limit))


def own(name, data, role="photo of our bread"):
    import base64
    w, h = Image.open(io.BytesIO(data)).size
    return (SiteFile(path=f"images/{name}.webp", content=base64.b64encode(data).decode(), encoding="base64"),
            ImageNote(path=f"images/{name}.webp", width=w, height=h, bytes=len(data), role=role))


def test_the_owners_photo_opens_the_site_and_no_stock_photo_is_bought():
    stock = Stock(lambda q: WARM)
    events, *_ = run([(MasterPlan, PLAN), (write.FoodDraft, draft()), (Review, review())], stock=stock, images=[own("mine", WARM)])
    first = published(events)["index.html"].split("</section>")[0]
    assert "hero--own" in first and "images/mine.webp" in first and not stock.searched


# ---- the owner's logo and many photos ------------------------------------------------------------------------------

def picture(size=(900, 900), ground=(0, 0, 0, 0), colour="#15110e"):
    im = Image.new("RGBA", size, ground)
    w, h = size
    ImageDraw.Draw(im).rectangle((w * .25, h * .3, w * .75, h * .7), fill=colour)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def sent(*images, limits=None):
    """(name, role, bytes) as the service hands them to the pipeline."""
    import base64
    from agent.images import prepare_images
    return prepare_images([{"name": n, "role": r, "data": base64.b64encode(d).decode()} for n, r, d in images], limits or ACCOUNT_LIMITS)


def shade(n, size=(1200, 900)):
    im = Image.new("RGB", size)
    ImageDraw.Draw(im).ellipse((100, 100, size[0] - 100, size[1] - 100), fill=(250 - n * 4, 190, 60 + n * 15))
    im = Image.blend(im, Image.effect_noise(size, 90).convert("RGB"), .3)
    im = Image.eval(im, lambda v: min(255, v + 70))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85)
    return out.getvalue()


def with_pictures(images, looks_=(), words="", stock=None, **more):
    script = [(MasterPlan, PLAN), (write.FoodDraft, draft(**more)), (Review, review())]

    class Eyes(FakeLLM):
        def chat(self, model, system, messages, schema, on_text=None):
            if schema.__name__ == "LogoWords":
                return {"words": words}
            if schema.__name__ == "OwnPhoto":
                note = re.search(r"note on the photo: (.*)", messages[-1]["content"][0]["text"])[1]
                return {**pictures.OwnPhoto().model_dump(), **dict(looks_).get(note, {})}
            return super().chat(model, system, messages, schema, on_text)

    events = list(run_pipeline(SAID, llm=Eyes(script), agentack=FakeAgenTack().client(), models=MODELS, food_design=True, stock=stock, images=images))
    return published(events), events


@pytest.mark.parametrize("data, size", [(picture(size=(1500, 360)), (750, 144)), (picture(), (450, 360)), (picture(colour="#ffffff"), (450, 360)),
                                        (picture(ground="#f6ead2"), (450, 360))])
def test_a_logo_gets_the_design_in_its_own_proportions(data, size):
    files, _ = with_pictures(sent(("logo.png", "logo", data)))
    assert is_food(files)
    for path in ("index.html", "menu.html"):
        head, foot = files[path].split("</header>")[0], files[path].split("<footer")[1]
        for part in (head, foot):
            img = re.search(r'<img class="brand__mark"[^>]*>', part)[0]
            w, h = (int(re.search(rf'{k}="(\d+)"', img)[1]) for k in ("width", "height"))
            shown = [int(x) for x in re.search(r"--w:(\d+)px;--h:(\d+)px", img).groups()]
            assert abs(w / h - size[0] / size[1]) < .08 and abs(shown[0] / shown[1] - w / h) < .1 * w / h
        assert "Mill Lane Bakery" in re.sub(r"<[^>]+>", "", head.split("<body")[1]) and 'class="wordmark"' in foot  # nobody could tell: the name stays


def test_the_name_is_not_written_twice_when_the_logo_has_it():
    files, _ = with_pictures(sent(("logo.png", "logo", picture(size=(1500, 360)))), words="MILL LANE bakery")
    head = files["index.html"].split("</header>")[0].split("<body")[1]
    assert "Mill Lane Bakery" not in re.sub(r"<[^>]+>", "", head) and 'alt="Mill Lane Bakery"' in head
    assert 'class="wordmark"' not in files["index.html"]


def test_a_logo_without_photos_still_gets_stock_photos():
    stock = Stock(lambda q: WARM)
    files, _ = with_pictures(sent(("logo.png", "logo", picture())), stock=stock)
    assert stock.searched and "images/design-first.webp" in files["index.html"] and "images/logo.webp" in files["index.html"]


@pytest.mark.parametrize("colour, ground, plate", [
    ("#15110e", "#fbf4e6", ""), ("#15110e", "#8b2150", logo.LIGHT), ("#15110e", "#2f1b10", logo.LIGHT),
    ("#ffffff", "#fbf4e6", logo.DARK), ("#ffffff", "#2f1b10", ""), ("#ffffff", "#8b2150", ""), ("#24603d", "#24603d", logo.LIGHT)])
def test_a_plate_only_where_the_logo_would_not_be_seen(colour, ground, plate):
    (f, n), = sent(("logo.png", "logo", picture(colour=colour)))
    assert logo.plate(logo.prepare(f, n)[2], ground) == plate


def test_a_logo_with_a_ground_of_its_own_gets_more_of_it():
    (f, n), = sent(("logo.jpg", "logo", picture(ground="#f6ead2")))
    found = logo.prepare(f, n)[2]
    assert logo._near(logo.plate(found, "#2f1b10"), "#f6ead2") and logo.plate(found, found.ground) == ""


def test_the_logos_colours_are_not_changed():
    import base64
    (f, n), = sent(("logo.png", "logo", picture(colour="#9c3d17")))
    new, *_ = logo.prepare(f, n)
    px = Image.open(io.BytesIO(base64.b64decode(new.content))).convert("RGBA").getpixel((100, 100))
    assert all(abs(a - b) <= 4 for a, b in zip(px, (0x9c, 0x3d, 0x17, 255)))


@pytest.mark.parametrize("name, words, there", [("Field & Oven", "FIELD AND OVEN", True), ("Field & Oven", "Field", False), ("Նռնենի", "ՆՌՆԵՆԻ ռեստորան", True), ("Al", "", False)])
def test_whether_the_logo_says_the_name(name, words, there):
    assert logo.says(name, words) == there


@pytest.mark.parametrize("with_logo", [False, True])
def test_ten_photos_are_all_shown(with_logo):
    notes = [f"n{k}" for k in range(10 - with_logo)]
    images = sent(*[("logo.png", "logo", picture())][:with_logo], *[(f"{n}.jpg", n, shade(k)) for k, n in enumerate(notes)])
    files, events = with_pictures(images, {"n0": {"item": 1, "sure": "certain", "kind": "item", "look": "strong"}, "n1": {"item": 2, "sure": "likely", "kind": "item"}, "n2": {"kind": "place"}})
    html = files["index.html"] + files["menu.html"]
    assert is_food(files) and all(f'src="{f.path}"' in html for f, _ in images) and 'id="gallery"' in files["index.html"]
    assert len(events[-1].files) <= 20


def test_the_photo_of_an_item_stands_beside_it():
    images = sent(*[(f"{n}.jpg", n, shade(k)) for k, n in enumerate(("a", "b", "c", "d"))])
    files, _ = with_pictures(images, {"a": {"item": 2, "sure": "likely", "kind": "item"}, "b": {"item": 1, "sure": "certain", "kind": "item", "headline": True}, "c": {"item": 3, "sure": "certain", "kind": "item"}, "d": {"item": 2, "sure": "likely", "kind": "item"}})
    names = [i["name"] for i in draft()["groups"][0]["items"]]
    for path, name in (("images/a.webp", names[1]), ("images/c.webp", names[2])):
        card = next(x for x in files["menu.html"].split("<li") if f'src="{path}"' in x)
        assert name in card
    assert "images/b.webp" in files["index.html"].split("</section>")[0]  # the headline's food, the best photo
    assert 'src="images/d.webp"' in files["index.html"] and 'src="images/d.webp"' not in files["menu.html"]  # a second one of the same bread


def test_a_doubtful_photo_does_not_stand_beside_an_item():
    images = sent(*[(f"{n}.jpg", n, shade(k)) for k, n in enumerate(("a", "b", "c"))])
    files, _ = with_pictures(images, {"b": {"item": 2, "sure": "unsure", "kind": "item"}})
    assert 'class="card"' not in files["menu.html"] and 'src="images/b.webp"' in files["index.html"]


@pytest.mark.parametrize("answer, good", [({"one": True, "same": "yes"}, True), ({"one": True, "same": "partly"}, False), ({"one": True, "same": "no"}, False),
                                          ({"one": False, "same": "yes"}, False), ({"one": True, "same": "yes", "writing": True}, False), ({}, False)])
def test_a_stock_photo_must_show_exactly_the_dish(answer, good):
    assert pictures.dish_checker(FakeLLM([(pictures.DishFit, answer)] * 2), "m", "a bakery")("Baguette")(WARM, "baguette") == good


def test_a_photo_needs_two_yeses_and_the_dishs_own_name():
    llm = FakeLLM([(pictures.DishFit, {"one": True, "same": "yes"}), (pictures.DishFit, {"one": True, "same": "no"})])
    assert not pictures.dish_checker(llm, "m", "an Armenian restaurant")("Գաթա", "gata pastry")(WARM, "pastry")
    assert all("Գաթա (gata pastry)" in c.prompt[0]["text"] for c in llm.calls) and len(llm.calls) == 2


def test_the_photo_behind_the_large_words_shows_what_they_say():
    fits = lambda data, query="": True  # noqa: E731
    both = pictures._agreeing(fits, "coffee cup", lambda data: False)
    assert both(WARM, "bakery oven") and not both(WARM, "coffee cup")
    assert pictures.scene_checker(FakeLLM([(pictures.SceneFit, {"agrees": False})]), "m")("Come in for a coffee")(WARM) is False


@pytest.mark.parametrize("kind, words, said, old", [
    ("booking_form", "a form to book a table", "We want a form to book a table.", True), ("online_shop", "Order bread by phone the day before", "Order bread by phone the day before.", False),
    ("booking_form", "a booking form", "A website for my café.", False), ("", "", "A website.", False), ("page_layout", "three columns with the phone on the left", "Make three columns with the phone on the left", True)])
def test_the_old_way_only_for_what_the_owner_really_asked(kind, words, said, old):
    assert write.really_asked(write.FoodDraft.model_validate(draft(cannot=kind, cannot_words=words)), said) == old


def test_the_owner_hears_what_the_site_has_and_the_reviewer_knows_the_logo():
    (pair,) = sent(("logo.png", "logo", picture()))
    site_ = food_build.FoodSite(FakeLLM([(write.FoodDraft, draft(summary="Your menu is on the site.")), (write.FoodDraft, draft(summary="Removed the logo."))]), "m",
                                MasterPlan.model_validate(PLAN), SAID, SAID, guest=False, limits=None, clean=lambda f: f, owner=[], images=[pair], leave_out=set())
    site_.first()
    assert "images/logo.webp (their logo)" in site_.review_note()
    assert site_.again([Issue(**issue("no logo was sent"))]).summary == "Your menu is on the site."


def test_nobody_looked_then_the_owners_own_note_places_a_photo():
    names = [i["name"] for i in draft()["groups"][0]["items"]]
    images = sent(("x.jpg", names[1], shade(1)), ("y.jpg", "", shade(2, (1600, 1000))))
    c = write.content(write.FoodDraft.model_validate(draft()), "Mill Lane", "en", "morning", "wheat")
    out = pictures.place_own(c, images, pictures.own(images, "Mill Lane", {}, set()), {}, "")
    assert out.hero_photo == "images/y.webp" and out.groups[0].items[1].photo == "images/x.webp"


def test_one_picture_about_something_else_is_left_out_only_when_two_looks_agree():
    class Unfit(FakeLLM):
        about = False

        def chat(self, model, system, messages, schema, on_text=None):
            if schema.__name__ == "PhotoFit":
                return {"fits": False}
            if schema.__name__ == "OwnPhoto":
                return {"about": self.about}
            return super().chat(model, system, messages, schema, on_text)

    for about in (False, True):
        llm = Unfit([(MasterPlan, PLAN), (write.FoodDraft, draft()), (Review, review())])
        llm.about = about
        files = published(list(run_pipeline(SAID, llm=llm, agentack=FakeAgenTack().client(), models=MODELS, food_design=True, images=sent(("ad.jpg", "", shade(3))))))
        assert is_food(files) and ('src="images/ad.webp"' in files["index.html"]) == about
        assert "images/ad.webp" not in files["index.html"].split("<body")[1].split("</section>")[0]


def test_a_gallery_is_not_a_reason_for_the_old_way_but_a_booking_form_is():
    assert "Photos, a gallery, a logo" in write.PROMPT
    events, llm, _ = run([(MasterPlan, PLAN), (write.FoodDraft, draft(cannot="booking_form", cannot_words="a booking form")), OLD_WAY, (Review, review())], images=sent(("logo.png", "logo", picture())),
                         request=SAID + " We want a booking form.")
    assert not is_food(published(events))


def test_our_own_cut_out_is_never_taken_for_a_picture_of_words():
    # The first real build: a cup on plain white was "mostly text" and left the first screen.
    from agent import quality
    flat = Image.new("RGB", (900, 900), "white")
    for n in range(0, 800, 24):
        ImageDraw.Draw(flat).rectangle((60 + n, 60, 70 + n, 840), fill="black")
    out = io.BytesIO()
    flat.save(out, "PNG")
    assert quality.heavy_images([own("mine", out.getvalue())[0]]) and not quality.heavy_images([own("design-first", out.getvalue())[0]])


def test_a_drawn_poster_counts_as_the_first_screens_picture():
    from agent import quality
    assert quality._hero_has_picture(pictured(Stock(lambda q: None)) + "</section>")


def test_the_same_sentence_is_not_said_twice():
    told = draft(intro="A small café in Dubai serving coffee.", about=["Corner is a small café in Dubai serving coffee.", "We open 7 days for 24 people in Dubai."])
    out = write.checked_words(write.FoodDraft.model_validate(told), lambda f: f)
    assert out.about == ["We open 7 days for 24 people in Dubai."]


# ---- the poster's colours ----------------------------------------------------------------------------------------

def test_every_look_has_strong_readable_colours():
    for look, tones in looks.TONES.items():
        assert len(tones) >= 4
        for tone in tones:
            p = looks.palette(look, "", tone)
            assert ratio(p["on-field"], p["field"]) >= 4.5 and ratio(p["on-accent"], p["accent"]) >= 4.5 and ratio(p["on-deep"], p["deep"]) >= 4.5
            assert ratio(p["on-deep-muted"], p["deep"]) >= 4.5
            assert all(ratio(p[a], p[b]) >= 4.5 for a in ("ink", "muted", "accent-ink") for b in ("bg", "surface", "tint"))


def test_two_cafes_rarely_look_the_same():
    names = ["Corner Café", "Blue Door", "Café Nord", "The Little Cup", "Maple Café", "Second Street Coffee", "Morning Bird", "Anna's Café", "Station Coffee", "Old Town Café"]
    for look in looks.TONES:
        got = [looks.pick_tone(look, "cup", n, f"A website for {n}, a café") for n in names]
        assert len(set(got)) >= 4 and sum(a == b for a, b in zip(got, got[1:])) <= 3, (look, got)
        assert got == [looks.pick_tone(look, "cup", n, f"A website for {n}, a café") for n in names]


def test_the_name_and_the_logo_lead_the_colour_and_the_owners_colour_wins():
    assert looks.pick_tone("morning", "cup", "Harbour Café") == "cobalt" and looks.pick_tone("garden", "cup", "Lemon Tree") == "lemon"
    assert looks.pick_tone("morning", "cup", "Harbour Café", logo="#8b2150") == "berry"
    assert looks.palette("morning", "#1f5a3a", "cobalt")["field"] == "#1f5a3a" == looks.palette("morning", "#1f5a3a", "berry")["accent"]


# ---- changes later -----------------------------------------------------------------------------------------------

def change(request, edits, live=None, by_hand=None, **planned):
    events, _, agentack = built()
    files = live or events[-1].files
    script = [(MasterPlan, {**PLAN, "style": "", **planned}), (SiteChanges, edits), (Review, review())]
    after, llm, _ = run(script, request=request, agentack=agentack, site_id="site_1", current_files=files, by_hand=by_hand)
    return {f.path: f.content for f in files}, published(after), llm


def swap(path, old, new):
    return {"path": path, "find": old, "replace": new}


def edits(*changes):
    return {"edits": list(changes), "summary": "Done."}


def only_changed(before, after):
    return {p for p in {*before, *after} if before.get(p) != after.get(p)}


def test_a_price_changes_and_nothing_else_does():
    before, after, llm = change("Change the price of rye bread to $6.25", edits(*[swap(p, "$5.50", "$6.25") for p in ("index.html", "menu.html")]))
    assert only_changed(before, after) == {"index.html", "menu.html"}
    for p in ("index.html", "menu.html"):
        assert after[p].split() == before[p].replace("$5.50", "$6.25").split()
    prompt = next(c.prompt for c in llm.calls if c.schema == "SiteChanges")
    assert food_build.CHANGE_NOTE in prompt and ".hero--cut" not in prompt


def test_an_item_is_added():
    row = '<li class="row"><div class="row__line"><h3>Seeded roll</h3><span class="dots" aria-hidden="true"></span><bdi class="price">$2</bdi></div></li>'
    mark = '<li class="row"><div class="row__line"><h3>Rye bread</h3>'
    before, after, _ = change("Add a seeded roll for $2", edits(*[swap(p, mark, row + mark) for p in ("index.html", "menu.html")]))
    assert "Seeded roll" in after["index.html"] and "Seeded roll" in after["menu.html"] and after["base.css"] == before["base.css"]


def test_the_colour_changes_in_styles_css():
    events, *_ = built()
    css = next(f.content for f in events[-1].files if f.path == "styles.css")
    accent = re.search(r"--accent:\s*(#\w{6})", css)[0]
    before, after, _ = change("Make the main colour dark green", edits(swap("styles.css", accent, "--accent: #1f5a3a")))
    assert "#1f5a3a" in after["styles.css"] and after["base.css"] == before["base.css"] and is_food(after)


def test_a_section_is_added():
    section = ('<section class="section place place--words" id="classes"><div class="wrap place__grid"><div class="place__words"><h2 style="--long:5">Classes</h2>'
               "<p>Bread classes on Saturdays.</p></div></div></section>")
    mark = '<section class="section visit" id="visit">'
    before, after, _ = change("Add a section: bread classes on Saturdays", edits(swap("index.html", mark, section + mark)))
    assert 'id="classes"' in after["index.html"] and is_food(after) and "action-bar" not in after["index.html"] and "nav-toggle" not in after["index.html"]


def test_a_completely_different_design_is_built_the_old_way():
    events, _, agentack = built()
    pages = [{"path": "styles.css", "content": ":root { --accent: #1f5a3a; }"}]  # every word kept, in the usual design
    for f in events[-1].files:
        if f.path.endswith(".html"):
            plain = re.sub(r' (?:class|style)="[^"]*"|<svg.*?</svg>', "", f.content)
            pages.append({"path": f.path, "content": plain.replace("<section", '<section class="section"').replace('<div>', '<div class="container">')})
    script = [(MasterPlan, {**PLAN, "style": "local"}), (SiteFiles, {"files": pages, "summary": "New look."}), (Review, review())]
    after, llm, _ = run(script, request="Make a completely different design", agentack=agentack, site_id="site_1", current_files=events[-1].files)
    files = published(after)
    assert not is_food(files) and "FoodDraft" not in llm.schemas and "SiteFiles" in llm.schemas
    assert "14 Mill Lane, Bristol" in files["index.html"]


def test_a_planned_style_alone_does_not_take_the_design_away():
    _, after, _ = change("Change the price of rye bread to $6.25", edits(*[swap(p, "$5.50", "$6.25") for p in ("index.html", "menu.html")]), style="local")
    assert is_food(after)


def test_with_the_setting_off_a_food_site_still_changes_in_its_own_design():
    events, _, agentack = built()
    script = [(MasterPlan, {**PLAN, "style": ""}), (SiteChanges, edits(*[swap(p, "$5.50", "$6.25") for p in ("index.html", "menu.html")])), (Review, review())]
    after, *_ = run(script, request="Rye bread is $6.25 now", agentack=agentack, site_id="site_1", current_files=events[-1].files, food_design=False)
    assert is_food(published(after))


def test_what_the_owner_wrote_in_the_edit_tool_survives_the_next_change():
    events, *_ = built()
    ours = events[-1].files
    live = [f.model_copy(update={"content": f.content.replace("Warm bread on Mill Lane", "Bread and quiet mornings")}) if f.path == "index.html" else f for f in ours]
    hand = owner_edits.compare(ours, live)
    assert hand
    _, after, _ = change("Change the price of rye bread to $6.25", edits(*[swap(p, "$5.50", "$6.25") for p in ("index.html", "menu.html")]), live=live, by_hand=hand)
    assert "Bread and quiet mornings" in after["index.html"] and "$6.25" in after["index.html"]


def test_the_preview_event_has_the_drawn_pages():
    events, *_ = built()
    first = next(e for e in events if e.type == "preview")
    assert any(f.path == "index.html" for f in first.files or []) or first.data


# ---- the Persian word for a bar ----------------------------------------------------------------------------------

@pytest.mark.parametrize("said, dark", [("یک بار در تهران", True), ("درباره ما", False), ("اخبار محله", False), ("نان بربری و بارانی", False), ("کافه‌بار", False)])
def test_persian_bar_is_a_word_of_its_own(said, dark):
    assert bool(mood._DARK_ASKED.search(said)) == dark


# ---- drawn in a browser ------------------------------------------------------------------------------------------

def test_a_layout_that_does_not_fit_is_redrawn_plainer_without_a_paid_call():
    broken = Issue(category="broken", path="menu.html", detail="menu.html: bdi.price sits 35 px outside its card (li.card) at desktop size")
    site_ = food_build.FoodSite(FakeLLM([(write.FoodDraft, draft())]), "m", MasterPlan.model_validate(PLAN), SAID, SAID, guest=False, limits=None,
                                clean=lambda f: f, owner=[], images=[], leave_out=set(), stock=Stock(lambda q: WARM if "loaf" in q and "bread" in q else COOL), exactly=lambda n, p: lambda d, q="": True)
    first = {f.path: f.content for f in site_.first().files}
    second = {f.path: f.content for f in site_.again([broken]).files}  # no second answer is scripted
    assert 'class="card"' in first["menu.html"] and 'class="card"' not in second["menu.html"] and "hero--shape" in second["index.html"]
    third = {f.path: f.content for f in site_.again([Issue(category="broken", path="index.html", detail="the word in h1 is broken")]).files}
    assert "hero--type" in third["index.html"] and "$5.50" in third["menu.html"]


def test_an_armenian_menu_gives_no_sentence_as_an_item():
    from agent import facts
    said = "Կայք «Նռնենի» ռեստորանի համար։ Խորոված 3500 դրամ, տոլմա 2800 դրամ։ Ունենք ամառային բակ։"
    assert "Խորոված" in [f.label for f in facts.collect(MasterPlan.model_validate({**plan(), "owner_facts": []}), said) if f.kind == "price"]


def test_codes_own_labels_stay():
    events, *_ = built()
    assert "Open the map" in published(events)["index.html"]


def test_the_large_fact_is_not_repeated_under_it():
    events, *_ = run([(MasterPlan, PLAN), (write.FoodDraft, draft(moment="Dogs are welcome", features=["Dogs welcome", "Order by phone"])), (Review, review())],
                     request=SAID + " Order by phone.")
    html = published(events)["index.html"]
    assert "Order by phone" in html and "<li>Dogs welcome</li>" not in html


def test_an_address_in_any_script_keeps_its_map_link():
    said = "Կայք «Նռնենի» ռեստորանի համար։ Խորոված 3500 դրամ։ Հասցե՝ Այգու փողոց 12, Դիլիջան։"
    d = draft(headline="Խորոված կրակի վրա", headline_food="", headline_photo="", kind="Ռեստորան", intro="", items_title="", features=[], hours=[], contacts=[], address="Այգու փողոց 12, Դիլիջան",
              groups=[{"title": "", "items": [item("Խորոված", "3500 դրամ")]}])
    events, *_ = run([(MasterPlan, {**PLAN, "site_name": "Նռնենի", "summary": "Ռեստորան", "language": "hy"}), (write.FoodDraft, d), (Review, review())], request=said)
    assert "maps/search" in published(events)["index.html"]
