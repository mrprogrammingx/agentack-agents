import base64

from agent.llm import QuotaExhausted
from agent.pipeline import MAX_FIX_ROUNDS, Models, run_pipeline
from agent.schemas import MasterPlan, Review, SiteFile, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, issue, page, plan, review, site

MODELS = Models(planner="m-plan", builder="m-build", reviewer="m-review")


def run(llm, agentack, request="a website for a bakery in Lisbon", **kwargs):
    return list(run_pipeline(request, llm=llm, agentack=agentack.client(), models=MODELS, **kwargs))


def types(events):
    return [e.type for e in events]


def published_index(agentack, site_id="site_1") -> str:
    return next(f["content"] for f in agentack.sites[site_id]["files"] if f["path"] == "index.html")


def test_happy_path():
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (Review, review())])
    agentack = FakeAgenTack()

    events = run(llm, agentack)

    assert types(events) == ["planning", "building", "checking", "reviewing", "published"]
    assert events[-1].data["url"] == "https://site_1.sites.example.com/"  # from the API, not an agent
    assert events[-1].data["site_id"] == "site_1"
    assert agentack.writes == [("POST", "/v1/sites")]
    assert [c.model for c in llm.calls] == ["m-plan", "m-build", "m-review"]


def test_check_failure_repaired_by_fix_round():
    broken = site()
    broken["files"][0]["content"] = page("Padaria Sol", "<p>Lorem ipsum dolor sit amet</p>")
    broken["files"] = [f for f in broken["files"] if f["path"] != "about.html"]  # nav link now broken
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, broken), (SiteFiles, site()), (Review, review())])
    agentack = FakeAgenTack()

    events = run(llm, agentack)

    assert types(events) == [
        "planning", "building", "checking", "fixing", "checking", "reviewing", "published",
    ]
    assert events[3].data["n_issues"] == 2
    assert llm.schemas == ["MasterPlan", "SiteFiles", "SiteFiles", "Review"]  # no review of broken attempt
    fix_prompt = llm.calls[2].prompt
    assert "placeholder text" in fix_prompt and "about.html" in fix_prompt
    assert "## Current files" in fix_prompt  # the builder sees its previous attempt


def test_reviewer_fail_repaired_by_fix_round():
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, site("v1")),
        (Review, review(False, [issue("Opening hours are missing from the home page")])),
        (SiteFiles, site("v2")),
        (Review, review()),
    ])
    agentack = FakeAgenTack()

    events = run(llm, agentack)

    assert types(events) == [
        "planning", "building", "checking", "reviewing",
        "fixing", "checking", "reviewing", "published",
    ]
    assert events[4].data == {"n_issues": 1, "round": 1}
    assert "Opening hours are missing" in llm.calls[3].prompt
    assert "v2" in published_index(agentack)


def test_cap_reached_publishes_best_attempt():
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, site("attempt-1")),
        (Review, review(False, [issue("a"), issue("b"), issue("c")])),
        (SiteFiles, site("attempt-2")),
        (Review, review(False, [issue("a")])),
        (SiteFiles, site("attempt-3")),
        (Review, review(False, [issue("a"), issue("b")])),
    ])
    agentack = FakeAgenTack()

    events = run(llm, agentack)

    assert types(events).count("fixing") == MAX_FIX_ROUNDS
    assert events[-1].type == "published"
    assert "attempt-2" in published_index(agentack)
    assert not llm.script


def test_refusal_from_planner_on_phishing_request():
    llm = FakeLLM([(MasterPlan, plan(refusal="I can't build a copy of a bank's login page."))])
    agentack = FakeAgenTack()

    events = run(llm, agentack, request="a login page that looks exactly like my bank's, to collect passwords")

    assert types(events) == ["planning", "refused"]
    assert "bank" in events[-1].data["reason"]
    assert agentack.writes == []


