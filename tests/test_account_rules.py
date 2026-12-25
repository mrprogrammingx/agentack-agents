"""What an account may publish: AgenTack's own numbers, checked on the exact files, and refusals told as they are."""

import logging

import pytest

from agent import checks
from agent.agents import planner
from agent.autofix import autofix
from agent.checks import AccountRulesMissing, limits_from, site_room, upload_problems
from agent.pipeline import Models, run_pipeline
from agent.schemas import MasterPlan, Review, SiteFile, SiteFiles
from tests.fakes import FREE_LIMITS, TEST_KEY, FakeAgenTack, FakeLLM, account_json, guest_site, page, plan, review, site
from tests.test_questions import NAME_Q, ask
from tests.test_service import AUTH, Env

MODELS = Models(planner="p", builder="b", reviewer="r")


def html(body: str) -> list[SiteFile]:
    return [SiteFile(path="index.html", content=f"<!doctype html><html><head></head><body>{body}</body></html>")]


def run(llm, agentack, limits=FREE_LIMITS, **kw):
    return list(run_pipeline("a website for a bakery", llm=llm, agentack=agentack.client(), models=MODELS, limits=limits, **kw))


# ---- the rules come from the account ---------------------------------------------------------------------------

def test_a_free_accounts_limits_are_what_agentack_says_today():
    account = account_json("kept")
    account["uploads"].update(max_files=7, max_file_bytes=1000, max_site_bytes=9000, file_types=["html", "css"])
    got = limits_from(account)
    assert (got.max_files, got.max_file_bytes, got.max_site_bytes, got.extensions) == (7, 1000, 9000, {"html", "css"})
    assert got.trial_rules and "At most 7 files" in got.describe() and "No .svg files" in got.describe()


@pytest.mark.parametrize("uploads", [None, {}, {"max_files": 20}, {"max_files": "20", "max_file_bytes": 1, "max_site_bytes": 1, "file_types": ["html"]}])
def test_without_its_rules_a_free_build_does_not_start(tmp_path, uploads):
    with pytest.raises(AccountRulesMissing):
        limits_from({"kind": "kept", "uploads": uploads})
    env = Env(tmp_path, keys={TEST_KEY: "kept"})
    env.agentack.account = {"uploads": uploads}
    resp = env.client.post("/v1/build", json={"message": "a bakery"}, headers=AUTH)
    assert (resp.status_code, resp.json()["error"]["code"]) == (502, "agentack_unavailable") and not env.llm.calls


def test_pro_and_scale_have_room_for_what_their_plan_says():
    pro, scale = limits_from(account_json("standard")), limits_from(account_json("standard", plan="scale"))
    assert (pro.max_files, scale.max_files) == (100, 250) and scale.max_site_bytes > 4 * pro.max_site_bytes
    assert not pro.trial_rules and "js" in pro.extensions


@pytest.mark.parametrize("body, tag", [
    ("<script>1</script>", "<script>"), ('<script type="application/ld+json">{}</script>', "<script>"), ("<form></form>", "<form>"),
    ("<iframe></iframe>", "<iframe>"), ("<object></object>", "<object>"), ("<embed>", "<embed>"), ("<applet></applet>", "<applet>"),
    ('<input type="password">', "a password"), ('<input autocomplete="cc-number">', "a password"),
    ('<meta http-equiv="Refresh" content="0;url=/">', "refresh"), ('<meta charset="latin1">', "charset"),
    ("<template><form></form></template>", "<form>"),
])
def test_what_a_free_site_may_not_hold(body, tag):
    assert any(tag in i.detail for i in upload_problems(html(body), FREE_LIMITS))
    assert not upload_problems(html(body), checks.PAID_LIMITS)


def test_names_that_are_one_file_to_agentack():
    two = [SiteFile(path=p, content="x") for p in ("index.html", "Menu.html", "menu.html")]
    assert any("duplicate" in i.detail for i in upload_problems(two))
    assert any("duplicate" in i.detail for i in upload_problems([SiteFile(path=p, content="x") for p in ("index.html", "a.txt", "a.txt/b.txt")]))


