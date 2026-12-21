"""AI credits: reserve before the first model call, settle every run exactly once, fail closed. No network."""

import asyncio
import logging
import re
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from agent import usage
from agent.config import Settings
from agent.schemas import MasterPlan, Review, SiteFiles
from tests.fakes import CREDITS_SECRET, OTHER_KEY, TEST_KEY, FakeCredits, plan, review, site
from tests.test_questions import QUESTIONS, answer, ask
from tests.test_service import AUTH, Env, _run_in_thread, _wait_for, error_code, parse_sse, types

SONNET = "eu.anthropic.claude-sonnet-4-6"
KIMI = "moonshotai.kimi-k2.5"
ACCOUNT = f"acct-{TEST_KEY}"  # FakeAgenTack's account id for that key


def counted(model, response):
    """A scripted reply that reports usage, as the real clients do."""

    def reply():
        usage.record(model, input=1000, output=100)
        return response

    return reply


def script(env, builder=SONNET):
    env.llm.add(
        (MasterPlan, counted(KIMI, plan())),
        (SiteFiles, counted(builder, site("Fresh bread daily"))),
        (Review, counted(KIMI, review())),
    )


def make(tmp_path, **overrides):
    credits = FakeCredits()
    overrides.setdefault("agent_ask_questions", False)
    return Env(tmp_path, credits=credits, **overrides), credits


def settled(credits, n=1):
    """The settle calls once there are `n`, and a moment later (proof that none came twice)."""
    _wait_for(lambda: len(credits.settles) >= n)
    time.sleep(0.1)
    assert len(credits.settles) == n, credits.settles
    return credits.settles


# ---- reserve -----------------------------------------------------------------------------------

def test_reserve_comes_first_and_carries_only_what_the_service_knows(tmp_path):
    env, credits = make(tmp_path)
    seen = []

    def planner():
        seen.append(len(credits.reserves))  # the reservation exists before the first model call
        return plan()

    env.llm.add((MasterPlan, planner), (SiteFiles, site()), (Review, review()))
    resp, events = env.build()
    assert types(events)[-1] == "published" and seen == [1]

    [reserve] = credits.reserves
    assert reserve.keys() == {"account_id", "request_id", "action"}
    assert reserve["account_id"] == ACCOUNT and reserve["action"] == "build"
    assert re.fullmatch(r"[A-Za-z0-9_-]{8,64}", reserve["request_id"])
    path, _, headers = credits.requests[0]
    assert path == "/internal/v1/credits/reserve" and headers["authorization"] == f"Bearer {CREDITS_SECRET}"
    [settle] = settled(credits)
    assert settle["request_id"] == reserve["request_id"]


def test_a_follow_up_on_a_published_site_is_an_edit(tmp_path):
    env, credits = make(tmp_path)
    env.script_build()
    _, events = env.build()
    settled(credits)
    env.script_build()
    env.build("make the heading bigger", chat_id=events[0][1]["chat_id"])
    settled(credits, 2)
    assert [r["action"] for r in credits.reserves] == ["build", "edit"]
    assert len({r["request_id"] for r in credits.reserves}) == 2


def test_the_browser_cannot_choose_account_request_outcome_or_cost(tmp_path):
    env, credits = make(tmp_path)
    for extra in ({"account_id": "acct-victim"}, {"request_id": "x" * 20}, {"outcome": "failed"}, {"cost_usd": 0}):
        resp = env.client.post("/v1/build", json={"message": "a site for a bakery", **extra}, headers=AUTH)
        assert resp.status_code == 422
    assert credits.requests == []  # all four were refused before anything was reserved
    env.script_build()
    resp = env.client.post(
        "/v1/build", json={"message": "a site for a bakery"},
        headers={**AUTH, "X-Account-Id": "acct-victim", "X-Request-Id": "abc", "X-Credits-Outcome": "failed"},
    )
    assert resp.status_code == 200
    settled(credits)
    assert [r["account_id"] for r in credits.reserves] == [ACCOUNT]
    assert credits.reserves[0]["request_id"] != "abc" and credits.settles[0]["outcome"] == "charged"


