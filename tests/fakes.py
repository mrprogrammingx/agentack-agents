"""Test doubles: a scripted LLM and an in-memory AgenTack behind httpx.MockTransport. No network."""

import json
from dataclasses import dataclass

import httpx
from pydantic import BaseModel

from agent.publisher import AgenTackClient
from agent.schemas import MasterPlan, Review, SiteFiles

TEST_KEY = "test-key"
BASE_URL = "http://agentack.example.com"


@dataclass
class Call:
    model: str
    schema: str
    prompt: str  # the user message the agent sent


class FakeLLM:
    """Returns scripted responses in order. Each entry is (schema, dict | Exception)."""

    def __init__(self, script: list[tuple[type[BaseModel], object]]):
        self.script = list(script)
        self.calls: list[Call] = []

    def chat(self, model, system, messages, schema):
        self.calls.append(Call(model, schema.__name__, messages[-1]["content"]))
        assert self.script, f"unexpected LLM call for {schema.__name__}"
        expected, response = self.script.pop(0)
        assert expected is schema, f"expected a {expected.__name__} call, got {schema.__name__}"
        if isinstance(response, Exception):
            raise response
        return schema.model_validate(response).model_dump(by_alias=True)

    @property
    def schemas(self) -> list[str]:
        return [c.schema for c in self.calls]


class FakeAgenTack:
    def __init__(self):
        self.sites: dict[str, dict] = {}
        self.requests: list[tuple[str, str, dict | None]] = []
        self._errors: list[tuple[int, str, str]] = []

    def fail_next(self, status: int, code: str, message: str = "") -> None:
        self._errors.append((status, code, message))

    def client(self) -> AgenTackClient:
        return AgenTackClient(BASE_URL, TEST_KEY, transport=httpx.MockTransport(self.handler))

    @property
    def writes(self) -> list[tuple[str, str]]:
        return [(m, p) for m, p, _ in self.requests if m in ("POST", "PUT")]

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, request.url.path, body))
        if request.headers.get("authorization") != f"Bearer {TEST_KEY}":
            return _error(401, "unauthorized", "invalid API key")
        if self._errors:
            return _error(*self._errors.pop(0))

        path = request.url.path
        if request.method == "GET" and path == "/v1/account":
            return httpx.Response(200, json={"id": "acct_1", "plan": "standard"})
        if request.method == "POST" and path == "/v1/sites":
            if problem := _validate(body):
                return _error(422, "validation_error", problem)
            site_id = f"site_{len(self.sites) + 1}"
            self.sites[site_id] = {"files": body["files"], "version": 1}
            return httpx.Response(201, json=self._site_json(site_id))
        if path.startswith("/v1/sites/"):
            site_id = path.rsplit("/", 1)[-1]
            if site_id not in self.sites:
                return _error(404, "not_found", "site not found")
            if request.method == "PUT":
                if problem := _validate(body):
                    return _error(422, "validation_error", problem)
                self.sites[site_id] = {"files": body["files"], "version": self.sites[site_id]["version"] + 1}
                return httpx.Response(200, json={"version": self.sites[site_id]["version"], "url": _url(site_id)})
            if request.method == "GET":
                return httpx.Response(200, json=self._site_json(site_id))
        return _error(404, "not_found", "no such route")

    def _site_json(self, site_id: str) -> dict:
        return {"id": site_id, "slug": site_id, "url": _url(site_id), "version": self.sites[site_id]["version"]}


def _url(site_id: str) -> str:
    return f"https://{site_id}.sites.example.com/"


def _error(status: int, code: str, message: str = "") -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": message}})


def _validate(body) -> str | None:
    """A strict subset of AgenTack's schema: exact keys, index.html required."""
    if not isinstance(body, dict) or set(body) != {"files"}:
        return "body must be exactly {files}"
    for f in body["files"]:
        if set(f) != {"path", "content", "encoding"}:
            return "unknown or missing file fields"
    if "index.html" not in {f["path"] for f in body["files"]}:
        return "index.html is required"
    return None


# ---- canned agent outputs --------------------------------------------------------------------

def page(title: str, body: str, links: str = '<a href="index.html">Home</a> <a href="about.html">About</a>') -> str:
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{title}</title><link rel="stylesheet" href="styles.css"></head>'
        f"<body><header><nav>{links}</nav></header><main><h1>{title}</h1>{body}</main>"
        '<script src="script.js" defer></script></body></html>'
    )


def site(marker: str = "Fresh bread daily") -> dict:
    """A valid two-page site. `marker` lets tests tell attempts apart."""
    return {
        "files": [
            {"path": "index.html", "content": page("Padaria Sol", f"<p>{marker}</p>"), "encoding": "utf8"},
            {"path": "about.html", "content": page("About us", "<p>Since 1987.</p>"), "encoding": "utf8"},
            {"path": "styles.css", "content": "body{font-family:system-ui;margin:0}", "encoding": "utf8"},
            {"path": "script.js", "content": "document.documentElement.classList.add('js');", "encoding": "utf8"},
        ]
    }


def plan(**overrides) -> dict:
    data = {
        "site_name": "Padaria Sol",
        "summary": "A bakery in Lisbon",
        "pages": [
            {"path": "index.html", "title": "Home", "purpose": "Welcome", "sections": ["Hero"]},
            {"path": "about.html", "title": "About", "purpose": "Story", "sections": ["History"]},
        ],
        "shared_files": ["styles.css", "script.js"],
        "must_include": ["opening hours"],
    }
    data.update(overrides)
    return data


def review(passed: bool = True, issues: list[dict] | None = None) -> dict:
    return {"pass": passed, "summary": "ok" if passed else "needs work", "issues": issues or []}


def issue(detail: str, category: str = "request", path: str = "index.html") -> dict:
    return {"category": category, "path": path, "detail": detail}


__all__ = ["FakeLLM", "FakeAgenTack", "MasterPlan", "SiteFiles", "Review"]
