"""Test doubles: a scripted LLM and an in-memory AgenTack behind httpx.MockTransport. No network."""

import json
import threading
from dataclasses import dataclass

import httpx
from pydantic import BaseModel

from agent.checks import limits_from
from agent.publisher import AgenTackClient
from agent.schemas import MasterPlan, Review, SiteFiles

TEST_KEY = "test-key"
OTHER_KEY = "other-key"
# A short-lived browser token from AgenTack's /build page (made up; same shape as the real ones).
TEST_TOKEN = "ap_bt_test0browser0token0for0test0key0account"
BASE_URL = "http://agentack.example.com"


@dataclass
class Call:
    model: str
    schema: str
    prompt: str  # the user message the agent sent


class FakeLLM:
    """Returns scripted responses in order. Each entry is (schema, dict | Exception | callable).
    A callable is called first (it may block, e.g. on a threading.Event) and returns the dict."""

    def __init__(self, script: list[tuple[type[BaseModel], object]] | None = None):
        self.script = list(script or [])
        self.calls: list[Call] = []
        self._lock = threading.Lock()

    def add(self, *entries: tuple[type[BaseModel], object]) -> None:
        with self._lock:
            self.script.extend(entries)

    # With on_text (a streamed Builder call), the JSON answer is handed out in pieces this long, so
    # paths arrive split across pieces like a real stream.
    chunk_chars = 7

    def chat(self, model, system, messages, schema, on_text=None):
        with self._lock:
            # The pipeline asks whether each of the person's pictures fits the business (stock.picture_checker).
            # Unless a test scripts that answer, it is "yes", and the call is not recorded.
            if schema.__name__ == "PhotoFit" and not (self.script and self.script[0][0].__name__ == "PhotoFit"):
                return {"fits": True}
            # The same for rewording unproven claims (agent/reword.py): unless scripted, nothing is reworded.
            if schema.__name__ == "Rewordings" and not (self.script and self.script[0][0].__name__ == "Rewordings"):
                return {"texts": []}
            # And for the check of every sentence (agent/invented.py): unless scripted, nothing is invented.
            if schema.__name__ == "FactCheck" and not (self.script and self.script[0][0].__name__ == "FactCheck"):
                return {"texts": [{"id": i, "kind": "ok"} for i in range(1, 400)]}
            # Is this dish on the stock photo (agent/food/pictures.dish_checker): yes, as for PhotoFit.
            if schema.__name__ == "DishFit" and not (self.script and self.script[0][0].__name__ == "DishFit"):
                return {"one": True, "same": "yes"}
            if schema.__name__ == "PhotoPairs" and not (self.script and self.script[0][0].__name__ == "PhotoPairs"):
                return {"pairs": []}
            if schema.__name__ == "SceneFit" and not (self.script and self.script[0][0].__name__ == "SceneFit"):
                return {"agrees": True}
            # The looks at the owner's photos and logo on a food site: unless scripted, nobody can tell.
            if schema.__name__ in ("OwnPhoto", "LogoWords") and not (self.script and self.script[0][0].__name__ == schema.__name__):
                return schema().model_dump()
            self.calls.append(Call(model, schema.__name__, messages[-1]["content"]))
            assert self.script, f"unexpected LLM call for {schema.__name__}"
            expected, response = self.script.pop(0)
        # A MasterPlan entry also answers the Planner's questions call (PlanWithQuestions is a MasterPlan).
        assert issubclass(schema, expected), f"expected a {expected.__name__} call, got {schema.__name__}"
        if callable(response):
            response = response()
        if isinstance(response, Exception):
            raise response
        output = schema.model_validate(response).model_dump(by_alias=True)
        if on_text is not None:
            text = json.dumps(output)
            for i in range(0, len(text), self.chunk_chars):
                on_text(text[i : i + self.chunk_chars], i == 0)
        return output

    @property
    def schemas(self) -> list[str]:
        return [c.schema for c in self.calls]


def account_json(kind: str, *, plan: str | None = None, used: int = 0, svg: bool = True, updates: int = 0) -> dict:
    """GET /v1/account as AgenTack answers it for a guest ("trial"), Free ("kept"), Pro or Scale ("standard")."""
    plan = plan or {"trial": "guest", "kept": "free"}.get(kind, "pro")
    if kind in ("trial", "kept"):
        types = ["avif", "css", "gif", "html", "ico", "jpeg", "jpg", "json", "otf", "png", "svg", "ttf", "txt", "webp", "woff", "woff2"]
        uploads = {"max_files": 20, "max_file_bytes": 512 * 1024, "max_site_bytes": 2 * 1024 * 1024,
                   "file_types": [t for t in types if svg or t != "svg"], "rules": "https://www.example.com/#trial-rules"}
    else:
        scale = plan == "scale"
        uploads = {"max_files": 250 if scale else 100, "max_file_bytes": 1024 * 1024, "max_body_bytes": (25 if scale else 5) * 1024 * 1024}
    return {
        "kind": kind, "plan": plan, "sites": {"used": used, "limit": {"pro": 10, "scale": 30}.get(plan, 3)},
        "updates": {"used": updates, "limit": 10 if kind == "trial" else None}, "uploads": uploads,
    }


