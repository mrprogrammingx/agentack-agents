"""BedrockClient (boto3 Converse / ConverseStream) against a fake client or botocore's Stubber. No AWS calls."""

import json
import logging

import boto3
import pytest
from botocore.exceptions import (
    ClientError,
    EndpointConnectionError,
    EventStreamError,
    NoCredentialsError,
    ReadTimeoutError,
    ResponseStreamingError,
)
from botocore.stub import Stubber
from urllib3.exceptions import IncompleteRead

from agent.bedrock import BedrockClient
from agent.llm import FallbackLLM, LLMError, QuotaExhausted, bedrock_schema, fits_bedrock_limits, json_schema_for
from agent.schemas import MasterPlan, PlanWithQuestions, Review, SiteFiles

MODEL = "eu.anthropic.claude-test"
GOOD = {"not_given": [], "pass": True, "summary": "fine", "issues": []}
SITE = {"files": [{"path": "index.html", "content": "<h1>Hi</h1>", "encoding": "utf8"}], "made_up": [],
        "summary": "", "suggestions": []}
PLAN = MasterPlan(site_name="Bakery").model_dump()


def reply(text: str, stop: str = "end_turn") -> dict:
    return {
        "output": {"message": {"role": "assistant", "content": [{"text": text}]}},
        "stopReason": stop,
        "usage": {"inputTokens": 11, "outputTokens": 7, "totalTokens": 18},
        "metrics": {"latencyMs": 5},
    }


def stream(*pieces, stop: str = "end_turn", error: Exception | None = None) -> list:
    """ConverseStream events; `error` is raised after the pieces, as botocore raises an exception event."""
    events: list = [{"messageStart": {"role": "assistant"}}]
    events += [{"contentBlockDelta": {"delta": {"text": p}, "contentBlockIndex": 0}} for p in pieces]
    if error is not None:
        return events + [error]
    return events + [
        {"contentBlockStop": {"contentBlockIndex": 0}},
        {"messageStop": {"stopReason": stop}},
        {"metadata": {"usage": {"inputTokens": 11, "outputTokens": 7, "totalTokens": 18}, "metrics": {"latencyMs": 5}}},
    ]


def aws_error(code: str, status: int | None = None, headers: dict | None = None, op: str = "Converse") -> ClientError:
    meta = {"HTTPHeaders": headers or {}}
    if status is not None:
        meta["HTTPStatusCode"] = status
    return ClientError({"Error": {"Code": code, "Message": "detail"}, "ResponseMetadata": meta}, op)


class FakeBedrock:
    """converse / converse_stream that replay scripted results (a reply dict, a list of events, or an exception)."""

    def __init__(self, *results):
        self.results = list(results)
        self.requests: list[tuple[str, dict]] = []

    def _next(self, kind, request):
        self.requests.append((kind, request))
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def converse(self, **request):
        return self._next("converse", request)

    def converse_stream(self, **request):
        events = self._next("stream", request)

        def gen():
            for event in events:
                if isinstance(event, Exception):
                    raise event
                yield event

        return {"stream": gen()}


def make(*results, **kwargs) -> tuple[BedrockClient, FakeBedrock, list[float]]:
    fake, sleeps = FakeBedrock(*results), []
    kwargs.setdefault("jitter", lambda low, high: (low + high) / 2)
    return BedrockClient("eu-central-1", client=fake, sleep=sleeps.append, **kwargs), fake, sleeps


def ask(llm, schema=Review, on_text=None):
    return llm.chat(MODEL, "You review sites.", [{"role": "user", "content": "the files"}], schema, on_text=on_text)


def all_objects(node):
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield node
        for key, value in node.items():
            yield from all_objects(list(value.values()) if key == "properties" else value)
    elif isinstance(node, list):
        for value in node:
            yield from all_objects(value)


# ---- schemas ----------------------------------------------------------------------------------

@pytest.mark.parametrize(
    "schema, fits", [(SiteFiles, True), (Review, True), (MasterPlan, False), (PlanWithQuestions, False)]
)
def test_our_schemas_against_bedrock_limits(schema, fits):
    schema_json = json_schema_for(schema)
    assert fits_bedrock_limits(schema_json) is fits
    strict = bedrock_schema(schema_json)
    objects = list(all_objects(strict))
    assert objects and all(obj["additionalProperties"] is False for obj in objects)
    assert "additionalProperties" not in json.dumps(schema_json)  # the original is untouched


