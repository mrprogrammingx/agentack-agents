import json
import logging

import httpx
import pytest

from agent.llm import LLMClient, LLMError, QuotaExhausted, json_schema_for
from agent.schemas import MasterPlan, Review

SECRET = "sk-test-secret"
GOOD = {"not_given": [], "pass": True, "summary": "fine", "issues": []}


def completion(content: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        },
    )


class Scripted:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.bodies: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        assert request.headers["authorization"] == f"Bearer {SECRET}"
        self.bodies.append(json.loads(request.content))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def client(handler, **kwargs) -> tuple[LLMClient, list[float]]:
    sleeps: list[float] = []
    llm = LLMClient(
        "http://llm.example.com/v1", SECRET, transport=httpx.MockTransport(handler), sleep=sleeps.append, **kwargs
    )
    return llm, sleeps


def ask(llm):
    return llm.chat("model-x", "You review sites.", [{"role": "user", "content": "the files"}], Review)


def test_structured_output_request_and_parse():
    handler = Scripted(completion(json.dumps(GOOD)))
    llm, _ = client(handler)

    assert ask(llm) == GOOD
    body = handler.bodies[0]
    assert body["model"] == "model-x"
    assert body["response_format"]["type"] == "json_schema"
    assert body["messages"][0]["role"] == "system" and "JSON Schema" in body["messages"][0]["content"]
    assert body["messages"][1] == {"role": "user", "content": "the files"}


def test_code_fences_are_stripped():
    llm, _ = client(Scripted(completion("```json\n" + json.dumps(GOOD) + "\n```")))
    assert ask(llm) == GOOD


def test_invalid_json_retried_once_then_succeeds():
    handler = Scripted(completion("{not json"), completion(json.dumps(GOOD)))
    llm, _ = client(handler)
    assert ask(llm) == GOOD
    assert "not a valid JSON object" in handler.bodies[1]["messages"][-1]["content"]


def test_schema_mismatch_twice_fails_cleanly():
    llm, _ = client(Scripted(completion('{"summary": 1}'), completion('{"issues": "no"}')))
    with pytest.raises(LLMError) as exc:
        ask(llm)
    assert exc.value.code == "llm_invalid_output"


def test_429_becomes_quota_exhausted_without_retry():
    handler = Scripted(httpx.Response(429, json={"error": {"status": "RESOURCE_EXHAUSTED"}}))
    llm, sleeps = client(handler)
    with pytest.raises(QuotaExhausted) as exc:
        ask(llm)
    assert exc.value.code == "quota_exhausted"
    assert sleeps == []


def test_quota_error_with_other_status_is_detected():
    llm, _ = client(Scripted(httpx.Response(403, json={"error": {"message": "Quota exceeded for project"}})))
    with pytest.raises(QuotaExhausted):
        ask(llm)


def test_server_error_retried_once_with_backoff():
    handler = Scripted(httpx.Response(503, text="unavailable"), completion(json.dumps(GOOD)))
    llm, sleeps = client(handler)
    assert ask(llm) == GOOD
    assert sleeps == [2.0]


def test_repeated_errors_fail_cleanly():
    llm, _ = client(Scripted(httpx.ReadTimeout("slow"), httpx.Response(500, text="boom")))
    with pytest.raises(LLMError) as exc:
        ask(llm)
    assert exc.value.code == "llm_http_500"


def test_json_schema_rejected_falls_back_to_json_object():
    handler = Scripted(httpx.Response(400, json={"error": {"message": "bad response_format"}}), completion(json.dumps(GOOD)))
    llm, sleeps = client(handler)
    assert ask(llm) == GOOD
    assert handler.bodies[1]["response_format"] == {"type": "json_object"}
    assert sleeps == []


def test_no_response_format_in_none_mode():
    handler = Scripted(completion(json.dumps(GOOD)))
    llm, _ = client(handler, structured_output="none")
    ask(llm)
    assert "response_format" not in handler.bodies[0]


def test_logs_never_contain_key_prompt_or_output(caplog):
    caplog.set_level(logging.DEBUG)
    handler = Scripted(completion("{oops"), completion(json.dumps({**GOOD, "summary": "SECRET-OUTPUT"})))
    llm, _ = client(handler)
    llm.chat("model-x", "SECRET-SYSTEM", [{"role": "user", "content": "SECRET-PROMPT"}], Review)
    logs = caplog.text
    assert "model-x" in logs and "prompt_tokens=10" in logs
    for secret in (SECRET, "SECRET-SYSTEM", "SECRET-PROMPT", "SECRET-OUTPUT"):
        assert secret not in logs


def test_schema_inlines_refs_and_keeps_title_properties():
    schema = json_schema_for(MasterPlan)
    text = json.dumps(schema)
    assert "$ref" not in text and "$defs" not in text
    page_props = schema["properties"]["pages"]["items"]["properties"]
    assert "title" in page_props  # a field named "title" survives title-stripping
    assert "pass" in json_schema_for(Review)["properties"]


# ---- images ------------------------------------------------------------------------------------

def test_an_image_block_is_sent_as_a_data_url():
    from agent.llm import image_block

    handler = Scripted(completion(json.dumps(GOOD)))
    llm, _ = client(handler)
    content = [{"text": "does it fit?"}, image_block(b"\xff\xd8jpeg", "jpeg")]
    llm.chat("model-x", "s", [{"role": "user", "content": content}], Review)
    sent = handler.bodies[0]["messages"][1]["content"]
    assert sent[0] == {"type": "text", "text": "does it fit?"}
    assert sent[1] == {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,/9hqcGVn"}}


def test_image_block_refuses_unknown_formats():
    from agent.llm import image_block

    with pytest.raises(ValueError):
        image_block(b"x", "bmp")
