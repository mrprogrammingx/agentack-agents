"""FastAPI service: POST /v1/build streams the pipeline as Server-Sent Events.

The caller's Bearer token is their own AgenTack key. It is checked with GET /v1/account, used
for this build only, and never stored or logged (chats keep an HMAC of it).
Logs: stage names, timings, error codes and chat ids only.
"""

import asyncio
import json
import logging
import secrets
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from agent import limits
from agent.config import Settings
from agent.pipeline import Event, LLMs, Models, make_llms, rename_request, run_pipeline
from agent.publisher import AgenTackClient, AgenTackError
from agent.store import Store

log = logging.getLogger(__name__)

DB_FILE = "agentack-agents.sqlite3"
RETENTION_EVERY_SECONDS = 3600


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.headers = status, code, message, headers or {}


class BuildRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=4000)
    chat_id: str | None = Field(default=None, max_length=100)


class _Builds:
    """Builds running in this process: one per chat, at most `limit` in total."""

    def __init__(self, limit: int):
        self.limit = limit
        self._lock = threading.Lock()
        self._running: dict[str, dict] = {}

    def reserve(self, chat_id: str, now: float) -> None:
        with self._lock:
            if chat_id in self._running:
                raise ApiError(409, "build_running", "A build is already running in this chat; wait for it to finish.")
            if len(self._running) >= self.limit:
                raise ApiError(503, "busy", "The AI builder is busy. Try again in a minute.", {"Retry-After": "60"})
            self._running[chat_id] = {"stage": "starting", "started_at": now}

    def stage(self, chat_id: str, stage: str) -> None:
        with self._lock:
            if chat_id in self._running:
                self._running[chat_id]["stage"] = stage

    def release(self, chat_id: str) -> None:
        with self._lock:
            self._running.pop(chat_id, None)

    def get(self, chat_id: str) -> dict | None:
        with self._lock:
            state = self._running.get(chat_id)
            return dict(state) if state else None


class _Counted:
    """Wraps an LLM client so every call counts toward the global daily budget."""

    def __init__(self, inner, on_call):
        self._inner, self._on_call = inner, on_call

    def chat(self, *args, **kwargs):
        self._on_call()
        return self._inner.chat(*args, **kwargs)