TRIAL_LIMITS = limits_from(account_json("trial"))
FREE_LIMITS = limits_from(account_json("kept"))


class FakeAgenTack:
    def __init__(self, keys: dict[str, str] | None = None, accounts: dict[str, str | None] | None = None):
        self.keys = keys or {TEST_KEY: "standard", OTHER_KEY: "standard"}  # key or token -> kind
        # key or token -> account id; default: one account per key ("acct-<key>"). None: AgenTack
        # sends no account_id (an AgenTack from before the /build page).
        self.accounts: dict[str, str | None] = dict(accounts or {})
        self.account: dict = {}  # what GET /v1/account says instead of account_json's
        self.taken_names: set[str] = set()
        self.unreadable = False  # GET /v1/sites/{id}/content answers 503
        self.sites: dict[str, dict] = {}
        self.requests: list[tuple[str, str, dict | None]] = []
        self._errors: list[tuple[int, str, str, str]] = []
        self._lock = threading.Lock()

    def fail_next(self, status: int, code: str, message: str = "", reason: str = "") -> None:
        self._errors.append((status, code, message, reason))

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def client(self) -> AgenTackClient:
        return AgenTackClient(BASE_URL, TEST_KEY, transport=self.transport())

    @property
    def writes(self) -> list[tuple[str, str]]:
        return [(m, p) for m, p, _ in self.requests if m in ("POST", "PUT")]

    def handler(self, request: httpx.Request) -> httpx.Response:
        with self._lock:
            return self._handle(request)

    def add_token(self, token: str, for_key: str) -> None:
        """A browser token for the same account (and kind) as `for_key`."""
        self.keys[token] = self.keys[for_key]
        self.accounts[token] = self.accounts.get(for_key, f"acct-{for_key}")

    def _handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, request.url.path, body))
        scheme, _, key = request.headers.get("authorization", "").partition(" ")
        kind = self.keys.get(key) if scheme == "Bearer" else None
        if kind is None:
            return _error(401, "unauthorized", "invalid API key")
        if self._errors:
            return _error(*self._errors.pop(0))

        path = request.url.path
        if request.method == "GET" and path == "/v1/account":
            account = {**account_json(kind), **self.account}
            account_id = self.accounts.get(key, f"acct-{key}")
            if account_id is not None:
                account["account_id"] = account_id
            return httpx.Response(200, json=account)
        if request.method == "POST" and path == "/v1/sites":
            if problem := _validate(body, allow_name=True):
                return _error(422, "validation_error", problem)
            name = body.get("name")
            if name and kind == "trial":
                return _error(403, "name_not_allowed", "trial keys can't choose a site name")
            if name and name in self.taken_names:
                return _error(409, "name_unavailable", "That site name is not available.")
            site_id = f"site_{len(self.sites) + 1}"
            slug = name or site_id
            self.taken_names.add(slug)
            self.sites[site_id] = {"files": body["files"], "version": 1, "slug": slug}
            return httpx.Response(201, json=self._site_json(site_id))
        if path.startswith("/v1/sites/"):
            site_id, _, part = path.removeprefix("/v1/sites/").partition("/")
            if site_id not in self.sites or self.sites[site_id].get("owner", key) != key:
                return _error(404, "not_found", "site not found")
            site = self.sites[site_id]
            if part == "content" and request.method == "GET":
                if self.unreadable:
                    return _error(503, "storage_unavailable", "The site's files could not be read. Try again.")
                return httpx.Response(200, json={"version": site["version"], "files": sorted(site["files"], key=lambda f: f["path"])})
            if request.method == "PUT":
                if problem := _validate(body, extra="base_version"):
                    return _error(422, "validation_error", problem)
                if body.get("base_version", site["version"]) != site["version"]:
                    return _error(409, "site_changed", f"The site has changed since version {body['base_version']}; nothing was updated.")
                site.update(files=body["files"], version=site["version"] + 1)
                return httpx.Response(200, json=self._site_json(site_id))
            if request.method == "PATCH":
                if not isinstance(body, dict) or set(body) != {"name"}:
                    return _error(422, "validation_error", "body must be exactly {name}")
                if body["name"] in self.taken_names:
                    return _error(409, "name_unavailable", "That site name is not available.")
                self.taken_names.add(body["name"])
                site["slug"] = body["name"]
                return httpx.Response(200, json=self._site_json(site_id))
            if request.method == "GET":
                return httpx.Response(200, json=self._site_json(site_id))
        return _error(404, "not_found", "no such route")

    def _site_json(self, site_id: str) -> dict:
        site = self.sites[site_id]
        return {"id": site_id, "slug": site["slug"], "url": url_for(site["slug"]), "version": site["version"]}


