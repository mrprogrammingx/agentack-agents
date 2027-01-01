"""The last safety checks: the owner's facts stay (agent/facts.py), no hole is left (agent/bare.py), and the first photo
is bright enough to see (agent/images.too_dark). Free: no model."""

import base64
import io

import pytest
from PIL import Image

from agent import autofix, bare, details, facts, mend, wording
from agent.images import too_dark
from agent.pipeline import Models, run_pipeline
from agent.schemas import Issue, MasterPlan, NotGiven, OwnerFact, Review, SiteFile, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, plan, review, site

TEA = ("A website for Blue Kettle, a tea room. Pot of tea 4 euro, iced tea 3.5 euro and scones 4.5 euro. Open Wednesday to Sunday 9 to 17. "
       "Garden tables in summer. Write to hello@kettle.example or call +374 10 123456.")


class P:
    def __init__(self, *found):
        self.owner_facts = list(found)


def page(body, path="index.html"):
    return SiteFile(path=path, content=f"<html><head><title>x</title></head><body><main>{body}</main></body></html>")


def section(inner, more=""):
    return f'<section class="section"{more}><div class="container">{inner}</div></section>'


MENU = section('<h2>Menu</h2><ul class="menu"><li><div class="menu__line"><span class="menu__name">Pot of tea</span>'
               '<span class="menu__price">€4.00</span></div></li></ul>')


# ---- 1. what the owner gave is on the site ------------------------------------------------------------------------

def test_prices_hours_and_contacts_are_found_in_the_owners_words():
    found = {(f.kind, f.label, f.value) for f in facts.collect(P(), TEA)}
    assert {("price", "Pot of tea", "4 euro"), ("price", "Iced tea", "3.5 euro"), ("price", "Scones", "4.5 euro"),
            ("hours", "Wednesday to Sunday", "9 to 17"), ("contact", "Email", "hello@kettle.example")} <= found
    assert any(k == "contact" and "123456" in v.replace(" ", "") for k, _, v in found)


def test_a_fact_the_owner_never_said_is_not_one_of_theirs():
    made_up = OwnerFact(kind="price", said="Cake 9 euro", label="Cake", value="9 euro")
    look = OwnerFact(kind="feature", said="Garden tables in summer", label="Warm colours on every page")
    kept = facts.collect(P(made_up, look), TEA)
    assert not any(f.label in ("Cake", look.label) for f in kept)


def test_every_missing_fact_is_put_back_where_it_belongs():
    own = facts.collect(P(OwnerFact(kind="feature", said="Garden tables in summer", label="Garden tables in summer")), TEA)
    files, gone = facts.restore([page(MENU)], own)
    assert len(gone) >= 6 and not facts.missing(own, files)
    html = files[0].content
    assert html.index("Scones") < html.index("</ul>") and '<a href="mailto:hello@kettle.example">' in html
    assert facts.restore(files, own) == (files, [])  # and only once


def test_the_same_fact_in_other_words_or_signs_is_not_missing():
    own = facts.collect(P(), TEA)
    shown = page(MENU + section("<p>Iced tea €3.50</p><p>Scones €4.50</p><dl><dt>Wednesday – Sunday</dt><dd>9:00 – 17:00</dd></dl>"
                                '<a href="mailto:hello@kettle.example">Write</a><a href="tel:+37410123456">Call</a>'))
    assert facts.missing(own, [shown]) == []


def test_the_right_price_beside_the_wrong_thing_does_not_count():
    own = [OwnerFact(kind="price", said="Scones 4.5 euro", label="Scones", value="4.5 euro")]
    assert facts.missing(own, [page("<p>Scones €5</p>")])


def test_hours_only_in_the_footer_count_as_missing():
    own = [f for f in facts.collect(P(), TEA) if f.kind == "hours"]
    foot = page('<p>Tea</p>').model_copy(update={"content": '<main><p>Tea</p></main><footer class="site-footer">Wednesday to Sunday 9 to 17</footer>'})
    assert facts.missing(own, [foot])


