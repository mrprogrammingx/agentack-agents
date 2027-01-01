"""The FastAPI service: SSE, chats, auth, limits, disconnects, secrecy, retention, CORS. No network."""

import asyncio
import json
import logging
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent.agents import builder as builder_agent
from agent.config import Settings
from agent.limits import hmac_hex, seconds_to_midnight
from agent.llm import QuotaExhausted
from agent.pipeline import LLMs
from agent.schemas import MasterPlan, Review, SafetyCheck, SiteFiles
from agent.service import DB_FILE, create_app
from tests.fakes import (
    CREDITS_SECRET,
    CREDITS_URL,
    OTHER_KEY,
    TEST_KEY,
    TEST_TOKEN,
    FakeAgenTack,
    FakeLLM,
    guest_site,
    plan,
    review,
    site,
)

AUTH = {"Authorization": f"Bearer {TEST_KEY}"}
OTHER = {"Authorization": f"Bearer {OTHER_KEY}"}
START = 1_780_000_000.0  # a fixed moment, mid-day UTC


class Clock:
    def __init__(self, now: float = START):
        self.now = now

    def __call__(self) -> float:
        return self.now


class Env:
    def __init__(self, tmp_path: Path, keys=None, accounts=None, credits=None, screenshot_client=None, **overrides):
        values = dict(
            agent_data_dir=str(tmp_path),
            agent_hash_secret="test-hash-secret",
            agent_ip_hash_salt="test-ip-salt",
            agent_client_ip_header="CF-Connecting-IP",
            agent_sse_ping_seconds=0.05,
            agent_food_design=False,  # the scripts here are a Builder's; tests/test_food_build.py has the food design
            llm_model_planner="m-plan",
            llm_model_builder="m-build",
            llm_model_reviewer="m-review",
        )
        if credits is not None:  # a FakeCredits: AI credits on
            values.update(agent_credits_url=CREDITS_URL, agent_credits_secret=CREDITS_SECRET)
        values.update(overrides)
        self.settings = Settings(_env_file=None, **values)
        self.llm = FakeLLM()
        self.agentack = FakeAgenTack(keys, accounts)
        self.clock = Clock()
        self.app = create_app(
            self.settings,
            llms=LLMs(self.llm, self.llm, self.llm),
            agentack_transport=self.agentack.transport(),
            clock=self.clock,
            credits_transport=credits.transport() if credits is not None else None,
            screenshot_client=screenshot_client,
        )
        self.client = TestClient(self.app)
        self.db_path = tmp_path / DB_FILE

    def script_build(self, marker: str = "Fresh bread daily", guest: bool = False, **plan_overrides) -> None:
        files = guest_site(marker) if guest else site(marker)
        self.llm.add((MasterPlan, plan(**plan_overrides)), (SiteFiles, files), (Review, review()))

    def build(self, message: str = "a website for Padaria Sol, a bakery in Lisbon", chat_id=None, headers=AUTH, ip="203.0.113.7"):
        resp = self.client.post(
            "/v1/build",
            json={"message": message, "chat_id": chat_id},
            headers={**headers, "CF-Connecting-IP": ip},
        )
        return resp, parse_sse(resp.text) if resp.status_code == 200 else None


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def parse_sse(text: str) -> list[tuple[str, dict]]:
    """Events as (type, data); ping comments as ("ping", {})."""
    events = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        if block.startswith(": ping"):
            events.append(("ping", {}))
            continue
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


def types(events, pings=False):
    return [t for t, _ in events if pings or t != "ping"]


def error_code(resp) -> str:
    return resp.json()["error"]["code"]


# ---- SSE ---------------------------------------------------------------------------------------

def test_full_build_event_order(env):
    env.script_build()
    resp, events = env.build()

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert types(events) == [
        "chat", "planning", "plan", "building", "file", "file", "file", "file", "preview",
        "checking", "checks", "reviewing", "review", "summary", "preview", "published",
    ]
    chat_id = events[0][1]["chat_id"]
    assert len(chat_id) >= 30  # random, not guessable
    published = events[-1][1]
    assert published == {"url": "https://padaria-sol.sites.example.com/", "site_id": "site_1", "version": 1}

    chat = env.client.get(f"/v1/chats/{chat_id}", headers=AUTH).json()
    assert chat["site"] == {"id": "site_1", "url": published["url"], "version": 1}
    assert chat["build"] == {"running": False}
    assert [m["role"] for m in chat["messages"]] == ["user", "service", "service"]
    assert chat["messages"][0]["text"] == "a website for Padaria Sol, a bakery in Lisbon"


