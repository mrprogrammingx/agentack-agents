"""The lead finder through the service: operator-only access, the job flow, the CSV, limits, retention,
shutdown, and the model's own IAM role. No network: fake AgenTack, Nominatim, Overpass and model."""

import gzip
import json
import socket
import threading
import time
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from agent.bedrock import BedrockClient
from agent.config import Settings, load_service_settings
from agent.leads import jobs as lead_jobs
from agent.leads.jobs import LeadDeps, run_job
from agent.leads.netguard import SafeFetcher
from agent.leads.understand import LeadQuery
from agent.limits import utc_day
from agent.llm import LLMError
from agent.service import DB_FILE, create_app
from agent.store import Store
from tests.fakes import OTHER_KEY, TEST_KEY, FakeAgenTack, FakeLLM
from tests.leads_fakes import OVERPASS_MAIN, OVERPASS_MIRROR, FakeNominatim, FakeOverpass, element, lead_query
from tests.test_bedrock import aws_env  # noqa: F401 (a fixture)
from tests.test_service import AUTH, OTHER, START, Clock

pytestmark = pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
REQUEST = "barbershops in Austin without a website, open late"


@pytest.fixture(autouse=True)
def no_dns(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("tried a real DNS lookup"))


class LeadsEnv:
    def __init__(self, tmp_path, *, operators="acct-test-key", fetcher=None, **overrides):
        values = dict(
            agent_data_dir=str(tmp_path),
            agent_hash_secret="test-hash-secret",
            agent_ip_hash_salt="test-ip-salt",
            llm_model_planner="m-plan",
            llm_model_builder="m-build",
            llm_model_reviewer="m-review",
            agent_leads_enabled=True,
            agent_leads_operators=operators,
            agent_public_url="https://build.example.com",
        )
        values.update(overrides)
        self.settings = Settings(_env_file=None, **values)
        self.llm = FakeLLM()
        self.nominatim = FakeNominatim()
        self.overpass = FakeOverpass()
        self.agentack = FakeAgenTack()
        self.clock = Clock()
        self.deps = LeadDeps(self.llm, "m-leads", self.nominatim.geocoder(), self.overpass.overpass(), fetcher)
        self.app = create_app(
            self.settings, llms=_no_build_llms(), agentack_transport=self.agentack.transport(),
            clock=self.clock, leads=self.deps,
        )
        self.client = TestClient(self.app)
        self.store: Store = self.app.state.store

    def store_files(self):
        base = self.settings.agent_data_dir
        from pathlib import Path

        return [p for p in Path(base).iterdir() if p.name.startswith(DB_FILE)]

    def start(self, request=REQUEST, headers=AUTH):
        return self.client.post("/v1/leads/jobs", json={"request": request}, headers=headers)

    def wait(self, job_id, headers=AUTH, timeout=5.0) -> dict:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            job = self.client.get(f"/v1/leads/jobs/{job_id}", headers=headers).json()
            if job["status"] in ("done", "failed"):
                for _ in range(100):  # the thread releases its slot just after recording the result
                    if job_id not in self.app.state.lead_runs.running():
                        break
                    time.sleep(0.01)
                return job
            time.sleep(0.01)
        raise AssertionError("the job did not finish")

    def run(self, answer=None, request=REQUEST) -> dict:
        self.llm.add((LeadQuery, answer if answer is not None else lead_query(ignored=["open late"])))
        resp = self.start(request)
        assert resp.status_code == 202, resp.text
        return self.wait(resp.json()["job_id"])


def _no_build_llms():
    from agent.pipeline import LLMs

    unused = FakeLLM()
    return LLMs(unused, unused, unused)


@pytest.fixture
def env(tmp_path):
    return LeadsEnv(tmp_path)


# ---- access -------------------------------------------------------------------------------------

ROUTES = [
    ("post", "/v1/leads/jobs"), ("get", "/v1/leads/jobs"), ("get", "/v1/leads/jobs/x"),
    ("get", "/v1/leads/jobs/x/csv"), ("delete", "/v1/leads/jobs/x"),
]