def test_limits_on_keywords_and_counts():
    def obj(props, required=()):
        return {"type": "object", "properties": props, "required": list(required)}

    assert fits_bedrock_limits(obj({"minimum": {"type": "string"}}))  # a field name, not the keyword
    assert not fits_bedrock_limits(obj({"a": {"type": "string", "maxLength": 3}}))
    assert not fits_bedrock_limits(obj({"a": {"type": "integer", "minimum": 0}}))
    assert not fits_bedrock_limits(obj({"a": {"type": "array", "items": {"type": "string"}, "minItems": 2}}))
    assert fits_bedrock_limits(obj({"a": {"type": "array", "items": {"type": "string"}, "minItems": 1}}))
    assert fits_bedrock_limits(obj({f"p{i}": {"type": "string"} for i in range(12)}))
    assert not fits_bedrock_limits(obj({f"p{i}": {"type": "string"} for i in range(13)}))
    assert fits_bedrock_limits(obj({f"p{i}": {"type": "string"} for i in range(13)}, required=["p0"]))
    union = {f"u{i}": {"anyOf": [{"type": "string"}, {"type": "null"}]} for i in range(17)}
    assert not fits_bedrock_limits(obj(union, required=union))


# ---- request shape ----------------------------------------------------------------------------

def test_request_shape_with_text_format():
    llm, fake, _ = make(reply(json.dumps(GOOD)))
    assert ask(llm) == GOOD
    kind, request = fake.requests[0]
    assert kind == "converse"
    assert request["modelId"] == MODEL
    assert request["system"][0]["text"].startswith("You review sites.")
    assert "JSON Schema" in request["system"][0]["text"]
    assert request["messages"] == [{"role": "user", "content": [{"text": "the files"}]}]
    assert request["inferenceConfig"] == {"maxTokens": 8000}
    text_format = request["outputConfig"]["textFormat"]
    assert text_format["type"] == "json_schema"
    assert text_format["structure"]["jsonSchema"]["name"] == "Review"
    sent = json.loads(text_format["structure"]["jsonSchema"]["schema"])
    assert sent == bedrock_schema(json_schema_for(Review))
    assert all(obj["additionalProperties"] is False for obj in all_objects(sent))
    assert "effort" not in request["outputConfig"]


def test_site_files_get_text_format_when_streamed():
    llm, fake, _ = make(stream(json.dumps(SITE)), max_tokens=64000)
    assert ask(llm, SiteFiles, on_text=lambda d, n: None) == SITE
    kind, request = fake.requests[0]
    assert kind == "stream" and request["inferenceConfig"] == {"maxTokens": 64000}
    assert request["outputConfig"]["textFormat"]["structure"]["jsonSchema"]["name"] == "SiteFiles"


@pytest.mark.parametrize("schema", [MasterPlan, PlanWithQuestions])
def test_planner_schemas_are_prompt_only(schema):
    llm, fake, _ = make(reply(json.dumps(PLAN)))
    ask(llm, schema)
    request = fake.requests[0][1]
    assert "outputConfig" not in request
    assert "JSON Schema" in request["system"][0]["text"]


def test_effort_and_prompt_only_mode():
    llm, fake, _ = make(reply(json.dumps(PLAN)), reply(json.dumps(GOOD)), effort="high")
    ask(llm, MasterPlan)
    assert fake.requests[0][1]["outputConfig"] == {"effort": "high"}
    llm2, fake2, _ = make(reply(json.dumps(GOOD)), structured_output=False)
    ask(llm2)
    assert "outputConfig" not in fake2.requests[0][1]


def test_request_passes_botocore_validation_with_stubber():
    """The real bedrock-runtime client validates our parameters against its service model (no network)."""
    real = boto3.client("bedrock-runtime", region_name="eu-central-1",
                        aws_access_key_id="testing", aws_secret_access_key="testing")
    with Stubber(real) as stub:
        stub.add_response("converse", reply(json.dumps(GOOD)))
        llm = BedrockClient("eu-central-1", client=real, effort="medium")
        assert ask(llm) == GOOD
        stub.assert_no_pending_responses()