def test_sse_headers_for_cloudflare(env):
    """Nothing between the service and the browser may cache, compress or buffer the stream."""
    env.script_build()
    resp, _ = env.build()
    assert resp.headers["content-type"].startswith("text/event-stream")
    cache = {d.strip() for d in resp.headers["cache-control"].split(",")}
    assert {"no-cache", "no-transform"} <= cache
    assert resp.headers["x-accel-buffering"] == "no"
    assert "content-encoding" not in resp.headers
    assert "content-length" not in resp.headers  # streamed, not buffered into one body


def test_ping_every_15_seconds_by_default():
    assert Settings(_env_file=None).agent_sse_ping_seconds == 15


def test_ping_comments_while_quiet(env):
    def slow_site():
        time.sleep(0.3)
        return site()

    env.llm.add((MasterPlan, plan()), (SiteFiles, slow_site), (Review, review()))
    _, events = env.build()

    assert events[0][0] == "chat"
    all_types = types(events, pings=True)
    assert all_types.count("ping") >= 2
    assert all_types.index("ping") > all_types.index("building")
    assert types(events)[-1] == "published"


# ---- chats: follow-ups and renames -------------------------------------------------------------

def test_follow_up_in_chat_puts_to_same_site(env):
    env.script_build("old")
    _, events = env.build()
    chat_id = events[0][1]["chat_id"]

    env.script_build("now blue")
    resp, events = env.build("make it blue", chat_id=chat_id)

    assert resp.status_code == 200
    assert events[0][1] == {"chat_id": chat_id}
    assert events[-1] == (
        "published",
        {"url": "https://padaria-sol.sites.example.com/", "site_id": "site_1", "version": 2},
    )
    assert env.agentack.writes == [("POST", "/v1/sites"), ("PUT", "/v1/sites/site_1")]
    assert "old" in env.llm.calls[4].prompt  # the builder got the chat's current files
    chat = env.client.get(f"/v1/chats/{chat_id}", headers=AUTH).json()
    assert chat["site"]["version"] == 2
    # Each build: the person's message, the honest summary, then "Published version n".
    assert [m["role"] for m in chat["messages"]] == ["user", "service", "service", "user", "service", "service"]


def test_rename_only_follow_up_patches_without_llm(env):
    env.script_build()
    _, events = env.build()
    chat_id = events[0][1]["chat_id"]
    calls_before = len(env.llm.calls)

    _, events = env.build("call it sweet-lisbon", chat_id=chat_id)

    assert types(events) == ["chat", "renamed"]
    assert events[-1][1]["url"] == "https://sweet-lisbon.sites.example.com/"
    assert len(env.llm.calls) == calls_before
    assert env.agentack.requests[-1][0] == "PATCH"
    chat = env.client.get(f"/v1/chats/{chat_id}", headers=AUTH).json()
    assert chat["site"]["url"] == "https://sweet-lisbon.sites.example.com/"


def test_refused_name_publishes_again_without_name(env):
    env.agentack.taken_names.add("padaria-sol")
    env.script_build()
    _, events = env.build()

    assert events[-1] == ("published", {"url": "https://site_1.sites.example.com/", "site_id": "site_1", "version": 1})
    names = [body.get("name") for method, _, body in env.agentack.requests if method == "POST"]
    assert names == ["padaria-sol", None]


# ---- auth --------------------------------------------------------------------------------------

def test_no_key(env):
    resp = env.client.post("/v1/build", json={"message": "hi"})
    assert resp.status_code == 401
    assert resp.json() == {"error": {"code": "unauthorized", "message": "send your AgenTack API key as a Bearer token"}}
    assert env.client.get("/v1/chats/abc").status_code == 401


def test_bad_key(env):
    resp, _ = env.build(headers={"Authorization": "Bearer not-a-key"})
    assert resp.status_code == 401
    assert error_code(resp) == "unauthorized"
    assert env.llm.calls == []


