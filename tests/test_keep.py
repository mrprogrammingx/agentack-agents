"""A change never harms a live site (agent/keep.py), and "by arrangement" is said once. Free: no model."""

import pytest

from agent import keep, quality, wording
from agent.pipeline import Models, run_pipeline
from agent.render import RenderError
from agent.schemas import Issue, MasterPlan, Review, SiteFile, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, plan, review
from tests.test_credits import make, settled

SAID = ("A website for North Chair, a barber shop. Haircut 25 euro, beard trim 15 euro. Open Monday to Friday 9 to 18. "
        "Hot towels on the shelf, children welcome. Call +374 10 123456.")
HERO = '<section class="hero"><div class="container"><h1>Haircut and beard</h1><p>A barber shop with hot towels on the shelf.</p></div></section>'
PRICES = ('<section class="section" id="prices"><div class="container"><h2>What we do</h2><ul class="menu"><li>Haircut €25</li>'
          "<li>Beard trim €15</li></ul></div></section>")
TEAM = '<section class="section" id="team"><div class="container"><h2>Our barbers</h2><p>Two people with steady hands and good stories cut hair here.</p></div></section>'
HOURS = ('<section class="section" id="hours"><div class="container"><h2>Hours</h2><p>Monday to Friday 9:00 – 18:00. Children welcome. '
         '<a href="tel:+37410123456">+374 10 123456</a></p></div></section>')
CSS = SiteFile(path="styles.css", content="body{color:#222}")


def html(*parts, lang="en"):
    return (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            '<title>North Chair</title><link rel="stylesheet" href="styles.css"></head><body><nav><a href="index.html">Home</a>'
            f'<a href="about.html">About</a></nav><main>{"".join(parts)}</main></body></html>')


def files(*parts, about=True, **kw):
    out = [SiteFile(path="index.html", content=html(*parts, **kw)), CSS]
    if about:
        return [*out, SiteFile(path="about.html", content=html("<h1>About us</h1><p>We opened the shop to cut hair well.</p>"))]
    out[0] = out[0].model_copy(update={"content": out[0].content.replace('<a href="about.html">About</a>', "")})
    return out


LIVE = files(HERO, PRICES, TEAM, HOURS)


def change(request, new, *, live=LIVE, draw=None, history=SAID, rounds=1, **planned):
    llm = FakeLLM([(MasterPlan, plan(**planned)), *[(SiteFiles, {"files": [f.model_dump() for f in new], "summary": "Done."})] * rounds, (Review, review())])
    shop = FakeAgenTack()
    shop.sites["site_1"] = {"files": [f.model_dump() for f in live], "version": 1, "slug": "north-chair"}
    events = list(run_pipeline(request, llm=llm, agentack=shop.client(), models=Models("p", "b", "r"), site_id="site_1",
                               current_files=live, draw=draw, history=history))
    return events[-1], shop


@pytest.mark.parametrize("request_,new,named", [
    ("make it blue", files(HERO, PRICES.replace("<li>Beard trim €15</li>", ""), TEAM, HOURS), "beard trim 15 euro"),
    ("make it blue", files(HERO, PRICES, TEAM, HOURS.replace("Monday to Friday 9:00 – 18:00. ", "")), "Open Monday to Friday 9 to 18"),
    ("make it blue", files(HERO, PRICES, TEAM, HOURS.replace("Children welcome. ", "")), "children welcome"),
    ("make it blue", files(HERO, PRICES, HOURS), "the section “Our barbers”"),
    ("make it blue", files(HERO, PRICES, TEAM, HOURS, about=False), "the page “About us”"),
    ("Remove the team section", files(HERO, TEAM.replace("team", "x").replace("Our barbers", "Y"), HOURS), "What we do"),
    ("Add a new service: kids haircut 12 euro", files(HERO, PRICES.replace("Haircut €25", "Kids haircut €12"), TEAM, HOURS), "Haircut 25 euro")])
def test_a_change_that_loses_something_unasked_keeps_the_live_site(request_, new, named):
    last, shop = change(request_, new)
    assert last.type == "refused" and not shop.writes
    assert last.data["reason"].startswith("Your live site was not changed.") and named in last.data["reason"]
    assert "not charged AI credits" in last.data["reason"] and len(last.data["reason"]) <= 300


BLUE = [f if f is not CSS else CSS.model_copy(update={"content": "body{color:#00c}"}) for f in LIVE]


