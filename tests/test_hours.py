"""Opening hours and days the owner never gave are not on the site (agent/hours.py)."""

import pytest

from agent import hours
from agent.schemas import SiteFile

PAGE = """<html lang="en"><head><meta name="description" content="A bakery. Open Tuesday to Sunday, 7am to 4pm.">
<script type="application/ld+json" id="agentack-ld">{"@type":"LocalBusiness","name":"C","openingHoursSpecification":[{"opens":"07:00"}]}</script></head><body><main>
<section class="section" id="hours"><div class="container"><h2>When to come</h2><dl class="fact-row"><div><dt>Hours</dt><dd>Tuesday – Sunday</dd><dd><span class="keep">7:00 am – 4:00 pm</span></dd></div></dl>
<p class="muted">Closed on Mondays.</p></div></section></main>
<footer class="site-footer"><div class="container"><div><h3>Hours</h3><ul class="contact-list"><li>Tue – Sun, 7:00 am – 4:00 pm</li></ul></div><div><h3>Contact</h3><p>Bread</p></div></div></footer></body></html>"""


def run(said, html=PAGE, before=None):
    files, n = hours.only_given([SiteFile(path="index.html", content=html)], said, before or {})
    return files[0].content, n


@pytest.mark.parametrize("said", ["A bakery. Menu, opening hours and a Find us button.", "Пекарня с часами работы", "Փռան կայք՝ աշխատանքային ժամերով", "A bakery, sourdough 4 euro."])
def test_hours_nobody_gave_leave_the_page_the_footer_the_description_and_googles_data(said):
    out, n = run(said)
    assert n and not any(w in out for w in ("Tuesday", "Tue", "Monday", "7:00", "7am", "openingHours"))
    assert "When to come" in out and "A bakery." in out and "<h3>Contact</h3>" in out and "<h3>Hours</h3>" not in out


@pytest.mark.parametrize("said", ["Open Tuesday to Sunday 7am to 4pm, closed Mondays.", "We open 7-4, Tuesday to Sunday. Monday closed."])
def test_the_owners_own_hours_stay(said):
    out, n = run(said)
    assert n == 0 and out == PAGE


def test_other_times_than_theirs_go_and_their_days_stay():
    out, _ = run("Open Saturdays 10:00 to 14:00", PAGE.replace("Closed on Mondays.", "Saturdays 10:00 – 14:00."))
    assert "7:00" not in out and "Saturdays 10:00 – 14:00." in out


def test_marked_examples_prices_and_what_was_already_live_stay():
    for line in ("Example: Monday to Friday, 9:00 to 17:00", "Rye bread 4.50", "Baked this morning.", "Since 2019, 24 loaves a day."):
        html = f"<main><section><p>{line}</p></section></main>"
        assert run("a bakery", html) == (html, 0)
    assert run("Make it blue", before={"index.html": PAGE}) == (PAGE, 0)


def test_a_new_site_shows_the_marked_example_instead_of_invented_hours():
    from agent.pipeline import Models, run_pipeline
    from agent.schemas import MasterPlan, Review, SiteFiles
    from tests.fakes import FakeAgenTack, FakeLLM, plan, site

    built = site()
    built["files"][0]["content"] = built["files"][0]["content"].replace(
        "</main>", '<section class="section" id="hours"><div class="container"><h2>When to come</h2><p>Tuesday to Sunday, 7:00 am – 4:00 pm. Closed on Mondays.</p></div></section></main>')
    llm = FakeLLM([(MasterPlan, {**plan(), "language": "en", "style": "local", "useful_details": ["hours"]}), (SiteFiles, built), (Review, {**Review(passed=True, issues=[]).model_dump()})])
    events = list(run_pipeline("A bakery website with a menu and opening hours", llm=llm, agentack=FakeAgenTack().client(), models=Models("p", "b", "r")))
    home = next(f.content for f in events[-1].files if f.path == "index.html")
    assert "7:00 am" not in home and "Mondays" not in home and "Example: Monday to Friday" in home


def test_hours_nobody_gave_cost_no_fix_round():
    """A live bakery paid two rounds: the Reviewer asked for the hours section that code itself fills with an example."""
    from agent.pipeline import Models, run_pipeline
    from agent.schemas import Issue, MasterPlan, Review, SiteFiles
    from tests.fakes import FakeAgenTack, FakeLLM, plan, site

    asked = Review(passed=False, issues=[Issue(category="request", detail="index.html: The Hours section is missing entirely.")]).model_dump()
    llm = FakeLLM([(MasterPlan, {**plan(), "language": "en", "style": "local", "useful_details": ["hours"]}), (SiteFiles, site()), (Review, asked)])
    events = list(run_pipeline("A bakery website with opening hours", llm=llm, agentack=FakeAgenTack().client(), models=Models("p", "b", "r")))
    assert events[-1].type == "published" and not [e for e in events if e.type == "fixing"]
    assert "Example: Monday to Friday" in next(f.content for f in events[-1].files if f.path == "index.html")
    assert "no opening hours" in next(str(c) for c in llm.calls if "SiteFiles" in str(c))