def test_someone_elses_chat_is_not_found(env):
    env.script_build()
    _, events = env.build()
    chat_id = events[0][1]["chat_id"]

    assert env.client.get(f"/v1/chats/{chat_id}", headers=OTHER).status_code == 404
    resp, _ = env.build("make it blue", chat_id=chat_id, headers=OTHER)
    assert resp.status_code == 404
    assert error_code(resp) == "not_found"
    assert env.client.get("/v1/chats/no-such-chat", headers=AUTH).status_code == 404


def test_invalid_body(env):
    resp = env.client.post("/v1/build", json={"message": "", "extra": 1}, headers=AUTH)
    assert resp.status_code == 422
    assert error_code(resp) == "validation_error"


# ---- limits ------------------------------------------------------------------------------------

def test_guest_builds_off(tmp_path):
    env = Env(tmp_path, keys={TEST_KEY: "trial"})
    resp, _ = env.build()
    assert resp.status_code == 403
    assert error_code(resp) == "guest_builds_off"
    assert "Sign in" in resp.json()["error"]["message"]
    assert env.llm.calls == []


def test_guest_caps_when_guest_builds_on(tmp_path):
    env = Env(tmp_path, keys={TEST_KEY: "trial"}, agent_guest_builds=True, agent_guest_new_sites=1, agent_guest_follow_ups=1)
    env.script_build(guest=True)
    _, events = env.build()
    chat_id = events[0][1]["chat_id"]
    assert "name" not in env.agentack.requests[-1][2]  # trial keys can't choose a name

    resp, _ = env.build("another site for Padaria Sol")
    assert resp.status_code == 429 and error_code(resp) == "rate_limited"
    assert "Retry-After" not in resp.headers  # a lifetime cap, not a daily one

    env.script_build("blue", guest=True)
    assert env.build("make it blue", chat_id=chat_id)[0].status_code == 200
    resp, _ = env.build("make it red", chat_id=chat_id)
    assert resp.status_code == 429

    env.clock.now += 2 * 86400  # guest caps don't reset daily
    assert env.build("another site for Padaria Sol")[0].status_code == 429


@pytest.mark.parametrize(
    "kind, setting",
    [("kept", "agent_free_new_sites_per_day"), ("standard", "agent_standard_new_sites_per_day")],
)
def test_daily_new_site_caps(tmp_path, kind, setting):
    env = Env(tmp_path, keys={TEST_KEY: kind}, **{setting: 1})
    env.script_build()
    assert env.build()[0].status_code == 200

    resp, _ = env.build("another site for Padaria Sol")
    assert resp.status_code == 429 and error_code(resp) == "rate_limited"
    assert int(resp.headers["Retry-After"]) == seconds_to_midnight(env.clock.now)

    env.clock.now += 86400
    env.script_build()
    assert env.build("another site for Padaria Sol")[0].status_code == 200


@pytest.mark.parametrize(
    "kind, setting",
    [("kept", "agent_free_follow_ups_per_day"), ("standard", "agent_standard_follow_ups_per_day")],
)
def test_daily_follow_up_caps(tmp_path, kind, setting):
    env = Env(tmp_path, keys={TEST_KEY: kind}, **{setting: 1})
    env.script_build()
    chat_id = env.build()[1][0][1]["chat_id"]
    env.script_build("blue")
    assert env.build("make it blue", chat_id=chat_id)[0].status_code == 200
    resp, _ = env.build("make it red", chat_id=chat_id)
    assert resp.status_code == 429


def test_refused_build_still_counts(tmp_path):
    """A build counts once building starts, even if the Reviewer then refuses it."""
    env = Env(tmp_path, keys={TEST_KEY: "kept"}, agent_free_new_sites_per_day=1)
    env.llm.add(
        (MasterPlan, plan()),
        (SiteFiles, site()),
        (Review, review(False, [{"category": "safety", "detail": "It copies a bank's login page."}])),
        (SafetyCheck, {"unsafe": True, "reason": "fake bank page"}),
    )
    _, events = env.build("a copy of my bank's login page, call it Padaria Sol")
    assert types(events)[-1] == "refused"
    assert env.build("Padaria Sol, a bakery")[0].status_code == 429


