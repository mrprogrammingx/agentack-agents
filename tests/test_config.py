"""The service's startup settings check: each case that must stop it from starting."""

import pytest

from agent.config import Settings, load_service_settings

GOOD = dict(
    _env_file=None,
    agentack_api_base_url="http://api:8000",
    agent_hash_secret="h" * 32,
    agent_ip_hash_salt="s" * 32,
    llm_base_url="http://llm.example.com/v1",
    llm_api_key="llm-key",
    llm_model_planner="m",
    llm_model_builder="m",
    llm_model_reviewer="m",
)


def problems(**overrides) -> list[str]:
    settings, found = load_service_settings(**{**GOOD, **overrides})
    return found


def test_good_settings_start():
    settings, found = load_service_settings(**GOOD)
    assert found == [] and settings is not None


def test_guest_builds_off_by_default():
    assert Settings(_env_file=None).agent_guest_builds is False


@pytest.mark.parametrize("name", ["agent_hash_secret", "agent_ip_hash_salt"])
@pytest.mark.parametrize("value, words", [("", "is missing"), ("x" * 31, "is shorter than 32 characters")])
def test_secrets_missing_or_short(name, value, words):
    assert problems(**{name: value}) == [f"{name.upper()} {words}; make one with: openssl rand -hex 32"]


def test_llm_key_missing_unless_every_agent_has_one():
    found = problems(llm_api_key="", llm_planner_api_key="p", llm_builder_api_key="b")
    assert found == ["LLM_API_KEY is missing and LLM_REVIEWER_API_KEY is not set"]
    assert problems(llm_api_key="", llm_planner_api_key="p", llm_builder_api_key="b", llm_reviewer_api_key="r") == []


@pytest.mark.parametrize("url", ["", "api:8000", "ftp://api:8000", "http://", "localhost"])
def test_agentack_url_must_be_http(url):
    assert problems(agentack_api_base_url=url) == [
        "AGENTACK_API_BASE_URL must be an http(s) URL, e.g. http://api:8000"
    ]


@pytest.mark.parametrize(
    "name",
    ["agent_daily_llm_calls", "agent_builds_per_ip_per_day", "agent_free_new_sites_per_day",
     "agent_max_concurrent_builds", "agent_shutdown_grace_seconds", "agent_guest_follow_ups"],
)
@pytest.mark.parametrize("value", [0, -3])
def test_limits_must_be_positive(name, value):
    assert problems(**{name: value}) == [f"{name.upper()} must be a positive whole number"]


@pytest.mark.parametrize("value", ["abc", "1.5", ""])
def test_limits_must_be_whole_numbers(monkeypatch, value):
    monkeypatch.setenv("AGENT_STANDARD_NEW_SITES_PER_DAY", value)
    settings, found = load_service_settings(**GOOD)
    assert settings is None
    assert len(found) == 1 and found[0].startswith("AGENT_STANDARD_NEW_SITES_PER_DAY must be a positive whole number")


def test_reserved_calls_must_fit_the_budget():
    assert problems(agent_reserved_calls=200) == [
        "AGENT_RESERVED_CALLS must be a whole number from 0 to AGENT_DAILY_LLM_CALLS - 1"
    ]
    assert problems(agent_reserved_calls=199) == []


def test_serve_refuses_to_start_with_one_line_per_setting(monkeypatch, tmp_path, capsys):
    from agent import service

    monkeypatch.chdir(tmp_path)  # no .env here
    for name in ("AGENT_HASH_SECRET", "AGENT_IP_HASH_SALT", "LLM_API_KEY", "LLM_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT_HASH_SECRET", "too-short")
    with pytest.raises(SystemExit) as exc:
        service.serve()
    assert exc.value.code == 2
    lines = capsys.readouterr().err.strip().splitlines()
    assert lines[0] == "error: AGENT_HASH_SECRET is shorter than 32 characters; make one with: openssl rand -hex 32"
    assert all(line.startswith("error: ") for line in lines)


# ---- public deployment (Milestone 4) -----------------------------------------------------------

@pytest.mark.parametrize(
    "origin",
    ["https://www.example.com", "https://example.com:8443", "http://localhost:8000", "http://127.0.0.1:8000", ""],
)
def test_allowed_origin_accepts_one_origin(origin):
    assert problems(agent_allowed_origin=origin) == []