@pytest.mark.parametrize("said,label,value,html", [
    ("Բաց ենք ամեն օր 9-18", "Ամեն օր", "9-18", "<dl><dt>Ամեն օր</dt><dd>9:00–18:00</dd></dl>"),
    ("مفتوح كل يوم 9-18", "كل يوم", "9-18", "<dl><dt>كل يوم</dt><dd>9:00–18:00</dd></dl>")])
def test_hours_in_armenian_and_arabic(said, label, value, html):
    own = facts.collect(P(OwnerFact(kind="hours", said=said, label=label, value=value)), said)
    assert own and facts.missing(own, [page(html)]) == [] and facts.missing(own, [page("<p>x</p>")]) == own
    assert facts.missing(own, facts.restore([page("<p>x</p>")], own)[0]) == []


def test_a_correction_never_takes_a_fact_away_and_costs_no_round():
    own = facts.collect(P(), TEA)
    files = [page(MENU + section("<dl><dt>Wednesday to Sunday</dt><dd>9 to 17</dd></dl>"))]
    out, left = wording.apply(files, [Issue(category="request", path="index.html", detail="twice", words="Wednesday to Sunday", instead="Most days")], TEA, own)
    assert out == files and left == []


def _build(script, request):
    llm, shop = FakeLLM(script), FakeAgenTack()
    return list(run_pipeline(request, llm=llm, agentack=shop.client(), models=Models("p", "b", "r"))), shop


def test_a_build_that_forgot_the_hours_is_published_with_them():
    request = "A website for a bakery. Rye bread 3 euro. Open Monday to Friday 9 to 18."
    events, _ = _build([(MasterPlan, plan()), (SiteFiles, site()), (Review, review())], request)
    out = next(e for e in events if e.type == "published")
    text = facts.page_words(next(f.content for f in out.files if f.path == "index.html"))
    assert "Rye bread" in text and "3 euro" in text and "Monday to Friday" in text and "9 to 18" in text


def test_a_fact_that_cannot_be_put_back_is_named_with_a_button_and_the_site_is_published(monkeypatch):
    monkeypatch.setattr(facts, "restore", lambda files, *a: (files, []))
    request = "A website for a bakery. Open Monday to Friday 9 to 18."
    events, _ = _build([(MasterPlan, plan()), (SiteFiles, site()), (Review, review())], request)
    assert events[-1].type == "published"
    told = next(e.data for e in events if e.type == "summary")
    assert "Not on the site yet: Open Monday to Friday 9 to 18." in told["text"]
    assert told["suggestions"][0] == {"label": "Add what's missing", "message": "Please add this to the site: Open Monday to Friday 9 to 18"}


# ---- 2 and 4. no holes, no empty labels -----------------------------------------------------------------------------

WORDS = section("<h2>Hours</h2><p>Open Monday to Friday, nine to six.</p>")


def test_a_photo_left_alone_joins_the_words_beside_it():
    out = bare.settle(page(WORDS + section('<h2>Inside</h2><img src="images/stock-a.webp" alt="">')).content)
    assert bare.count(out) == 0 and 'class="split"' in out and out.count("<img") == 1 and "Inside" not in out


def test_the_persons_own_picture_is_never_dropped():
    own = page(section("<h2>Us</h2>") + section('<img src="images/me.webp" alt="">')).content
    assert "me.webp" in bare.settle(own)
    named = page(WORDS + section('<h2>Our shop</h2><img src="images/me.webp" alt="">')).content
    assert bare.settle(named) == named


def test_a_title_left_alone_goes_with_its_menu_link():
    html = '<nav><ul><li><a href="#more">More</a></li><li><a href="#b">B</a></li></ul></nav>' + WORDS + section("<h2>More</h2>", ' id="more"') + WORDS
    out = bare.settle(html)
    assert "More" not in out and "#b" in out and out.count("<section") == 2


def test_an_empty_column_goes():
    html = page(WORDS + section('<div class="split"><div><h2>Us</h2><p>We cut hair and trim beards.</p></div><div></div></div>')).content
    out = bare.settle(html)
    assert "split" not in out and "We cut hair" in out