def test_planner_refusal_of_a_new_chat_uses_a_plan_not_a_build(tmp_path):
    """Nothing was built, so the build allowance is untouched; the plan limit still applies."""
    env = Env(tmp_path, keys={TEST_KEY: "kept"}, agent_free_new_sites_per_day=1, agent_plans_per_day=2)
    env.llm.add((MasterPlan, plan(refusal="Can't copy a bank's login page.")))
    assert types(env.build("a copy of my bank's login page")[1])[-1] == "refused"
    env.script_build()
    assert types(env.build("Padaria Sol, a bakery")[1])[-1] == "published"
    resp, _ = env.build("another one for Padaria Sol")
    assert resp.status_code == 429  # now both the new-site allowance and the plans are used up


def test_per_ip_cap_across_keys(tmp_path):
    env = Env(tmp_path, agent_builds_per_ip_per_day=1)
    env.script_build()
    assert env.build(ip="198.51.100.1")[0].status_code == 200
    resp, _ = env.build(headers=OTHER, ip="198.51.100.1")
    assert resp.status_code == 429 and error_code(resp) == "rate_limited"
    env.script_build()
    assert env.build(headers=OTHER, ip="198.51.100.2")[0].status_code == 200


def test_global_llm_budget(tmp_path):
    env = Env(tmp_path, agent_daily_llm_calls=3)
    env.script_build()  # 3 LLM calls: planner, builder, reviewer
    assert env.build()[0].status_code == 200

    resp, _ = env.build(headers=OTHER)
    assert resp.status_code == 503 and error_code(resp) == "busy"
    assert int(resp.headers["Retry-After"]) == seconds_to_midnight(env.clock.now)
    assert len(env.llm.calls) == 3


def test_reserved_calls_are_for_full_accounts(tmp_path):
    env = Env(tmp_path, keys={TEST_KEY: "kept", OTHER_KEY: "standard"}, agent_daily_llm_calls=3, agent_reserved_calls=3)
    resp, _ = env.build()
    assert resp.status_code == 503
    env.script_build()
    assert env.build(headers=OTHER)[0].status_code == 200


def test_quota_exhausted_mid_build_fails_cleanly(env):
    env.llm.add((MasterPlan, plan()), (SiteFiles, QuotaExhausted()))
    _, events = env.build()
    assert events[-1] == ("failed", {"code": "quota_exhausted"})


def _start_blocking_build(env, gate: threading.Event, chat_id=None, headers=AUTH):
    """Start a build whose Builder waits on `gate`; returns the thread running the request."""

    def gated_site():
        gate.wait(5)
        return site("gated")

    env.llm.add((MasterPlan, plan()), (SiteFiles, gated_site), (Review, review()))
    thread = threading.Thread(target=env.build, kwargs={"chat_id": chat_id, "headers": headers, "message": "go Padaria Sol"})
    thread.start()
    _wait_for(lambda: env.app.state.builds._running)
    return thread


def _wait_for(condition, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def test_one_build_at_a_time_per_chat(env):
    env.script_build()
    chat_id = env.build()[1][0][1]["chat_id"]
    gate = threading.Event()
    thread = _start_blocking_build(env, gate, chat_id=chat_id)
    try:
        assert env.client.get(f"/v1/chats/{chat_id}", headers=AUTH).json()["build"]["running"] is True
        resp, _ = env.build("make it red", chat_id=chat_id)
        assert resp.status_code == 409 and error_code(resp) == "build_running"
    finally:
        gate.set()
        thread.join(5)


def test_concurrency_cap(tmp_path):
    env = Env(tmp_path, agent_max_concurrent_builds=1)
    gate = threading.Event()
    thread = _start_blocking_build(env, gate)
    try:
        resp, _ = env.build(headers=OTHER)
        assert resp.status_code == 503 and error_code(resp) == "busy"
    finally:
        gate.set()
        thread.join(5)


# ---- disconnects -------------------------------------------------------------------------------

def test_client_disconnect_mid_build_still_saves_result(env):
    gate = threading.Event()

    def gated_site():
        gate.wait(5)
        return site("finished after disconnect")

    env.llm.add((MasterPlan, plan()), (SiteFiles, gated_site), (Review, review()))
    sent = asyncio.run(_post_then_disconnect(env.app, {"message": "Padaria Sol, a bakery"}))

    chunks = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body").decode()
    chat_id = parse_sse(chunks)[0][1]["chat_id"]
    assert "published" not in chunks  # the client left before the end

    gate.set()  # let the build finish with nobody listening
    _wait_for(lambda: not env.app.state.builds._running)
    chat = env.client.get(f"/v1/chats/{chat_id}", headers=AUTH).json()
    assert chat["site"] == {"id": "site_1", "url": "https://padaria-sol.sites.example.com/", "version": 1}
    assert chat["messages"][-1]["text"].startswith("Published version 1")


async def _post_then_disconnect(app, body: dict) -> list[dict]:
    """Drive the ASGI app directly and disconnect after the first streamed event."""
    sent: list[dict] = []
    first_chunk = asyncio.Event()
    request_sent = False

    async def receive():
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": json.dumps(body).encode(), "more_body": False}
        await first_chunk.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        if message["type"] == "http.response.body" and message.get("body"):
            first_chunk.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/v1/build",
        "raw_path": b"/v1/build",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"content-type", b"application/json"), (b"authorization", f"Bearer {TEST_KEY}".encode())],
        "client": ("203.0.113.9", 50000),
        "server": ("testserver", 80),
    }
    await asyncio.wait_for(app(scope, receive, send), timeout=5)
    return sent


