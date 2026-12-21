"""Client for Amazon Bedrock (boto3 Converse / ConverseStream), with the same `chat` contract as LLMClient.

`chat(..., on_text=...)` uses ConverseStream and hands each text delta to `on_text(delta, new)`
(`new` is True for the first piece of each attempt); without `on_text` it uses Converse.

Structured output: schemas that fit Bedrock's limits are sent as `outputConfig.textFormat` (with
`additionalProperties: false` on every object). The others, and every schema once Bedrock has rejected
textFormat with a ValidationException, rely on the schema in the prompt. In both cases the reply is
parsed and retried once by the same code as LLMClient (`structured_chat`).

AWS credentials come from boto3's default chain (environment, shared config, instance or task role).
Logs only model names, timings, token counts, stop reasons and error codes; never credentials,
prompts or outputs.
"""

import json
import logging
import random
import time
from collections.abc import Callable

from botocore.config import Config
from botocore.exceptions import (
    ClientError,
    CredentialRetrievalError,
    HTTPClientError,
    NoCredentialsError,
    PartialCredentialsError,
    ReadTimeoutError,
    SSOError,
    TokenRetrievalError,
)
from botocore.exceptions import ConnectionError as BotoConnectionError
from pydantic import BaseModel
from urllib3.exceptions import HTTPError as Urllib3Error
from urllib3.exceptions import ReadTimeoutError as Urllib3ReadTimeout

from agent import usage as token_usage
from agent.llm import LLMError, OnText, QuotaExhausted, bedrock_schema, fits_bedrock_limits, structured_chat

log = logging.getLogger(__name__)

EFFORTS = ("low", "medium", "high")
# A stop reason other than these means the text is incomplete or not the model's answer: treated as
# invalid output, so the usual retry-once applies.
_COMPLETE_STOPS = ("end_turn", "stop_sequence")
THROTTLE_DELAY = (2.0, 6.0)  # seconds, with jitter, before the one retry after a ThrottlingException
RETRY_AFTER_CAP = 10.0
# HTTP status per error code, for errors that arrive inside a stream (they carry no status of their own).
_STATUS = {
    "ValidationException": 400,
    "AccessDeniedException": 403,
    "ResourceNotFoundException": 404,
    "ModelTimeoutException": 408,
    "ModelErrorException": 424,
    "ModelStreamErrorException": 424,
    "ThrottlingException": 429,
    "InternalServerException": 500,
    "ServiceUnavailableException": 503,
}
# Bedrock answers 429 here, but it means "the model is starting": temporary, like a 503, and retried
# as one (a 429 code would not be retried by FallbackLLM).
_STATUS_OVERRIDE = {"ModelNotReadyException": 503}
# Credentials that are missing, half set (a key ID without its secret) or can't be fetched (a role,
# SSO): the call can never succeed, so llm_http_403 at once, like AccessDeniedException.
class _StreamCut(Exception):
    """A ConverseStream that ended without its messageStop event: the connection dropped part-way,
    sometimes without urllib3 raising anything. A network problem, not the model's output."""


_CREDENTIAL_ERRORS = (
    NoCredentialsError, PartialCredentialsError, CredentialRetrievalError, TokenRetrievalError, SSOError,
)