@pytest.mark.parametrize("method, path", ROUTES)
def test_off_by_default_every_route_is_404_without_asking_agentack(tmp_path, method, path):
    env = LeadsEnv(tmp_path, agent_leads_enabled=False)
    resp = getattr(env.client, method)(path, headers=AUTH)
    assert resp.status_code == 404 and resp.json()["error"]["code"] == "not_found"
    assert env.agentack.requests == []


@pytest.mark.parametrize("method, path", ROUTES)
def test_other_accounts_get_404_even_for_a_bad_body(env, method, path):
    kwargs = {"content": b"not json"} if method == "post" else {}
    resp = getattr(env.client, method)(path, headers=OTHER, **kwargs)
    assert resp.status_code == 404 and resp.json()["error"]["code"] == "not_found"


def test_no_credential_is_401(env):
    assert env.client.get("/v1/leads/jobs").status_code == 401


def test_bad_body_from_an_operator_is_422(env):
    resp = env.client.post("/v1/leads/jobs", json={"request": "x"}, headers=AUTH)
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "validation_error"
    resp = env.client.post("/v1/leads/jobs", json={"request": "barbers in Austin", "extra": 1}, headers=AUTH)
    assert resp.status_code == 422


def test_jobs_belong_to_their_operator(tmp_path):
    env = LeadsEnv(tmp_path, operators="acct-test-key, acct-other-key")
    job = env.run()
    assert env.client.get(f"/v1/leads/jobs/{job['job_id']}", headers=OTHER).status_code == 404
    assert env.client.get(f"/v1/leads/jobs/{job['job_id']}/csv", headers=OTHER).status_code == 404
    assert env.client.delete(f"/v1/leads/jobs/{job['job_id']}", headers=OTHER).status_code == 404
    assert env.client.get("/v1/leads/jobs", headers=OTHER).json() == {"jobs": []}
    assert len(env.client.get("/v1/leads/jobs", headers=AUTH).json()["jobs"]) == 1


def test_categories_are_listed_for_operators_only(env):
    resp = env.client.get("/v1/leads/categories", headers=AUTH)
    assert resp.status_code == 200 and resp.headers["cache-control"] == "no-store"
    found = {c["id"]: c for c in resp.json()["categories"]}
    assert found["barber"]["label"] == "hairdresser/barber" and "barbershop" in found["barber"]["synonyms"]
    assert env.client.get("/v1/leads/categories", headers=OTHER).status_code == 404
    assert env.client.get("/v1/leads/categories").status_code == 401


# ---- the job flow -------------------------------------------------------------------------------