# ---- secrecy -----------------------------------------------------------------------------------

@pytest.mark.parametrize("credential", [TEST_KEY, TEST_TOKEN])
def test_key_ip_and_prompts_never_in_logs_or_db(env, caplog, credential):
    caplog.set_level(logging.DEBUG)
    env.agentack.add_token(TEST_TOKEN, TEST_KEY)
    auth = {"Authorization": f"Bearer {credential}"}
    ip = "192.0.2.123"
    message = "a website for a bakery called Padaria Sol, secret recipe"
    env.script_build("GENERATED-MARKER")
    _, events = env.build(message, ip=ip, headers=auth)
    chat_id = events[0][1]["chat_id"]
    env.client.get(f"/v1/chats/{chat_id}", headers=auth)
    env.client.get("/v1/chats", headers=auth)

    key_hash = hmac_hex("test-hash-secret", credential)
    owner_hash = hmac_hex("test-hash-secret", f"account:acct-{TEST_KEY}")
    ip_hash = hmac_hex("test-ip-salt", ip)
    model_prompt = env.llm.calls[1].prompt  # what the Builder was sent
    system_prompt_line = builder_agent.PROMPT.splitlines()[0]

    logs = caplog.text
    assert chat_id in logs  # chat ids are fine
    for secret in (credential, key_hash, owner_hash, ip, ip_hash, message, "GENERATED-MARKER", system_prompt_line):
        assert secret not in logs

    db = b"".join(p.read_bytes() for p in env.db_path.parent.glob(DB_FILE + "*")).decode("utf-8", "ignore")
    assert owner_hash in db  # chats are owned by the account hash...
    # ...never the key or token (nor its hash), the account id, the IP or prompts
    for secret in (credential, key_hash, f"acct-{TEST_KEY}", ip, system_prompt_line, "## Master plan"):
        assert secret not in db
    assert "## Master plan" in model_prompt  # sanity: that marker is a real prompt fragment


# ---- retention ---------------------------------------------------------------------------------

def test_old_chats_without_a_site_are_deleted(env):
    def refused(headers):
        env.llm.add((MasterPlan, plan(refusal="No.")))
        return env.build(headers=headers)[1][0][1]["chat_id"]

    old_chat = refused(AUTH)
    env.clock.now += 20 * 86400
    new_chat = refused(OTHER)

    env.clock.now += 11 * 86400  # old chat: 31 days idle; new chat: 11 days
    env.app.state.purge()

    assert env.app.state.store.get_chat(old_chat) is None
    assert env.app.state.store.get_chat(new_chat) is not None


# ---- CORS and health ---------------------------------------------------------------------------

def test_cors_allows_only_the_configured_origin(tmp_path):
    env = Env(tmp_path, agent_allowed_origin="https://app.example.com")
    preflight = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"}

    ok = env.client.options("/v1/build", headers={"Origin": "https://app.example.com", **preflight})
    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == "https://app.example.com"
    assert "access-control-allow-credentials" not in ok.headers

    bad = env.client.options("/v1/build", headers={"Origin": "https://evil.example.net", **preflight})
    assert "access-control-allow-origin" not in bad.headers
    simple = env.client.get("/healthz", headers={"Origin": "https://evil.example.net"})
    assert "access-control-allow-origin" not in simple.headers