def url_for(slug: str) -> str:
    return f"https://{slug}.sites.example.com/"


def _error(status: int, code: str, message: str = "", reason: str = "") -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": message, **({"reason": reason} if reason else {})}})


def _validate(body, allow_name: bool = False, extra: str = "") -> str | None:
    """A strict subset of AgenTack's schema: exact keys, index.html required. PUT refuses "name"."""
    allowed = {"files", "name"} if allow_name else {"files", extra}
    if not isinstance(body, dict) or "files" not in body or not set(body) <= allowed:
        return "unknown or missing fields"
    for f in body["files"]:
        if set(f) != {"path", "content", "encoding"}:
            return "unknown or missing file fields"
    if "index.html" not in {f["path"] for f in body["files"]}:
        return "index.html is required"
    return None


# ---- canned agent outputs --------------------------------------------------------------------

FONTS = "https://fonts.googleapis.com/css2?family=Fraunces:wght@700&family=Inter:wght@400&display=swap"


def page(title: str, body: str, links: str = '<a href="index.html">Home</a> <a href="about.html">About</a>') -> str:
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{title}</title><link rel="stylesheet" href="{FONTS}">'
        '<link rel="stylesheet" href="styles.css"></head>'
        f"<body><header><nav>{links}</nav></header><main><h1>{title}</h1>{body}</main>"
        '<script src="script.js" defer></script></body></html>'
    )


def site(marker: str = "Fresh bread daily") -> dict:
    """A valid two-page site. `marker` lets tests tell attempts apart."""
    return {
        "files": [
            {"path": "index.html", "content": page("Padaria Sol", f"<p>{marker}</p>"), "encoding": "utf8"},
            {"path": "about.html", "content": page("About us", "<p>Since 1987.</p>"), "encoding": "utf8"},
            {"path": "styles.css", "content": "body{font-family:Inter,system-ui;margin:0}", "encoding": "utf8"},
            {"path": "script.js", "content": "document.documentElement.classList.add('js');", "encoding": "utf8"},
        ]
    }


def guest_site(marker: str = "Fresh bread daily") -> dict:
    """A valid site under AgenTack's guest rules: no scripts, no .js or .svg files."""
    def no_script(html: str) -> str:
        return html.replace('<script src="script.js" defer></script>', "")

    files = [f for f in site(marker)["files"] if f["path"] != "script.js"]
    for f in files:
        f["content"] = no_script(f["content"])
    return {"files": files}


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


CREDITS_SECRET = "credits-secret-0123456789abcdef-0123456789abcdef"
CREDITS_URL = "http://credits.internal:8002"


class FakeCredits:
    """AgenTack's internal credits app behind httpx.MockTransport. `reserve_replies` / `settle_replies` are
    queues of scripted answers (an httpx.Response, or an exception to raise); empty = allow / accept."""

    def __init__(self):
        self.requests: list[tuple[str, dict, dict]] = []  # (path, JSON body, headers)
        self.reserve_replies: list = []
        self.settle_replies: list = []
        self.sites: dict[str, str] = {}  # POST /internal/v1/sites/status: what isn't "live"
        self.deleted_accounts: list[str] = []
        self.status_reply = None  # an httpx.Response or an exception instead
        self._lock = threading.Lock()

    def refuse(self, status: int, code: str, message: str = "Not now.", headers: dict | None = None) -> None:
        self.reserve_replies.append(httpx.Response(status, json={"error": {"code": code, "message": message}}, headers=headers))

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def handler(self, request: httpx.Request) -> httpx.Response:
        with self._lock:
            body = json.loads(request.content) if request.content else {}
            self.requests.append((request.url.path, body, dict(request.headers)))
            if request.headers.get("authorization") != f"Bearer {CREDITS_SECRET}":
                return httpx.Response(401, json={"error": {"code": "unauthorized", "message": "no"}})
            if request.url.path == "/internal/v1/sites/status":
                if isinstance(self.status_reply, Exception):
                    raise self.status_reply
                return self.status_reply or httpx.Response(200, json={
                    "sites": {s: self.sites.get(s, "live") for s in body["site_ids"]}, "deleted_accounts": self.deleted_accounts})
            replies = self.reserve_replies if request.url.path.endswith("/reserve") else self.settle_replies
            if replies:
                reply = replies.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return reply
            if request.url.path.endswith("/reserve"):
                return httpx.Response(200, json={"allowed": True, "enforced": True, "credits": 5})
            return httpx.Response(200, json={"status": "ok"})

    @property
    def reserves(self) -> list[dict]:
        return [b for p, b, _ in self.requests if p.endswith("/reserve")]

    @property
    def settles(self) -> list[dict]:
        return [b for p, b, _ in self.requests if p.endswith("/settle")]
