"""Sample hours, address and prices on a new site: marked, never to Google, gone when the real ones come. Free: no model."""

import re

import pytest

from agent import details, examples, jsonld, structure
from agent.pipeline import Models, base_css, run_pipeline
from agent.publisher import PublishResult
from agent.schemas import MasterPlan, OwnerFact, Review, SiteFile, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, plan, review, site

SAID = "A website for Crumb, a neighbourhood bakery. We bake rye bread, sourdough and cinnamon buns."


def the_plan(**kw):
    return MasterPlan(**{**plan(), "language": "en", "request_language": "en", "style": "local", "owner_facts": [], "needed_details": [],
                         "useful_details": ["address", "hours", "prices", "reviews"], **kw})


def item(name, price=""):
    line = f'<span class="menu__dots" aria-hidden="true"></span><span class="menu__price">{price}</span>' if price else ""
    return f'<li><div class="menu__line"><span class="menu__name">{name}</span>{line}</div><p class="menu__note">Good with butter.</p></li>'


def menu(*items):
    return f'<ul class="menu">{"".join(items)}</ul>'


HERO = '<section class="hero"><div class="container"><h1>Bread worth the walk</h1></div></section>'


def page(body, nav=""):
    return SiteFile(path="index.html", content=f'<html lang="en"><head><title>Crumb</title><meta name="description" content="A bakery."></head>'
                                               f'<body>{nav}<main>{HERO}{body}</main><footer class="site-footer"><p>Crumb</p></footer></body></html>')


def section(inner, sid="menu"):
    return f'<section class="section" id="{sid}"><div class="container">{inner}</div></section>'


OURS = section(menu(item("Rye bread"), item("Sourdough"), item("Cinnamon buns")))


def text(f):
    return structure.text_of(f.content, structure.tree(f.content))


def test_a_site_with_nothing_given_gets_marked_samples():
    [f], kinds = examples.add([page(OURS + section("<h2>Find us</h2><p>On the corner.</p>", "find-us"))], the_plan(), SAID)
    assert kinds == ["hours", "address", "prices"]
    assert "<dd>Example: Monday to Friday, 9:00 to 17:00</dd>" in f.content and "<dd>Example: Your street 1, your city</dd>" in f.content
    assert f.content.count("Example prices") == 1 and "Example: $" not in f.content
    assert f.content.index("Example prices") < f.content.index('<ul class="menu">')
    assert f.content.count('class="menu__price"') == 3
    assert f.content.index("Example: Monday") > f.content.index('id="find-us"')


def test_never_a_contact_a_link_a_review_or_anything_for_google():
    [f], _ = examples.add([page(OURS)], the_plan(), SAID)
    assert "<a" not in f.content and "@" not in f.content and "tel:" not in f.content and "★" not in f.content
    assert jsonld.facts([f], "Crumb") is None
    assert "Example" not in f.content[:f.content.index("<body>")]
    real = f.model_copy(update={"content": f.content.replace("Example: Monday to Friday, 9:00 to 17:00", "Monday to Friday, 8:00 to 15:00")})
    data = jsonld.facts([real], "Crumb")
    assert data["openingHoursSpecification"] and "address" not in data


def test_with_no_place_for_it_the_page_gets_one_and_the_menu_leads_there():
    nav = '<nav class="site-nav"><ul><li><a href="#menu">Menu</a></li></ul></nav>'
    [f], _ = examples.add([page(OURS, nav)], the_plan(), SAID)
    assert '<section class="section section--tint" id="visit">' in f.content and '<a href="#visit">Visit us</a>' in f.content


def test_no_prices_beside_items_the_owner_never_named():
    [f], kinds = examples.add([page(section(menu(item("Butter croissant"), item("Almond Danish"))))], the_plan(), "A website for Crumb, a bakery, with the menu.")
    assert "menu" in kinds and "prices" not in kinds and "Example menu" in f.content and "menu__price" not in f.content
    [f], kinds = examples.add([page(section(menu(item("Rye bread"), item("Almond Danish"))))], the_plan(), SAID)
    assert "prices" not in kinds and "menu" not in kinds  # half theirs: neither line would be true