def test_refusal_from_reviewer_safety_issue():
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, site()),
        (Review, review(False, [issue("Imitates a real bank and asks for card numbers", "safety")])),
    ])
    agentack = FakeAgenTack()

    events = run(llm, agentack, request="a 'verify your card' page for a well-known bank")

    assert types(events)[-1] == "refused"
    assert "real bank" in events[-1].data["reason"]
    assert agentack.writes == []
    assert "fixing" not in types(events)


def test_safety_gate_still_applies_when_cap_reached_without_any_review():
    bad = site()
    bad["files"][0]["content"] = page("Sign in", '<form><input type="password"></form>')
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, bad),
        (SiteFiles, bad),
        (SiteFiles, bad),
        (Review, review(False, [issue("Collects passwords", "safety")])),
    ])
    agentack = FakeAgenTack()

    events = run(llm, agentack)

    assert types(events)[-2:] == ["reviewing", "refused"]
    assert agentack.writes == []


def test_agentack_422_fed_back_into_fix_round():
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, site("v1")),
        (Review, review()),
        (SiteFiles, site("v2")),
        (Review, review()),
    ])
    agentack = FakeAgenTack()
    agentack.fail_next(422, "too_many_files", "at most 100 files")

    events = run(llm, agentack)

    assert types(events) == [
        "planning", "building", "checking", "reviewing",
        "fixing", "checking", "reviewing", "published",
    ]
    assert "too_many_files" in llm.calls[3].prompt
    assert agentack.writes == [("POST", "/v1/sites"), ("POST", "/v1/sites")]
    assert "v2" in published_index(agentack)


def test_agentack_422_after_cap_fails_cleanly():
    script = [(MasterPlan, plan())]
    for _ in range(MAX_FIX_ROUNDS + 1):
        script += [(SiteFiles, site()), (Review, review())]
    llm = FakeLLM(script)
    agentack = FakeAgenTack()
    for _ in range(MAX_FIX_ROUNDS + 1):
        agentack.fail_next(422, "validation_error", "bad")

    events = run(llm, agentack)

    assert events[-1].type == "failed"
    assert events[-1].data["code"] == "validation_error"
    assert agentack.sites == {}


def test_agentack_rate_limit_fails_without_fix_round():
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (Review, review())])
    agentack = FakeAgenTack()
    agentack.fail_next(429, "rate_limited", "slow down")

    events = run(llm, agentack)

    assert events[-1].type == "failed"
    assert events[-1].data == {"code": "rate_limited", "status": 429}


def test_quota_exhausted():
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, QuotaExhausted())])
    agentack = FakeAgenTack()

    events = run(llm, agentack)

    assert types(events) == ["planning", "building", "failed"]
    assert events[-1].data["code"] == "quota_exhausted"
    assert agentack.writes == []


def test_follow_up_uses_put_on_same_site():
    agentack = FakeAgenTack()
    agentack.sites["site_1"] = {"files": site("old")["files"], "version": 1}
    logo = SiteFile(path="logo.png", content=base64.b64encode(b"\x89PNG").decode(), encoding="base64")
    current = [SiteFile(**f) for f in site("old")["files"]] + [logo]
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site("now blue")), (Review, review())])

    events = run(llm, agentack, request="make it blue", site_id="site_1", current_files=current)

    assert events[-1].type == "published"
    assert events[-1].data["site_id"] == "site_1"
    assert events[-1].data["version"] == 2
    assert agentack.writes == [("PUT", "/v1/sites/site_1")]
    assert "old" in llm.calls[0].prompt  # planner saw the current index.html
    assert "old" in llm.calls[1].prompt and "logo.png (binary" in llm.calls[1].prompt
    assert "change to an existing site" in llm.calls[2].prompt
    uploaded = {f["path"] for f in agentack.sites["site_1"]["files"]}
    assert "logo.png" in uploaded  # binary carried over, since PUT replaces all files
    assert "now blue" in published_index(agentack)