@pytest.mark.parametrize("html", [
    '<footer class="site-footer"><div><h3>Hours</h3></div><div><h3>Pages</h3><a href="/">Home</a></div></footer>',
    '<footer class="site-footer"><div><h3>Hours</h3><ul></ul></div><div><h3>Pages</h3><a href="/">Home</a></div></footer>',
    '<div><p><strong>Hours:</strong></p></div><p>Pages</p>', "<dl><div><dt>Hours</dt></div><div><dt>Pages</dt><dd>1</dd></div></dl>",
    "<dl><div><dt>Hours</dt><dd></dd></div><div><dt>Pages</dt><dd>1</dd></div></dl>"])
def test_a_label_with_nothing_under_it_goes(html):
    out = bare.labels(html)
    assert "Hours" not in out and "Pages" in out


def test_full_sections_stay_as_they_are():
    full = page('<section class="hero"><h1>Hi</h1></section>' + MENU + WORDS + section('<p class="big-words">Dogs welcome</p>')
                + section('<h2>Photos</h2><div class="gallery"><img src="a"><img src="b"><img src="c"></div>')
                + section('<h2>Call</h2><a class="button" href="tel:1">Call</a>') + section("<p>Hours: 9 to 18</p>")).content
    assert bare.settle(full) == full


# ---- 3. a page is not cut bare ---------------------------------------------------------------------------------------

def test_a_correction_that_leaves_a_hole_is_undone_unless_it_was_invented():
    text = "A bright room with two chairs."
    files = [page(WORDS + section(f'<h2>Inside</h2><p>{text}</p>'))]
    keep, left = wording.apply(files, [Issue(category="request", path="index.html", detail="x", words=text, instead="")], TEA)
    assert keep == files and left == []
    lie = "Family owned since 1987."
    files = [page(WORDS + section(f'<h2>Inside</h2><p>{lie}</p>'))]
    cut, _ = wording.apply(files, [Issue(category="made_up", path="index.html", detail="x", words=lie, instead="")], TEA)
    assert "1987" not in cut[0].content


def test_what_the_reviewer_calls_invented_does_not_leave_a_hole():
    text = "A bright room with two chairs."
    files = [page(WORDS + section(f'<h2>Inside</h2><p>{text}</p>'))]
    assert wording.take_out(files, [NotGiven(kind="service", words=text, instead="")], TEA) == (files, 0)


# ---- 5. the first photo ------------------------------------------------------------------------------------------------

def photo(grey, path):
    b = io.BytesIO()
    Image.new("RGB", (120, 80), (grey,) * 3).save(b, "WEBP")
    return SiteFile(path=path, content=base64.b64encode(b.getvalue()).decode(), encoding="base64")


HERO = ('<section class="hero hero--photo"><img class="hero__bg" src="images/stock-a.webp" alt="" width="1" height="1">'
        '<div class="container"><h1>Soup at six</h1><p class="lead">Come in.</p></div></section>')


def test_dark_and_bright():
    assert too_dark(base64.b64decode(photo(30, "x").content)) and not too_dark(base64.b64decode(photo(140, "x").content))


def test_a_dark_first_photo_changes_places_with_a_bright_one():
    files = [page(HERO + '<img src="images/stock-b.webp" alt="b">'), photo(30, "images/stock-a.webp"), photo(150, "images/stock-b.webp")]
    out, changed = autofix.light_hero(files)
    html = out[0].content
    assert changed and html.index("stock-b") < html.index("<h1>") < html.index("stock-a")


def test_with_no_bright_photo_the_words_leave_the_dark_one():
    out, changed = autofix.light_hero([page(HERO), photo(30, "images/stock-a.webp")])
    html = out[0].content
    assert changed and "hero--wide" in html and "hero--photo" not in html and html.index("</h1>") < html.index("<img")
    bright = [page(HERO), photo(150, "images/stock-a.webp")]
    assert autofix.light_hero(bright) == (bright, False)


def test_a_note_where_a_photo_should_be_goes_in_code():
    note = '<p>Board games.</p><div class="box"><span>Photo coming soon</span></div>'
    assert "coming soon" not in bare.notes(note) and "Board games" in bare.notes(note)
    asked = "<p>Send your photo here.</p><p>See the photo</p><p>Here we are</p>"
    assert bare.notes(asked) == asked