def test_two_columns_get_one_line_above_both():
    cols = f'<div class="menu-cols"><div>{menu(item("Rye bread"))}</div><div>{menu(item("Sourdough"))}</div></div>'
    [f], _ = examples.add([page(section(cols))], the_plan(), SAID)
    assert f.content.count("Example prices") == 1 and '<p class="example-note">Example prices</p>\n<div class="menu-cols">' in f.content


@pytest.mark.parametrize("said,none", [
    ("Rye bread 4 euro, sourdough 6 euro.", {"prices"}), ("We are open from 8:00 to 15:00.", {"hours"}), ("We work evenings and Saturdays.", {"hours"}),
    ("Find us at 4 Mill Street, York.", {"address"}), ("Please show no prices.", {"prices"}), ("Don't show the address.", {"address"}),
])
def test_what_the_owner_gave_or_does_not_want_gets_no_sample(said, none):
    _, kinds = examples.add([page(OURS)], the_plan(), f"{SAID} {said}")
    assert not none & set(kinds) and set(kinds) == {"hours", "address", "prices"} - none


def test_a_fact_the_planner_heard_counts_too():
    _, kinds = examples.add([page(OURS)], the_plan(owner_facts=[OwnerFact(kind="address", said="behind the old mill", label="Behind the old mill")]), SAID)
    assert "address" not in kinds


NO_INVENTING = {
    "en": "Don't invent anything.", "hy": "Ոչինչ մի հորինիր։", "ru": "Ничего не выдумывай.", "uk": "Нічого не вигадуй.", "fa": "چیزی از خودت ننویس.",
    "ar": "لا تخترع أي معلومات.", "es": "No inventes nada.", "fr": "N'invente rien.", "de": "Bitte nichts erfinden.", "pt": "Não inventes nada.",
    "it": "Non inventare niente.", "tr": "Hiçbir şey uydurma.",
}


@pytest.mark.parametrize("said", [*NO_INVENTING.values(), "Do not make anything up.", "Please don't invent details like hours or awards.", "Only use the facts I gave.",
                                  "No placeholder text.", "Without made-up prices.", "Never invent prices"])
def test_dont_invent_means_none(said):
    assert examples.refused(said) and examples.add([page(OURS)], the_plan(), f"{SAID} {said}")[1] == []


@pytest.mark.parametrize("said", [SAID, "No reviews and no invented awards.", "Don't invent reviews.", "We never use fake flavours in reviews.", "Не придумывай отзывы.",
                                  "We invented the seaweed loaf.", "Make up artist Anna"])
def test_other_words_do_not_stop_them(said):
    assert not examples.refused(said)


def test_an_event_gets_none():
    assert examples.add([page(OURS)], the_plan(style="event"), SAID)[1] == []


@pytest.mark.parametrize("lang", examples.LANGUAGES)
def test_every_language_marks_reads_and_tells_its_own(lang):
    [f], kinds = examples.add([page(section("<h2>x</h2><p>y</p>", "visit"))], the_plan(language=lang), "x")
    assert kinds == ["hours", "address"] and examples.on_site([f]) == ["hours", "address"]
    t = examples._T[lang]
    assert examples.marked(t[0] + t[1]) and examples.marked(t[0] + "anything") and examples.marked(t[6]) and examples.marked(t[7])
    told, ready = examples.line(["hours", "address", "prices"], lang, lang)
    assert t[6] in told and len(told) <= 360 and len(ready[0]["label"]) <= 40
    assert jsonld.facts([f], "Crumb") is None


def live():
    return examples.add([page(OURS + section("<h2>Find us</h2>", "find-us"))], the_plan(), SAID)[0]


def before(files):
    return {f.path: f.content for f in files}


