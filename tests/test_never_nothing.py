"""A limit reached once a page exists never leaves the visitor with nothing; and only real faults cost a second round."""

from agent import pipeline
from agent.llm import LimitReached
from agent.schemas import Issue, MasterPlan, Review, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, issue, page, plan, review, site
from tests.test_pipeline import run, types

FAULT = issue("The page does not give the price the owner named")


def limit():
    raise LimitReached()


def published(events, agentack):
    assert types(events)[-1] == "published", [(e.type, e.data) for e in events][-3:]
    assert agentack.writes == [("POST", "/v1/sites")]
    return agentack.sites["site_1"]["files"]


def test_limit_before_a_repair_round_starts():
    llm, agentack = FakeLLM([(MasterPlan, plan()), (SiteFiles, site("v1")), (Review, review(False, [FAULT]))]), FakeAgenTack()
    events = run(llm, agentack, repair_seconds=0)
    published(events, agentack)
    assert "fixing" not in types(events) and llm.schemas == ["MasterPlan", "SiteFiles", "Review"]


def test_limit_during_the_repair_round():
    llm, agentack = FakeLLM([(MasterPlan, plan()), (SiteFiles, site("v1")), (Review, review(False, [FAULT])), (SiteFiles, limit)]), FakeAgenTack()
    events = run(llm, agentack)
    assert any("v1" in f["content"] for f in published(events, agentack) if f["path"] == "index.html")


def test_limit_after_the_repair_round_built_but_before_its_review():
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site("v1")), (Review, review(False, [FAULT])), (SiteFiles, site("v2")), (Review, limit)])
    agentack = FakeAgenTack()
    published(run(llm, agentack), agentack)


def test_limit_at_the_first_review_still_has_the_safety_check():
    llm, agentack = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (Review, limit), (Review, review())]), FakeAgenTack()
    published(run(llm, agentack), agentack)
    assert llm.schemas == ["MasterPlan", "SiteFiles", "Review", "Review"]


def test_no_page_yet_or_no_safety_answer_is_still_an_error():
    for script in ([(MasterPlan, plan()), (SiteFiles, limit)], [(MasterPlan, plan()), (SiteFiles, site()), (Review, limit), (Review, limit)]):
        events = run(FakeLLM(script), agentack := FakeAgenTack())
        assert types(events)[-1] == "failed" and events[-1].data == {"code": "build_limit"} and not agentack.writes


def test_only_real_faults_pay_for_a_round():
    assert pipeline.MAX_FIX_ROUNDS == 1
    for detail in ("The dark band uses the cinnamon roll photo which also appears in the menu", "Dogs welcome shows desserts instead of a photo of a dog",
                   "The section 'fresh-now' contains only a heading and paragraph: no tiles, no product cards, no images",
                   "Opening hours are shown in two places on index.html", "The hero shows a bouquet photo instead of flowers being arranged"):
        assert not pipeline.worth_a_round(Issue(category="quality", path="index.html", detail=detail)), detail
    for category, detail in (("broken", "the picture overlaps the words"), ("safety", "asks for a password"), ("request", "contact.html is missing"),
                             ("quality", "The page does not give the price the owner named"), ("consistency", "The hours say 8:00 but the owner said 7:00"),
                             ("agentack", "Upload rejected")):
        assert pipeline.worth_a_round(Issue(category=category, path="index.html", detail=detail)), detail