@pytest.fixture
def aws_env(monkeypatch, tmp_path):
    """An environment where boto3 finds only what a test sets: no profile, keys, config files or metadata."""
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY",
                 "AWS_SESSION_TOKEN", "AWS_ROLE_ARN", "AWS_WEB_IDENTITY_TOKEN_FILE", "AWS_BEARER_TOKEN_BEDROCK",
                 "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "AWS_CONTAINER_CREDENTIALS_FULL_URI"):
        monkeypatch.delenv(name, raising=False)
    empty = tmp_path / "aws-empty"
    empty.write_text("")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(empty))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(empty))
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    return monkeypatch


def test_default_client_config(aws_env):
    aws_env.setenv("AWS_ACCESS_KEY_ID", "testkey")
    aws_env.setenv("AWS_SECRET_ACCESS_KEY", "testsecret")
    llm = BedrockClient("eu-central-1", timeout=123)
    assert llm._client is None  # nothing is created until the first call
    client = llm._bedrock()  # creating a client makes no network call
    assert llm._bedrock() is client
    config = client.meta.config
    assert client.meta.region_name == "eu-central-1"
    assert config.retries["total_max_attempts"] == 1  # botocore never retries on its own
    assert config.read_timeout == 123 and config.connect_timeout == 10


# ---- success, streaming, invalid output -------------------------------------------------------

def test_streaming_deltas_reach_on_text_in_order():
    text = json.dumps(GOOD)
    pieces = [text[:5], text[5:20], text[20:]]
    seen: list[tuple[str, bool]] = []
    llm, fake, _ = make(stream(*pieces))
    assert ask(llm, on_text=lambda delta, new: seen.append((delta, new))) == GOOD
    assert seen == [(pieces[0], True), (pieces[1], False), (pieces[2], False)]


def test_invalid_json_retried_once_in_one_user_turn():
    llm, fake, _ = make(reply("{not json"), reply(json.dumps(GOOD)))
    assert ask(llm) == GOOD
    messages = fake.requests[1][1]["messages"]
    assert len(messages) == 1 and messages[0]["role"] == "user"  # Converse wants alternating roles
    assert messages[0]["content"][0] == {"text": "the files"}
    assert "not a valid JSON object" in messages[0]["content"][1]["text"]


def test_invalid_twice_fails_cleanly():
    llm, _, _ = make(reply('{"summary": 1}'), reply('{"issues": "no"}'))
    with pytest.raises(LLMError) as exc:
        ask(llm)
    assert exc.value.code == "llm_invalid_output"


def test_max_tokens_counts_as_invalid_output():
    llm, fake, _ = make(reply(json.dumps(GOOD), stop="max_tokens"), reply(json.dumps({**GOOD, "summary": "again"})))
    assert ask(llm)["summary"] == "again"
    assert len(fake.requests) == 2


def test_streamed_retry_restarts_on_text():
    seen = []
    llm, _, _ = make(stream("{trunc", stop="max_tokens"), stream(json.dumps(GOOD)))
    ask(llm, on_text=lambda d, new: seen.append(new))
    assert seen == [True, True]


# ---- structured-output fallback ---------------------------------------------------------------

def test_text_format_rejected_falls_back_for_good():
    llm, fake, sleeps = make(aws_error("ValidationException", 400), reply(json.dumps(GOOD)), reply(json.dumps(GOOD)))
    assert ask(llm) == GOOD
    assert "textFormat" in fake.requests[0][1]["outputConfig"]
    assert "outputConfig" not in fake.requests[1][1]
    ask(llm)
    assert "outputConfig" not in fake.requests[2][1]  # remembered
    assert sleeps == []


def test_validation_error_without_text_format_is_400():
    llm, fake, _ = make(aws_error("ValidationException", 400))
    with pytest.raises(LLMError) as exc:
        ask(llm, MasterPlan)
    assert exc.value.code == "llm_http_400" and len(fake.requests) == 1


# ---- errors -----------------------------------------------------------------------------------

def test_throttled_twice_is_quota_exhausted_after_a_jittered_wait():
    windows = []
    llm, fake, sleeps = make(aws_error("ThrottlingException", 429), aws_error("ThrottlingException", 429),
                             jitter=lambda low, high: windows.append((low, high)) or 4.2)
    with pytest.raises(QuotaExhausted):
        ask(llm)
    assert windows == [(2.0, 6.0)] and sleeps == [4.2] and len(fake.requests) == 2


