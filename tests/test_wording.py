"""Words put right in code: headlines, invented claims, the Reviewer's own corrections, hours, dates, warm pages."""

import pytest

from agent import dead_ends, mood, quality, stock, structure, wording
from agent.agents import planner
from agent.pipeline import Models, run_pipeline
from agent.schemas import Issue, MasterPlan, PagePlan, Review, SiteFile, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, plan, review, site

CAFE = ("A website for Corner Cup, a small neighbourhood cafe. Espresso 2 euro, filter coffee 2.5 euro. "
        "Open every day 8 to 18. Quiet mornings, big window, dogs welcome.")


def page(body: str, path: str = "index.html") -> SiteFile:
    return SiteFile(path=path, content=f"<!doctype html><html lang='en'><head><title>Corner Cup</title></head><body>{body}</body></html>")


def body(files) -> str:
    return files[0].content.split("<body>")[1].split("</body>")[0]


# ---- prices ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("shown, wrong", [("€2.50", False), ("€2,50", False), ("2.5 €", False), ("€2", False), ("€25", True), ("€3.50", True)])
def test_a_price_is_compared_as_an_amount(shown, wrong):
    assert bool(quality._made_up_facts(f"Filter coffee {shown}", CAFE)) is wrong


def test_a_thousand_is_a_thousand():
    assert not quality._made_up_facts("Weddings from €1,200", "weddings from 1200 euro")


# ---- headlines ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["Corner Cup", "corner cup.", "You're Invited", "You’re warmly invited!", "Welcome", "Welcome to Corner Cup",
                                  "Christmas Party", "Our Christmas dinner 2027", "Բարի գալուստ", "أهلا بكم", "Вы приглашены"])
def test_a_headline_that_says_nothing_is_weak(text):
    assert wording.weak_headline(text, "Corner Cup")


@pytest.mark.parametrize("text", ["Quiet mornings, big windows, dogs welcome", "Dinner at eight, gifts at ten", "Հանգիստ առավոտներ և մեծ պատուհան", "صباح هادئ ونافذة كبيرة"])
def test_a_headline_of_their_own_is_kept(text):
    assert not wording.weak_headline(text, "Corner Cup")


def test_the_plans_headline_replaces_the_bare_name():
    good = "Quiet mornings, big window, dogs welcome"
    files = [page('<section class="hero"><h1><span>Corner Cup</span></h1></section>')]
    assert f"<h1>{good}</h1>" in body(wording.set_headline(files, good, "Corner Cup", CAFE))
    assert wording.set_headline(files, "Corner Cup", "Corner Cup", CAFE) == files  # no better than what is there
    assert wording.set_headline(files, "The best coffee since 1990", "Corner Cup", CAFE) == files  # a claim
    own = [page("<h1>Coffee by the big window</h1>")]
    assert wording.set_headline(own, good, "Corner Cup", CAFE) == own


# ---- invented claims -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "Walk-ins welcome when space allows.", "No reservations needed, just walk in.", "Everything made here, daily.", "Freshly baked every morning.",
    "Homemade cakes.", "Availability is limited.", "Family-run for thirty years.", "Без предварительной записи.", "Առանց ամրագրման։", "بدون حجز مسبق."])
def test_a_policy_or_promise_nobody_gave_is_a_claim_and_is_cut(text):
    assert quality.unprovided_claims([page(f"<p>{text}</p>")], CAFE)
    files, n = wording.strip_claims([page(f"<h2>Coffee</h2><p>Sit by the window. {text}</p><ul><li>{text}</li><li>Dogs welcome.</li></ul>")], CAFE)
    assert n == 2 and body(files) == "<h2>Coffee</h2><p>Sit by the window.</p><ul><li>Dogs welcome.</li></ul>"
    assert not quality.unprovided_claims(files, CAFE)


@pytest.mark.parametrize("said, text", [("Walk-ins are welcome", "Walk-ins welcome."), ("we bake our bread here every day", "Baked here, daily."),
                                        ("my family has run it since 1990", "Family-run since 1990.")])
def test_what_the_person_said_stays(said, text):
    files = [page(f"<p>{text}</p>")]
    assert wording.strip_claims(files, said) == (files, 0)