def test_words_the_planner_added_to_a_fact_are_not_the_owners():
    f = OwnerFact(kind="feature", said="Garden tables in summer", label="Garden tables", value="In summer, free to use")
    kept = facts.collect(P(f), TEA)[0]
    assert (kept.label, kept.value) == ("Garden tables in summer", "")


def test_how_customers_book_is_told_even_with_no_contact_to_link():
    request = "A website for a barber shop. Haircut 25 euro. Open Monday to Friday 9 to 18. Customers book a time."
    events, _ = _build([(MasterPlan, plan(must_include=["Customers book a time"], needed_details=["contact"])), (SiteFiles, site()), (Review, review())], request)
    out = next(e for e in events if e.type == "published")
    text = facts.page_words(next(f.content for f in out.files if f.path == "index.html"))
    assert "By appointment" in text and "Customers book" not in text


# ---- said to the visitor ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("said,language,shown", [
    ("Customers book a time", "en", "By appointment"), ("Clients book a visit", "hy", "Նախնական գրանցմամբ"),
    ("Customers book a time", "ar", "بموعد مسبق"), ("Guests should bring slippers", "en", "Please bring slippers"),
    ("Children welcome", "en", "Children welcome"), ("Please add a big photo", "en", None), ("Customers book a time", "xx", None)])
def test_a_fact_is_said_to_the_visitor(said, language, shown):
    told = facts.for_visitors(OwnerFact(kind="feature", said=said, label=said), language)
    assert (told and told.label) == shown


def test_the_owners_instruction_on_the_page_is_said_to_the_visitor():
    own = [OwnerFact(kind="feature", said="Customers book a time", label="By appointment")]
    out, _ = facts.restore([page(MENU + "<p>Customers book a time.</p>")], own)
    assert "<p>By appointment.</p>" in out[0].content and "Customers book" not in out[0].content


def test_a_service_by_arrangement_is_not_the_whole_shop_by_appointment():
    f = OwnerFact(kind="service", said="wedding mornings for grooms by arrangement", label="Wedding mornings for grooms", value="By arrangement")
    assert facts.for_visitors(f).label == "Wedding mornings for grooms"


BARBER = ("A website for a barber shop. Haircut 25 euro, beard trim 15 euro, wedding mornings for grooms by arrangement. "
          "Open Monday to Friday 9 to 18. Customers book a time.")


@pytest.mark.parametrize("headline,true", [
    ("Hair and beard by arrangement", "Hair and beard"), ("Sharp cuts, close shaves", "Sharp cuts, close shaves"),
    ("Haircuts, trims and wedding mornings by arrangement", "Haircuts, trims and wedding mornings")])
def test_a_headline_is_true_for_the_whole_business(headline, true):
    assert wording.true_headline(headline, BARBER) == true
    h1 = wording.true_headlines([page(f"<h1>{headline}</h1>")], BARBER)[0].content
    assert f"<h1>{true}</h1>" in h1


def test_a_condition_beside_its_own_thing_stays():
    said = "A tea room by the river. Tea 4 euro. Garden tables in summer."
    assert wording.true_headline("Tea by the river, garden tables in summer", said) == "Tea by the river, garden tables in summer"
    assert wording.true_headline("Tea by the river in summer", said) == "Tea by the river"
    assert wording.true_headline("Portraits by appointment", "Portraits by appointment.") == "Portraits by appointment"


def test_many_missing_facts_are_all_named_and_every_message_fits():
    said = [f"Service number {i} with a rather long name for it, price {i} euro" for i in range(1, 7)]
    line, ready = details.not_shown(said, "en")
    assert all(s in line for s in said) and len(ready) == 3 and all(len(r["message"]) <= 200 for r in ready)


# ---- no paid round for what code can fix ----------------------------------------------------------------------------------

WORDY = "<h2>Bread</h2><p>Rye and wheat loaves are baked each week, and there is a bench by the window to sit and eat.</p>"