def test_throttled_once_then_ok():
    llm, _, sleeps = make(aws_error("ThrottlingException", 429), reply(json.dumps(GOOD)))
    assert ask(llm) == GOOD and sleeps == [4.0]


def test_service_quota_exceeded_at_once():
    llm, fake, sleeps = make(aws_error("ServiceQuotaExceededException", 400))
    with pytest.raises(QuotaExhausted):
        ask(llm)
    assert len(fake.requests) == 1 and sleeps == []


@pytest.mark.parametrize(
    "code, status, expected",
    [
        ("InternalServerException", 500, "llm_http_500"),
        ("ServiceUnavailableException", 503, "llm_http_503"),
        ("ServiceUnavailableException", 529, "llm_http_529"),
        ("ModelNotReadyException", 429, "llm_http_503"),
    ],
)
def test_server_errors_retried_once(code, status, expected):
    llm, fake, sleeps = make(aws_error(code, status), aws_error(code, status))
    with pytest.raises(LLMError) as exc:
        ask(llm)
    assert exc.value.code == expected and len(fake.requests) == 2 and sleeps == [2.0]


def test_server_error_then_ok():
    llm, _, _ = make(aws_error("ServiceUnavailableException", 503), reply(json.dumps(GOOD)))
    assert ask(llm) == GOOD


@pytest.mark.parametrize("header, wait", [("30", 10.0), ("4", 4.0), ("soon", 2.0)])
def test_529_honours_retry_after_up_to_10s(header, wait):
    error = aws_error("ServiceUnavailableException", 529, {"retry-after": header})
    llm, _, sleeps = make(error, reply(json.dumps(GOOD)))
    ask(llm)
    assert sleeps == [wait]


@pytest.mark.parametrize(
    "error, code",
    [
        (aws_error("ModelTimeoutException", 408), "llm_timeout"),
        (ReadTimeoutError(endpoint_url="https://bedrock.invalid"), "llm_timeout"),
        (EndpointConnectionError(endpoint_url="https://bedrock.invalid"), "llm_unreachable"),
    ],
)
def test_timeouts_and_connection_errors_retried_once(error, code):
    llm, fake, sleeps = make(error, error)
    with pytest.raises(LLMError) as exc:
        ask(llm)
    assert exc.value.code == code and len(fake.requests) == 2 and sleeps == [2.0]


@pytest.mark.parametrize(
    "error, code",
    [
        (aws_error("AccessDeniedException", 403), "llm_http_403"),
        (aws_error("UnrecognizedClientException", 403), "llm_http_403"),  # e.g. a wrong access key
        (NoCredentialsError(), "llm_http_403"),
        (aws_error("ResourceNotFoundException", 404), "llm_http_404"),
    ],
)
def test_client_errors_not_retried(error, code):
    llm, fake, sleeps = make(error)
    with pytest.raises(LLMError) as exc:
        ask(llm)
    assert exc.value.code == code and len(fake.requests) == 1 and sleeps == []


def test_errors_inside_a_stream():
    throttled = EventStreamError({"Error": {"Code": "throttlingException", "Message": "x"}}, "ConverseStream")
    broken = EventStreamError({"Error": {"Code": "internalServerException", "Message": "x"}}, "ConverseStream")
    seen = []
    llm, fake, sleeps = make(stream("{", error=throttled), stream("{", error=broken), stream(json.dumps(GOOD)))
    assert ask(llm, on_text=lambda d, new: seen.append(new)) == GOOD
    assert sleeps == [4.0, 2.0] and seen.count(True) == 3


def test_fallback_llm_switches_when_bedrock_is_throttled():
    primary, _, _ = make(aws_error("ThrottlingException", 429), aws_error("ThrottlingException", 429))

    class Other:
        calls: list = []

        def chat(self, model, system, messages, schema, on_text=None):
            self.calls.append(model)
            return {"from": "fallback"}

    other = Other()
    llm = FallbackLLM(primary, other, "other-model", sleep=lambda s: None, clock=lambda: 0.0, cooldown_seconds=900)
    assert llm.chat(MODEL, "s", [{"role": "user", "content": "x"}], Review) == {"from": "fallback"}
    assert other.calls == ["other-model"] and llm._skip_until == 900


# ---- logging ----------------------------------------------------------------------------------