@pytest.mark.parametrize("request_,new,planned", [
    ("make it blue", BLUE, {}),
    ("The beard trim is now 18 euro", files(HERO, PRICES.replace("€15", "€18"), TEAM, HOURS), {}),
    ("Raise all prices by 10%", files(HERO, PRICES.replace("€25", "€27.50").replace("€15", "€16.50"), TEAM, HOURS), {}),
    ("We are open 10 to 19 now", files(HERO, PRICES, TEAM, HOURS.replace("9:00 – 18:00", "10:00 – 19:00")), {}),
    ("Remove the team section", files(HERO, PRICES, HOURS), {"asked_to_go": ["Our barbers"]}),
    ("Remove our barbers and the price list", files(HERO, HOURS), {"asked_to_go": ["Our barbers", "What we do"]}),
    ("Delete the about page", files(HERO, PRICES, TEAM, HOURS, about=False), {}),
    ("Put everything on one page", files(HERO, PRICES, TEAM, HOURS, about=False), {}),
    ("Start over with a completely new site", files(HERO, HOURS, about=False), {}),
    ("Rewrite the text about our barbers in a warmer tone", files(HERO, PRICES, TEAM.replace("Our barbers", "Meet us").replace(
        "Two people with steady hands and good stories cut hair here.", "Come in, sit down, relax!"), HOURS), {}),
    ("Հեռացրու թիմի բաժինը", files(HERO, PRICES, HOURS), {"asked_to_go": ["Our barbers"]}),
    ("make it blue", files(HERO, TEAM, PRICES, HOURS.replace('id="hours"', 'id="visit"').replace("<h2>Hours", "<h2>Come by")), {})])
def test_a_change_the_person_asked_for_is_published(request_, new, planned):
    last, shop = change(request_, new, **planned)
    assert last.type == "published", last.data
    assert shop.writes


def test_a_translation_is_not_a_loss():
    hy = files(HERO.replace("Haircut and beard", "Սանրվածք և մորուք"), PRICES.replace("What we do", "Մեր ծառայությունները").replace("Haircut", "Սանրվածք")
               .replace("Beard trim", "Մորուքի խնամք"), TEAM.replace("Our barbers", "Մեր վարպետները").replace(
               "Two people with steady hands and good stories cut hair here.", "Երկու վարպետ սպասում են ձեզ"),
               HOURS.replace("Hours", "Ժամեր").replace("Monday to Friday", "Երկուշաբթիից ուրբաթ").replace("Children welcome", "Երեխաները ողջունելի են"), lang="hy")
    last, _ = change("Translate the site to Armenian", hy)
    assert last.type == "published", last.data
    last, _ = change("Translate the site to Armenian", [hy[0].model_copy(update={"content": hy[0].content.replace("€15", "")}), *hy[1:]])
    assert last.type == "refused"


# ---- faults ---------------------------------------------------------------------------------------------------------

WIDE = Issue(category=quality.BROKEN, path="index.html", detail="something sticks out 40 px past the side of the screen")
TASTE = Issue(category="quality", path="index.html", detail="the text is a little small")
OURS = [*LIVE, SiteFile(path="base.css", content="body{margin:0}")]


def drawn(now, then=()):
    def draw(found, pages):
        text = next(f.content for f in found if f.path == "index.html")
        return list(now if "fresh" in text else then)
    return draw


FRESH = files(HERO, PRICES, TEAM, HOURS.replace("Children welcome", "Children welcome, fresh towels"))


def test_a_serious_new_fault_keeps_the_live_site():
    last, shop = change("mention fresh towels", FRESH, live=OURS, draw=drawn([WIDE]), rounds=3)
    assert last.type == "refused" and "serious fault" in last.data["reason"] and not shop.writes


@pytest.mark.parametrize("now,then", [([TASTE], []), ([WIDE], [WIDE.model_copy(update={"detail": WIDE.detail.replace("40", "12")})])])
def test_taste_or_a_fault_the_live_page_has_too_does_not_block(now, then):
    last, shop = change("mention fresh towels", FRESH, live=OURS, draw=drawn(now, then), rounds=3)
    assert last.type == "published" and shop.writes


def test_no_browser_does_not_block_a_change():
    def draw(found, pages):
        raise RenderError("none")
    assert change("mention fresh towels", FRESH, live=OURS, draw=draw)[0].type == "published"