def test_real_details_written_beside_the_sample_replace_it():
    was = live()
    now = [was[0].model_copy(update={"content": was[0].content.replace("<h2>Find us</h2>", "<h2>Find us</h2><p>Tuesday to Sunday, 8:00 to 14:00</p>")})]
    out = examples.settle(now, before(was), "We open Tuesday to Sunday, 8:00 to 14:00")
    assert "Monday to Friday" not in out[0].content and "Opening hours" not in out[0].content and examples.on_site(out) == ["address", "prices"]


def test_a_sample_typed_over_is_an_example_no_more():
    was = live()
    done = [was[0].model_copy(update={"content": was[0].content.replace("Example: Your street 1, your city", "4 Mill Lane, York")})]
    assert "address" not in examples.on_site(done) and examples.settle(done, before(done), "Make the headline shorter")[0].content == done[0].content


def test_real_prices_take_the_line_away_and_leave_no_sample_unmarked():
    was = live()
    price = re.findall(r'menu__price">([^<]+)', was[0].content)[0]
    now = [was[0].model_copy(update={"content": was[0].content.replace(price, "$4.50", 1)})]
    out = examples.settle(now, before(was), "Rye bread is $4.50")
    assert "Example prices" not in out[0].content and re.findall(r'menu__price">([^<]+)', out[0].content) == ["$4.50"]
    all_three = "Rye bread $4, sourdough $6, cinnamon buns $3"
    prices = re.findall(r'menu__price">([^<]+)', was[0].content)
    html = was[0].content
    for old, new in zip(prices, ("$4", "$6", "$3")):
        html = html.replace(f">{old}<", f">{new}<", 1)
    out = examples.settle([was[0].model_copy(update={"content": html})], before(was), all_three)
    assert re.findall(r'menu__price">([^<]+)', out[0].content) == ["$4", "$6", "$3"] and "Example prices" not in out[0].content


def test_a_change_about_something_else_leaves_them():
    was = live()
    assert examples.settle(was, before(was), "Make the page green") == was


def _run(request, body, site_id=None, current=None, planned=None):
    built = site()
    built["files"][0]["content"] = re.sub(r"<main>.*</main>", lambda m: f"<main>{body}</main>", built["files"][0]["content"], flags=re.S)
    llm, shop = FakeLLM([(MasterPlan, (planned or the_plan()).model_dump()), (SiteFiles, built), (Review, review())]), FakeAgenTack()
    events = list(run_pipeline(request, llm=llm, agentack=shop.client(), models=Models("p", "b", "r"), site_id=site_id, current_files=current))
    assert events[-1].type == "published", events[-1]
    return events[-1].files, next(e.data for e in events if e.type == "summary")


def test_a_build_adds_them_and_the_answer_asks_for_the_real_ones():
    files, told = _run(SAID, HERO + OURS + section("<h2>Find us</h2><p>The corner with the blue door, near the park.</p>", "find-us"))
    home = next(f.content for f in files if f.path == "index.html")
    assert "Example: Your street 1, your city" in home and "Example prices" in home
    assert "These are examples, marked on the site: opening hours, address, prices. Send me the real ones." in told["text"]
    assert "delete the line “Example prices”" in told["text"]
    assert {m["what"] for m in told["made_up"]} >= {"opening hours", "address", "prices"}
    assert any(s["label"] == "Send the real details" for s in told["suggestions"])
    ld = re.search(r"ld\+json[^>]*>(.*?)</script>", home, re.S)
    assert not ld or "Your street" not in ld[1] and "opening" not in ld[1]
    assert not re.search(r'<meta[^>]*Example', home)