def test_request_to_csv(env, caplog):
    caplog.set_level("INFO")
    env.llm.add((LeadQuery, lead_query(ignored=["open late"])))
    resp = env.start()
    assert resp.status_code == 202 and resp.headers["cache-control"] == "no-store"
    body = resp.json()
    assert body["status"] == "queued"
    assert body["status_url"] == f"https://build.example.com/v1/leads/jobs/{body['job_id']}"

    job = env.wait(body["job_id"])
    assert job["status"] == "done" and job["error"] is None and job["stage"] is None
    assert job["searched"] == (
        "Searched: hairdresser/barber in Austin, Travis County, Texas, United States · no website · OpenStreetMap"
    )
    assert job["ignored"] == ["open late"]
    assert job["counts"] == {"osm_elements": 7, "rows": 3}
    assert job["csv_url"] == f"https://build.example.com/v1/leads/jobs/{body['job_id']}/csv"
    finished = datetime.fromisoformat(job["finished_at"])
    assert datetime.fromisoformat(job["expires_at"]) - finished == timedelta(hours=24)

    csv_resp = env.client.get(f"/v1/leads/jobs/{body['job_id']}/csv", headers=AUTH)
    assert csv_resp.status_code == 200
    assert csv_resp.headers["content-type"] == "text/csv; charset=utf-8"
    assert csv_resp.headers["content-disposition"] == f'attachment; filename="leads-{body["job_id"]}.csv"'
    assert csv_resp.headers["cache-control"] == "no-store"
    text = csv_resp.content.decode("utf-8")
    assert text.startswith("\ufeffname,category,source,link,")
    assert "'=HYPERLINK" in text and "'+1 512 555 0101" in text and "© OpenStreetMap contributors, ODbL 1.0" in text
    assert "Has Site Barbers" not in text

    # The query went to the main Overpass server only, with the area of Austin.
    assert [u for u, _ in env.overpass.requests] == [OVERPASS_MAIN]
    assert "area(id:3600113314)" in env.overpass.requests[0][1]
    # The model's call counts toward the lead finder's own budget, not the builds' one.
    day = utc_day(START)
    assert env.store.usage(day, "lead_llm_calls", "global") == 1
    assert env.store.usage(day, "llm_calls", "global") == 0
    # Our logs: no request, place, name or contact. (httpx logs URLs at INFO; the service sets it to WARNING.)
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("agent"))
    for secret in ("Austin", "barbershops", "Sharp Cuts", "555 0101", "open late"):
        assert secret not in ours
    assert "leads.end job=" in ours


def test_the_request_is_never_stored(env):
    env.run()
    raw = b"".join(p.read_bytes() for p in env.store_files())
    assert b"barbershops" not in raw and b"open late" in raw  # only the model's "ignored" quote


@pytest.mark.parametrize(
    "answer, code",
    [
        (lead_query(place="Dallas"), "no_place"),
        (lead_query(categories=["nurses"]), "not_understood"),
        (lead_query(place="Atlantis"), "place_not_found"),
        (lead_query(place="Texas"), "area_too_large"),
    ],
)
def test_failures_are_recorded_with_their_code(env, answer, code):
    request = {"no_place": REQUEST, "place_not_found": "barbers in Atlantis", "area_too_large": "barbers in Texas"}
    job = env.run(answer, request.get(code, REQUEST))
    assert job["status"] == "failed" and job["error"]["code"] == code and job["error"]["message"]
    assert job["csv_url"] is None
    resp = env.client.get(f"/v1/leads/jobs/{job['job_id']}/csv", headers=AUTH)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "not_ready"


def test_overpass_down_everywhere(env):
    env.overpass.script = {OVERPASS_MAIN: [(504, b"")] * 3, OVERPASS_MIRROR: [(504, b"")] * 3}
    job = env.run()
    assert job["error"]["code"] == "osm_unavailable"
    assert job["searched"]  # how it was understood is still shown


def test_geocoder_down(env):
    env.nominatim.status = 503
    assert env.run()["error"]["code"] == "geocode_unavailable"


def test_model_errors_are_the_failure_code(env):
    assert env.run(LLMError("llm_http_403"))["error"]["code"] == "llm_http_403"


def test_website_checks_use_the_url_guard(tmp_path):
    def handler(request):
        return httpx.Response(200)

    fetcher = SafeFetcher(
        "ua", resolver=lambda host, port: {"barbers.example.com": ["93.184.215.14"]}.get(host, []),
        transport=httpx.MockTransport(handler),
    )
    env = LeadsEnv(tmp_path, fetcher=fetcher)
    env.overpass.elements = [
        element(1, name="Good", shop="hairdresser", website="https://barbers.example.com"),
        element(2, name="Inside", shop="hairdresser", website="http://10.0.0.5/"),
    ]
    job = env.run(lead_query(website_filter="any"), "all barbers in Austin")
    assert job["counts"]["websites_checked"] == 2
    text = env.client.get(f"/v1/leads/jobs/{job['job_id']}/csv", headers=AUTH).text
    assert ",reachable," in text and ",refused," in text


# ---- limits -------------------------------------------------------------------------------------