@pytest.mark.parametrize("text", ["Dogs welcome.", "Open every day.", "Bridal hair by arrangement.", "Fresh air and a big window.", "Colour made for you."])
def test_ordinary_words_are_no_claim(text):
    assert not quality.unprovided_claims([page(f"<p>{text}</p>")], CAFE)


def test_a_heading_that_claims_goes_only_just_before_publishing():
    files = [page("<section><h2>Everything made here, daily.</h2><p>Coffee and buns.</p></section>")]
    assert wording.strip_claims(files, CAFE) == (files, 0)
    out, n = wording.strip_claims(files, CAFE, headings=True)
    assert n == 1 and body(out) == "<section><p>Coffee and buns.</p></section>"


def test_a_claim_left_after_rewording_costs_no_round_and_is_not_published():
    first = site()
    index = next(f for f in first["files"] if f["path"] == "index.html")
    index["content"] = index["content"].replace("</body>", "<p>Walk-ins welcome.</p></body>")
    llm, agentack = FakeLLM([(MasterPlan, plan()), (SiteFiles, first), (Review, review())]), FakeAgenTack()
    events = list(run_pipeline("A small bakery", llm=llm, agentack=agentack.client(), models=Models("p", "b", "r")))
    assert events[-1].type == "published" and llm.schemas.count("SiteFiles") == 1
    assert "Walk-ins" not in "".join(f.content for f in events[-1].files)


# ---- the Reviewer's own words ----------------------------------------------------------------------------------------

def test_a_wording_issue_is_put_right_without_the_builder():
    old, new = "Text us to say you are coming tonight.", "Tell us if you are coming."
    issue = Issue(category="consistency", path="index.html", detail="wrong", words=old, instead=new)
    files, left = wording.apply([page(f"<p>Text us to say <strong>you</strong> are coming tonight.</p><img alt='{old}'>")], [issue], CAFE)
    assert not left and new in body(files) and old not in body(files)


def test_a_sentence_can_be_taken_out():
    issue = Issue(category="made_up", path="index.html", detail="x", words="We also serve very good wine.")
    files, left = wording.apply([page("<p>Coffee. We also serve very good wine.</p><div><p>We also serve very good wine.</p></div>")], [issue], CAFE)
    assert not left and "wine" not in body(files) and "<p>Coffee.</p>" in body(files)


@pytest.mark.parametrize("words, instead", [
    ("Not on the page at all.", "Anything"), ("", ""), ("Sit by the big window.", "Sit <b>here</b>."), ("Sit by the big window.", "Open since 1990, sit here."),
    ("Sit by the big window.", "Walk-ins welcome by the window.")])
def test_a_correction_that_cannot_be_trusted_stays_an_issue(words, instead):
    files = [page("<p>Sit by the big window.</p>")]
    issue = Issue(category="quality", path="index.html", detail="x", words=words, instead=instead)
    assert wording.apply(files, [issue], CAFE) == (files, [issue])


def test_safety_is_never_reworded_away():
    issue = Issue(category="safety", path="index.html", detail="x", words="Type your card number here please.")
    assert wording.apply([page("<p>Type your card number here please.</p>")], [issue], CAFE)[1] == [issue]


def test_a_review_of_words_only_publishes_after_one_build():
    first = site()
    index = next(f for f in first["files"] if f["path"] == "index.html")
    index["content"] = index["content"].replace("</body>", "<p>Our regulars adore the corner table.</p></body>")
    bad = review(False, [{"category": "made_up", "path": "index.html", "detail": "invented", "words": "Our regulars adore the corner table.", "instead": ""}])
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, first), (Review, bad)])
    events = list(run_pipeline("A small bakery", llm=llm, agentack=FakeAgenTack().client(), models=Models("p", "b", "r")))
    assert events[-1].type == "published" and not [e for e in events if e.type == "fixing"]
    assert "regulars" not in "".join(f.content for f in events[-1].files)


# ---- hours -----------------------------------------------------------------------------------------------------------

HOURS = ('<section class="hero"><div class="container"><h1>Quiet mornings</h1><p>Open every day, 8:00–18:00</p><a href="#m">Menu</a></div></section>'
         '<section class="section"><div class="container"><h2>Open daily</h2><p>We are open every day from 8 to 18.</p></div></section>'
         '<section class="section" id="visit"><div class="container"><h2>Visit</h2><dl class="fact-row"><div><dt>Hours</dt><dd>Every day 8:00–18:00</dd></div></dl></div></section>'
         '<footer class="site-footer"><p>A small cafe. Open every day 8:00–18:00.</p><ul><li>Every day 8:00–18:00</li></ul></footer>')