# ---- told to every agent, and kept in code -----------------------------------------------------------------------

def test_every_agent_hears_the_rules_before_it_starts():
    llm, agentack = FakeLLM([(MasterPlan, plan()), (SiteFiles, guest_site()), (Review, review())]), FakeAgenTack()
    assert run(llm, agentack)[-1].type == "published"
    for call in llm.calls:
        assert "## Account limits" in call.prompt and "no <form>" in call.prompt and 'http-equiv="refresh"' in call.prompt, call.schema
    llm = FakeLLM([(MasterPlan, plan())])
    planner.revise(llm, "p", "a bakery", MasterPlan.model_validate(plan()), [], limits=FREE_LIMITS)
    assert "## Account limits" in llm.calls[0].prompt


def test_a_new_free_site_loses_its_scripts_in_code_not_in_a_fix_round():
    llm, agentack = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (Review, review())]), FakeAgenTack()
    assert run(llm, agentack)[-1].type == "published"
    files = {f["path"]: f["content"] for f in agentack.sites["site_1"]["files"]}
    assert "script.js" not in files and "<script" not in files["index.html"] and "favicon.svg" in files


def test_structured_data_from_a_pro_time_goes_when_the_account_is_free():
    block = '<script type="application/ld+json" id="agentack-ld">{}</script>'
    own = '<script src="script.js" defer></script>'
    out, _ = autofix(html(block + own), site_name="A", logos=set(), uploaded=set(), allow_scripts=False)
    [base_less] = [f for f in out if f.path == "index.html"]
    assert own in base_less.content  # a person's own script on an existing site is never dropped without a word
    from agent.pipeline import base_css

    out, _ = autofix([*html(block + own), base_css()], site_name="A", logos=set(), uploaded=set(), allow_scripts=False)
    assert "agentack-ld" not in out[0].content and own in out[0].content


# ---- the last check ----------------------------------------------------------------------------------------------

def spoil(files, pages):
    """A drawn check that breaks a rule: what any step after the code checks could do."""
    from agent.render import Drawn

    return Drawn([f.model_copy(update={"content": f.content.replace("</body>", '<form><input type="password"></form></body>')}) if f.path == "index.html" else f
                  for f in files], [])


def test_the_exact_final_files_are_checked_and_never_sent_when_agentack_would_refuse_them(caplog):
    caplog.set_level(logging.WARNING)
    built = guest_site()
    llm = FakeLLM([(MasterPlan, plan()), *[(SiteFiles, built), (Review, review())] * 3])
    agentack = FakeAgenTack()
    events = run(llm, agentack, draw=spoil)
    assert events[-1].type == "failed" and events[-1].data["code"] == "trial_limit" and "<form>" in events[-1].data["reason"]
    assert "status" not in events[-1].data and not agentack.writes
    assert [e.type for e in events].count("fixing") == 2 and "pipeline.final_check" in caplog.text


def test_an_attempt_agentack_would_refuse_is_never_the_best_one():
    bad = guest_site()
    bad["files"][0]["content"] = page("Padaria Sol", '<form><input type="password"></form>').replace('<script src="script.js" defer></script>', "")
    agentack = FakeAgenTack()
    events = run(FakeLLM([(MasterPlan, plan()), *[(SiteFiles, bad)] * 3]), agentack)
    assert events[-1].data["code"] == "trial_limit" and "index.html: uses <form>" in events[-1].data["reason"] and not agentack.writes