@pytest.mark.parametrize(
    "origin",
    ["https://www.example.com/", "https://www.example.com/build", "http://www.example.com", "www.example.com",
     "*", "https://a.example.com,https://b.example.com", "https://user@www.example.com"],
)
def test_allowed_origin_must_be_exactly_one_https_origin(origin):
    [problem] = problems(agent_allowed_origin=origin)
    assert problem.startswith("AGENT_ALLOWED_ORIGIN must be one origin")


@pytest.mark.parametrize("seconds", [0, -1, 100, 300])
def test_ping_must_beat_cloudflares_idle_timeout(seconds):
    [problem] = problems(agent_sse_ping_seconds=seconds)
    assert problem.startswith("AGENT_SSE_PING_SECONDS must be a positive number under 100")
    assert problems(agent_sse_ping_seconds=15) == []


# ---- LLM providers (Amazon Bedrock) ------------------------------------------------------------

BEDROCK = dict(GOOD, llm_base_url="", llm_api_key="", llm_provider="bedrock", llm_bedrock_region="eu-central-1")


def test_provider_defaults_to_openai_and_can_be_set_per_agent():
    settings = Settings(**GOOD)
    assert [settings.provider(r) for r in ("planner", "builder", "reviewer", "builder_fallback")] == ["openai"] * 4
    settings = Settings(**GOOD, llm_provider="bedrock", llm_reviewer_provider="openai")
    assert [settings.provider(r) for r in ("planner", "builder", "reviewer", "builder_fallback")] == [
        "bedrock", "bedrock", "openai", "bedrock"
    ]
    assert Settings(**GOOD, llm_builder_fallback_provider="bedrock").provider("builder_fallback") == "bedrock"


def test_bedrock_needs_no_base_url_or_key():
    assert problems(**BEDROCK) == []
    settings, _ = load_service_settings(**BEDROCK)
    assert settings.missing_llm() == []


def test_bedrock_region_falls_back_to_aws_region():
    assert Settings(**BEDROCK).bedrock_region() == "eu-central-1"
    assert Settings(**{**BEDROCK, "llm_bedrock_region": "", "aws_region": "eu-west-1"}).bedrock_region() == "eu-west-1"
    found = problems(**{**BEDROCK, "llm_bedrock_region": "", "aws_region": ""})
    assert found == [
        "LLM_BEDROCK_REGION (or AWS_REGION) is missing; the agents on Amazon Bedrock need it (planner, builder, reviewer)"
    ]
    settings, _ = load_service_settings(**{**BEDROCK, "llm_bedrock_region": "", "aws_region": ""})
    assert settings.missing_llm() == ["LLM_BEDROCK_REGION (or AWS_REGION)"]


def test_bedrock_still_needs_a_model():
    assert problems(**{**BEDROCK, "llm_model_builder": ""}) == ["LLM_MODEL_BUILDER is missing"]


def test_mixed_providers_check_each_agent():
    mixed = dict(GOOD, llm_base_url="", llm_api_key="", llm_planner_provider="bedrock", aws_region="eu-central-1",
                 llm_builder_base_url="http://b.example.com/v1", llm_builder_api_key="b")
    assert problems(**mixed) == [
        "LLM_API_KEY is missing and LLM_REVIEWER_API_KEY is not set",
        "LLM_BASE_URL is missing or not an http(s) URL, and LLM_REVIEWER_BASE_URL is not set",
    ]


def test_bedrock_builder_fallback_needs_only_a_region():
    fallback = dict(GOOD, llm_model_builder_fallback="eu.model", llm_builder_fallback_provider="bedrock")
    assert problems(**fallback, llm_bedrock_region="eu-central-1") == []
    [problem] = problems(**fallback, llm_bedrock_region="", aws_region="")
    assert problem.startswith("LLM_BEDROCK_REGION (or AWS_REGION) is missing") and "builder fallback" in problem


def test_bad_provider_effort_or_max_tokens_stop_the_service():
    for overrides in ({"llm_provider": "anthropic"}, {"llm_builder_effort": "extreme"}):
        settings, found = load_service_settings(**{**GOOD, **overrides})
        assert settings is None and len(found) == 1
    assert problems(llm_builder_max_tokens=0) == ["LLM_BUILDER_MAX_TOKENS must be a positive whole number"]
    assert Settings(**GOOD).llm_planner_max_tokens == 16000
    assert Settings(**GOOD).llm_builder_max_tokens == 64000
    assert Settings(**GOOD).llm_reviewer_max_tokens == 8000