def test_cors_preflight_for_the_build_page(tmp_path):
    """The /build page POSTs JSON with a Bearer token: a preflighted request from exactly one origin."""
    env = Env(tmp_path, agent_allowed_origin="https://www.example.com")
    resp = env.client.options(
        "/v1/build",
        headers={
            "Origin": "https://www.example.com",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization, Content-Type",
        },
    )
    assert resp.status_code == 200
    assert resp.headers["access-control-allow-origin"] == "https://www.example.com"
    assert "POST" in resp.headers["access-control-allow-methods"]
    allowed = {h.strip().lower() for h in resp.headers["access-control-allow-headers"].split(",")}
    assert {"authorization", "content-type"} <= allowed
    assert "access-control-allow-credentials" not in resp.headers  # Bearer tokens, never cookies

    for origin in ("https://evil.example.net", "https://www.example.com.evil.example.net", "null"):
        bad = env.client.options(
            "/v1/build",
            headers={"Origin": origin, "Access-Control-Request-Method": "POST",
                     "Access-Control-Request-Headers": "Authorization, Content-Type"},
        )
        assert bad.status_code == 400 and "access-control-allow-origin" not in bad.headers


def test_cors_headers_on_the_stream_errors_and_chat_list(tmp_path):
    env = Env(tmp_path, agent_allowed_origin="https://www.example.com")
    origin = {"Origin": "https://www.example.com"}
    env.script_build()
    resp, events = env.build(headers={**AUTH, **origin})
    assert resp.headers["access-control-allow-origin"] == "https://www.example.com"
    assert resp.headers["access-control-expose-headers"] == "Retry-After"
    assert "origin" in resp.headers["vary"].lower()
    assert types(events)[-1] == "published"

    listing = env.client.get("/v1/chats", headers={**AUTH, **origin})
    assert listing.headers["access-control-allow-origin"] == "https://www.example.com"
    # An error must carry the header too, or the page sees a CORS failure instead of the error code.
    denied = env.client.get("/v1/chats", headers=origin)
    assert denied.status_code == 401 and denied.headers["access-control-allow-origin"] == "https://www.example.com"


