"""Nothing invented on a site: no service, room, feature or "free" thing the owner never named (agent/invented.py, agent/quality.py).
Free: no model. A live guesthouse showed "Tree-side rooms" and "Rowing boats free for all guests"; the Reviewer had passed it with no word."""

import json

import pytest

from agent import facts, invented, quality
from agent.pipeline import run_pipeline
from agent.schemas import FactCheck, MasterPlan, Review, SiteFile, SiteFiles
from tests.fakes import FakeLLM, plan, review
from tests.test_first_build import HERO, _build, section

HOUSE = "A website for Lakeside House, a guesthouse with six rooms by a lake. Breakfast on the terrace, rowing boats for guests, dogs welcome."


def page(*parts, lang="en"):
    return (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><title>Site</title></head><body><main>{"".join(parts)}</main></body></html>')


def site(*parts, **kw):
    return [SiteFile(path="index.html", content=page(*parts, **kw))]


# ---- what code itself knows, whatever the models say --------------------------------------------------------------------

FREE = [
    (HOUSE, "Rowing boats free for all guests"), (HOUSE, "Free rowing boats"), (HOUSE, "The boats are free to use."), (HOUSE, "Complimentary breakfast"),
    ("A hair salon. Cuts 38 euro.", "A free fringe trim between visits"), ("A plumber. Leaks and drains.", "No call-out charge"),
    ("A bakery with sourdough bread.", "Coffee is on the house."), ("A gym with two rooms.", "Your first class is free"),
    ("Гостевой дом у озера, шесть комнат, лодки для гостей.", "Лодки бесплатно для всех гостей"), ("Парикмахерская, стрижка 1500 руб.", "Кофе в подарок"),
    ("Հյուրատուն լճի ափին, վեց սենյակ, նավակներ։", "Նավակները՝ անվճար բոլոր հյուրերի համար"), ("مقهى صغير في الحي", "قهوة مجانية لكل ضيف"),
    ("یک مهمان‌خانه کنار دریاچه با شش اتاق", "قایق‌ها برای مهمانان رایگان است"),
]


@pytest.mark.parametrize("given,text", FREE)
def test_nothing_is_free_unless_the_owner_said_so(given, text):
    assert quality.unprovided_claims(site(f"<p>{text}</p>"), given), text


FEATURES = [
    (HOUSE, "Tree-side rooms"), (HOUSE, "Lake-facing rooms"), (HOUSE, "Garden rooms"), (HOUSE, "Two family rooms"), (HOUSE, "Each room has a private bathroom."),
    (HOUSE, "Free of noise, with Wi-Fi in every room"), (HOUSE, "Rooms with a lake view"), (HOUSE, "Parking behind the house"), (HOUSE, "Push off from the dock."), (HOUSE, "A jetty of our own"),
    ("A small restaurant with a summer garden.", "Vegan options every day"), ("A dentist in the centre.", "Wheelchair access from the street"),
    ("A salon. Cuts 38 euro, colour from 70.", "Your choice of colour or highlights"),
    ("Гостевой дом у озера, шесть комнат.", "Номера с видом на озеро"), ("Гостевой дом у озера, шесть комнат.", "Парковка во дворе"),
    ("Հյուրատուն լճի ափին, վեց սենյակ։", "Սենյակներ լճի տեսարանով"), ("بيت ضيافة قرب البحيرة، ست غرف", "غرف مطلة على البحيرة"),
    ("یک مهمان‌خانه کنار دریاچه با شش اتاق", "پارکینگ اختصاصی"),
]


@pytest.mark.parametrize("given,text", FEATURES)
def test_kinds_of_rooms_and_features_the_owner_never_named_are_found(given, text):
    assert quality.unprovided_claims(site(f"<h3>{text}</h3>"), given), text


@pytest.mark.parametrize("given,text", [
    (HOUSE, "Feel free to bring your dog"), (HOUSE, "Six rooms by the lake"), (HOUSE, "Rowing boats for guests"), (HOUSE, "The rooms and the garden"),
    ("A bakery.", "Gluten-free bread"), ("A plumber. Blocked drains.", "Drains cleared so water flows freely again"), ("A salon.", "Keep an afternoon free for yourself"),
    ("A guesthouse with a sea view and free parking.", "Sea view rooms and free parking"), ("Гостевой дом, лодки бесплатно.", "Лодки бесплатно"),
    ("A gym. The first class is free.", "Your first class is free"), ("A hotel with family rooms and Wi-Fi.", "Family rooms with Wi-Fi"),
])
def test_what_is_true_or_no_claim_is_left_alone(given, text):
    assert not quality.unprovided_claims(site(f"<p>{text}</p>"), given), text


def test_words_of_two_elements_are_never_read_as_one_claim():
    """"by the lake" above "Rooms" was read as "lake rooms", and a live build paid for a round over it."""
    assert not quality.unprovided_claims(site("<p>A small guesthouse by the lake</p><h2>Rooms</h2><p>Feel</p><p>free</p><p>Breakfast</p>"), HOUSE)
    assert quality.unprovided_claims(site("<p>Our <strong>lake</strong> rooms</p>"), HOUSE)


# ---- every sentence gets a verdict ---------------------------------------------------------------------------------------

class Judge:
    """Answers with what each invented sentence should say; every other sentence is fine. `skip`: ids it leaves out at first."""

    def __init__(self, wrong, skip=0, error=None):
        self.wrong, self.skip, self.error, self.asked = wrong, skip, error, []

    def chat(self, model, system, messages, schema, on_text=None):
        assert schema is FactCheck
        if self.error:
            raise self.error
        listed = json.loads(messages[-1]["content"].split(invented.LIST, 1)[1])
        self.asked.append([t["text"] for t in listed])
        out = [{"id": t["id"], "kind": "service", "adds": self.wrong[t["text"]][0], "instead": self.wrong[t["text"]][1]} if t["text"] in self.wrong else {"id": t["id"], "kind": "ok"} for t in listed]
        cut, self.skip = self.skip, 0
        return {"texts": out[:len(out) - cut]}


def run(html, wrong, given, name="Lakeside House", **kw):
    judge = Judge(wrong, **kw)
    checker = invented.Checker(judge, "m", given, name)
    out, n = checker.clean([SiteFile(path="index.html", content=html)])
    return out[0].content, n, judge


ROOMS = section(
    "<h2>The rooms</h2><p>Six rooms by the lake.</p><div class=\"grid\">"
    + "".join(f'<div class="card"><h3>{h}</h3><p>{p}</p></div>' for h, p in (
        ("Lake-facing rooms", "Wake to the water."), ("Garden rooms", "Shaded in the afternoons."), ("Tree-side rooms", "Birds in the morning."))) + "</div>")
BOATS = section('<h2>On the water</h2><p>Take a boat out on the lake. Rowing boats are free for all guests.</p><ul><li>Rowing boats free for all guests</li><li>Dogs are welcome</li></ul>')


def test_a_card_with_an_invented_name_goes_whole_and_the_rest_stays():
    wrong = {h: (h, "") for h in ("Lake-facing rooms", "Garden rooms", "Tree-side rooms")}
    html, n, _ = run(page(HERO.format("Six rooms by a lake"), ROOMS, BOATS), wrong, HOUSE)
    text = facts.page_words(html)
    assert n == 3 and "Six rooms by the lake" in text and "Dogs are welcome" in text
    assert not any(w in text for w in ("Lake-facing", "Shaded", "Birds")) and "grid" not in html and "card" not in html


def test_one_sentence_is_said_without_the_invented_part_everywhere():
    wrong = {"Rowing boats are free for all guests.": ("free", "Rowing boats are for guests."), "Rowing boats free for all guests": ("free", "Rowing boats for guests")}
    html, _, _ = run(page(HERO.format("Six rooms by a lake"), BOATS).replace("<title>", '<meta name="description" content="Rowing boats free for all guests"><title>'), wrong, HOUSE)
    assert "free" not in html and "Rowing boats are for guests." in html and "<li>Rowing boats for guests</li>" in html and 'content="Rowing boats for guests"' in html


CASES = {
    "salon en": ("A hair salon, two stylists. Cuts 38 euro.", "en", "Every colour starts with a skin test.", "Two stylists cut hair here."),
    "plumber en": ("A plumber. Leaks, drains and boilers. 020 7946 0123", "en", "We also fit underfloor heating.", "Leaks are found and repaired."),
    "restaurant hy": ("Ռեստորան, խորոված 3500 դրամ, ամառային բակ։", "hy", "Մանկական սենյակ և բար։", "Ամառային բակում սպասում ենք ձեզ։"),
    "photographer ru": ("Фотограф, снимаю свадьбы и семьи.", "ru", "Готовый альбом входит в стоимость.", "Снимаю свадьбы и семьи."),
    "cafe ar": ("مقهى صغير، قهوة وكعك", "ar", "لدينا غرفة اجتماعات للشركات.", "قهوة وكعك كل صباح."),
    "dentist fa": ("دندانپزشکی، معاینه و ترمیم", "fa", "ارتودنسی کودکان هم انجام می‌دهیم.", "معاینه و ترمیم دندان."),
}


@pytest.mark.parametrize("case", CASES)
def test_an_invented_sentence_is_taken_out_in_every_language(case):
    given, lang, wrong, right = CASES[case]
    html, n, _ = run(page(HERO.format("Name"), section(f"<h2>A</h2><p>{right} {wrong}</p><p>{right}</p>"), lang=lang), {wrong: (wrong, "")}, given, "Name")
    assert n == 1 and wrong not in html and html.count(right) == 2


def test_a_sentence_without_a_verdict_is_asked_about_again():
    html, n, judge = run(page(HERO.format("Six rooms"), BOATS), {"Dogs are welcome": ("always", "Dogs welcome")}, HOUSE, skip=2)
    assert len(judge.asked) == 2 and "Dogs are welcome" in judge.asked[1] and "Dogs welcome" in html and n == 1


def test_a_correction_that_invents_again_takes_the_sentence_out():
    wrong = {"Birds in the morning.": ("birds", "Free coffee in the morning."), "Wake to the water.": ("view", "Wake to a sauna."), "Wake to a sauna.": ("sauna", "Wake to a pool.")}
    html, _, _ = run(page(HERO.format("Six rooms"), ROOMS), wrong, HOUSE)
    assert not any(w in html for w in ("Free coffee", "sauna", "pool", "Birds", "Wake"))


def test_the_owners_words_numbers_and_examples_are_never_asked_about_or_lost():
    given = "A salon. Cuts 38 euro. We take our time."
    html = page(HERO.format("Salon"), section("<h2>Prices</h2><p>We take our time.</p><p>Cuts are 38 euro with a head massage.</p><p>Example: Monday to Friday, 9:00 to 17:00</p>"))
    out, _, judge = run(html, {"Cuts are 38 euro with a head massage.": ("massage", "")}, given, "Salon")
    asked = sum(judge.asked, [])
    assert "We take our time." not in asked and not any(t.startswith("Example") for t in asked)
    assert "38" in out and "massage" not in out


def test_a_page_heading_never_disappears():
    out, _, _ = run(page(HERO.format("The spa hotel by the lake"), BOATS), {"The spa hotel by the lake": ("spa", "")}, HOUSE)
    assert "<h1>Lakeside House</h1>" in out


def test_what_the_live_site_says_already_is_not_asked_about():
    judge = Judge({})
    old = page(HERO.format("Six rooms"), BOATS)
    checker = invented.Checker(judge, "m", HOUSE, "Lakeside House", {"index.html": old})
    checker.clean([SiteFile(path="index.html", content=old.replace("</main>", "<section><p>A new line about dogs.</p></section></main>"))])
    assert judge.asked == [["A new line about dogs."]]


def test_words_that_are_the_owners_after_all_stay():
    h1 = "Breakfast on the terrace"
    out, n, _ = run(page(HERO.format(h1), ROOMS), {h1: (h1, ""), "Garden rooms": ("Garden rooms", "")}, HOUSE)
    assert n == 1 and h1 in out and "Garden rooms" not in out  # "rooms" is the owner's word, "garden" is not


MENU = section('<h2>What we bake</h2><ul class="menu">' + "".join(f'<li><span class="menu__name">{n}</span><p class="menu__text">{d}</p></li>' for n, d in (
    ("Focaccia", "With flaky salt."), ("Rye & seed loaf", "Dense and dark."), ("Pain au chocolat", "Buttery layers."))) + "</ul>")


def test_every_dish_is_judged_one_word_ones_too():
    """They used to be passed over, for an "Example menu" line that code added. Nothing made up is published now, marked or not."""
    html, _, judge = run(page(HERO.format("Baked today"), MENU), {"Focaccia": ("Focaccia", ""), "With flaky salt.": ("salt", "")}, "A bakery. Rye loaves and pain au chocolat.", "Crumb")
    asked = sum(judge.asked, [])
    assert "Focaccia" in asked and "Dense and dark." in asked and "Focaccia" not in html and "Pain au chocolat" in html


def test_an_error_leaves_the_page_to_the_other_checks():
    html = page(HERO.format("Six rooms"), BOATS)
    out, n, _ = run(html, {}, HOUSE, error=RuntimeError("down"))
    assert out == html and n == 0


def test_a_correction_that_only_repeats_the_items_name_is_no_sentence():
    html = page(HERO.format("Salon"), section('<ul class="menu"><li><h3>Cut</h3><p>A cut that lasts eight weeks.</p></li></ul>'))
    out, _, _ = run(html, {"A cut that lasts eight weeks.": ("lasts eight weeks", "A cut.")}, "A salon. Cuts 38 euro.", "Salon")
    assert "<h3>Cut</h3>" in out and "<p>" not in out.split("<ul")[1]


def test_a_new_site_is_read_twice_and_either_reading_counts():
    """The model missed "from the dock" in one reading and found "from the jetty" in another."""
    judge = Judge({"Dogs are welcome": ("always", "Dogs welcome")})
    first, real = [], judge.chat
    judge.chat = lambda *a, **k: (first.append(1), {"texts": [{"id": i, "kind": "ok"} for i in range(1, 60)]})[1] if not first else real(*a, **k)
    out, n = invented.Checker(judge, "m", HOUSE, "Lakeside House", readings=2).clean([SiteFile(path="index.html", content=page(HERO.format("Six rooms"), BOATS))])
    assert n == 1 and "Dogs welcome" in out[0].content


def test_when_the_large_model_cannot_answer_the_small_one_does():
    wrong = {"Dogs are welcome": ("always", "Dogs welcome")}
    small = Judge(wrong)
    checker = invented.Checker(Judge({}, error=RuntimeError("throttled")), "large", HOUSE, "Lakeside House", backup=(small, "small"))
    out, n = checker.clean([SiteFile(path="index.html", content=page(HERO.format("Six rooms"), BOATS))])
    assert n == 1 and "Dogs welcome" in out[0].content and small.asked


# ---- the whole build -----------------------------------------------------------------------------------------------------

def test_a_build_the_reviewer_waves_through_still_loses_what_is_invented():
    """The live case: the Reviewer answers "pass" and lists nothing."""
    text = facts.page_words(_build(HOUSE, HERO.format("Six rooms by a lake") + ROOMS + BOATS, planned=plan(site_name="Lakeside House")))
    assert "free" not in text.casefold() and not any(w in text for w in ("Lake-facing", "Tree-side", "Garden rooms")), text
    assert "Six rooms" in text and "Dogs are welcome" in text and "boat" in text


# ---- a photographer is asked for their own photos first ------------------------------------------------------------------

from agent.pipeline import Models, OWN_PHOTOS  # noqa: E402
from tests.fakes import FakeAgenTack, site as built_site  # noqa: E402
from tests.test_stock import pexels  # noqa: E402


@pytest.mark.parametrize("request_,language,starts", [
    ("A site for me, a photographer. I photograph weddings. Write to nora@example.com.", "en", "First, please send your own photos"),
    ("Сайт для фотографа: свадьбы и семьи. Почта nora@example.com", "ru", "Прежде всего пришлите свои фотографии"),
    ("Կայք լուսանկարչի համար՝ հարսանիքներ։ nora@example.com", "hy", "Նախ ուղարկեք ձեր սեփական լուսանկարները"),
    ("A site for me, a developer. I make apps. Write to nora@example.com.", "en", None)])
def test_a_photographer_is_first_asked_for_their_own_photos(request_, language, starts):
    llm = FakeLLM([(MasterPlan, plan(style="portfolio", language=language, request_language=language, photo_queries=["wedding couple"])),
                   (SiteFiles, built_site()), (Review, review())])
    events = list(run_pipeline(request_, llm=llm, agentack=FakeAgenTack().client(), models=Models("p", "b", "r"), stock=pexels()))
    told = next(e.data for e in events if e.type == "summary")
    assert len(told["text"]) <= 400
    if starts:
        assert told["text"].startswith(starts) and told["suggestions"][0]["label"] == OWN_PHOTOS["label"]
    else:
        assert "First, please" not in told["text"]
