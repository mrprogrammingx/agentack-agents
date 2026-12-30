"""Minimal client for an OpenAI-compatible Chat Completions API.

`chat(..., on_text=...)` streams the completion (`stream: true`) and hands each piece of text to
`on_text(delta, new)` as it arrives (`new` is True for the first piece of each attempt, so a caller
can restart its parsing on a retry). A provider that refuses streaming (HTTP 400) is asked again
without it, and then `on_text` gets the whole text at once.

Logs only model names, timings, token counts and error codes; never keys, prompts or outputs.
"""

import base64
import json
import logging
import time
from collections.abc import Callable

import httpx
from pydantic import BaseModel, ValidationError

from agent import usage as token_usage

log = logging.getLogger(__name__)

OnText = Callable[[str, bool], None]

# What to fall back to when the provider rejects a response_format with HTTP 400.
_FALLBACK = {"json_schema": "json_object", "json_object": "none"}
_QUOTA_MARKERS = ("resource_exhausted", "insufficient_quota", "quota")


IMAGE_FORMATS = ("png", "jpeg", "gif", "webp")


def image_block(data: bytes, fmt: str) -> dict:
    """A picture inside a message: content may be a string or a list of blocks, {"text": ...} or this
    (Bedrock Converse's own shape; LLMClient sends it as an OpenAI-style data URL)."""
    if fmt not in IMAGE_FORMATS:
        raise ValueError(f"unsupported image format: {fmt}")
    return {"image": {"format": fmt, "source": {"bytes": data}}}


def _openai_content(content):
    """A message's content for an OpenAI-compatible API: text as is, blocks as text and image_url parts."""
    if isinstance(content, str):
        return content
    parts = []
    for block in content:
        if "text" in block:
            parts.append({"type": "text", "text": block["text"]})
        elif "image" in block:
            image = block["image"]
            data = base64.b64encode(image["source"]["bytes"]).decode()
            parts.append({"type": "image_url", "image_url": {"url": f"data:image/{image['format']};base64,{data}"}})
        else:
            raise ValueError("unknown message block")
    return parts


class LLMError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


class QuotaExhausted(LLMError):
    def __init__(self) -> None:
        super().__init__("quota_exhausted", "LLM provider quota or rate limit exhausted")


class LimitReached(LLMError):
    """A build's own spending or time limit: no further work is bought, and what is built is published."""

    def __init__(self) -> None:
        super().__init__("build_limit", "this build reached its limit")


class LLMClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: float = 180.0,
        structured_output: str = "json_schema",
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        backoff_seconds: float = 2.0,
    ):
        self._http = httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            transport=transport,
        )
        self._mode = structured_output
        self._stream = True  # turned off for good once the provider refuses stream=true
        self._sleep = sleep
        self._backoff = backoff_seconds

    def chat(
        self, model: str, system: str, messages: list[dict], schema: type[BaseModel], on_text: OnText | None = None
    ) -> dict:
        """Run one completion and return its output validated against `schema` (as a dict)."""

        def complete(system: str, convo: list[dict], schema_json: dict) -> str:
            convo = [{"role": "system", "content": system},
                     *({**m, "content": _openai_content(m["content"])} for m in convo)]
            return self._complete(model, convo, schema.__name__, schema_json, on_text)

        return structured_chat(model, system, messages, schema, complete)

    def _complete(
        self, model: str, messages: list[dict], name: str, schema_json: dict, on_text: OnText | None = None
    ) -> str:
        retried = False
        while True:
            stream = on_text is not None and self._stream
            body: dict = {"model": model, "messages": messages}
            if stream:
                body["stream"] = True
            if self._mode == "json_schema":
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": name, "schema": schema_json},
                }
            elif self._mode == "json_object":
                body["response_format"] = {"type": "json_object"}

            started = time.monotonic()
            error: LLMError
            try:
                if stream:
                    status, text = self._stream_call(body, model, on_text, started)
                else:
                    resp = self._http.post("chat/completions", json=body)
                    status, text = resp.status_code, None
            except httpx.TimeoutException:
                error = LLMError("llm_timeout")
            except httpx.TransportError:
                error = LLMError("llm_unreachable")
            else:
                if stream and status < 400:
                    return text
                if stream:
                    resp = self._last_error
                elapsed = time.monotonic() - started
                if resp.status_code == 429 or (resp.status_code >= 400 and _is_quota(resp)):
                    log.warning("llm.quota_exhausted model=%s status=%s", model, resp.status_code)
                    raise QuotaExhausted()
                if resp.status_code == 400 and stream:
                    log.warning("llm.stream_rejected model=%s", model)
                    self._stream = False  # ask again without streaming; the text comes all at once
                    continue
                if resp.status_code == 400 and self._mode in _FALLBACK:
                    log.warning("llm.response_format_rejected mode=%s model=%s", self._mode, model)
                    self._mode = _FALLBACK[self._mode]
                    continue
                if resp.status_code < 400:
                    content = _content(resp, model, elapsed)
                    if on_text is not None and content:
                        on_text(content, True)
                    return content
                error = LLMError(f"llm_http_{resp.status_code}")

            log.warning("llm.error model=%s code=%s retried=%s", model, error.code, int(retried))
            if retried:
                raise error
            retried = True
            self._sleep(self._backoff)


    def _stream_call(self, body: dict, model: str, on_text: OnText, started: float) -> tuple[int, str | None]:
        """POST with stream=true. (status, text); on an HTTP error, the read response is in _last_error."""
        with self._http.stream("POST", "chat/completions", json=body) as resp:
            if resp.status_code >= 400:
                resp.read()
                self._last_error = resp
                return resp.status_code, None
            if not resp.headers.get("content-type", "").startswith("text/event-stream"):
                resp.read()  # the provider ignored stream=true and answered in one piece
                content = _content(resp, model, time.monotonic() - started)
                if content:
                    on_text(content, True)
                return resp.status_code, content
            parts: list[str] = []
            usage: dict = {}
            finish = None
            for line in resp.iter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    chunk = json.loads(payload)
                except ValueError:
                    continue
                usage = chunk.get("usage") or usage
                for choice in chunk.get("choices") or []:
                    finish = choice.get("finish_reason") or finish
                    delta = (choice.get("delta") or {}).get("content")
                    if isinstance(delta, str) and delta:
                        on_text(delta, not parts)
                        parts.append(delta)
        log.info(
            "llm.call model=%s elapsed=%.1fs stream=1 prompt_tokens=%s completion_tokens=%s",
            model,
            time.monotonic() - started,
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
        )
        _record(model, usage)
        return 200, "" if _cut(model, finish) else "".join(parts)