def test_logs_carry_numbers_only(caplog):
    caplog.set_level(logging.DEBUG)
    llm, _, _ = make(reply("{oops SECRET-BAD-OUTPUT"), aws_error("ServiceUnavailableException", 503),
                     reply(json.dumps({**GOOD, "summary": "SECRET-OUTPUT"})))
    llm.chat(MODEL, "SECRET-SYSTEM", [{"role": "user", "content": "SECRET-PROMPT"}], Review)
    logs = caplog.text
    assert MODEL in logs and "input_tokens=11" in logs and "output_tokens=7" in logs and "stop_reason=end_turn" in logs
    for secret in ("SECRET-SYSTEM", "SECRET-PROMPT", "SECRET-OUTPUT", "SECRET-BAD-OUTPUT", "detail"):
        assert secret not in logs


# ---- review additions: failures that must still become LLMError --------------------------------
# Anything that isn't an LLMError escapes FallbackLLM and ends the build as failed(internal_error).

def test_read_timeout_in_the_middle_of_a_stream_is_llm_timeout():
    # ConverseStream reads the raw urllib3 response, so a stalled stream raises urllib3's error,
    # not botocore's ReadTimeoutError (botocore's subclasses urllib3's, not the other way round).
    from urllib3.exceptions import ReadTimeoutError as Urllib3ReadTimeout

    stalled = Urllib3ReadTimeout(None, "https://bedrock.invalid", "Read timed out.")
    llm, fake, sleeps = make(stream("{", error=stalled), stream("{", error=stalled))
    with pytest.raises(LLMError) as exc:
        ask(llm, on_text=lambda d, new: None)
    assert exc.value.code == "llm_timeout" and len(fake.requests) == 2


def test_connection_dropped_in_the_middle_of_a_stream_is_llm_unreachable():
    from urllib3.exceptions import ProtocolError

    dropped = ProtocolError("Connection broken: IncompleteRead")
    llm, fake, _ = make(stream("{", error=dropped), stream(json.dumps(GOOD)))
    assert ask(llm, on_text=lambda d, new: None) == GOOD
    assert len(fake.requests) == 2


@pytest.mark.parametrize("make_error", ["partial", "retrieval"])
def test_broken_credentials_are_llm_http_403(make_error):
    # e.g. AWS_ACCESS_KEY_ID set in .env but AWS_SECRET_ACCESS_KEY left empty
    from botocore.exceptions import CredentialRetrievalError, PartialCredentialsError

    error = (
        PartialCredentialsError(provider="env", cred_var="AWS_SECRET_ACCESS_KEY")
        if make_error == "partial"
        else CredentialRetrievalError(provider="container-role", error_msg="timeout")
    )
    llm, fake, _ = make(error)
    with pytest.raises(LLMError) as exc:
        ask(llm)
    assert exc.value.code == "llm_http_403" and len(fake.requests) == 1


def test_unrelated_validation_error_does_not_turn_structured_output_off_for_good():
    # A ValidationException that isn't about the schema (e.g. input too long) also fails without
    # textFormat; structured output must stay on for the next, normal call.
    llm, fake, _ = make(
        aws_error("ValidationException", 400), aws_error("ValidationException", 400), reply(json.dumps(GOOD))
    )
    with pytest.raises(LLMError) as exc:
        ask(llm)
    assert exc.value.code == "llm_http_400"
    assert ask(llm) == GOOD
    assert "textFormat" in fake.requests[2][1].get("outputConfig", {})


def test_map_fields_are_not_sent_as_text_format():
    # A dict[str, ...] field is an object with an additionalProperties schema. bedrock_schema() would
    # overwrite it with false (forcing {}), so such a schema must not count as fitting.
    from pydantic import BaseModel

    class WithMap(BaseModel):
        labels: dict[str, str]

    schema_json = json_schema_for(WithMap)
    assert not fits_bedrock_limits(schema_json)


# ---- follow-ups to the review additions --------------------------------------------------------

@pytest.mark.parametrize(
    "error, code",
    [
        (ReadTimeoutError(endpoint_url="https://bedrock.invalid"), "llm_timeout"),
        (IncompleteRead(10, 5), "llm_unreachable"),
        (ResponseStreamingError(error="dropped"), "llm_unreachable"),
    ],
)
def test_other_mid_stream_failures_are_retried_once(error, code):
    llm, fake, sleeps = make(stream("{", error=error), stream("{", error=error))
    with pytest.raises(LLMError) as exc:
        ask(llm, on_text=lambda d, new: None)
    assert exc.value.code == code and len(fake.requests) == 2 and sleeps == [2.0]