@pytest.mark.parametrize("bad,gone", [
    ('<p>Call <a href="tel:">us</a></p>', "tel:"), ('<img src="">', "<img"), ('<img src="images/none.webp" alt="">', "none.webp"),
    ('<span class="icon" data-icon="no-such"></span>', "no-such"), ("<p>© 2019 Padaria</p>", "2019"), ("<p>Join us tonight at the bar.</p>", "tonight"),
    ("<p>Good bread. Call +374 99 123456 now.</p>", "123456"), ("<p>Write to made@up.example.</p>", "made@up"), ("<p>Cakes for €99 each.</p>", "€99"),
    ('<p>See the <a href="gone.html">old page</a>.</p>', "gone.html"), ('<p><a class="button" href="/about.html">About</a></p>', '"/about.html"'),
    ("<p>[Your address here]</p>", "[Your"), ("<p>Photo coming soon</p>", "coming soon"), ('<script src="https://cdn.example/x.js"></script>', "cdn.example")])
def test_a_small_fault_is_put_right_without_a_paid_round(bad, gone):
    built = site()
    built["files"][0]["content"] = built["files"][0]["content"].replace("</main>", WORDY + bad + "</main>")
    events, _ = _build([(MasterPlan, plan()), (SiteFiles, built), (Review, review())], "A bakery website")
    assert events[-1].type == "published" and not any(e.type == "fixing" for e in events)
    html = next(f.content for f in events[-1].files if f.path == "index.html")
    assert gone not in html.split("<body", 1)[1] and "Rye and wheat" in html


def test_a_sentence_the_reviewer_cannot_place_costs_no_round():
    wrong = {"category": "made_up", "path": "index.html", "detail": "invented", "words": "Not on the page at all.", "instead": ""}
    events, _ = _build([(MasterPlan, plan()), (SiteFiles, site()), (Review, review(False, [wrong]))], "A bakery website")
    assert events[-1].type == "published" and not any(e.type == "fixing" for e in events)


def test_a_missing_page_of_the_plan_is_still_written_by_the_builder():
    issue = Issue(category="check", path="index.html", detail='<a href> points to "about.html", but about.html is not a file in the site')
    files = [page(WORDY + '<p><a href="about.html">About</a></p>')]
    assert mend.mend(files, [issue], planned=frozenset({"about.html"}))[0] == files
    assert "about.html" not in mend.mend(files, [issue])[0][0].content


def test_a_page_that_is_mostly_wrong_is_not_mended_to_nothing():
    issue = Issue(category="check", path="index.html", detail="contains placeholder text")
    files = [page("<h1>Hi</h1><p>Lorem ipsum dolor sit amet</p>")]
    assert mend.mend(files, [issue])[0] == files


def test_a_complaint_about_an_empty_row_code_removed_costs_no_round():
    wrong = {"category": "quality", "path": "index.html", "detail": "The hero has an empty dl.fact-row element; remove it", "words": "", "instead": ""}
    built = site()
    built["files"][0]["content"] = built["files"][0]["content"].replace("</main>", '<dl class="fact-row"></dl></main>')
    events, _ = _build([(MasterPlan, plan()), (SiteFiles, built), (Review, review(False, [wrong]))], "A bakery website")
    assert events[-1].type == "published" and not any(e.type == "fixing" for e in events)
    assert "fact-row" not in next(f.content for f in events[-1].files if f.path == "index.html")


def test_by_appointment_only_is_by_appointment_and_is_never_reworded_away():
    built = site()
    row = '<dl class="fact-row"><div><dt>Appointments</dt><dd>By appointment only</dd></div></dl>'
    built["files"][0]["content"] = built["files"][0]["content"].replace("</main>", WORDY + row + "</main>")
    events, _ = _build([(MasterPlan, plan()), (SiteFiles, built), (Review, review())], BARBER)  # a Rewordings call would fail
    html = next(f.content for f in events[-1].files if f.path == "index.html")
    assert "<dd>By appointment</dd>" in html
    assert facts.by_appointment([page("<p>By appointment only</p>")], "A barber shop.")[0].content.count("only") == 1  # not the owner's: a claim