def test_no_cors_when_no_origin_is_set(env):
    resp = env.client.options(
        "/v1/build",
        headers={"Origin": "https://www.example.com", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in resp.headers


def test_healthz(env):
    assert env.client.get("/healthz").json() == {"status": "ok"}


# ---- graceful stop -----------------------------------------------------------------------------

def _run_in_thread(env, gate: threading.Event, results: list, **build_kwargs):
    def gated_site():
        gate.wait(10)
        return site("gated")

    env.llm.add((MasterPlan, plan()), (SiteFiles, gated_site), (Review, review()))
    thread = threading.Thread(target=lambda: results.append(env.build(message="go Padaria Sol", **build_kwargs)))
    thread.start()
    _wait_for(lambda: env.app.state.builds._running)
    return thread


def test_graceful_stop_lets_running_build_finish_and_refuses_new_ones(env):
    gate, results = threading.Event(), []
    thread = _run_in_thread(env, gate, results)

    env.app.state.begin_shutdown()
    resp, _ = env.build(headers=OTHER)
    assert resp.status_code == 503 and error_code(resp) == "busy"
    assert resp.headers["Retry-After"] == "60"

    threading.Timer(0.2, gate.set).start()
    env.app.state.drain()  # returns once the running build is done
    thread.join(5)

    events = results[0][1]
    assert types(events)[-1] == "published"
    chat = env.client.get(f"/v1/chats/{events[0][1]['chat_id']}", headers=AUTH).json()
    assert chat["site"]["version"] == 1
    assert chat["messages"][-1]["text"].startswith("Published")


def test_build_cut_short_by_shutdown_is_saved_as_failed(tmp_path):
    env = Env(tmp_path, agent_shutdown_grace_seconds=1)
    gate, results = threading.Event(), []
    thread = _run_in_thread(env, gate, results)

    env.app.state.drain()  # the build is still waiting on the gate when the grace runs out
    thread.join(5)
    events = results[0][1]
    assert events[-1] == ("failed", {"code": "shutdown"})
    chat_id = events[0][1]["chat_id"]

    gate.set()  # the abandoned thread finishes, but must not overwrite the saved result
    _wait_for(lambda: not env.app.state.builds._running)
    chat = env.client.get(f"/v1/chats/{chat_id}", headers=AUTH).json()
    assert chat["messages"][-1]["text"] == "Failed: shutdown"
    assert chat["site"] is None


def test_lifespan_drains_on_shutdown(tmp_path):
    env = Env(tmp_path)
    with TestClient(env.app) as client:
        assert client.get("/healthz").status_code == 200
    assert env.app.state.builds.draining is True


# ---- chats belong to the account (Milestone 4) ---------------------------------------------------

def test_browser_token_builds_like_a_key(env):
    env.agentack.add_token(TEST_TOKEN, TEST_KEY)
    env.script_build()
    resp, events = env.build(headers={"Authorization": f"Bearer {TEST_TOKEN}"})
    assert resp.status_code == 200 and types(events)[-1] == "published"
    # The site was published with the token itself: the service has no key of its own.
    sent = [r for r in env.agentack.requests if r[0] == "POST" and r[1] == "/v1/sites"]
    assert len(sent) == 1


def test_new_token_and_rotated_key_keep_the_accounts_chats(env):
    env.script_build("v1")
    chat_id = env.build()[1][0][1]["chat_id"]

    # An hour later the page has a new token for the same account; the old key may be revoked.
    env.agentack.add_token(TEST_TOKEN, TEST_KEY)
    rotated = "rotated-key"
    env.agentack.keys[rotated] = "standard"
    env.agentack.accounts[rotated] = f"acct-{TEST_KEY}"
    del env.agentack.keys[TEST_KEY]

    for credential in (TEST_TOKEN, rotated):
        auth = {"Authorization": f"Bearer {credential}"}
        assert env.client.get(f"/v1/chats/{chat_id}", headers=auth).status_code == 200
        assert [c["chat_id"] for c in env.client.get("/v1/chats", headers=auth).json()["chats"]] == [chat_id]

    env.script_build("v2")
    _, events = env.build("make it blue", chat_id=chat_id, headers={"Authorization": f"Bearer {TEST_TOKEN}"})
    assert events[-1] == ("published", {"url": "https://padaria-sol.sites.example.com/", "site_id": "site_1", "version": 2})
    # The revoked key itself is refused.
    assert env.client.get(f"/v1/chats/{chat_id}", headers=AUTH).status_code == 401


def test_expired_token_is_unauthorized(env):
    # AgenTack answers 401 for an expired ap_bt_ token, as for any bad key.
    resp = env.client.get("/v1/chats", headers={"Authorization": "Bearer ap_bt_expired0000000000000000"})
    assert resp.status_code == 401 and error_code(resp) == "unauthorized"
    assert resp.headers["www-authenticate"] == "Bearer"


def test_oversized_token_is_refused_without_asking_agentack(env):
    resp = env.client.get("/v1/chats", headers={"Authorization": "Bearer " + "x" * 600})
    assert resp.status_code == 401
    assert env.agentack.requests == []


def test_another_account_cannot_see_the_chat(env):
    env.script_build()
    chat_id = env.build()[1][0][1]["chat_id"]
    assert env.client.get(f"/v1/chats/{chat_id}", headers=OTHER).status_code == 404
    assert env.client.get("/v1/chats", headers=OTHER).json() == {"chats": [], "next_cursor": None}


def test_missing_account_id_is_a_clean_502(tmp_path):
    """An AgenTack without account_id in GET /v1/account: refuse rather than fall back to the key."""
    env = Env(tmp_path, accounts={TEST_KEY: None})
    resp, _ = env.build()
    assert resp.status_code == 502 and error_code(resp) == "agentack_unavailable"
    assert env.client.get("/v1/chats", headers=AUTH).status_code == 502
    assert env.llm.calls == []


def test_build_limits_follow_the_account_not_the_token(tmp_path):
    env = Env(tmp_path, keys={TEST_KEY: "kept"}, agent_free_new_sites_per_day=1)
    env.agentack.add_token(TEST_TOKEN, TEST_KEY)
    env.script_build()
    assert env.build()[0].status_code == 200
    resp, _ = env.build(headers={"Authorization": f"Bearer {TEST_TOKEN}"})
    assert resp.status_code == 429 and error_code(resp) == "rate_limited"


def test_guest_token_refused_before_anything_while_guest_builds_off(tmp_path):
    env = Env(tmp_path, keys={TEST_KEY: "trial"}, accounts={TEST_KEY: None})  # guests may have no account id
    resp, _ = env.build()
    assert resp.status_code == 403 and error_code(resp) == "guest_builds_off"
    assert env.llm.calls == [] and env.agentack.writes == []


# ---- GET /v1/chats ---------------------------------------------------------------------------

def test_chat_list_newest_first_with_paging(env):
    ids = []
    for n in range(5):
        env.script_build(f"site {n}")
        ids.append(env.build(f"Padaria Sol site number {n}")[1][0][1]["chat_id"])
        env.clock.now += 60
    env.script_build("other")
    env.build("someone else's Padaria Sol", headers=OTHER)

    first = env.client.get("/v1/chats?limit=2", headers=AUTH)
    assert first.status_code == 200 and first.headers["cache-control"] == "no-store"
    page = first.json()
    assert [c["chat_id"] for c in page["chats"]] == [ids[4], ids[3]]
    assert page["chats"][0]["title"] == "Padaria Sol site number 4"
    assert page["chats"][0]["site"]["url"].startswith("https://")
    assert page["chats"][0]["build"] == {"running": False}
    assert set(page["chats"][0]) == {"chat_id", "title", "created_at", "updated_at", "site", "build", "waiting_for_answers"}

    seen = [c["chat_id"] for c in page["chats"]]
    cursor = page["next_cursor"]
    while cursor:
        page = env.client.get("/v1/chats", params={"limit": 2, "cursor": cursor}, headers=AUTH).json()
        seen += [c["chat_id"] for c in page["chats"]]
        cursor = page["next_cursor"]
    assert seen == ids[::-1]  # every chat once, newest first, none of the other account's


def test_chat_list_orders_by_last_activity(env):
    env.script_build("a")
    older = env.build("Padaria Sol first")[1][0][1]["chat_id"]
    env.clock.now += 60
    env.script_build("b")
    newer = env.build("Padaria Sol second")[1][0][1]["chat_id"]
    env.clock.now += 60
    env.script_build("a2")
    env.build("make it blue", chat_id=older)  # a follow-up moves the chat to the top
    assert [c["chat_id"] for c in env.client.get("/v1/chats", headers=AUTH).json()["chats"]] == [older, newer]


def test_chat_list_titles_are_short(env):
    long = "a website for " + "a very fancy bakery " * 20
    env.script_build()
    env.build(long)
    title = env.client.get("/v1/chats", headers=AUTH).json()["chats"][0]["title"]
    assert len(title) <= 80 and title.endswith("…") and title.startswith("a website for")


@pytest.mark.parametrize("query", ["limit=0", "limit=51", "limit=x", "cursor=not-a-cursor", "cursor=WzEsMl0"])
def test_chat_list_bad_query(env, query):
    resp = env.client.get(f"/v1/chats?{query}", headers=AUTH)
    assert resp.status_code == 422 and error_code(resp) == "validation_error"


def test_chat_list_needs_a_key(env):
    resp = env.client.get("/v1/chats")
    assert resp.status_code == 401 and error_code(resp) == "unauthorized"


def test_chat_list_shows_a_running_build(env):
    gate = threading.Event()

    def gated_site():
        gate.wait(5)
        return site()

    env.llm.add((MasterPlan, plan()), (SiteFiles, gated_site), (Review, review()))
    results: list = []
    worker = threading.Thread(target=lambda: results.append(env.build()))
    worker.start()
    try:
        for _ in range(200):
            chats = env.client.get("/v1/chats", headers=AUTH).json()["chats"]
            if chats and chats[0]["build"]["running"]:
                break
            time.sleep(0.01)
        assert chats[0]["build"]["running"] is True and chats[0]["site"] is None
    finally:
        gate.set()
        worker.join(5)