Complete = Callable[[str, list[dict], dict], str]


def structured_chat(model: str, system: str, messages: list[dict], schema: type[BaseModel], complete: Complete) -> dict:
    """The provider-independent part of `chat`: embed the schema in the system prompt, call
    `complete(system, messages, schema_json)` for the raw text, and validate it against `schema`.
    Output that isn't valid is asked for once more, with what was wrong; twice is `llm_invalid_output`."""
    schema_json = json_schema_for(schema)
    system = (
        f"{system}\n\n## Output format\nReply with one JSON object that matches this JSON Schema. "
        f"No prose, no markdown code fences.\n{json.dumps(schema_json)}"
    )
    content = complete(system, messages, schema_json)
    try:
        return _parse(content, schema)
    except (ValueError, ValidationError) as exc:
        log.warning("llm.invalid_output model=%s error=%s retrying=1", model, type(exc).__name__)
        retry = messages + [
            {
                "role": "user",
                "content": "Your previous reply was not a valid JSON object for the schema "
                f"({_describe(exc)}). Reply again with only the complete, valid JSON object.",
            }
        ]
        content = complete(system, retry, schema_json)
        try:
            return _parse(content, schema)
        except (ValueError, ValidationError) as exc2:
            log.error("llm.invalid_output model=%s error=%s", model, type(exc2).__name__)
            raise LLMError("llm_invalid_output") from None