def test_a_section_of_only_examples_may_go_when_the_real_details_stand_elsewhere():
    from agent import keep, structure
    row = '<div><dt>Hours</dt><dd>Example: Monday to Friday 9:00 – 18:00</dd></div>'
    ours = f'<section class="section" id="visit"><div class="container"><h2>Visit us</h2><dl class="fact-row">{row}</dl></div></section>'
    more = ours.replace("</dl>", "</dl><p>Ring twice, the bell is old.</p>")
    page = lambda s: f'<html lang="en"><body><main><section class="hero"><h1>Bread</h1><p>Rye loaves.</p></section>{s}</main></body></html>'  # noqa: E731
    assert len(examples.sample_sections(page(ours))) == 1 and not examples.sample_sections(page(more))
    settled = examples.settle([SiteFile(path="index.html", content=page(ours + "<p>Open Monday to Friday 8:00 – 17:00</p>"))],
                              {"index.html": page(ours)}, "We are open Monday to Friday 8:00 – 17:00")[0].content
    assert "Visit us" not in settled and "8:00 – 17:00" in settled and structure.tree(settled).find("main") is not None
    assert [p.title for p in keep._parts([SiteFile(path="index.html", content=page(more))])] == ["Bread", "Visit us"]


@pytest.mark.parametrize("said,style,opens,kinds", [
    ("Harbour Plumbing. We work evenings and Saturdays. Call 020 7946 0123.", "clinic", "bold", []),
    ("Lakeside House, a guesthouse with six rooms.", "local", "photo", ["address"])])
def test_no_sample_that_makes_no_sense(said, style, opens, kinds):
    p = MasterPlan.model_validate(plan(style=style, first_screen=opens, useful_details=["hours", "address"]))
    page = SiteFile(path="index.html", content='<main><p>Call <a href="tel:02079460123">020 7946 0123</a></p></main>')
    assert examples.wanted(p, said, [page]) == kinds


def test_samples_the_builder_wrote_give_way_to_ours_each_in_its_place():
    page = ('<main><section class="hero"><h1>Bread</h1></section><section class="section" id="hours"><div class="container"><h2>Opening hours</h2>'
            '<dl class="fact-row"><div><dt>Example: Monday – Friday</dt><dd>Example: 7:00 – 18:00</dd></div><div><dt>Saturday</dt><dd>Example: 8:00 – 15:00</dd></div></dl></div></section>'
            '<section class="section" id="find-us"><div class="container"><p class="big-words">Come and find us.</p></div></section></main>'
            '<footer class="site-footer"><div class="container"><div><h3>Hours</h3><ul><li>Mon – Fri: Example 7:00 – 18:00</li></ul></div><p>For example, rye.</p></div></footer>')
    p = MasterPlan.model_validate(plan(style="local", useful_details=["hours", "address"]))
    [out], kinds = examples.add([SiteFile(path="index.html", content=page)], p, "a bakery")
    html = out.content
    assert html.count("Example:") == 2 and "<h3>Hours</h3>" not in html and "For example, rye." in html and set(kinds) == {"hours", "address"}
    assert html.index("Example: Monday to Friday, 9:00") < html.index("Come and find us") < html.index("Example: Your street 1")


def test_a_day_off_nobody_told_us_goes():
    page = '<section id="hours"><div class="container"><h2>When</h2><dl><div><dt>Monday</dt><dd>Closed</dd></div></dl></div></section>'
    assert "Closed" not in examples._only_ours(page, "en", "a bakery") and "Closed" in examples._only_ours(page, "en", "closed on Mondays")


# ---- a message with only the real details changes only them --------------------------------------------------------------
# A live salon sent its hours and address: the examples went, but the Builder also swapped the footer's price list for them.

ROWS = ('<dl class="fact-row"><div><dt>Opening hours</dt><dd>Example: Monday to Friday, 9:00 to 17:00</dd></div>'
        '<div><dt>Address</dt><dd>Example: Your street 1, your city</dd></div></dl>')
SALON = ('<html lang="en"><head><title>Willow</title></head><body><main><section class="hero"><h1>Two stylists</h1></section><section class="section" id="visit"><h2>Visit us</h2>'
         + ROWS + '</section></main><footer class="site-footer"><h3>Prices</h3><ul><li>Cut — €38</li></ul></footer></body></html>')
HOURS_, STREET = "Tuesday to Saturday, 10:00 to 18:30", "14 Mill Lane, Bristol BS1 4QA"