def test_credential_errors_log_no_message(caplog):
    from botocore.exceptions import PartialCredentialsError

    caplog.set_level(logging.DEBUG)
    llm, _, _ = make(PartialCredentialsError(provider="env", cred_var="AWS_SECRET_ACCESS_KEY"))
    with pytest.raises(LLMError):
        ask(llm)
    assert "kind=PartialCredentialsError" in caplog.text and "AWS_SECRET_ACCESS_KEY" not in caplog.text


def test_text_format_stays_on_when_the_retry_without_it_never_succeeds():
    llm, fake, _ = make(
        aws_error("ValidationException", 400),
        aws_error("ServiceUnavailableException", 503),
        aws_error("ServiceUnavailableException", 503),
        reply(json.dumps(GOOD)),
    )
    with pytest.raises(LLMError) as exc:
        ask(llm)
    assert exc.value.code == "llm_http_503"
    assert [("textFormat" in r.get("outputConfig", {})) for _, r in fake.requests] == [True, False, False]
    ask(llm)
    assert "textFormat" in fake.requests[3][1]["outputConfig"]


def test_stream_without_message_stop_is_a_dropped_connection(caplog):
    # The connection closed before the end, and urllib3 didn't raise: a network problem, not bad output.
    caplog.set_level(logging.DEBUG)
    cut = stream(json.dumps(GOOD))[:-3]  # no contentBlockStop, messageStop or metadata
    llm, fake, sleeps = make(cut, stream(json.dumps(GOOD)))
    assert ask(llm, on_text=lambda d, new: None) == GOOD
    assert len(fake.requests) == 2 and sleeps == [2.0]
    assert "llm.no_stop_reason" in caplog.text and "code=llm_unreachable" in caplog.text
    assert "llm.invalid_output" not in caplog.text


def test_stream_ending_early_twice_is_llm_unreachable():
    text = json.dumps(GOOD)
    cut = [{"messageStart": {"role": "assistant"}},
           {"contentBlockDelta": {"delta": {"text": text[:4]}, "contentBlockIndex": 0}},
           {"contentBlockDelta": {"delta": {"text": text[4:9]}, "contentBlockIndex": 0}}]
    seen = []
    llm, fake, sleeps = make(cut, list(cut))
    with pytest.raises(LLMError) as exc:
        ask(llm, on_text=lambda d, new: seen.append(new))
    assert exc.value.code == "llm_unreachable" and len(fake.requests) == 2 and sleeps == [2.0]
    assert seen == [True, False, True, False]  # the retry starts a new piece of text


def test_bedrock_schema_keeps_a_map_fields_value_schema():
    from pydantic import BaseModel

    class WithMap(BaseModel):
        labels: dict[str, str]

    strict = bedrock_schema(json_schema_for(WithMap))
    assert strict["additionalProperties"] is False
    assert strict["properties"]["labels"]["additionalProperties"] == {"type": "string"}


# ---- credentials: checked on the first call, never at startup -----------------------------------

def test_half_set_key_fails_the_first_call_not_startup(aws_env):
    # AWS_ACCESS_KEY_ID in .env but AWS_SECRET_ACCESS_KEY missing: boto3 refuses while creating the client.
    aws_env.setenv("AWS_ACCESS_KEY_ID", "testkey")
    sleeps = []
    llm = BedrockClient("eu-central-1", sleep=sleeps.append)  # must not raise: the service still starts
    with pytest.raises(LLMError) as exc:
        ask(llm)
    assert exc.value.code == "llm_http_403" and sleeps == [] and llm._client is None


def test_no_credentials_fail_the_first_call(aws_env):
    # .env.example ships the keys empty: boto3 creates the client, then can't sign the request (no network).
    aws_env.setenv("AWS_ACCESS_KEY_ID", "")
    aws_env.setenv("AWS_SECRET_ACCESS_KEY", "")
    sleeps = []
    llm = BedrockClient("eu-central-1", sleep=sleeps.append)
    with pytest.raises(LLMError) as exc:
        ask(llm)
    assert exc.value.code == "llm_http_403" and sleeps == []