def create_app(
    settings: Settings | None = None,
    *,
    llms: LLMs | None = None,
    agentack_transport: httpx.BaseTransport | None = None,
    clock=time.time,
) -> FastAPI:
    settings = settings or Settings()
    store = Store(Path(settings.agent_data_dir) / DB_FILE)
    llms = llms or make_llms(settings)
    models = Models(settings.llm_model_planner, settings.llm_model_builder, settings.llm_model_reviewer)
    builds = _Builds(settings.agent_max_concurrent_builds)
    hash_secret = settings.agent_hash_secret.get_secret_value()
    ip_salt = settings.agent_ip_hash_salt.get_secret_value()

    def purge() -> None:
        now = clock()
        chats = store.delete_chats_before(now - settings.agent_chat_retention_days * 86400)
        store.delete_usage_before(limits.utc_day(now - 2 * 86400))
        log.info("retention.deleted chats=%d", chats)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async def retention_loop():
            while True:
                try:
                    await asyncio.to_thread(purge)
                except Exception as exc:  # keep the schedule alive
                    log.error("retention.error error=%s", type(exc).__name__)
                await asyncio.sleep(RETENTION_EVERY_SECONDS)

        task = asyncio.create_task(retention_loop())
        yield
        task.cancel()

    app = FastAPI(title="agentack-agents", lifespan=lifespan)
    app.state.store, app.state.builds, app.state.purge = store, builds, purge
    if settings.agent_allowed_origin.strip():
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[settings.agent_allowed_origin.strip()],
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type"],
            expose_headers=["Retry-After"],
            allow_credentials=False,
            max_age=600,
        )

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError):
        return _error(exc.status, exc.code, exc.message, exc.headers)

    @app.exception_handler(limits.LimitExceeded)
    async def _limit_error(request: Request, exc: limits.LimitExceeded):
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
        return _error(exc.status, exc.code, exc.message, headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        fields = ", ".join(".".join(str(p) for p in e["loc"][1:]) or "body" for e in exc.errors())
        return _error(422, "validation_error", f"invalid request: {fields}")

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "error")
        return _error(exc.status_code, code, str(exc.detail).lower())

    def key_hash(key: str) -> str:
        return limits.hmac_hex(hash_secret, key)

    def owned_chat(chat_id: str, key: str) -> dict:
        chat = store.get_chat(chat_id)
        if chat is None or not secrets.compare_digest(chat["key_hash"], key_hash(key)):
            raise ApiError(404, "not_found", "chat not found")  # same answer for "not yours"
        return chat

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/v1/chats/{chat_id}")
    async def get_chat(chat_id: str, request: Request):
        key = _bearer(request)
        chat = await asyncio.to_thread(owned_chat, chat_id, key)
        build = builds.get(chat_id)
        return {
            "chat_id": chat_id,
            "created_at": _iso(chat["created_at"]),
            "updated_at": _iso(chat["updated_at"]),
            "messages": [{"role": m["role"], "text": m["text"], "at": _iso(m["at"])} for m in chat["messages"]],
            "site": (
                {"id": chat["site_id"], "url": chat["site_url"], "version": chat["site_version"]}
                if chat["site_id"]
                else None
            ),
            "build": {"running": True, "stage": build["stage"]} if build else {"running": False},
        }

    @app.post("/v1/build")
    async def build(body: BuildRequest, request: Request):
        key = _bearer(request)
        agentack = AgenTackClient(settings.agentack_api_base_url, key, transport=agentack_transport)
        account = await asyncio.to_thread(_check_key, agentack)
        kind = limits.normalize_kind(account.get("kind"))

        chat = await asyncio.to_thread(owned_chat, body.chat_id, key) if body.chat_id else None
        chat_id = chat["chat_id"] if chat else secrets.token_urlsafe(24)
        site_id = chat["site_id"] if chat else None
        is_rename = bool(site_id) and rename_request(body.message) is not None

        now = clock()
        builds.reserve(chat_id, now)
        try:
            if not is_rename:  # a rename makes no LLM call, so it uses no build allowance
                await asyncio.to_thread(
                    limits.admit_build,
                    store,
                    settings,
                    kind=kind,
                    key_hash=key_hash(key),
                    ip_hash=limits.hmac_hex(ip_salt, _client_ip(request, settings)),
                    follow_up=bool(site_id),
                    now=now,
                )
            if chat is None:
                await asyncio.to_thread(store.create_chat, chat_id, key_hash(key), now)
            await asyncio.to_thread(store.add_message, chat_id, "user", body.message, now)
        except BaseException:
            builds.release(chat_id)
            raise

        # Until a site exists, the chat's earlier messages are part of the request ("try again").
        earlier = [m["text"] for m in chat["messages"] if m["role"] == "user"] if chat and not site_id else []
        job = {
            "chat_id": chat_id,
            "request": "\n\n".join([*earlier, body.message]),
            "agentack": agentack,
            "site_id": site_id,
            "files": chat["files"] if chat else None,
            "allow_name": kind != limits.TRIAL,
        }
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()

        def emit(item) -> None:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, item)
            except RuntimeError:  # loop closed (shutdown); the result is still saved
                pass

        threading.Thread(target=_run_build, args=(job, emit), daemon=True).start()
        log.info("build.start chat=%s follow_up=%s rename=%s", chat_id, bool(site_id), is_rename)

        async def stream():
            yield _sse("chat", {"chat_id": chat_id})
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=settings.agent_sse_ping_seconds)
                except TimeoutError:
                    yield ": ping\n\n"  # keeps proxies from closing a quiet connection
                    continue
                if item is None:
                    return
                yield _sse(item.type, item.data)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _run_build(job: dict, emit) -> None:
        """Runs in its own thread, so the build finishes and is saved even if the client leaves."""
        chat_id, started = job["chat_id"], time.monotonic()
        def on_call() -> None:
            limits.count_llm_call(store, clock())

        counted = LLMs(*(_Counted(c, on_call) for c in (llms.planner, llms.builder, llms.reviewer)))
        result = "failed"
        try:
            events = run_pipeline(
                job["request"],
                llm=counted,
                agentack=job["agentack"],
                models=models,
                site_id=job["site_id"],
                current_files=job["files"],
                allow_name=job["allow_name"],
            )
            for event in events:
                builds.stage(chat_id, event.type)
                _save(chat_id, event)
                result = event.type
                emit(event)
        except Exception as exc:
            log.error("build.crashed chat=%s error=%s", chat_id, type(exc).__name__)
            event = Event("failed", {"code": "internal_error"})
            _save(chat_id, event)
            emit(event)
        finally:
            builds.release(chat_id)
            log.info("build.end chat=%s result=%s elapsed=%.1fs", chat_id, result, time.monotonic() - started)
            emit(None)

    def _save(chat_id: str, event) -> None:
        now, d = clock(), event.data
        if event.type == "published":
            store.set_site(chat_id, now=now, url=d["url"], site_id=d["site_id"], version=d["version"], files=event.files)
            store.add_message(chat_id, "service", f"Published version {d['version']}: {d['url']}", now)
        elif event.type == "renamed":
            store.set_site(chat_id, now=now, url=d["url"])
            store.add_message(chat_id, "service", f"Renamed: {d['url']}", now)
        elif event.type == "refused":
            store.add_message(chat_id, "service", f"Refused: {d['reason']}", now)
        elif event.type == "failed":
            store.add_message(chat_id, "service", f"Failed: {d['code']}", now)

    return app


def _check_key(agentack: AgenTackClient) -> dict:
    try:
        return agentack.verify_key()
    except AgenTackError as exc:
        if exc.status == 401:
            raise ApiError(401, "unauthorized", "invalid AgenTack API key", {"WWW-Authenticate": "Bearer"}) from None
        log.warning("agentack.account_check_failed code=%s", exc.code)
        raise ApiError(502, "agentack_unavailable", "could not check the key with AgenTack; try again") from None


def _bearer(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise ApiError(401, "unauthorized", "send your AgenTack API key as a Bearer token", {"WWW-Authenticate": "Bearer"})
    return token.strip()


def _client_ip(request: Request, settings: Settings) -> str:
    header = settings.agent_client_ip_header.strip()
    if header and (value := request.headers.get(header)):
        return value.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _error(status: int, code: str, message: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=headers)


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds")


def serve() -> None:
    """`agentack-agents-service`: run the service with uvicorn (no access log: it would hold IPs)."""
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings()
    if missing := settings.missing_service():
        print(f"error: missing settings: {', '.join(missing)} (see .env.example)", file=sys.stderr)
        sys.exit(2)
    uvicorn.run(
        create_app(settings),
        host=settings.agent_host,
        port=settings.agent_port,
        access_log=False,
        log_config=None,
    )