def test_a_page_cut_off_part_way_keeps_the_live_site():
    cut = [FRESH[0].model_copy(update={"content": FRESH[0].content[:-60]}), *FRESH[1:]]
    last, shop = change("mention fresh towels", cut, rounds=3)
    assert last.type == "refused" and not shop.writes


@pytest.mark.parametrize("language", ["en", "hy", "ar", "fa", "ru", "xx"])
def test_the_reason_fits_in_every_language(language):
    long = "A very long name " * 8
    for gone in ([("page", long)], [("section", long)] * 3, [("fact", long), ("page", long)]):
        text = keep.reason(gone, [], language)
        assert len(text) <= 300 and "A very long" in text
    for fault in (WIDE, Issue(category="check", path="a.html", detail="link"), Issue(category="broken", path="a.html", detail="the page does not end with </html>")):
        assert len(keep.reason([], [fault], language)) <= 300


# ---- through the service: earlier messages are known, and nothing is charged ------------------------------------------

def test_a_kept_live_site_is_not_charged(tmp_path):
    env, credits = make(tmp_path)
    env.llm.add((MasterPlan, plan()), (SiteFiles, {"files": [f.model_dump() for f in LIVE], "summary": "x"}), (Review, review()))
    _, first = env.build(SAID)
    chat = first[0][1]["chat_id"]
    assert first[-1][0] == "published"
    worse = files(HERO, PRICES.replace("<li>Beard trim €15</li>", ""), TEAM, HOURS)
    env.llm.add((MasterPlan, plan()), (SiteFiles, {"files": [f.model_dump() for f in worse], "summary": "x"}), (Review, review()))
    _, second = env.build("make it blue", chat_id=chat)
    assert second[-1][0] == "refused" and "beard trim 15 euro" in second[-1][1]["reason"]
    assert [s["outcome"] for s in settled(credits, 2)] == ["charged", "failed"]
    state = env.client.get(f"/v1/chats/{chat}", headers={"Authorization": "Bearer test-key"}).json()
    assert "Beard" in str(env.agentack.sites) and state["messages"][-1]["text"].startswith("Refused: Your live site was not changed.")


# ---- said once --------------------------------------------------------------------------------------------------------

def _section(inner):
    return f'<main><section class="section"><div class="container">{inner}</div></section></main>'


def test_by_arrangement_is_said_once_in_a_section():
    out = wording.arranged_once(_section('<h2>Wedding mornings</h2><p>The chair on your wedding morning is by arrangement.</p><p class="muted">By arrangement.</p>'))
    assert out.lower().count("by arrangement") == 1 and "is by arrangement." in out
    out = wording.arranged_once(_section("<h2>Weddings</h2><p>By arrangement.</p><p>A haircut or a shave.</p><p>By arrangement</p>"))
    assert out.lower().count("by arrangement") == 1 and "A haircut or a shave." in out


@pytest.mark.parametrize("kept", [
    "<h2>Services</h2><ul><li><p>Weddings</p><p>By arrangement</p></li><li><p>Home visits</p><p>By arrangement</p></li></ul>",
    "<h2>Services</h2><div><h3>Weddings</h3><p>By arrangement</p></div><div><h3>Home visits</h3><p>By arrangement</p></div>",
    "<h2>Weddings</h2><p>By arrangement.</p>",
    "<h2>Weddings</h2><p>Mornings are by arrangement.</p><p>Home visits are by arrangement too.</p>"])
def test_two_services_by_arrangement_both_say_so(kept):
    assert wording.arranged_once(_section(kept)) == _section(kept)


def test_a_section_whose_words_stand_elsewhere_too_is_still_missed():
    book = '<section class="section"><div class="container"><h2>Booking</h2><p>Monday to Friday, call us. Hours by phone.</p></div></section>'
    asked = keep.Asked("make it blue", MasterPlan.model_validate(plan()))
    live = files(HERO, PRICES, book, HOURS)
    assert ("section", "Hours") in keep.lost(live, files(HERO, PRICES, book), asked, [])
    assert keep.lost(live, files(HERO, HOURS, book, PRICES), asked, []) == []  # another order


def test_two_sections_made_one_are_not_a_loss():
    asked = keep.Asked("make it blue", MasterPlan.model_validate(plan()))
    both = TEAM.replace("</div></section>", "<p>Monday to Friday 9:00 – 18:00. Children welcome. Hours. Call.</p></div></section>")
    assert keep.lost(files(HERO, TEAM, HOURS), files(HERO, both), asked, []) == []
