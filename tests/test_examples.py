"""Example text is never published on a new site; on an older site that still shows some, it goes when the real detail comes. Free: no model."""

import re

import pytest

from agent import details, examples, jsonld, structure
from agent.pipeline import Models, base_css, run_pipeline
from agent.publisher import PublishResult
from agent.schemas import MasterPlan, Review, SiteFile, SiteFiles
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


SAMPLES = {lang: (t[0] + t[1], t[0] + t[2]) for lang, t in examples._T.items()}


@pytest.mark.parametrize("lang", examples.LANGUAGES)
def test_no_sample_a_model_writes_is_published_in_any_language(lang):
    hours, address = SAMPLES[lang]
    t = examples._T[lang]
    rows = f"<dl class=\"fact-row\"><div><dt>{t[3]}</dt><dd>{hours}</dd></div><div><dt>{t[4]}</dt><dd>{address}</dd></div><div><dt>{t[4]}</dt><dd>{t[2]}</dd></div></dl>"
    [f] = examples.strip([page(OURS + section(f"<h2>{t[5]}</h2>{rows}", "visit"))], "x")
    assert not any(w in f.content for w in (hours, address, t[2], t[3], "fact-row")) and "Rye bread" in f.content


@pytest.mark.parametrize("line", ["Your street 1, your city", "123 Main Street, Springfield", "[your address]", "{{phone number}}", "Your address here", "Example prices", "Example menu"])
def test_a_template_line_without_the_word_example_goes_too(line):
    [f] = examples.strip([page(section(f"<h2>Find us</h2><p>{line}</p><p>In the old town.</p>"))], "x")
    assert line not in f.content and "In the old town." in f.content


@pytest.mark.parametrize("line", ["For example, a rye loaf.", "We deliver to your address in Bristol.", "Bring your city map along.", "14 Main Street, York", "Your city break starts here.", "Example photos"])
def test_ordinary_words_stay(line):
    [f] = examples.strip([page(section(f"<p>{line}</p>"))], "x")
    assert line in f.content


def old_rows(lang="en"):
    """What older versions of this builder put on a live site."""
    t = examples._T[lang]
    return f'<dl class="fact-row"><div><dt>{t[3]}</dt><dd>{t[0]}{t[1]}</dd></div><div><dt>{t[4]}</dt><dd>{t[0]}{t[2]}</dd></div></dl>'


@pytest.mark.parametrize("lang", examples.LANGUAGES)
def test_an_older_sites_samples_are_known_in_every_language(lang):
    f = page(section(f"<h2>x</h2>{old_rows(lang)}", "visit"))
    assert examples.on_site([f]) == ["hours", "address"]
    t = examples._T[lang]
    assert examples.marked(t[0] + t[1]) and examples.marked(t[0] + "anything") and examples.marked(t[6]) and examples.marked(t[7])
    told, ready = examples.line(["hours", "address", "prices"], lang, lang)
    assert t[6] in told and len(told) <= 360 and len(ready[0]["label"]) <= 40
    assert jsonld.facts([f], "Crumb") is None


def live():
    priced = section('<p class="example-note">Example prices</p>\n' + menu(item("Rye bread", "$12"), item("Sourdough", "$15"), item("Cinnamon buns", "$18")))
    return [page(priced + section("<h2>Find us</h2>" + old_rows(), "find-us"))]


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


def test_a_build_publishes_none_and_the_answer_asks_for_the_real_ones():
    """The live guest house: "Address: Example: Your street 1, your city"."""
    rows = '<dl class="fact-row"><div><dt>Address</dt><dd>Example: Your street 1, your city</dd></div><div><dt>Hours</dt><dd>Example: 9:00 to 17:00</dd></div></dl>'
    files, told = _run(SAID, HERO + OURS + section("<h2>Visit us</h2>" + rows, "visit"))
    home = next(f.content for f in files if f.path == "index.html")
    assert not re.search(r"(?i)example|your street", home) and "Visit us" not in home and "menu__price" not in home
    assert "address" in told["text"] and "opening hours" in told["text"] and "example" not in told["text"].casefold().split("for example")[0]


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


def test_samples_in_the_footer_and_half_a_row_go_with_their_headings():
    html = ('<main><section class="hero"><h1>Bread</h1></section><section class="section" id="hours"><div class="container"><h2>Opening hours</h2>'
            '<dl class="fact-row"><div><dt>Example: Monday – Friday</dt><dd>Example: 7:00 – 18:00</dd></div><div><dt>Saturday</dt><dd>Example: 8:00 – 15:00</dd></div></dl></div></section>'
            '<section class="section" id="find-us"><div class="container"><p class="big-words">Come and find us.</p></div></section></main>'
            '<footer class="site-footer"><div class="container"><div><h3>Hours</h3><ul><li>Mon – Fri: Example 7:00 – 18:00</li></ul></div><p>For example, rye.</p></div></footer>')
    [out] = examples.strip([SiteFile(path="index.html", content=html)], "a bakery")
    assert "Example" not in out.content and "<h3>Hours</h3>" not in out.content and "For example, rye." in out.content and "Come and find us." in out.content


def test_a_day_off_nobody_told_us_goes():
    page = '<section id="hours"><div class="container"><h2>When</h2><dl><div><dt>Monday</dt><dd>Closed</dd></div></dl></div></section>'
    assert "Closed" not in examples._stripped(page, "a bakery") and "Closed" in examples._stripped(page, "closed on Mondays")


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