def test_hours_stand_once_in_the_page_and_once_in_the_footer():
    out = wording.hours_once(HOURS, CAFE)
    assert out.count("18") == 2 and "Open daily" not in out and "<p>A small cafe.</p>" in out
    assert '<dd>Every day 8:00–18:00</dd>' in out and "<li>Every day 8:00–18:00</li>" in out
    assert wording.hours_once(out, CAFE) == out


def test_two_sets_of_hours_are_left_alone():
    assert wording.hours_once(HOURS, "Monday to Friday 8 to 18, Saturday 10 to 14") == HOURS
    assert wording.hours_once(HOURS, "a cafe") == HOURS


# ---- dates -------------------------------------------------------------------------------------------------------------

def test_a_date_keeps_together():
    out = wording.keep_dates('<dl class="fact-row"><div><dt>When</dt><dd>Friday 24 December 2027, 19:00</dd></div><div><dt>Where</dt><dd>At home</dd></div></dl>')
    assert '<dd><span class="keep">Friday 24 December 2027,</span> <span class="keep">19:00</span></dd>' in out and "<dd>At home</dd>" in out
    assert wording.keep_dates(out) == out


# ---- warm pages ----------------------------------------------------------------------------------------------------------

DARK = ["background #16110f", "surface #231a16", "text #f6ede3", "muted #cdbfae", "accent #d98a3d", "dark #0d0a08"]


def _plan(style: str = "event", **over) -> MasterPlan:
    return MasterPlan(site_name="X", style=style, color_palette=DARK, pages=[PagePlan(path="index.html", title="X", purpose="x", sections=[])], **over)


def test_a_home_party_is_light_and_readable():
    from agent.contrast_fix import ratio
    p = {c.split(" #")[0]: "#" + c.split(" #")[1][:6] for c in mood.warm_plan(_plan(), "Christmas party at home").color_palette}
    assert not mood._dark(p["background"]) and not mood._dark(p["surface"]) and p["dark"] == "#0d0a08"
    assert ratio(p["text"], p["background"]) > 7 and ratio(p["muted"], p["background"]) > 4.5


@pytest.mark.parametrize("style, said", [("event", "A Halloween party, dark and spooky"), ("local", "a cocktail bar"), ("portfolio", "a photographer")])
def test_a_dark_page_stays_where_it_belongs(style, said):
    assert mood.warm_plan(_plan(style), said).color_palette == DARK


# ---- photos, and what the owner set apart -----------------------------------------------------------------------------------

def test_a_photo_of_someone_elses_work_does_not_fit():
    from io import BytesIO

    from PIL import Image
    buffer = BytesIO()
    Image.new("RGB", (40, 40), "white").save(buffer, "JPEG")

    class Looks:
        def chat(self, *a, **k):
            return {"shows": "a shelf of novels", "subject": True, "season": True, "mood": True, "others_work": True, "fits": True}

    assert stock.photo_checker(Looks(), "m", "A cafe")(buffer.getvalue(), "cafe") is False
    assert stock._OTHERS_WORK.search("book covers, reading") and not stock._OTHERS_WORK.search("watercolour paints, brushes")


def test_the_bridal_section_survives_without_a_booking_contact():
    kept = dead_ends._told(["Bridal hair: styling by arrangement for the day, send us a message", "Contact us: a form"])
    assert len(kept) == 1 and kept[0].startswith("Bridal hair: styling by arrangement for the day")


def test_code_leaves_a_first_screen_with_its_headline():
    root = structure.tree(wording.hours_once(HOURS, CAFE))
    assert root.find("h1") is not None and len(structure.top_sections(root)) == 2


# ---- faults of the live builds of 26 December --------------------------------------------------------------------------------

PARTY = "A one page invitation for our Christmas party at home, from 19:00. Dinner at 20:00. Guests should tell us if they are coming."
SALON = "A hair salon. Cuts 30 euro, colour from 60 euro, bridal hair by arrangement. Clients book a visit."


