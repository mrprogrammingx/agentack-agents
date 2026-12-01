"""Minimal client for an OpenAI-compatible Chat Completions API.

Logs only model names, timings, token counts and error codes; never keys, prompts or outputs.
"""

import json
import logging
import time
from collections.abc import Callable

import httpx
from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)

# What to fall back to when the provider rejects a response_format with HTTP 400.
_FALLBACK = {"json_schema": "json_object", "json_object": "none"}
_QUOTA_MARKERS = ("resource_exhausted", "insufficient_quota", "quota")


class LLMError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


class QuotaExhausted(LLMError):
    def __init__(self) -> None:
        super().__init__("quota_exhausted", "LLM provider quota or rate limit exhausted")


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
        self._sleep = sleep
        self._backoff = backoff_seconds

    def chat(self, model: str, system: str, messages: list[dict], schema: type[BaseModel]) -> dict:
        """Run one completion and return its output validated against `schema` (as a dict)."""
        schema_json = json_schema_for(schema)
        system = (
            f"{system}\n\n## Output format\nReply with one JSON object that matches this JSON Schema. "
            f"No prose, no markdown code fences.\n{json.dumps(schema_json)}"
        )
        convo = [{"role": "system", "content": system}, *messages]
        content = self._complete(model, convo, schema.__name__, schema_json)
        try:
            return _parse(content, schema)
        except (ValueError, ValidationError) as exc:
            log.warning("llm.invalid_output model=%s error=%s retrying=1", model, type(exc).__name__)
            retry = convo + [
                {
                    "role": "user",
                    "content": "Your previous reply was not a valid JSON object for the schema "
                    f"({_describe(exc)}). Reply again with only the complete, valid JSON object.",
                }
            ]
            content = self._complete(model, retry, schema.__name__, schema_json)
            try:
                return _parse(content, schema)
            except (ValueError, ValidationError) as exc2:
                log.error("llm.invalid_output model=%s error=%s", model, type(exc2).__name__)
                raise LLMError("llm_invalid_output") from None

    def _complete(self, model: str, messages: list[dict], name: str, schema_json: dict) -> str:
        retried = False
        while True:
            body: dict = {"model": model, "messages": messages}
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
                resp = self._http.post("chat/completions", json=body)
            except httpx.TimeoutException:
                error = LLMError("llm_timeout")
            except httpx.TransportError:
                error = LLMError("llm_unreachable")
            else:
                elapsed = time.monotonic() - started
                if resp.status_code == 429 or (resp.status_code >= 400 and _is_quota(resp)):
                    log.warning("llm.quota_exhausted model=%s status=%s", model, resp.status_code)
                    raise QuotaExhausted()
                if resp.status_code == 400 and self._mode in _FALLBACK:
                    log.warning("llm.response_format_rejected mode=%s model=%s", self._mode, model)
                    self._mode = _FALLBACK[self._mode]
                    continue
                if resp.status_code < 400:
                    return _content(resp, model, elapsed)
                error = LLMError(f"llm_http_{resp.status_code}")

            log.warning("llm.error model=%s code=%s retried=%s", model, error.code, int(retried))
            if retried:
                raise error
            retried = True
            self._sleep(self._backoff)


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
        return data["choices"][0]["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return ""  # treated as invalid output and retried once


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