def test_one_job_at_a_time(env):
    gate = threading.Event()
    env.llm.add((LeadQuery, lambda: (gate.wait(5), lead_query())[1]))
    first = env.start()
    assert first.status_code == 202
    second = env.start()
    assert second.status_code == 503 and second.json()["error"]["code"] == "busy"
    assert second.headers["retry-after"] == "60"
    gate.set()
    assert env.wait(first.json()["job_id"])["status"] == "done"
    env.llm.add((LeadQuery, lead_query()))
    assert env.start().status_code == 202  # the slot is free again


def test_daily_job_cap(tmp_path):
    env = LeadsEnv(tmp_path, agent_leads_jobs_per_day=1)
    env.run()
    resp = env.start()
    assert resp.status_code == 429 and resp.json()["error"]["code"] == "rate_limited"
    assert int(resp.headers["retry-after"]) > 0


def test_the_lead_llm_budget(tmp_path):
    env = LeadsEnv(tmp_path, agent_leads_daily_llm_calls=1)
    env.run()
    resp = env.start()
    assert resp.status_code == 503 and resp.json()["error"]["code"] == "busy"


# ---- delete, retention, shutdown ----------------------------------------------------------------

def test_delete_stops_a_running_job_and_removes_it(env):
    gate = threading.Event()
    env.llm.add((LeadQuery, lambda: (gate.wait(5), lead_query())[1]))
    job_id = env.start().json()["job_id"]
    assert env.client.delete(f"/v1/leads/jobs/{job_id}", headers=AUTH).status_code == 204
    gate.set()
    for _ in range(200):
        if job_id not in env.app.state.lead_runs.running():
            break
        time.sleep(0.01)
    assert env.client.get(f"/v1/leads/jobs/{job_id}", headers=AUTH).status_code == 404
    assert env.store.get_lead_job(job_id) is None  # the thread did not bring it back
    assert env.overpass.requests == []  # it stopped before searching


def test_delete_a_finished_job(env):
    job = env.run()
    assert env.client.delete(f"/v1/leads/jobs/{job['job_id']}", headers=AUTH).status_code == 204
    assert env.store.lead_csv(job["job_id"]) is None


def test_retention_deletes_finished_jobs_after_24_hours(env):
    job = env.run()
    env.clock.now += 23 * 3600
    env.app.state.purge()
    assert env.store.get_lead_job(job["job_id"]) is not None
    env.clock.now += 2 * 3600
    env.app.state.purge()
    assert env.store.get_lead_job(job["job_id"]) is None


def test_jobs_left_running_by_a_stopped_process_fail_at_startup(tmp_path):
    store = Store(tmp_path / DB_FILE)
    store.create_lead_job("old", "owner", START)
    store.set_lead_stage("old", "searching_osm")
    env = LeadsEnv(tmp_path)
    job = env.store.get_lead_job("old")
    assert job["status"] == "failed" and job["error"] == "shutdown"


def test_shutdown_fails_running_jobs_at_once_and_takes_no_new_ones(env):
    gate = threading.Event()
    env.llm.add((LeadQuery, lambda: (gate.wait(5), lead_query())[1]))
    job_id = env.start().json()["job_id"]
    env.app.state.begin_shutdown()
    job = env.client.get(f"/v1/leads/jobs/{job_id}", headers=AUTH).json()
    assert job["status"] == "failed" and job["error"]["code"] == "shutdown"
    assert env.start().status_code == 503
    gate.set()
    time.sleep(0.1)
    assert env.store.get_lead_job(job_id)["error"] == "shutdown"


def test_the_deadline_stops_a_job(tmp_path):
    store = Store(tmp_path / DB_FILE)
    store.create_lead_job("j", "owner", START)
    settings = Settings(_env_file=None, agent_leads_max_seconds=10)
    now = [0.0]

    def slow_llm():
        now[0] += 11
        return lead_query()

    llm = FakeLLM([(LeadQuery, slow_llm)])
    nominatim, overpass = FakeNominatim(), FakeOverpass()
    deps = LeadDeps(llm, "m", nominatim.geocoder(), overpass.overpass(), None)
    result = run_job("j", REQUEST, deps=deps, settings=settings, store=store, cancel=threading.Event(),
                     clock=lambda: START, monotonic=lambda: now[0])
    assert result == "too_long" and store.get_lead_job("j")["error"] == "too_long"
    assert nominatim.requests == []