class BedrockClient:
    def __init__(
        self,
        region: str,
        *,
        timeout: float = 180.0,
        max_tokens: int = 8000,
        effort: str = "",
        structured_output: bool = True,
        client=None,
        sleep: Callable[[float], None] = time.sleep,
        backoff_seconds: float = 2.0,
        jitter: Callable[[float, float], float] = random.uniform,
        role_arn: str = "",
        role_session_name: str = "",
    ):
        self._region = region
        # Optional: an IAM role assumed with the default chain's credentials (e.g. the instance role), so
        # one feature calls Bedrock as its own narrowly scoped identity. Refreshed before it expires.
        self._role_arn = role_arn.strip()
        self._role_session_name = role_session_name.strip() or "agentack-agents"
        self._timeout = timeout
        # Created on the first call (see _bedrock), not here: boto3 can raise a credential error while
        # creating a client, and that must fail a call with llm_http_403, not stop the service starting.
        self._client = client
        self._owns_client = client is None  # only a client we made is dropped after a credential error
        self._max_tokens = max_tokens
        self._effort = effort.strip()
        # Turned off for good once a request without textFormat succeeds right after Bedrock rejected one
        # with it. Only ever set False after a success, so concurrent builds sharing this client can't
        # undo each other's state or loop.
        self._structured = structured_output
        self._sleep = sleep
        self._backoff = backoff_seconds
        self._jitter = jitter

    def _make_client(self):
        import boto3.session  # only when Bedrock is used, so an OpenAI-only setup never loads it

        # A session of its own, not boto3's shared default one: that one keeps the credentials it found
        # first and isn't safe to create clients from in several threads at once.
        # One attempt per call: our own retry, throttle and fallback logic is the only one. (botocore's
        # retries={"max_attempts": 1} would mean one *retry*, two attempts in all.)
        session = boto3.session.Session()
        if self._role_arn:
            session = _assumed_role_session(session, self._role_arn, self._role_session_name, self._region)
        return session.client(
            "bedrock-runtime",
            region_name=self._region,
            config=Config(
                retries={"total_max_attempts": 1, "mode": "standard"}, read_timeout=self._timeout, connect_timeout=10
            ),
        )

    def _bedrock(self):
        """The boto3 client, created on first use. A creation that fails leaves none, and a call that fails
        for lack of credentials drops the one it used (boto3 creates a client without credentials and only
        fails when signing), so the next call starts again from a fresh session: credentials may appear
        later, e.g. a role that wasn't ready yet. Two builds creating one at the same time is harmless:
        the last one is kept."""
        client = self._client
        if client is None:
            client = self._client = self._make_client()
        return client

    def chat(
        self, model: str, system: str, messages: list[dict], schema: type[BaseModel], on_text: OnText | None = None
    ) -> dict:
        """Run one completion and return its output validated against `schema` (as a dict)."""

        def complete(system: str, convo: list[dict], schema_json: dict) -> str:
            return self._complete(model, system, convo, schema.__name__, schema_json, on_text)

        return structured_chat(model, system, messages, schema, complete)

    def _request(
        self, model: str, system: str, messages: list[dict], name: str, schema_json: dict, prompt_only: bool = False
    ) -> dict:
        request: dict = {
            "modelId": model,
            "system": [{"text": system}],
            "messages": _messages(messages),
            "inferenceConfig": {"maxTokens": self._max_tokens},
        }
        output: dict = {}
        if self._structured and not prompt_only and fits_bedrock_limits(schema_json):
            output["textFormat"] = {
                "type": "json_schema",
                "structure": {"jsonSchema": {"name": name, "schema": json.dumps(bedrock_schema(schema_json))}},
            }
        if self._effort:
            output["effort"] = self._effort
        if output:
            request["outputConfig"] = output
        return request

    def _complete(
        self, model: str, system: str, messages: list[dict], name: str, schema_json: dict, on_text: OnText | None
    ) -> str:
        throttled = retried = prompt_only = False
        while True:
            request = self._request(model, system, messages, name, schema_json, prompt_only)
            structured = "textFormat" in request.get("outputConfig", {})
            started = time.monotonic()
            delay = self._backoff
            error: LLMError
            try:
                if on_text is None:
                    text, stop, usage = self._converse(request)
                else:
                    text, stop, usage = self._converse_stream(request, on_text)
            except ClientError as exc:
                code, status = _error(exc)
                if code == "ThrottlingException":
                    if throttled:
                        log.warning("llm.quota_exhausted model=%s code=%s", model, code)
                        raise QuotaExhausted() from None
                    throttled = True
                    wait = self._jitter(*THROTTLE_DELAY)
                    log.warning("llm.throttled model=%s retry_in=%.1fs", model, wait)
                    self._sleep(wait)
                    continue
                # Converse doesn't list ServiceQuotaExceededException, but Bedrock's quota docs name it
                # for quota refusals; kept so one never shows up as a plain llm_http_400.
                if code == "ServiceQuotaExceededException":
                    log.warning("llm.quota_exhausted model=%s code=%s", model, code)
                    raise QuotaExhausted() from None
                if code == "ValidationException" and structured:
                    # Maybe the schema, maybe something else (e.g. input too long): ask again with the
                    # schema in the prompt only. textFormat stays off for good only if that succeeds;
                    # a second ValidationException is llm_http_400 below, and textFormat stays on.
                    log.warning("llm.text_format_rejected model=%s", model)
                    prompt_only = True
                    continue
                if code == "AccessDeniedException" or status == 403:
                    log.warning("llm.access_denied model=%s code=%s", model, code)
                    raise LLMError("llm_http_403") from None
                if code == "ModelTimeoutException":
                    error = LLMError("llm_timeout")
                elif status >= 500:
                    error = LLMError(f"llm_http_{status}")
                    delay = _retry_after(exc) or delay
                else:
                    log.warning("llm.error model=%s code=llm_http_%s retried=0", model, status)
                    raise LLMError(f"llm_http_{status}") from None
            # A stream is read from the raw urllib3 response, so a stall or a dropped connection while
            # iterating it raises urllib3's own errors. botocore's ReadTimeoutError subclasses urllib3's,
            # so both timeouts land here; ResponseStreamingError is an HTTPClientError.
            except (ReadTimeoutError, Urllib3ReadTimeout):
                error = LLMError("llm_timeout")
            except (BotoConnectionError, HTTPClientError, Urllib3Error):
                error = LLMError("llm_unreachable")
            except _StreamCut:
                log.warning("llm.no_stop_reason model=%s stream=1", model)
                error = LLMError("llm_unreachable")
            except _CREDENTIAL_ERRORS as exc:
                log.warning("llm.credentials_error model=%s kind=%s", model, type(exc).__name__)
                if self._owns_client:
                    self._client = None  # the next call makes a fresh session, which looks for credentials again
                raise LLMError("llm_http_403") from None
            else:
                if prompt_only and self._structured:
                    log.warning("llm.text_format_off model=%s", model)
                    self._structured = False
                if stop is None:  # a non-streamed reply without stopReason (a stream without one is _StreamCut)
                    log.warning("llm.no_stop_reason model=%s stream=%d", model, int(on_text is not None))
                log.info(
                    "llm.call model=%s elapsed=%.1fs stream=%d input_tokens=%s output_tokens=%s stop_reason=%s",
                    model,
                    time.monotonic() - started,
                    int(on_text is not None),
                    usage.get("inputTokens"),
                    usage.get("outputTokens"),
                    stop,
                )
                token_usage.record(
                    model, input=usage.get("inputTokens"), output=usage.get("outputTokens"),
                    cache_read=usage.get("cacheReadInputTokens"), cache_write=usage.get("cacheWriteInputTokens"),
                )
                return text if stop in _COMPLETE_STOPS else ""

            log.warning("llm.error model=%s code=%s retried=%s", model, error.code, int(retried))
            if retried:
                raise error
            retried = True
            self._sleep(delay)

    def _converse(self, request: dict) -> tuple[str, str | None, dict]:
        response = self._bedrock().converse(**request)
        blocks = ((response.get("output") or {}).get("message") or {}).get("content") or []
        text = "".join(block.get("text", "") for block in blocks if isinstance(block, dict))
        return text, response.get("stopReason"), response.get("usage") or {}

    def _converse_stream(self, request: dict, on_text: OnText) -> tuple[str, str | None, dict]:
        response = self._bedrock().converse_stream(**request)
        parts: list[str] = []
        stop, usage, stopped = None, {}, False
        for event in response["stream"]:  # botocore raises an exception event as a ClientError
            if "contentBlockDelta" in event:
                delta = (event["contentBlockDelta"].get("delta") or {}).get("text")
                if isinstance(delta, str) and delta:
                    on_text(delta, not parts)
                    parts.append(delta)
            elif "messageStop" in event:
                stopped = True
                stop = event["messageStop"].get("stopReason")
            elif "metadata" in event:
                usage = event["metadata"].get("usage") or {}
        if not stopped:
            raise _StreamCut()
        return "".join(parts), stop, usage