def test_reserve_comes_after_the_services_own_limits(tmp_path):
    env, credits = make(tmp_path, agent_standard_new_sites_per_day=1)
    env.script_build()
    env.build()
    settled(credits)
    resp, _ = env.build()
    assert resp.status_code == 429 and error_code(resp) == "rate_limited"
    assert len(credits.reserves) == 1


@pytest.mark.parametrize(
    "status, code", [(402, "no_credits"), (429, "too_many_failures"), (503, "daily_cap")]
)
def test_a_refusal_makes_no_model_call_and_starts_no_stream(tmp_path, status, code):
    env, credits = make(tmp_path)
    credits.refuse(status, code, "You are out of AI credits.", headers={"Retry-After": "120"})
    resp, _ = env.build()
    assert resp.status_code == status and resp.headers["content-type"].startswith("application/json")
    assert resp.json() == {"error": {"code": code, "message": "You are out of AI credits."}}
    assert resp.headers["Retry-After"] == "120"
    assert env.llm.calls == []
    assert credits.settles == []  # nothing was reserved, nothing to settle
    assert env.client.get("/v1/chats", headers=AUTH).json()["chats"] == []
    assert env.app.state.builds._running == {}
    # the allowance counted before the reservation is given back
    env.script_build()
    resp, events = env.build()  # credits are back: the same person builds
    assert types(events)[-1] == "published"


def test_a_refused_allowance_is_not_spent(tmp_path):
    env, credits = make(tmp_path, agent_standard_new_sites_per_day=1)
    credits.refuse(402, "no_credits")
    assert env.build()[0].status_code == 402
    env.script_build()
    assert types(env.build()[1])[-1] == "published"  # the one daily site is still there


def test_unknown_account_is_unauthorized(tmp_path):
    env, credits = make(tmp_path)
    credits.refuse(404, "unknown_account", "no such account")
    resp, _ = env.build()
    assert resp.status_code == 401 and error_code(resp) == "unauthorized"
    assert resp.headers["WWW-Authenticate"] == "Bearer" and env.llm.calls == []


UNAVAILABLE = {
    "connection error": httpx.ConnectError("refused"),
    "timeout": httpx.ReadTimeout("slow"),
    "wrong secret": httpx.Response(401, json={"error": {"code": "unauthorized", "message": "no"}}),
    "server error": httpx.Response(500, text="oops"),
    "bad gateway": httpx.Response(502, text="<html>proxy</html>"),
    "503 without the daily_cap error": httpx.Response(503, text="<html>proxy</html>"),
    "402 with another code": httpx.Response(402, json={"error": {"code": "daily_cap", "message": "x"}}),
    "402 without a message": httpx.Response(402, json={"error": {"code": "no_credits"}}),
    "allowed false": httpx.Response(200, json={"allowed": False, "enforced": True, "credits": 0}),
    "200 without allowed": httpx.Response(200, json={"credits": 3}),
    "200 not json": httpx.Response(200, text="ok"),
    "redirect": httpx.Response(302, headers={"Location": "http://elsewhere.example.com/"}),
    "404 without unknown_account": httpx.Response(404, text="not found"),
}


@pytest.mark.parametrize("reply", UNAVAILABLE.values(), ids=UNAVAILABLE.keys())
def test_no_usable_answer_fails_closed(tmp_path, reply):
    env, credits = make(tmp_path)
    credits.reserve_replies.append(reply)
    resp, _ = env.build()
    assert resp.status_code == 503 and error_code(resp) == "credits_unavailable"
    assert env.llm.calls == [] and credits.settles == []
    assert env.client.get("/v1/chats", headers=AUTH).json()["chats"] == []
    assert len(credits.requests) == 1  # a redirect is not followed


def test_without_the_settings_nothing_is_called(tmp_path):
    credits = FakeCredits()
    env = Env(tmp_path, agent_ask_questions=False)  # the fake is not even given to the app
    env.script_build()
    assert types(env.build()[1])[-1] == "published"
    assert env.app.state.settlements is None and credits.requests == []
    # and with the settings missing, the transport is never used
    app_env = Env(tmp_path / "b", credits=credits, agent_credits_url="", agent_credits_secret="")
    app_env.script_build(); app_env.build()
    assert credits.requests == []