# ---- settings -----------------------------------------------------------------------------------

GOOD = dict(
    _env_file=None, agentack_api_base_url="http://api:8000", agent_hash_secret="h" * 32, agent_ip_hash_salt="s" * 32,
    llm_base_url="http://llm.example.com/v1", llm_api_key="k", llm_model_planner="m", llm_model_builder="m",
    llm_model_reviewer="m",
)
LEADS = dict(
    agent_leads_enabled=True, agent_leads_operators="acct-1", leads_user_agent="agentack-leads/1.0 (ops@example.com)",
    leads_nominatim_url="https://nominatim.example.com", leads_overpass_urls="https://overpass.example.com/api/interpreter",
    llm_model_leads="eu.anthropic.claude-haiku-4-5-20251001-v1:0", aws_region="eu-north-1",
    llm_leads_role_arn="arn:aws:iam::123456789012:role/agentack-agents-leads",
)


def problems(**overrides):
    return load_service_settings(**{**GOOD, **LEADS, **overrides})[1]


def test_leads_settings_are_checked_only_when_enabled():
    assert problems() == []
    assert load_service_settings(**GOOD)[1] == []
    assert load_service_settings(**{**GOOD, "agent_leads_enabled": False, "leads_user_agent": ""})[1] == []


@pytest.mark.parametrize(
    "overrides, start",
    [
        ({"agent_leads_operators": " , "}, "AGENT_LEADS_OPERATORS"),
        ({"leads_user_agent": ""}, "LEADS_USER_AGENT"),
        ({"leads_nominatim_url": "https://user:pw@nominatim.example.com"}, "LEADS_NOMINATIM_URL"),
        ({"leads_nominatim_url": "nominatim.example.com"}, "LEADS_NOMINATIM_URL"),
        ({"leads_overpass_urls": "https://overpass.example.com, ftp://x"}, "LEADS_OVERPASS_URLS"),
        ({"leads_overpass_urls": ""}, "LEADS_OVERPASS_URLS"),
        ({"llm_model_leads": ""}, "LLM_MODEL_LEADS"),
        ({"aws_region": ""}, "LLM_BEDROCK_REGION"),
        ({"llm_leads_role_arn": "agentack-agents-leads"}, "LLM_LEADS_ROLE_ARN"),
        ({"leads_max_rows": 0}, "LEADS_MAX_ROWS"),
    ],
)
def test_bad_leads_settings_stop_the_start(overrides, start):
    found = problems(**overrides)
    assert len(found) == 1 and found[0].startswith(start), found


def test_make_deps_builds_the_model_with_its_role():
    settings = Settings(**{**GOOD, **LEADS, "leads_check_websites": True})
    deps = lead_jobs.make_deps(settings)
    assert deps.model == "eu.anthropic.claude-haiku-4-5-20251001-v1:0"
    assert deps.llm._role_arn == LEADS["llm_leads_role_arn"] and deps.llm._role_session_name == "leads"
    assert deps.llm._region == "eu-north-1" and deps.fetcher is not None


# ---- the model's IAM role -----------------------------------------------------------------------

STS_REPLY = b"""<AssumeRoleResponse xmlns="https://sts.amazonaws.com/doc/2011-06-15/"><AssumeRoleResult>
<Credentials><AccessKeyId>ASIAROLEKEY</AccessKeyId><SecretAccessKey>rolesecret</SecretAccessKey>
<SessionToken>roletoken</SessionToken><Expiration>2099-01-01T00:00:00Z</Expiration></Credentials>
<AssumedRoleUser><AssumedRoleId>AROAEXAMPLE:leads</AssumedRoleId>
<Arn>arn:aws:sts::123456789012:assumed-role/agentack-agents-leads/leads</Arn></AssumedRoleUser>
</AssumeRoleResult></AssumeRoleResponse>"""