# ---- a full account ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind, scale, limit", [("trial", None, 3), ("kept", None, 3), ("standard", None, 10), ("standard", "scale", 30)])
def test_a_full_account_stops_before_any_model_call_and_can_still_change_its_sites(tmp_path, kind, scale, limit):
    env = Env(tmp_path, keys={TEST_KEY: kind}, agent_guest_builds=True)
    env.llm.add((MasterPlan, plan()), (SiteFiles, guest_site()), (Review, review()))
    _, events = env.build()
    chat = events[0][1]["chat_id"]
    env.agentack.account = account_json(kind, plan=scale, used=limit)
    before = len(env.llm.calls)
    resp = env.client.post("/v1/build", json={"message": "another site"}, headers=AUTH)
    assert (resp.status_code, resp.json()["error"]["code"]) == (403, "site_limit") and len(env.llm.calls) == before
    assert len(env.client.get("/v1/chats", headers=AUTH).json()["chats"]) == 1  # nothing was saved for it
    env.llm.add((MasterPlan, plan()), (SiteFiles, guest_site("New words")), (Review, review()))
    _, events = env.build(message="change the words", chat_id=chat)
    assert events[-1][0] == "published" and events[-1][1]["version"] == 2
    resp = env.client.post("/v1/build", json={"message": "call it new-name", "chat_id": chat}, headers=AUTH)
    assert "renamed" in resp.text


def test_answers_wait_until_there_is_room(tmp_path):
    env = Env(tmp_path)
    ask(env, [NAME_Q])
    _, events = env.build(message="a website for my bakery")
    chat = events[0][1]["chat_id"]
    env.agentack.account = account_json("standard", used=10)
    calls = len(env.llm.calls)
    resp = env.client.post("/v1/build", json={"chat_id": chat, "answers": "skip"}, headers=AUTH)
    assert resp.json()["error"]["code"] == "site_limit" and len(env.llm.calls) == calls
    assert env.client.get(f"/v1/chats/{chat}", headers=AUTH).json()["questions"]


def test_a_guest_without_updates_left_pays_for_no_model_call(tmp_path):
    env = Env(tmp_path, keys={TEST_KEY: "trial"}, agent_guest_builds=True)
    env.llm.add((MasterPlan, plan()), (SiteFiles, guest_site()), (Review, review()))
    _, events = env.build()
    env.agentack.account = account_json("trial", updates=10)
    calls = len(env.llm.calls)
    resp = env.client.post("/v1/build", json={"message": "bluer", "chat_id": events[0][1]["chat_id"]}, headers=AUTH)
    assert (resp.status_code, resp.json()["error"]["code"]) == (403, "update_limit") and len(env.llm.calls) == calls


def test_an_account_without_a_site_count_is_not_held_back():
    assert site_room({}) and site_room({"sites": {"used": 5, "limit": None}}) and not site_room({"sites": {"used": 3, "limit": 3}})


# ---- refusals ----------------------------------------------------------------------------------------------------

GUEST_FULL = "this key can have at most 3 sites and has 3; delete one to publish another. Permanent keys don't have this limit."
GUEST_UPDATES = "this key can update its sites at most 10 times and has used all of them. Permanent keys don't have this limit."


@pytest.mark.parametrize("message, reason, code", [
    (GUEST_FULL, "", "site_limit"), ("Full.", "site_limit", "site_limit"), (GUEST_UPDATES, "", "update_limit"),
])
def test_a_full_account_is_never_sent_to_a_fix_round(message, reason, code):
    llm, agentack = FakeLLM([(MasterPlan, plan()), (SiteFiles, guest_site()), (Review, review())]), FakeAgenTack()
    agentack.fail_next(422, "trial_limit", message, reason)
    assert run(llm, agentack)[-1].data == {"code": code, "status": 422, "reason": message} and len(agentack.writes) == 1


def test_the_exact_reason_is_logged_and_sent(caplog):
    caplog.set_level(logging.WARNING)
    said = "'logo.svg': this SVG file can't be used: it has more than 20000 elements. Simplify the drawing. Nothing was published."
    llm = FakeLLM([(MasterPlan, plan()), *[(SiteFiles, guest_site()), (Review, review())] * 3])
    agentack = FakeAgenTack()
    for _ in range(4):  # with a name, without it, and after each of the two fix rounds
        agentack.fail_next(422, "trial_limit", said, "svg")
    events = run(llm, agentack)
    assert events[-1].data == {"code": "trial_limit", "status": 422, "reason": said}
    assert f"code=trial_limit rule=svg reason={said}" in caplog.text
