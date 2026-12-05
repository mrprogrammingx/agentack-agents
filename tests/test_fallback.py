"""The Builder's fallback: a few tries on the primary, then the fallback model. No network."""

import pytest

from agent.config import Settings
from agent.llm import FallbackLLM, LLMError, QuotaExhausted
from agent.pipeline import make_llms
from agent.schemas import Review


class Scripted:
    def __init__(self, *results):
        self.results, self.calls = list(results), []

    def chat(self, model, system, messages, schema, on_text=None):
        self.calls.append(model)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def make(primary, fallback, now=None, **kw):
    clock = now or (lambda: 0.0)
    return FallbackLLM(primary, fallback, "nemotron", sleep=lambda s: None, clock=clock, **kw)


def test_primary_answers():
    p, f = Scripted({"ok": 1}), Scripted()
    assert make(p, f).chat("gemini", "s", [], Review) == {"ok": 1} and f.calls == []


def test_temporary_errors_are_retried_then_fall_back():
    p = Scripted(LLMError("llm_http_503"), LLMError("llm_timeout"), LLMError("llm_http_500"))
    f = Scripted({"from": "fallback"})
    assert make(p, f, attempts=3).chat("gemini", "s", [], Review) == {"from": "fallback"}
    assert p.calls == ["gemini"] * 3 and f.calls == ["nemotron"]


def test_a_retry_can_succeed():
    p, f = Scripted(LLMError("llm_http_503"), {"ok": 2}), Scripted()
    assert make(p, f).chat("gemini", "s", [], Review) == {"ok": 2} and f.calls == []


def test_quota_switches_at_once_and_cools_down():
    t = [0.0]
    p, f = Scripted(QuotaExhausted(), {"ok": "later"}), Scripted({"a": 1}, {"b": 2})
    llm = make(p, f, now=lambda: t[0], cooldown_seconds=900)
    assert llm.chat("gemini", "s", [], Review) == {"a": 1}
    t[0] = 100
    assert llm.chat("gemini", "s", [], Review) == {"b": 2}  # still cooling down: primary skipped
    assert p.calls == ["gemini"]
    t[0] = 1000
    assert llm.chat("gemini", "s", [], Review) == {"ok": "later"}


def test_invalid_output_switches_at_once():
    p, f = Scripted(LLMError("llm_invalid_output")), Scripted({"ok": 3})
    assert make(p, f).chat("gemini", "s", [], Review) == {"ok": 3} and len(p.calls) == 1


def test_the_fallback_failing_is_the_error():
    p, f = Scripted(QuotaExhausted()), Scripted(LLMError("llm_http_502"))
    with pytest.raises(LLMError):
        make(p, f).chat("gemini", "s", [], Review)


def test_settings_build_the_fallback_only_when_set():
    base = dict(_env_file=None, llm_base_url="https://g.example/v1", llm_api_key="k", llm_model_builder="gemini")
    assert not isinstance(make_llms(Settings(**base)).builder, FallbackLLM)
    llms = make_llms(Settings(**base, llm_model_builder_fallback="nemotron",
                              llm_builder_fallback_base_url="https://o.example/api/v1", llm_builder_fallback_api_key="k2"))
    assert isinstance(llms.builder, FallbackLLM) and llms.builder.fallback_model == "nemotron"
    bad = Settings(**base, llm_model_builder_fallback="n", llm_builder_fallback_base_url="ftp://x")
    assert any("FALLBACK_BASE_URL" in p for p in bad.service_problems())