class _Raw:
    def __init__(self, body: bytes):
        self.body = body

    def stream(self, **kwargs):
        yield self.body


def test_the_model_calls_bedrock_as_the_assumed_role(aws_env):  # noqa: F811
    from botocore.awsrequest import AWSResponse

    aws_env.setenv("AWS_ACCESS_KEY_ID", "instancekey")
    aws_env.setenv("AWS_SECRET_ACCESS_KEY", "instancesecret")
    sent = []

    def send(endpoint, request):
        sent.append(request)
        if "sts." in request.url:
            return AWSResponse(request.url, 200, {"Content-Type": "text/xml"}, _Raw(STS_REPLY))
        body = json.dumps({
            "output": {"message": {"role": "assistant", "content": [{"text": json.dumps(lead_query())}]}},
            "stopReason": "end_turn", "usage": {"inputTokens": 1, "outputTokens": 1},
        }).encode()
        return AWSResponse(request.url, 200, {"Content-Type": "application/json"}, _Raw(body))

    aws_env.setattr("botocore.endpoint.Endpoint._send", send)
    llm = BedrockClient("eu-north-1", role_arn=LEADS["llm_leads_role_arn"], role_session_name="leads")
    assert llm.chat("eu.anthropic.claude-haiku-4-5-20251001-v1:0", "s", [{"role": "user", "content": "q"}], LeadQuery)

    sts, bedrock = sent
    assert sts.url.startswith("https://sts.eu-north-1.amazonaws.com")
    sts_body = sts.body.decode() if isinstance(sts.body, bytes) else sts.body
    assert "Action=AssumeRole" in sts_body and "RoleSessionName=leads" in sts_body
    assert "agentack-agents-leads" in sts_body
    auth = lambda r: r.headers["Authorization"].decode() if isinstance(r.headers["Authorization"], bytes) else r.headers["Authorization"]  # noqa: E731
    assert "Credential=instancekey/" in auth(sts)
    assert "bedrock-runtime.eu-north-1" in bedrock.url and "Credential=ASIAROLEKEY/" in auth(bedrock)


def test_a_refused_assume_role_is_llm_http_403(aws_env):  # noqa: F811
    from botocore.awsrequest import AWSResponse

    aws_env.setenv("AWS_ACCESS_KEY_ID", "instancekey")
    aws_env.setenv("AWS_SECRET_ACCESS_KEY", "instancesecret")
    denied = b"""<ErrorResponse><Error><Type>Sender</Type><Code>AccessDenied</Code><Message>no</Message></Error></ErrorResponse>"""
    aws_env.setattr(
        "botocore.endpoint.Endpoint._send",
        lambda endpoint, request: AWSResponse(request.url, 403, {"Content-Type": "text/xml"}, _Raw(denied)),
    )
    llm = BedrockClient("eu-north-1", role_arn=LEADS["llm_leads_role_arn"], sleep=lambda s: None)
    with pytest.raises(LLMError) as exc:
        llm.chat("m", "s", [{"role": "user", "content": "q"}], LeadQuery)
    assert exc.value.code == "llm_http_403"


def test_no_source_credentials_is_llm_http_403(aws_env):  # noqa: F811
    llm = BedrockClient("eu-north-1", role_arn=LEADS["llm_leads_role_arn"], sleep=lambda s: None)
    with pytest.raises(LLMError) as exc:
        llm.chat("m", "s", [{"role": "user", "content": "q"}], LeadQuery)
    assert exc.value.code == "llm_http_403" and llm._client is None


def test_csv_is_stored_compressed(env):
    job = env.run()
    stored = env.store.lead_csv(job["job_id"])
    assert gzip.decompress(stored).startswith("\ufeffname".encode())