def test_client_creation_is_retried_on_the_next_call(monkeypatch):
    from botocore.exceptions import CredentialRetrievalError

    fake = FakeBedrock(reply(json.dumps(GOOD)))
    results = [CredentialRetrievalError(provider="container-role", error_msg="not ready"), fake]
    created = []

    def factory(self):
        created.append(self)
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(BedrockClient, "_make_client", factory)
    llm = BedrockClient("eu-central-1", sleep=lambda s: None)
    with pytest.raises(LLMError) as exc:
        ask(llm)
    assert exc.value.code == "llm_http_403"
    assert ask(llm) == GOOD  # the role is ready now
    assert len(created) == 2 and llm._client is fake


def test_an_injected_client_is_never_replaced(monkeypatch):
    monkeypatch.setattr(BedrockClient, "_make_client", lambda self: pytest.fail("must not create a client"))
    llm, fake, _ = make(reply(json.dumps(GOOD)))
    assert ask(llm) == GOOD and llm._client is fake


def test_credentials_that_appear_later_are_used(aws_env):
    # Empty keys: boto3 creates a client anyway and fails only when signing. That client must not be kept.
    aws_env.setenv("AWS_ACCESS_KEY_ID", "")
    aws_env.setenv("AWS_SECRET_ACCESS_KEY", "")
    llm = BedrockClient("eu-central-1", sleep=lambda s: None)
    with pytest.raises(LLMError) as exc:
        ask(llm)
    assert exc.value.code == "llm_http_403" and llm._client is None

    aws_env.setenv("AWS_ACCESS_KEY_ID", "testkey")
    aws_env.setenv("AWS_SECRET_ACCESS_KEY", "testsecret")

    class Sent(Exception):
        pass

    sent = []

    def capture(endpoint, request):  # stands in for the network: the request never leaves the process
        sent.append(request)
        raise Sent()

    aws_env.setattr("botocore.endpoint.Endpoint._send", capture)
    with pytest.raises(Sent):
        ask(llm)
    auth = sent[0].headers["Authorization"]
    auth = auth.decode() if isinstance(auth, bytes) else auth
    assert "Credential=testkey/" in auth  # a fresh client, signing with the new keys
    assert llm._client is not None


def test_an_injected_client_is_kept_after_a_credential_error():
    llm, fake, _ = make(NoCredentialsError(), reply(json.dumps(GOOD)))
    with pytest.raises(LLMError) as exc:
        ask(llm)
    assert exc.value.code == "llm_http_403" and llm._client is fake
    assert ask(llm) == GOOD


# ---- images ------------------------------------------------------------------------------------

def test_an_image_block_reaches_converse_as_format_and_bytes():
    from agent.llm import image_block

    llm, fake, _ = make(reply(json.dumps(GOOD)))
    content = [{"text": "does it fit?"}, image_block(b"\xff\xd8jpeg", "jpeg")]
    llm.chat(MODEL, "s", [{"role": "user", "content": content}], Review)
    assert fake.requests[0][1]["messages"] == [
        {"role": "user", "content": [{"text": "does it fit?"}, {"image": {"format": "jpeg", "source": {"bytes": b"\xff\xd8jpeg"}}}]}
    ]


def test_an_image_request_passes_botocore_validation():
    from agent.llm import image_block

    real = boto3.client("bedrock-runtime", region_name="eu-central-1",
                        aws_access_key_id="testing", aws_secret_access_key="testing")
    with Stubber(real) as stub:
        stub.add_response("converse", reply(json.dumps(GOOD)))
        llm = BedrockClient("eu-central-1", client=real)
        content = [{"text": "fit?"}, image_block(b"\xff\xd8jpeg", "jpeg")]
        assert llm.chat(MODEL, "s", [{"role": "user", "content": content}], Review) == GOOD
        stub.assert_no_pending_responses()


def test_a_retry_after_an_image_message_joins_the_same_user_turn():
    from agent.bedrock import _messages
    from agent.llm import image_block

    out = _messages([{"role": "user", "content": [{"text": "a"}, image_block(b"x", "png")]},
                     {"role": "user", "content": "again"}])
    assert len(out) == 1 and out[0]["content"][-1] == {"text": "again"} and len(out[0]["content"]) == 3