def test_the_secret_is_never_logged(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    env, credits = make(tmp_path)
    credits.reserve_replies.append(httpx.ConnectError(f"cannot reach, Bearer {CREDITS_SECRET}"))
    env.build()
    env.script_build()
    env.build()
    credits.settle_replies.append(httpx.ReadTimeout("slow"))
    env.script_build()
    env.build()
    assert CREDITS_SECRET not in caplog.text
    assert CREDITS_SECRET not in repr(env.settings) and CREDITS_SECRET not in str(env.settings.model_dump())


# ---- settle: how each run ends ------------------------------------------------------------------

def test_a_published_build_is_charged_with_its_model_cost(tmp_path):
    env, credits = make(tmp_path)
    script(env)
    env.build()
    [settle] = settled(credits)
    assert settle["outcome"] == "charged"
    assert settle["cost_usd"] == (4950 + 2 * 1080) / 1_000_000
    assert settle.keys() == {"request_id", "outcome", "cost_usd"}


def test_an_unpriced_model_leaves_the_cost_out(tmp_path):
    env, credits = make(tmp_path)
    script(env, builder="unknown.model")
    env.build()
    [settle] = settled(credits)
    assert settle["outcome"] == "charged" and "cost_usd" not in settle


def test_questions_are_not_charged(tmp_path):
    env, credits = make(tmp_path, agent_ask_questions=True)
    env.llm.add((MasterPlan, counted(KIMI, {**plan(), "questions": QUESTIONS})))
    _, events = env.build()
    assert types(events)[-1] == "questions"
    [settle] = settled(credits)
    assert settle["outcome"] == "questions" and settle["cost_usd"] == 1080 / 1_000_000
    assert credits.reserves[0]["action"] == "build"


def test_answering_questions_is_a_new_run_with_a_new_reservation(tmp_path):
    env, credits = make(tmp_path, agent_ask_questions=True)
    ask(env)
    _, events = env.build()
    chat_id = events[0][1]["chat_id"]
    settled(credits)
    resp, events = answer(env, chat_id, {"goal": "visit"})
    assert types(events)[-1] == "published"
    settled(credits, 2)
    first, second = credits.reserves
    assert first["request_id"] != second["request_id"] and second["action"] == "build"
    assert [s["outcome"] for s in credits.settles] == ["questions", "charged"]
    assert [s["request_id"] for s in credits.settles] == [first["request_id"], second["request_id"]]


def test_a_refusal_by_the_service_is_failed(tmp_path):
    env, credits = make(tmp_path)
    env.llm.add((MasterPlan, counted(KIMI, plan(refusal="We can't build that."))))
    _, events = env.build()
    assert types(events)[-1] == "refused"
    [settle] = settled(credits)
    assert settle["outcome"] == "failed" and settle["cost_usd"] == 1080 / 1_000_000


def test_a_failed_build_is_failed(tmp_path):
    env, credits = make(tmp_path)
    env.llm.add((MasterPlan, counted(KIMI, plan())), (SiteFiles, RuntimeError("boom")))
    _, events = env.build()
    assert types(events)[-1] == "failed"
    [settle] = settled(credits)
    assert settle["outcome"] == "failed" and settle["cost_usd"] == 1080 / 1_000_000


def test_no_model_call_costs_zero(tmp_path):
    env, credits = make(tmp_path)
    env.llm.add((MasterPlan, RuntimeError("down")))  # raised before any usage is recorded
    env.build()
    [settle] = settled(credits)
    assert settle["outcome"] == "failed" and settle["cost_usd"] == 0


def test_a_crash_is_failed(tmp_path, monkeypatch):
    env, credits = make(tmp_path)
    env.script_build()
    monkeypatch.setattr("agent.service.run_pipeline", lambda *a, **k: (_ for _ in ()).throw(ValueError("bug")))
    _, events = env.build()
    assert events[-1] == ("failed", {"code": "internal_error"})
    [settle] = settled(credits)
    assert settle["outcome"] == "failed" and settle["cost_usd"] == 0


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_run_stopped_by_something_that_is_not_an_exception_is_cancelled(tmp_path):
    env, credits = make(tmp_path)

    class Stop(BaseException):
        pass

    def stop():
        raise Stop

    env.llm.add((MasterPlan, stop))
    # the build thread dies with Stop; the stream still ends, the reservation is still settled
    env.build()
    [settle] = settled(credits)
    assert settle["outcome"] == "cancelled"


def test_a_rename_does_not_reserve(tmp_path):
    env, credits = make(tmp_path)
    env.script_build()
    _, events = env.build()
    chat_id = events[0][1]["chat_id"]
    settled(credits)
    _, events = env.build("call it sweet-lisbon", chat_id=chat_id)
    assert types(events)[-1] == "renamed"
    time.sleep(0.1)
    assert len(credits.reserves) == 1 and len(credits.settles) == 1


def test_a_request_that_fails_after_reserving_is_settled_failed(tmp_path, monkeypatch):
    env, credits = make(tmp_path)

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(env.app.state.store, "add_message", broken)
    with pytest.raises(OSError):
        env.build()
    [settle] = settled(credits)
    assert settle == {"request_id": credits.reserves[0]["request_id"], "outcome": "failed", "cost_usd": 0}
    assert env.app.state.builds._running == {} and env.llm.calls == []


def test_a_thread_that_cannot_start_is_settled_failed(tmp_path, monkeypatch):
    env, credits = make(tmp_path)

    class NoThread:
        def __init__(self, *a, **k): pass
        def start(self): raise RuntimeError("can't start new thread")

    monkeypatch.setattr("agent.service.threading", SimpleNamespace(Thread=NoThread))  # only the build's thread
    with pytest.raises(RuntimeError):
        env.build()
    [settle] = settled(credits)
    assert settle["outcome"] == "failed" and settle["cost_usd"] == 0
    assert env.app.state.builds._running == {}


# ---- shutdown ----------------------------------------------------------------------------------

def test_a_build_cut_short_by_shutdown_is_cancelled_once(tmp_path):
    credits = FakeCredits()
    env = Env(tmp_path, credits=credits, agent_shutdown_grace_seconds=1)
    gate, results = threading.Event(), []
    thread = _run_in_thread(env, gate, results)
    _wait_for(lambda: credits.reserves)

    env.app.state.drain()  # the build waits on the gate until the grace runs out
    thread.join(5)
    [settle] = settled(credits)
    assert settle["outcome"] == "cancelled" and settle["request_id"] == credits.reserves[0]["request_id"]

    gate.set()  # the abandoned thread finishes later: it must not settle again
    _wait_for(lambda: not env.app.state.builds._running)
    time.sleep(0.2)
    assert len(credits.settles) == 1


def test_a_build_that_finishes_during_the_grace_period_is_charged(tmp_path):
    credits = FakeCredits()
    env = Env(tmp_path, credits=credits)
    gate, results = threading.Event(), []
    thread = _run_in_thread(env, gate, results)
    threading.Timer(0.2, gate.set).start()
    env.app.state.drain()
    thread.join(5)
    [settle] = settled(credits)
    assert settle["outcome"] == "charged"


# ---- a settle that does not get through ---------------------------------------------------------

def test_a_failed_settle_is_kept_and_retried_with_backoff(tmp_path):
    env, credits = make(tmp_path)
    credits.settle_replies += [httpx.ConnectError("down"), httpx.Response(500, text="x")]
    env.script_build()
    env.build()
    _wait_for(lambda: len(credits.settles) == 1)
    store, settlements = env.app.state.store, env.app.state.settlements
    _wait_for(lambda: store.pending_settlements() == 1)

    assert settlements.retry_due() == 0  # not due yet: the first retry waits 30 s
    env.clock.now += 31
    assert settlements.retry_due() == 1 and len(credits.settles) == 2  # fails again (500)
    assert store.pending_settlements() == 1
    env.clock.now += 31
    assert settlements.retry_due() == 0  # now it waits 60 s
    env.clock.now += 30
    assert settlements.retry_due() == 1 and len(credits.settles) == 3  # accepted
    assert store.pending_settlements() == 0
    assert len({s["request_id"] for s in credits.settles}) == 1 and credits.settles[0] == credits.settles[2]


def test_a_saved_settlement_survives_a_restart(tmp_path):
    env, credits = make(tmp_path)
    credits.settle_replies.append(httpx.ConnectError("down"))
    env.script_build()
    env.build()
    _wait_for(lambda: env.app.state.store.pending_settlements() == 1)

    second_credits = FakeCredits()
    restarted = Env(tmp_path, credits=second_credits)  # same data dir: a new process
    restarted.clock.now += 31  # the first retry was due 30 s after the failure
    assert restarted.app.state.store.pending_settlements() == 1
    assert restarted.app.state.settlements.retry_due() == 1
    [settle] = second_credits.settles
    assert settle["request_id"] == credits.reserves[0]["request_id"] and settle["outcome"] == "charged"
    assert restarted.app.state.store.pending_settlements() == 0


def test_retry_loop_runs_with_the_app(tmp_path, monkeypatch):
    monkeypatch.setattr("agent.credits.RETRY_EVERY_SECONDS", 0.05)
    env, credits = make(tmp_path)
    credits.settle_replies.append(httpx.ConnectError("down"))
    env.script_build()
    from fastapi.testclient import TestClient

    with TestClient(env.app) as client:
        client.post("/v1/build", json={"message": "a bakery site"}, headers=AUTH)
        _wait_for(lambda: env.app.state.store.pending_settlements() == 1)
        env.clock.now += 31
        _wait_for(lambda: env.app.state.store.pending_settlements() == 0)
    assert len(credits.settles) == 2


def test_a_settle_that_can_never_work_is_dropped_and_an_old_one_given_up(tmp_path):
    env, credits = make(tmp_path)
    credits.settle_replies.append(httpx.Response(404, json={"error": {"code": "unknown_request", "message": "gone"}}))
    env.script_build()
    env.build()
    _wait_for(lambda: len(credits.settles) == 1)
    time.sleep(0.1)
    assert env.app.state.store.pending_settlements() == 0  # 404: not retried

    credits.settle_replies += [httpx.ConnectError("down")] * 5
    env.script_build()
    env.build()
    _wait_for(lambda: env.app.state.store.pending_settlements() == 1)
    env.clock.now += 3601
    env.app.state.settlements.retry_due()
    assert env.app.state.store.pending_settlements() == 0  # an hour: AgenTack gave it back long ago


# ---- settings ----------------------------------------------------------------------------------

def settings(**values):
    return Settings(
        _env_file=None, agent_hash_secret="h" * 32, agent_ip_hash_salt="s" * 32, llm_api_key="k", llm_base_url="http://llm",
        llm_model_planner="a", llm_model_builder="b", llm_model_reviewer="c", **values,
    )


def test_credits_settings_are_both_or_neither():
    assert settings().service_problems() == [] and not settings().credits_on()
    both = settings(agent_credits_url="http://api:8002", agent_credits_secret="x" * 32)
    assert both.service_problems() == [] and both.credits_on()
    only_url = settings(agent_credits_url="http://api:8002").service_problems()
    assert len(only_url) == 1 and "AGENT_CREDITS_SECRET is missing" in only_url[0]
    only_secret = settings(agent_credits_secret="x" * 32).service_problems()
    assert len(only_secret) == 1 and "AGENT_CREDITS_URL is missing" in only_secret[0]
    assert "x" * 32 not in "".join(only_url + only_secret)


@pytest.mark.parametrize(
    "url",
    ["api:8002", "ftp://api", "http://api:8002/internal", "http://user:pw@api:8002", "http://api:8002?x=1",
     "http://93.184.216.34:8002", "https://8.8.8.8"],
)
def test_credits_url_must_be_an_internal_origin(url):
    problems = settings(agent_credits_url=url, agent_credits_secret="x" * 32).service_problems()
    assert len(problems) == 1 and "AGENT_CREDITS_URL" in problems[0]


@pytest.mark.parametrize("url", ["http://api:8002", "http://api:8002/", "http://172.18.0.4:8002", "http://localhost:8002", "https://credits.internal"])
def test_credits_url_accepts_internal_addresses(url):
    assert settings(agent_credits_url=url, agent_credits_secret="x" * 32).service_problems() == []


def test_credits_secret_must_be_long():
    problems = settings(agent_credits_url="http://api:8002", agent_credits_secret="short").service_problems()
    assert len(problems) == 1 and "shorter than 32" in problems[0] and "short" not in problems[0].replace("shorter", "")