def _assumed_role_session(base, role_arn: str, session_name: str, region: str):
    """A boto3 session whose credentials come from sts:AssumeRole, made with `base`'s credentials.

    The role's credentials are fetched on first use and refreshed before they expire (botocore's own
    assume-role fetcher, as a profile with role_arn would use). A refusal by STS arrives as a ClientError
    (AccessDenied, 403) when the first call is signed, and is handled like Bedrock's own 403.
    """
    import functools

    import boto3.session
    import botocore.session
    from botocore.credentials import AssumeRoleCredentialFetcher, DeferredRefreshableCredentials

    source = base.get_credentials()
    if source is None:
        raise NoCredentialsError()
    fetcher = AssumeRoleCredentialFetcher(
        client_creator=functools.partial(base.client, region_name=region),  # the regional STS endpoint
        source_credentials=source,
        role_arn=role_arn,
        extra_args={"RoleSessionName": session_name},
    )
    core = botocore.session.Session()
    # botocore has no public setter for a session's credentials; setting _credentials is the usual way
    # to give a session refreshable assumed-role credentials without a config file (the root is read-only).
    core._credentials = DeferredRefreshableCredentials(method="assume-role", refresh_using=fetcher.fetch_credentials)
    return boto3.session.Session(botocore_session=core, region_name=region)


def _messages(messages: list[dict]) -> list[dict]:
    """Chat messages as Converse messages. Converse wants user and assistant turns to alternate, so
    consecutive messages from one role (e.g. the invalid-output retry after the user's message) are
    joined into one message with several text blocks."""
    out: list[dict] = []
    for message in messages:
        content = message["content"]
        blocks = [{"text": content}] if isinstance(content, str) else [dict(b) for b in content]
        if out and out[-1]["role"] == message["role"]:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": message["role"], "content": blocks})
    return out


def _error(exc: ClientError) -> tuple[str, int]:
    """(error code, HTTP status). Errors inside a stream have camelCase codes and no status."""
    code = str((exc.response.get("Error") or {}).get("Code") or "")
    code = code[:1].upper() + code[1:]
    status = (exc.response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
    status = _STATUS_OVERRIDE.get(code) or status or _STATUS.get(code, 500)
    return code, int(status)


def _retry_after(exc: ClientError) -> float:
    headers = (exc.response.get("ResponseMetadata") or {}).get("HTTPHeaders") or {}
    try:
        return max(0.0, min(float(headers.get("retry-after", "")), RETRY_AFTER_CAP))
    except ValueError:
        return 0.0