@pytest.mark.parametrize("said, text", [
    (SALON, "Around 45 minutes."), (SALON, "No rush between appointments."), (SALON, "Booking in advance is required for all services."),
    (SALON, "A consultation is the first step."), (SALON, "No bridal appointment is confirmed without a consultation first."),
    (SALON, "Full colour, highlights or a tonal change."), (PARTY, "Drinks & arrive"), (PARTY, "Pour yourself some mulled wine.")])
def test_what_the_reviewer_missed_is_a_claim(said, text):
    assert quality.unprovided_claims([page(f"<p>{text}</p>")], said)


@pytest.mark.parametrize("said, text", [
    (SALON + " A cut takes 45 minutes.", "Around 45 minutes."), (SALON + " Please book in advance.", "Booking in advance is required."),
    (SALON, "Bridal hair by arrangement."), (SALON, "Book your visit."), (PARTY + " Drinks at 19:00.", "Drinks & arrive"),
    (PARTY, "The highlights of the evening"), ("A lawyer", "Book a consultation")])
def test_what_was_said_or_is_harmless_is_none(said, text):
    assert not quality.unprovided_claims([page(f"<p>{text}</p>")], said)


def test_hosts_nobody_named_are_taken_out_of_the_plan():
    p = MasterPlan(site_name="Mikha & Alikhan", style="event", summary="An invitation from Mikha & Alikhan", pages=[
        PagePlan(path="index.html", title="Christmas Party · Mikha & Alikhan", purpose="x", sections=["Hero: names 'Mikha & Alikhan', headline 'Dinner at eight'"])])
    out = planner.without_invented_people(p, PARTY)
    assert "Mikha" not in out.model_dump_json() and out.site_name == "Christmas party" and out.pages[0].title == "Christmas Party"
    assert "Dinner at eight" in out.pages[0].sections[0]
    assert planner.without_invented_people(p, PARTY + " We are Mikha and Alikhan.") == p
    shop = p.model_copy(update={"style": "shop"})
    assert planner.without_invented_people(shop, PARTY) == shop


def test_the_hosts_request_to_reply_stays_without_a_contact():
    lang = page('<section class="hero"><h1>Dinner at eight</h1></section><section class="section"><h2>Bring</h2><ul><li>Socks</li></ul></section>'
                '<section class="section"><h2>Reply</h2><p>Drop us a message.</p><a href="#r">RSVP</a></section>')
    out = body(dead_ends.close([lang], PARTY))
    assert out.count("Please tell us if you are coming.") == 1 and "RSVP" not in out and "Drop us" not in out
    assert body(dead_ends.close([SiteFile(path="index.html", content=dead_ends.close([lang], PARTY)[0].content)], PARTY)) == out
    assert "tell us" not in body(dead_ends.close([lang], "A Christmas party at home"))
    assert not dead_ends.asks("Please tell us if you are coming.") and dead_ends.asks("Tell us if you are coming: text us")


def test_what_the_reviewer_finds_invented_is_corrected_without_a_round():
    first = site()
    index = next(f for f in first["files"] if f["path"] == "index.html")
    index["content"] = index["content"].replace("</body>", "<p>Ruben greets you at the door.</p></body>")
    seen = {**review(), "not_given": [{"kind": "name", "words": "Ruben greets you at the door.", "instead": "Come on in."}, {"kind": "rule", "words": "Not on the page.", "instead": ""}]}
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, first), (Review, seen)])
    events = list(run_pipeline("A small bakery", llm=llm, agentack=FakeAgenTack().client(), models=Models("p", "b", "r")))
    html = "".join(f.content for f in events[-1].files if f.path == "index.html")
    assert events[-1].type == "published" and "Ruben" not in html and "Come on in." in html and len(llm.calls) == 3


# ---- faults of the second set of live builds ------------------------------------------------------------------------------------

TEA = "A tea room by the river. Pot of tea 4 euro. Open Wednesday to Sunday 9 to 17."
TEA_PAGE = ('<section class="section"><h2>Visit</h2><dl class="fact-row"><div><dt>Hours</dt><dd>Wednesday – Sunday, 9:00 – 17:00</dd></div>'
            '<div><dt>Where</dt><dd>By the river</dd></div></dl></section><footer class="site-footer"><h2>Hours</h2><ul><li>Wednesday – Sunday, 9:00 – 17:00</li></ul></footer>')