def _content(resp: httpx.Response, model: str, elapsed: float) -> str:
    try:
        data = resp.json()
        usage = data.get("usage") or {}
        log.info(
            "llm.call model=%s elapsed=%.1fs prompt_tokens=%s completion_tokens=%s",
            model,
            elapsed,
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
        )
        _record(model, usage)
        choice = data["choices"][0]
        return "" if _cut(model, choice.get("finish_reason")) else choice["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return ""  # treated as invalid output and retried once


def _record(model: str, usage: dict) -> None:
    """An OpenAI-style usage object; its prompt_tokens include the cached ones. None sent, nothing counted."""
    if not usage:
        return
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    token_usage.record(
        model, input=(usage.get("prompt_tokens") or 0) - cached, output=usage.get("completion_tokens"), cache_read=cached
    )


def _cut(model: str, finish: str | None) -> bool:
    """The answer stopped at the output-token cap: it is incomplete and is treated as invalid output."""
    if finish != "length":
        return False
    log.warning("llm.cut_off model=%s", model)
    return True


def _is_quota(resp: httpx.Response) -> bool:
    text = resp.text.lower()
    return any(marker in text for marker in _QUOTA_MARKERS)


def _parse(content: str, schema: type[BaseModel]) -> dict:
    text = content.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    try:
        data = json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise
        data = json.loads(text[start : end + 1])
    return schema.model_validate(data).model_dump(by_alias=True)


def _describe(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        parts = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors(include_input=False)[:5]]
        return "; ".join(parts)
    return "not parseable as JSON"


def json_schema_for(model: type[BaseModel]) -> dict:
    """JSON Schema with $refs inlined and titles/defaults dropped (friendlier to more providers)."""
    raw = model.model_json_schema(by_alias=True)
    defs = raw.pop("$defs", {})

    def walk(node):
        if isinstance(node, list):
            return [walk(v) for v in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return walk(defs[node["$ref"].rsplit("/", 1)[-1]])
        out = {}
        for key, value in node.items():
            if key in ("title", "default"):
                continue
            if key == "properties":
                out[key] = {name: walk(sub) for name, sub in value.items()}
            else:
                out[key] = walk(value)
        return out

    return walk(raw)


# Amazon Bedrock structured outputs (Converse `outputConfig.textFormat`) accept only part of JSON Schema.
BEDROCK_MAX_OPTIONAL = 12
BEDROCK_MAX_UNION = 16
_BEDROCK_UNSUPPORTED = ("minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf")


def _schema_nodes(node):
    """Every (sub)schema inside a JSON Schema, depth first. A `properties` map is not itself a schema,
    so a field that happens to be named e.g. "minimum" isn't mistaken for a keyword."""
    if isinstance(node, dict):
        yield node
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                for sub in value.values():
                    yield from _schema_nodes(sub)
            else:
                yield from _schema_nodes(value)
    elif isinstance(node, list):
        for value in node:
            yield from _schema_nodes(value)


def bedrock_schema(schema_json: dict) -> dict:
    """A copy of `schema_json` with `"additionalProperties": false` on every object (Bedrock requires it).
    An object that already says what its additional properties are (a map field) keeps that; such a
    schema doesn't fit Bedrock's limits anyway (see fits_bedrock_limits)."""

    def walk(node):
        if isinstance(node, list):
            return [walk(v) for v in node]
        if not isinstance(node, dict):
            return node
        out = {}
        for key, value in node.items():
            out[key] = {name: walk(sub) for name, sub in value.items()} if key == "properties" else walk(value)
        if out.get("type") == "object" or "properties" in out:
            out.setdefault("additionalProperties", False)
        return out

    return walk(schema_json)


def fits_bedrock_limits(schema_json: dict) -> bool:
    """Whether Bedrock's structured outputs can take this schema: at most 12 optional properties and
    16 properties with a type array or anyOf in the whole schema, no length or number bounds, and
    minItems only 0 or 1. Map fields (`dict[str, X]`: an object whose additionalProperties is a schema
    or true) don't fit either, since every object must have `additionalProperties: false`. A schema that
    doesn't fit is sent without textFormat (prompt-only)."""
    optional = union = 0
    for node in _schema_nodes(schema_json):
        if any(key in node for key in _BEDROCK_UNSUPPORTED):
            return False
        extra = node.get("additionalProperties", False)
        if extra is True or isinstance(extra, dict):
            return False
        if node.get("minItems", 0) not in (0, 1):
            return False
        props = node.get("properties")
        if isinstance(props, dict):
            required = set(node.get("required") or ())
            optional += sum(1 for name in props if name not in required)
            union += sum(
                1 for sub in props.values()
                if isinstance(sub, dict) and (isinstance(sub.get("type"), list) or "anyOf" in sub)
            )
    return optional <= BEDROCK_MAX_OPTIONAL and union <= BEDROCK_MAX_UNION


class FallbackLLM:
    """A primary client tried a few times, then a fallback client with its own model.

    Temporary failures (5xx, timeouts, network) are retried on the primary up to `attempts` times
    (each LLMClient call already retries once inside). A quota or rate-limit refusal, or output that
    still isn't valid after the client's own retry, switches to the fallback at once; after a quota
    refusal the primary is skipped for `cooldown_seconds`, so the next builds don't wait on it.
    Same `chat` signature as LLMClient: the `model` argument is the primary's model.
    """

    TEMPORARY = ("llm_timeout", "llm_unreachable")

    def __init__(
        self,
        primary,
        fallback,
        fallback_model: str,
        *,
        attempts: int = 3,
        cooldown_seconds: float = 900.0,
        backoff_seconds: float = 3.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.primary, self.fallback, self.fallback_model = primary, fallback, fallback_model
        self._attempts = max(1, attempts)
        self._cooldown = cooldown_seconds
        self._backoff = backoff_seconds
        self._sleep, self._clock = sleep, clock
        self._skip_until = 0.0

    def chat(self, model: str, system: str, messages: list[dict], schema: type[BaseModel], on_text: OnText | None = None) -> dict:
        if self._clock() >= self._skip_until:
            for attempt in range(1, self._attempts + 1):
                try:
                    return self.primary.chat(model, system, messages, schema, on_text=on_text)
                except QuotaExhausted:
                    self._skip_until = self._clock() + self._cooldown
                    log.warning("llm.fallback model=%s reason=quota_exhausted cooldown=%ds", model, int(self._cooldown))
                    break
                except LLMError as exc:
                    temporary = exc.code in self.TEMPORARY or exc.code.startswith("llm_http_5")
                    if not temporary or attempt == self._attempts:
                        log.warning("llm.fallback model=%s reason=%s attempts=%d", model, exc.code, attempt)
                        break
                    self._sleep(self._backoff * attempt)
        else:
            log.info("llm.fallback model=%s reason=cooling_down", model)
        return self.fallback.chat(self.fallback_model, system, messages, schema, on_text=on_text)