def _changed(html=SALON):
    return html.replace("Example: Monday to Friday, 9:00 to 17:00", HOURS_).replace("Example: Your street 1, your city", STREET).replace(
        "<h3>Prices</h3><ul><li>Cut — €38</li></ul>", f"<h3>Visit</h3><ul><li>{HOURS_}</li><li>{STREET}</li></ul>").replace("Two stylists", "Two good stylists").replace(
        "</head>", '<script type="application/ld+json" id="agentack-ld">{"x":1}</script></head>')


def _only(request, new=None, old=SALON):
    files = [SiteFile(path="index.html", content=new or _changed(old)), SiteFile(path="styles.css", content="a{}"), SiteFile(path="extra.html", content="<p>x</p>")]
    return examples.only_details(files, {"index.html": old, "styles.css": "b{}"}, request)


@pytest.mark.parametrize("request_", [
    f"Our real opening hours are {HOURS_}. Our address is {STREET}.", f"{HOURS_}\n{STREET}", f"Here are my real details: opening hours: {HOURS_}, address: {STREET}. Please replace the examples, thanks!",
    f"Часы работы: {HOURS_}. Наш адрес: {STREET}", f"Մեր հասցեն՝ {STREET}։ Աշխատանքային ժամերը՝ {HOURS_}։", f"ساعات العمل: {HOURS_}. عنواننا: {STREET}"])
def test_only_the_examples_change_when_only_the_details_are_sent(request_):
    out = {f.path: f.content for f in _only(request_)}
    assert set(out) == {"index.html", "styles.css"} and out["styles.css"] == "b{}"
    want = SALON.replace("Example: Monday to Friday, 9:00 to 17:00", HOURS_).replace("Example: Your street 1, your city", STREET)
    assert re.sub(r"<script.*?</script>", "", out["index.html"]) == want and "agentack-ld" in out["index.html"]  # Google's data is told too


@pytest.mark.parametrize("more", ["Also make the page blue.", "Remove the prices.", "Add a photo of our shop.", "Удалите цены."])
def test_a_message_that_asks_for_more_is_the_builders_to_answer(more):
    assert _only(f"Our opening hours are {HOURS_}. Our address is {STREET}. {more}") is None
    assert _only(f"Our address is {STREET} and {more}") is None


def test_one_detail_leaves_the_other_example_and_a_detail_written_elsewhere_is_the_builders():
    new = SALON.replace("Example: Your street 1, your city", STREET)
    out = _only(f"Our address is {STREET}", new)[0].content
    assert out == new and examples.on_site([SiteFile(path="index.html", content=out)]) == ["hours"]
    assert _only(f"Our address is {STREET}", SALON.replace("<h2>Visit us</h2>", f"<h2>Visit us</h2><p>{STREET}</p>")) is None


def test_an_address_just_given_is_not_asked_for_again():
    assert "address" not in details.missing(["address"], [], "Come to 14 Mill Lane, Bristol BS1 4QA")


def test_the_answer_names_only_what_really_changed():
    """The Builder's own words told a live salon that its footer was updated; that change had been undone."""
    class There:
        def replace_site(self, site_id, files, base_version=None):
            return PublishResult(site_id=site_id, url="https://example.com", version=2)

    live_ = [SiteFile(path="index.html", content=SALON), SiteFile(path="styles.css", content="body{}"), base_css("local", 2)]
    built = {"files": [{"path": "index.html", "content": _changed(), "encoding": "utf8"}], "summary": "The footer now shows the hours.", "made_up": [], "suggestions": []}
    llm = FakeLLM([(MasterPlan, the_plan().model_dump()), (SiteFiles, built), (Review, review())])
    events = list(run_pipeline(f"Our opening hours are {HOURS_}. Our address is {STREET}.", llm=llm, agentack=There(), models=Models("p", "b", "r"),
                               site_id="site_1", current_files=live_, history="A salon"))
    told = next(e.data for e in events if e.type == "summary")["text"]
    assert "footer" not in told and told.startswith(f"Opening hours: {HOURS_}. Address: {STREET}.")