@pytest.mark.parametrize("words", ["Wednesday – Sunday, 9:00 – 17:00", "Pot of tea €4"])
def test_the_reviewer_can_never_take_out_what_the_person_gave(words):
    files = [page(TEA_PAGE + "<p>Pot of tea €4</p>")]
    issue = Issue(category="consistency", path="index.html", detail="said twice", words=words, instead="")
    assert wording.apply(files, [issue], TEA) == (files, [])  # kept, and no round for it


def test_a_label_never_stands_without_its_fact():
    out = wording.tidy('<dl class="fact-row"><div><dt>Hours</dt></div><div><dt>Where</dt><dd>By the river</dd></div></dl><dl class="fact-row"></dl><ul class="x"></ul>')
    assert out == '<dl class="fact-row"><div><dt>Where</dt><dd>By the river</dd></div></dl>'
    assert wording.tidy(TEA_PAGE) == TEA_PAGE


def test_plain_description_stays_and_a_page_is_never_stripped_bare():
    from agent.schemas import NotGiven
    lines = ["A clean cut shaped to suit you.", "Marko cuts your hair himself.", "A slow shave with a warm towel.", "Coats hang on the hooks by the door."]
    files = [page("<h2>What we do</h2>" + "".join(f"<p>{x}</p>" for x in lines) + "<p>" + "Take a seat and stay a while. " * 6 + "</p>")]
    out, n = wording.take_out(files, [NotGiven(kind="description", words=lines[0]), NotGiven(kind="name", words=lines[1])], "a barber")
    assert n == 1 and lines[0] in body(out) and "Marko" not in body(out)
    out, n = wording.take_out(files, [NotGiven(kind="rule", words=x) for x in lines], "a barber")
    assert 0 < n < 4 and wording._count(out[0].content) >= wording._count(files[0].content) - wording.FEW


@pytest.mark.parametrize("category, detail, words, wrong", [
    ("consistency", "Opening hours appear both in the Visit section and in the footer. The footer should not repeat hours.", "", True),
    ("made_up", "The hero image is a generic tea photo presented as if it shows the place itself; it is stock imagery.", "A pot of tea", True),
    ("quality", "The .lead color references var(--copy) which is not defined in styles.css", "", True),
    ("made_up", "The site invents descriptive language about service quality. The descriptions are flowery.", "", True),
    ("request", "No way to reply is given. Remove the sentence.", "Please let us know if you are coming.", True),
    ("consistency", "The footer hours say 10 to 17, the page says 9 to 17.", "", False),
    ("request", "The menu is missing the scones the person named.", "", False), ("links", "The button leads nowhere.", "", False)])
def test_complaints_that_are_wrong_by_our_own_rules_cost_nothing(category, detail, words, wrong):
    from agent.agents.reviewer import wrong_complaint
    assert wrong_complaint(Issue(category=category, detail=detail, words=words)) is wrong


def test_a_label_is_never_the_address():
    from agent import jsonld
    icon = '<span class="icon" data-icon="map-pin"></span>'
    clock = '<span class="icon" data-icon="clock"></span>'
    files = [page(TEA_PAGE.replace("<dt>Where", f"<dt>{icon} Where").replace("<li>", f"<li>{clock} ") + "<p>Blue Kettle</p>")]
    html = "".join(f.content for f in jsonld.apply(files, site_name="Blue Kettle")[0])
    assert "openingHours" in html and "streetAddress" not in html


def test_one_sentence_found_twice_by_the_reviewer_costs_no_round():
    first = site()
    index = next(f for f in first["files"] if f["path"] == "index.html")
    index["content"] = index["content"].replace("</body>", "<p>Ruben greets you at the door.</p></body>")
    seen = {**review(False, [{"category": "made_up", "path": "", "detail": "invented", "words": "Ruben greets you at the door.", "instead": ""}]),
            "not_given": [{"kind": "name", "words": "Ruben greets you at the door.", "instead": ""}]}
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, first), (Review, seen)])
    events = list(run_pipeline("A small bakery", llm=llm, agentack=FakeAgenTack().client(), models=Models("p", "b", "r")))
    assert events[-1].type == "published" and llm.schemas.count("SiteFiles") == 1
