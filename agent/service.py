"""FastAPI service: POST /v1/build streams the pipeline as Server-Sent Events.

The caller's Bearer token is their own AgenTack key, or a short-lived browser token (ap_bt_...) from
AgenTack's /build page; both are checked with GET /v1/account in the same way. The token is used
for this request only and never stored or logged. Chats and build counters belong to the ACCOUNT:
they are keyed by an HMAC of the account id that GET /v1/account returns, so a new token or a
rotated key keeps its chats.

The contract for AgenTack's /build page is docs/API.md: routes, events (agent/events.py), errors and
the draft preview rules (GET /preview/{token}/{path}, agent/preview.py).
Logs: stage names, timings, error codes and chat ids only.
"""

import asyncio
import base64
import gzip
import json
import logging
import secrets
import sqlite3
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, Path as PathParam, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.exceptions import HTTPException as StarletteHTTPException

from agent import checks, deletions, events, limits, owner_edits, preview, render, screenshots, site_start
from agent import credits as ai_credits
from agent.leads import categories as lead_categories
from agent.leads import jobs as lead_jobs
from agent.leads.understand import MAX_REQUEST_CHARS as LEAD_REQUEST_CHARS
from agent.config import Settings, load_service_settings
from agent.images import MAX_IMAGES, ImageError, ImageNote, prepare_images
from agent.stock import from_settings as stock_from_settings
from agent.pipeline import Event, LLMs, Models, make_llms, rename_request, run_pipeline
from agent.publisher import AgenTackClient, AgenTackError
from agent.questions import answers_text, resolve_answers
from agent.schemas import MadeUp, MasterPlan, SiteFile
from agent.store import Store

log = logging.getLogger(__name__)

DB_FILE = "agentack-agents.sqlite3"
RETENTION_EVERY_SECONDS = 3600
MAX_TOKEN_CHARS = 512
SITE_ID = r"^[A-Za-z0-9_-]{1,100}$"
TITLE_CHARS = 80
MAX_BODY_BYTES = 8 * 1024 * 1024  # room for 10 photos of 600 KB in base64 (the build page sends at most 6 MB of photos); bigger is 413 payload_too_large
# SSE through Cloudflare and any proxy: no caching, no compression or other changes (no-transform),
# no buffering (X-Accel-Buffering). Pings keep the connection under Cloudflare's 100 s idle limit.
SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict | None = None, reason: str = ""):
        super().__init__(message)
        self.status, self.code, self.message, self.headers, self.reason = status, code, message, headers or {}, reason


class ImageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    role: str = Field(min_length=1, max_length=80)
    data: str = Field(min_length=1)


class BuildRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str | None = Field(default=None, min_length=1, max_length=4000)
    chat_id: str | None = Field(default=None, max_length=100)
    site_id: str | None = Field(default=None, pattern=SITE_ID)  # a site without a chat: start one from its live files
    answers: dict[str, str] | Literal["skip"] | None = None
    images: list[ImageIn] = Field(default_factory=list, max_length=MAX_IMAGES)

    @model_validator(mode="after")
    def _one_kind(self):
        if (self.message is None) == (self.answers is None):
            raise ValueError("send either message or answers")
        if self.answers is not None and (not self.chat_id or self.images):
            raise ValueError("answers need chat_id and take no images")
        if self.site_id is not None and (self.chat_id or self.answers is not None):
            raise ValueError("site_id takes a message and no chat_id")
        return self


class LeadJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request: str = Field(min_length=3, max_length=LEAD_REQUEST_CHARS)


class _BodyLimit:
    """ASGI middleware: a POST body over `limit` bytes ends in 413 payload_too_large.

    The error is raised while the app reads the body, as an HTTPException, so the app's own error
    handler answers it (with the CORS headers). Content-Length is checked before anything is read.
    """

    def __init__(self, app, limit: int):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        declared = dict(scope["headers"]).get(b"content-length", b"")
        too_big = declared.isdigit() and int(declared) > self.limit
        received = 0

        async def limited():
            nonlocal received
            if too_big:
                raise StarletteHTTPException(413)
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.limit:
                    raise StarletteHTTPException(413)
            return message

        await self.app(scope, limited, send)


class _Builds:
    """Builds running in this process: one per chat and per site, at most `limit` in total.

    During shutdown it takes no new builds ("draining") and waits for running ones.
    """

    def __init__(self, limit: int):
        self.limit = limit
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._running: dict[str, dict] = {}
        self._abandoned: set[str] = set()
        self.draining = False

    def reserve(self, chat_id: str, now: float, site_id: str | None = None) -> None:
        with self._lock:
            if self.draining:
                raise ApiError(503, "busy", "The AI builder is restarting. Try again in a minute.", {"Retry-After": "60"})
            if chat_id in self._running or site_id and any(b["site_id"] == site_id for b in self._running.values()):
                raise ApiError(409, "build_running", "A build is already running in this chat; wait for it to finish.")
            if len(self._running) >= self.limit:
                raise ApiError(503, "busy", "The AI builder is busy. Try again in a minute.", {"Retry-After": "60"})
            self._running[chat_id] = {"stage": "starting", "started_at": now, "site_id": site_id}

    def stage(self, chat_id: str, stage: str) -> None:
        with self._lock:
            if chat_id in self._running:
                self._running[chat_id]["stage"] = stage

    def attach(self, chat_id: str, emit) -> None:
        with self._lock:
            if chat_id in self._running:
                self._running[chat_id]["emit"] = emit

    def release(self, chat_id: str) -> None:
        with self._lock:
            self._running.pop(chat_id, None)
            self._idle.notify_all()

    def begin_drain(self) -> None:
        with self._lock:
            self.draining = True

    def wait_idle(self, timeout: float) -> list[tuple[str, object]]:
        """Wait for running builds; return (chat_id, emit) of those still running, now abandoned."""
        with self._lock:
            self._idle.wait_for(lambda: not self._running, timeout=max(0.0, timeout))
            left = [(chat_id, state.get("emit")) for chat_id, state in self._running.items()]
            self._abandoned.update(chat_id for chat_id, _ in left)
            return left

    def abandoned(self, chat_id: str) -> bool:
        with self._lock:
            return chat_id in self._abandoned

    def get(self, chat_id: str) -> dict | None:
        with self._lock:
            state = self._running.get(chat_id)
            return {k: v for k, v in state.items() if k != "emit"} if state else None


def _usage_json(row: dict) -> dict:
    fields = ("builds", "calls", "input", "output", "cache_read", "cache_write", "unpriced_builds")
    return {**{name: row[name] for name in fields}, "cost_usd": row["cost_micros"] / 1_000_000}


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
    leads: lead_jobs.LeadDeps | None = None,
    credits_transport: httpx.BaseTransport | None = None,
    screenshot_client=None,
) -> FastAPI:
    settings = settings or Settings()
    store = Store(Path(settings.agent_data_dir) / DB_FILE)
    llms = llms or make_llms(settings)
    reader = screenshots.from_settings(settings, screenshot_client)  # None: the step is off
    models = Models(settings.llm_model_planner, settings.llm_model_builder, settings.llm_model_reviewer)
    stock = stock_from_settings(settings)
    draw = render.check_and_fix_pages if settings.agent_draw_check else None
    builds = _Builds(settings.agent_max_concurrent_builds)
    hash_secret = settings.agent_hash_secret.get_secret_value()
    ip_salt = settings.agent_ip_hash_salt.get_secret_value()
    shutdown: dict[str, float] = {}
    # AI credits (agent/credits.py): None when AGENT_CREDITS_URL and AGENT_CREDITS_SECRET are not set.
    settlements = (
        ai_credits.Settlements(
            ai_credits.Credits(
                settings.agent_credits_url.strip(), settings.agent_credits_secret.get_secret_value().strip(),
                transport=credits_transport,
            ),
            store,
            clock,
        )
        if settings.credits_on()
        else None
    )
    runs: dict[str, tuple[ai_credits.Reservation, set[str]]] = {}  # chat id -> its run's reservation and events
    # Lead finder (agent/leads/): only for the operators' account hashes, and only when enabled.
    leads_on = settings.agent_leads_enabled
    lead_deps = (leads or lead_jobs.make_deps(settings)) if leads_on else None
    lead_runs = lead_jobs.LeadJobs(settings.agent_leads_max_concurrent)
    operators = {limits.hmac_hex(hash_secret, f"account:{a}") for a in settings.leads_operator_ids()}
    admins = {limits.hmac_hex(hash_secret, f"account:{a}") for a in settings.admin_operator_ids()}
    left = store.fail_unfinished_lead_jobs(clock())  # a previous process stopped mid-job (even if now off)
    if left:
        log.warning("leads.failed_at_start jobs=%d", left)

    def account_hash(account_id: str) -> str:
        return limits.hmac_hex(hash_secret, f"account:{account_id.strip()}")

    def begin_shutdown() -> None:
        """First step of a graceful stop (on SIGTERM): no new builds from now on."""
        if "deadline" in shutdown:
            return
        grace = settings.agent_shutdown_grace_seconds
        # Keep a few seconds of the grace period to save the builds that are cut short.
        shutdown["deadline"] = time.monotonic() + grace - min(10.0, grace / 5)
        builds.begin_drain()
        # Lead jobs don't hold the stop up: they are told to stop and recorded as failed(shutdown) now.
        if lead_runs.stop_all():
            store.fail_unfinished_lead_jobs(clock())
        log.info("shutdown.draining")

    def drain() -> None:
        """Wait for running builds until the deadline; save the rest as failed(shutdown)."""
        begin_shutdown()
        for chat_id, emit in builds.wait_idle(shutdown["deadline"] - time.monotonic()):
            event = Event("failed", {"code": "shutdown"})
            _record(chat_id, event)
            log.warning("build.cut_short chat=%s", chat_id)
            if emit:
                emit(event)
                emit(None)
            # The build thread may never get to its own settlement: it is cut short with the process.
            if settlements and (run := runs.pop(chat_id, None)):
                reservation, seen = run
                settlements.settle(reservation, "charged" if "published" in seen else "cancelled")
        if settlements:
            settlements.retry_due(everything=True)  # a last try for what could not be sent so far

    def purge() -> None:
        now = clock()
        chats = store.delete_chats_before(now - settings.agent_chat_retention_days * 86400)
        try:
            if settlements is not None:  # without AgenTack's word a chat with a site stays, whatever its age
                chats += deletions.check(store, settlements.credits, account_hash, now)
        except ai_credits.SitesUnknown as exc:  # the chats stay; the next hour asks again
            log.warning("retention.sites_unknown error=%s", exc)
        store.delete_usage_before(limits.utc_day(now - 2 * 86400))
        leads_deleted = store.delete_lead_jobs_before(now - settings.agent_leads_retention_hours * 3600)
        log.info("retention.deleted chats=%d lead_jobs=%d", chats, leads_deleted)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async def retention_loop():
            while True:
                try:
                    await asyncio.to_thread(purge)
                except Exception as exc:  # keep the schedule alive
                    log.error("retention.error error=%s", type(exc).__name__)
                await asyncio.sleep(RETENTION_EVERY_SECONDS)

        async def settle_loop():
            while True:
                try:
                    await asyncio.to_thread(settlements.retry_due)
                except Exception as exc:
                    log.error("credits.retry_error error=%s", type(exc).__name__)
                await asyncio.sleep(ai_credits.RETRY_EVERY_SECONDS)

        task = asyncio.create_task(retention_loop())
        settle_task = asyncio.create_task(settle_loop()) if settlements else None
        yield
        task.cancel()
        if settle_task:
            settle_task.cancel()
        await asyncio.to_thread(drain)

    app = FastAPI(title="agentack-agents", lifespan=lifespan)
    app.state.store, app.state.builds, app.state.purge = store, builds, purge
    app.state.lead_runs, app.state.settlements = lead_runs, settlements
    app.state.begin_shutdown, app.state.drain = begin_shutdown, drain
    app.add_middleware(_BodyLimit, limit=MAX_BODY_BYTES)  # inside CORS, so a 413 carries its headers
    if settings.agent_allowed_origin.strip():
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[settings.agent_allowed_origin.strip()],
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["Authorization", "Content-Type"],
            expose_headers=["Retry-After"],
            allow_credentials=False,
            max_age=600,
        )

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError):
        return _error(exc.status, exc.code, exc.message, exc.headers, exc.reason)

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
        if exc.status_code == 413:
            return _error(413, "payload_too_large", f"the request body is over {MAX_BODY_BYTES} bytes")
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "error")
        return _error(exc.status_code, code, str(exc.detail).lower())

    def owner_hash(account: dict) -> str:
        """HMAC of the account id: the owner of chats and build counters. Never the key itself."""
        account_id = account.get("account_id")
        if isinstance(account_id, bool) or not isinstance(account_id, (str, int)) or not str(account_id).strip():
            log.warning("agentack.account_check_failed code=account_id_missing")
            raise ApiError(502, "agentack_unavailable", "AgenTack did not say which account this key belongs to; try again")
        return account_hash(str(account_id))

    async def authenticate(request: Request) -> tuple[AgenTackClient, dict]:
        """The caller's AgenTack client (their key or token, this request only) and their account."""
        key = _bearer(request)
        agentack = AgenTackClient(settings.agentack_api_base_url, key, transport=agentack_transport)
        return agentack, await asyncio.to_thread(_check_key, agentack)

    def upload_limits(account: dict) -> checks.Limits:
        try:
            return checks.limits_from({**account, "kind": limits.normalize_kind(account.get("kind"))})
        except checks.AccountRulesMissing:
            log.warning("agentack.account_check_failed code=upload_rules_missing")
            raise ApiError(502, "agentack_unavailable", "AgenTack did not say what this account may upload; try again") from None

    async def reserve_credits(account: dict, action: str, refund) -> ai_credits.Reservation | None:
        """Ask AgenTack for credits before any model call; None when credits are off. A refusal (or no answer:
        fail closed) is an ApiError, after `refund` gives back the allowance this service counted."""
        if settlements is None:
            return None
        try:
            return await asyncio.to_thread(settlements.reserve, str(account["account_id"]).strip(), action)
        except (ai_credits.CreditsRefused, ai_credits.CreditsUnavailable) as exc:
            await asyncio.to_thread(refund)
            if isinstance(exc, ai_credits.CreditsUnavailable):
                raise ApiError(
                    503, "credits_unavailable", "AI credits can't be checked right now. Try again in a minute.",
                    {"Retry-After": "60"},
                ) from None
            if exc.status == 404:  # unknown_account: AgenTack does not know whose key this is
                raise ApiError(
                    401, "unauthorized", "invalid or expired AgenTack key or token", {"WWW-Authenticate": "Bearer"}
                ) from None
            headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
            raise ApiError(exc.status, exc.code, exc.message, headers) from None

    def owned_chat(chat_id: str, owner: str) -> dict:
        chat = store.get_chat(chat_id)
        if chat is None or not secrets.compare_digest(chat["owner_hash"], owner):
            raise ApiError(404, "not_found", "chat not found")  # same answer for "not yours"
        return chat

    def site_json(chat: dict) -> dict | None:
        if not chat["site_id"]:
            return None
        return {"id": chat["site_id"], "url": chat["site_url"], "version": chat["site_version"]}

    def build_json(chat_id: str) -> dict:
        build = builds.get(chat_id)
        return {"running": True, "stage": build["stage"]} if build else {"running": False}

    def base_url(request: Request) -> str:
        return settings.agent_public_url.strip() or str(request.base_url).rstrip("/")

    def preview_url(base: str, chat_id: str, round_: int) -> str:
        return f"{base}/preview/{preview.make_token(hash_secret, chat_id, round_, clock())}/index.html"

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/v1/chats")
    async def list_chats(
        request: Request,
        limit: int = Query(20, ge=1, le=50),
        cursor: str | None = Query(None, min_length=1, max_length=200),
    ):
        """The account's chats, most recently updated first, `limit` per page; `next_cursor` for more."""
        _, account = await authenticate(request)
        owner = owner_hash(account)
        try:
            rows, next_cursor = await asyncio.to_thread(store.list_chats, owner, limit, cursor)
        except ValueError:
            raise ApiError(422, "validation_error", "invalid request: cursor") from None
        return JSONResponse(
            {
                "chats": [
                    {
                        "chat_id": row["chat_id"],
                        "title": _title(row["first_message"]),
                        "created_at": _iso(row["created_at"]),
                        "updated_at": _iso(row["updated_at"]),
                        "site": site_json(row),
                        "build": build_json(row["chat_id"]),
                        "waiting_for_answers": bool(row["waiting"]),
                    }
                    for row in rows
                ],
                "next_cursor": next_cursor,
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/v1/chats/{chat_id}")
    async def get_chat(chat_id: str, request: Request):
        _, account = await authenticate(request)
        chat = await asyncio.to_thread(owned_chat, chat_id, owner_hash(account))
        draft_round = await asyncio.to_thread(store.draft_round, chat_id)
        return JSONResponse(
            {
                "chat_id": chat_id,
                "created_at": _iso(chat["created_at"]),
                "updated_at": _iso(chat["updated_at"]),
                "messages": [_message_json(m) for m in chat["messages"]],
                "site": site_json(chat),
                "build": build_json(chat_id),
                "questions": chat["pending"]["questions"] if chat["pending"] else None,
                "draft": (
                    {"url": preview_url(base_url(request), chat_id, draft_round), "round": draft_round}
                    if draft_round is not None
                    else None
                ),
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/v1/sites/{site_id}/chat")
    async def get_site_chat(request: Request, site_id: str = PathParam(pattern=SITE_ID)):
        """The account's chat for a site, or whether one can be started from the live site. Changes nothing."""
        agentack, account = await authenticate(request)
        chat_id = await asyncio.to_thread(store.site_chat, owner_hash(account), site_id)
        found = None
        if chat_id is None:
            _, files = await asyncio.to_thread(_live_files, agentack, site_id)
            found = await asyncio.to_thread(site_start.problem, files, upload_limits(account))
        return JSONResponse(
            {
                "chat_id": chat_id,
                "can_start": chat_id is None and found is None,
                "reason": found[0] if found else None,
                "message": found[1] if found else None,
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/preview/{token}/{path:path}")
    async def get_preview(token: str, path: str, request: Request):
        """A file of a chat's current draft, only inside a frame (docs/API.md, "Draft previews")."""
        dest = request.headers.get("sec-fetch-dest")
        if dest is not None and dest.lower() not in preview.FRAME_DESTS:
            raise ApiError(403, "forbidden", "a draft preview opens only inside the build page")
        found = preview.read_token(hash_secret, token, clock())
        file_path = preview.draft_path(path)
        if found is None or file_path is None:
            raise ApiError(404, "not_found", "this preview link is invalid or has expired")
        chat_id, round_ = found
        f = await asyncio.to_thread(store.draft_file, chat_id, round_, file_path)
        if f is None:
            raise ApiError(404, "not_found", "this preview link is invalid or has expired")
        content = base64.b64decode(f.content) if f.encoding == "base64" else f.content.encode("utf-8")
        return Response(content, headers=preview.headers(file_path, settings.agent_allowed_origin))

    @app.post("/v1/build")
    async def build(body: BuildRequest, request: Request):
        agentack, account = await authenticate(request)
        kind = limits.normalize_kind(account.get("kind"))
        limits.refuse_guests_if_off(settings, kind)  # before anything else, even a rename
        owner = owner_hash(account)
        site_limits = upload_limits(account)
        ip_hash = limits.hmac_hex(ip_salt, _client_ip(request, settings))

        known = body.chat_id or (await asyncio.to_thread(store.site_chat, owner, body.site_id) if body.site_id else None)
        chat = await asyncio.to_thread(owned_chat, known, owner) if known else None
        chat_id = chat["chat_id"] if chat else secrets.token_urlsafe(24)
        site_id = chat["site_id"] if chat else body.site_id
        starts_from_site = chat is None and site_id is not None  # a site without a chat: always a change, never a new site

        resolved = None
        if body.answers is not None:
            if not chat or not chat["pending"]:
                raise ApiError(409, "not_waiting", "this chat isn't waiting for answers")
            try:
                resolved = resolve_answers(chat["pending"]["questions"], body.answers)
            except ValueError as exc:
                raise ApiError(422, "validation_error", f"invalid request: answers ({exc})") from None
            mode = "answers"
        elif site_id and not body.images and rename_request(body.message) is not None:
            mode = "rename"  # no LLM call, so it uses no allowance at all
        elif chat is None and not site_id and settings.agent_ask_questions:
            mode = "ask"  # the first message of a new chat: the Planner may ask questions
        else:
            mode = "build"

        if mode != "rename":  # nothing AgenTack is sure to refuse at the end is started, or paid for
            if not site_id and not checks.site_room(account):
                log.info("build.not_started code=site_limit")
                raise ApiError(403, "site_limit", "This account has as many sites as it may have. Delete one to build another.")
            if site_id and not checks.updates_left(account):
                log.info("build.not_started code=update_limit")
                raise ApiError(403, "update_limit", "This account has used all of its site updates.")

        now = clock()
        builds.reserve(chat_id, now, site_id)
        images, uploads = [], []
        by_hand, base_version = None, None
        pending = None
        reservation = None
        action = "edit" if site_id else "build"  # AI credits; answering questions is a new run of its own

        def refund_build() -> None:
            limits.refund_build(
                store, kind=kind, owner_hash=owner, ip_hash=ip_hash, follow_up=bool(site_id), now=now
            )

        try:
            if starts_from_site:
                if await asyncio.to_thread(store.site_chat, owner, site_id):  # another tab was a moment earlier
                    raise ApiError(409, "build_running", "This site has just got a chat. Open it and send your message there.")
                chat = await asyncio.to_thread(_start_from_live, agentack, site_id, site_limits)
                base_version, by_hand = chat["site_version"], owner_edits.Edits.from_dict(chat["owner_edits"])
            elif site_id and mode != "rename" and settings.agent_read_live_site:
                # Before anything is counted, charged or asked of a model. The chat is read again: a change that was
                # still running a moment ago may have published since.
                chat = await asyncio.to_thread(owned_chat, chat_id, owner)
                base_version, chat["files"], by_hand = await asyncio.to_thread(_read_live, agentack, chat)
            if body.images:
                current = chat["files"] if chat and chat["files"] else []
                try:
                    images = await asyncio.to_thread(
                        prepare_images, [i.model_dump() for i in body.images], site_limits, current
                    )
                except ImageError as exc:
                    raise ApiError(422, exc.code, exc.message) from None
                if reader is not None:  # checked above; the build thread reads them before anything else does
                    uploads = [i.model_dump() for i in body.images]
            if mode == "answers":
                pending = await asyncio.to_thread(store.take_pending, chat_id)  # only one answer wins
                if pending is None:
                    raise ApiError(409, "not_waiting", "this chat isn't waiting for answers")
                try:
                    await asyncio.to_thread(
                        limits.admit_build, store, settings, kind=kind, owner_hash=owner, ip_hash=ip_hash,
                        follow_up=False, now=now,
                    )
                    reservation = await reserve_credits(account, action, refund_build)
                except BaseException:
                    await asyncio.to_thread(store.set_pending, chat_id, pending)  # still waiting
                    raise
            elif mode == "ask":
                # Nobody should answer questions only to be refused: check the allowance now, count it later.
                await asyncio.to_thread(
                    limits.admit_build, store, settings, kind=kind, owner_hash=owner, ip_hash=ip_hash,
                    follow_up=False, now=now, count=False,
                )
                await asyncio.to_thread(limits.admit_plan, store, settings, kind=kind, owner_hash=owner, ip_hash=ip_hash, now=now)
                reservation = await reserve_credits(
                    account, action,
                    lambda: limits.refund_plan(store, owner_hash=owner, ip_hash=ip_hash, now=now),
                )
            elif mode == "build":
                await asyncio.to_thread(
                    limits.admit_build, store, settings, kind=kind, owner_hash=owner, ip_hash=ip_hash,
                    follow_up=bool(site_id), now=now,
                )
                reservation = await reserve_credits(account, action, refund_build)
                if chat and chat["pending"]:  # a message instead of answers: the questions are dropped
                    pending = await asyncio.to_thread(store.take_pending, chat_id)
            if chat is None or starts_from_site:
                await asyncio.to_thread(store.create_chat, chat_id, owner, now, chat)
            if mode == "answers":
                text = answers_text(resolved, skipped=body.answers == "skip")
                await asyncio.to_thread(store.add_message, chat_id, "user", text, now)
            else:
                extra = {"images": [{"path": n.path, "role": n.role} for _, n in images]} if images else None
                await asyncio.to_thread(store.add_message, chat_id, "user", body.message, now, extra)
        except BaseException as exc:
            builds.release(chat_id)
            if reservation:  # reserved, but the chat or its message could not be saved: no model call was made
                await asyncio.to_thread(
                    settlements.settle, reservation, "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed", 0
                )
            raise

        started = False
        try:
            if mode == "answers":
                request_text = pending["request"]
            elif mode == "build" and not site_id:
                # Until a site exists, the chat's earlier messages are part of the request ("try again").
                earlier = [m["text"] for m in chat["messages"] if m["role"] == "user"] if chat else []
                request_text = "\n\n".join([*earlier, body.message])
            else:
                request_text = body.message
            # With the screenshot step on, this request's pictures are only what it returns, in the build thread.
            ready = [] if uploads else images
            if pending and pending.get("images"):  # images sent with the first message
                new_paths = {f.path for f, _ in ready}
                ready = [img for img in _load_images(pending["images"]) if img[0].path not in new_paths] + ready

            def before_build() -> str | None:
                try:
                    limits.admit_build(
                        store, settings, kind=kind, owner_hash=owner, ip_hash=ip_hash, follow_up=False, now=clock()
                    )
                except limits.LimitExceeded as exc:
                    return exc.code
                return None

            job = {
                "chat_id": chat_id,
                "owner": owner,
                "request": request_text,
                "agentack": agentack,
                "site_id": site_id,
                "files": chat["files"] if chat else None,
                "by_hand": by_hand,
                "base_version": base_version,
                "allow_name": kind != limits.TRIAL,
                "limits": site_limits,
                "ask": mode == "ask",
                "draft_plan": MasterPlan.model_validate(pending["plan"]) if mode == "answers" else None,
                "answers": resolved,
                "images": ready,
                "uploads": uploads,
                "left_out_pictures": tuple((pending or {}).get("left_out_pictures") or (0, 0, 0)),
                "made_up": [MadeUp(**m) for m in chat["made_up"]] if chat and site_id else None,
                "before_build": before_build if mode == "ask" else None,
                # What they told us earlier in this chat: a change may not lose it unasked.
                "history": "\n".join(m["text"] for m in chat["messages"] if m["role"] == "user") if chat and site_id else "",
                "base_url": base_url(request),
                "reservation": reservation,
                "seen": set(),  # the types of the events the run sent, for its settlement
            }
            loop = asyncio.get_running_loop()
            queue: asyncio.Queue = asyncio.Queue()

            def emit(item) -> None:
                try:
                    loop.call_soon_threadsafe(queue.put_nowait, item)
                except RuntimeError:  # loop closed (shutdown); the result is still saved
                    pass

            builds.attach(chat_id, emit)
            if reservation:
                runs[chat_id] = (reservation, job["seen"])
            threading.Thread(target=_run_build, args=(job, emit), daemon=True).start()
            started = True
        except BaseException as exc:
            if not started:  # nothing is running: the reservation and the build slot are ours to give back
                runs.pop(chat_id, None)
                builds.release(chat_id)
                if reservation:
                    await asyncio.to_thread(
                        settlements.settle, reservation,
                        "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed", 0,
                    )
            raise
        log.info("build.start chat=%s mode=%s follow_up=%s images=%d", chat_id, mode, bool(site_id), len(body.images))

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
            headers=SSE_HEADERS,
        )

    # ---- admin: what builds used ------------------------------------------------------------

    @app.get("/v1/admin/usage")
    async def admin_usage(
        request: Request,
        days: int = Query(30, ge=1, le=366),
        account_id: str | None = Query(None, min_length=1, max_length=200),
    ):
        """Token and estimated-cost totals from the ledger. 404 for everyone but the listed operators."""
        if not admins:
            raise ApiError(404, "not_found", "not found")
        _, account = await authenticate(request)
        if owner_hash(account) not in admins:
            raise ApiError(404, "not_found", "not found")
        one = None if account_id is None else limits.hmac_hex(hash_secret, f"account:{account_id.strip()}")
        since = clock() - days * 86400
        kinds, rows = await asyncio.to_thread(store.usage_totals, since, one)
        accounts: dict[str, dict] = {}
        for row in rows:
            entry = accounts.setdefault(row["owner_hash"], {"account": row["owner_hash"], "kinds": {}})
            entry["kinds"][row["kind"]] = _usage_json(row)
        return JSONResponse(
            {
                "since": _iso(since),
                "totals": {row["kind"]: _usage_json(row) for row in kinds},
                "accounts": sorted(
                    accounts.values(), key=lambda a: -sum(k["cost_usd"] for k in a["kinds"].values())
                ),
            },
            headers={"Cache-Control": "no-store"},
        )

    # ---- lead finder ------------------------------------------------------------------------

    async def lead_operator(request: Request) -> str:
        """The operator's owner hash. 404 for everyone else, and for everyone while the feature is off."""
        if not leads_on:
            raise ApiError(404, "not_found", "not found")
        _, account = await authenticate(request)
        owner = owner_hash(account)
        if owner not in operators:
            raise ApiError(404, "not_found", "not found")
        return owner

    def owned_lead_job(job_id: str, owner: str) -> dict:
        job = store.get_lead_job(job_id) if len(job_id) <= 100 else None
        if job is None or not secrets.compare_digest(job["owner_hash"], owner):
            raise ApiError(404, "not_found", "lead search not found")
        return job

    def lead_json(job: dict, base: str) -> dict:
        info = job["info"]
        expires = job["finished_at"] + settings.agent_leads_retention_hours * 3600 if job["finished_at"] else None
        error = None
        if job["error"]:
            error = {"code": job["error"], "message": info.get("error_message") or job["error"]}
        return {
            "job_id": job["job_id"],
            "status": job["status"],
            "stage": job["stage"],
            "created_at": _iso(job["created_at"]),
            "finished_at": _iso(job["finished_at"]) if job["finished_at"] else None,
            "expires_at": _iso(expires) if expires else None,
            "searched": info.get("searched"),
            "ignored": info.get("ignored", []),
            "notes": info.get("notes", []),
            "counts": info.get("counts", {}),
            "error": error,
            "csv_url": f"{base}/v1/leads/jobs/{job['job_id']}/csv" if job["has_csv"] else None,
        }

    @app.post("/v1/leads/jobs")
    async def start_lead_job(request: Request):
        owner = await lead_operator(request)  # before reading the body: others learn nothing, not even 422
        try:
            body = LeadJobRequest.model_validate_json(await request.body())
        except ValueError:
            raise ApiError(422, "validation_error", f"invalid request: request (3 to {LEAD_REQUEST_CHARS} characters)") from None
        job_id = secrets.token_urlsafe(18)
        try:
            cancel = lead_runs.reserve(job_id)
        except lead_jobs.Busy:
            raise ApiError(503, "busy", "A lead search is already running. Try again when it has finished.", {"Retry-After": "60"}) from None
        try:
            await asyncio.to_thread(limits.admit_lead_job, store, settings, owner_hash=owner, now=clock())
            await asyncio.to_thread(store.create_lead_job, job_id, owner, clock())
        except BaseException:
            lead_runs.release(job_id)
            raise

        def count_call() -> None:
            limits.count_lead_llm_call(store, clock())

        deps = lead_jobs.LeadDeps(
            _Counted(lead_deps.llm, count_call), lead_deps.model, lead_deps.geocoder, lead_deps.overpass, lead_deps.fetcher
        )

        def run() -> None:
            try:
                lead_jobs.run_job(
                    job_id, body.request, deps=deps, settings=settings, store=store, cancel=cancel,
                    stop_reason=lambda: lead_runs.reason(job_id), clock=clock,
                )
            finally:
                lead_runs.release(job_id)

        threading.Thread(target=run, daemon=True).start()
        log.info("leads.start job=%s", job_id)
        base = base_url(request)
        return JSONResponse(
            {"job_id": job_id, "status": "queued", "status_url": f"{base}/v1/leads/jobs/{job_id}"},
            status_code=202,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/v1/leads/categories")
    async def list_lead_categories(request: Request):
        await lead_operator(request)
        found = [{"id": c.id, "label": c.label, "synonyms": list(c.synonyms)} for c in lead_categories.CATEGORIES]
        return JSONResponse({"categories": found}, headers={"Cache-Control": "no-store"})

    @app.get("/v1/leads/jobs")
    async def list_lead_jobs(request: Request):
        owner = await lead_operator(request)
        rows = await asyncio.to_thread(store.list_lead_jobs, owner, 20)
        base = base_url(request)
        return JSONResponse({"jobs": [lead_json(r, base) for r in rows]}, headers={"Cache-Control": "no-store"})

    @app.get("/v1/leads/jobs/{job_id}")
    async def get_lead_job(job_id: str, request: Request):
        owner = await lead_operator(request)
        job = await asyncio.to_thread(owned_lead_job, job_id, owner)
        return JSONResponse(lead_json(job, base_url(request)), headers={"Cache-Control": "no-store"})

    @app.get("/v1/leads/jobs/{job_id}/csv")
    async def get_lead_csv(job_id: str, request: Request):
        owner = await lead_operator(request)
        job = await asyncio.to_thread(owned_lead_job, job_id, owner)
        data = await asyncio.to_thread(store.lead_csv, job_id) if job["has_csv"] else None
        if data is None:
            raise ApiError(409, "not_ready", "this lead search has no CSV (still running, or it failed)")
        return Response(
            gzip.decompress(data),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="leads-{job_id}.csv"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.delete("/v1/leads/jobs/{job_id}")
    async def delete_lead_job(job_id: str, request: Request):
        """Stops the job if it is running and deletes it with its CSV."""
        owner = await lead_operator(request)
        await asyncio.to_thread(owned_lead_job, job_id, owner)
        lead_runs.cancel(job_id, "cancelled")
        await asyncio.to_thread(store.delete_lead_job, job_id)
        log.info("leads.deleted job=%s", job_id)
        return Response(status_code=204)

    def _run_build(job: dict, emit) -> None:
        """Runs in its own thread, so the build finishes and is saved even if the client leaves."""
        chat_id, started = job["chat_id"], time.monotonic()
        reservation, seen = job["reservation"], job["seen"]
        cost: list[int | None] = [0]  # millionths of a US dollar; 0 until a model is called, None: unknown
        finished = False

        def on_call() -> None:
            limits.count_llm_call(store, clock())

        counted = LLMs(*(_Counted(c, on_call) for c in (llms.planner, llms.builder, llms.reviewer)))
        result = "failed"

        def on_usage(build_id: str, kind: str, outcome: str, totals: dict) -> None:
            cost[0] = ai_credits.cost_micros(totals)  # first: a ledger failure must not lose the cost
            store.add_usage(build_id, job["owner"], kind, outcome, totals, clock())

        try:
            pipeline_events = run_pipeline(
                job["request"],
                llm=counted,
                agentack=job["agentack"],
                models=models,
                site_id=job["site_id"],
                current_files=job["files"],
                allow_name=job["allow_name"],
                limits=job["limits"],
                ask=job["ask"],
                draft_plan=job["draft_plan"],
                answers=job["answers"],
                images=job["images"],
                screen=(lambda: reader.screen(job["uploads"], job["limits"], job["files"] or [])) if job["uploads"] else None,
                left_out_pictures=job["left_out_pictures"],
                made_up=job["made_up"],
                before_build=job["before_build"],
                history=job["history"],
                by_hand=job["by_hand"],
                base_version=job["base_version"],
                stock=stock,
                draw=draw,
                # A site we didn't build is never written again from memory if its changes can be put in place.
                changes_only=settings.llm_edit_mode == "patch" or bool(job["site_id"] and job["files"] and not owner_edits.built_here(job["files"])),
                fix_changes_only=settings.llm_fix_mode == "patch",
                on_usage=on_usage,
                food_design=settings.agent_food_design,
            )
            for event in pipeline_events:
                seen.add(event.type)  # before anything that could fail: a published site is delivered
                if event.type == "preview" and "url" not in event.data:
                    store.set_draft(chat_id, event.data["round"], event.files, clock())
                    event.data = {"url": preview_url(job["base_url"], chat_id, event.data["round"]), **event.data}
                if problems := events.validate(event.type, event.data):
                    log.error("event.contract chat=%s event=%s problems=%d", chat_id, event.type, len(problems))
                builds.stage(chat_id, event.type)
                _save(chat_id, event, job)
                result = event.type
                emit(event)
            finished = True
        except Exception as exc:
            finished = True
            log.error("build.crashed chat=%s error=%s", chat_id, type(exc).__name__)
            event = Event("failed", {"code": "internal_error"})
            _save(chat_id, event, job)
            emit(event)
        finally:
            row = None
            if reservation and settlements:
                runs.pop(chat_id, None)
                # Not finished and not delivered: the thread was stopped (BaseException) -> cancelled.
                outcome = ai_credits.outcome_of(seen) if finished or "published" in seen else "cancelled"
                row = settlements.record(reservation, outcome, cost[0])  # saved first; sent after the stream is closed
            builds.release(chat_id)
            log.info("build.end chat=%s result=%s elapsed=%.1fs", chat_id, result, time.monotonic() - started)
            emit(None)
            if row:
                settlements.send(row)

    def _save(chat_id: str, event, job: dict | None = None) -> None:
        if not builds.abandoned(chat_id):  # already saved as failed(shutdown)
            _record(chat_id, event, job)

    def _record(chat_id: str, event, job: dict | None = None) -> None:
        now, d = clock(), event.data
        if event.type == "questions":
            images = [{"file": f.model_dump(), "note": n.as_dict()} for f, n in event.internal["images"]]
            plan = event.internal["plan"]
            store.set_pending(
                chat_id,
                {
                    "plan": plan.model_dump(), "questions": d["questions"], "request": job["request"], "images": images,
                    "left_out_pictures": event.internal["left_out_pictures"],
                },
            )
            store.add_message(chat_id, "service", "A few questions before building.", now, {"questions": d["questions"]})
        elif event.type == "summary":
            store.set_made_up(chat_id, d["made_up"])
            store.add_message(
                chat_id, "service", d["text"], now, {"made_up": d["made_up"], "suggestions": d["suggestions"]}
            )
        elif event.type == "published":
            store.delete_draft(chat_id)  # the live site replaces the draft; its links stop working
            store.set_site(chat_id, now=now, url=d["url"], site_id=d["site_id"], version=d["version"], files=event.files,
                           owner_edits=event.internal.get("owner_edits"))
            store.add_message(chat_id, "service", f"Published version {d['version']}: {d['url']}", now)
        elif event.type == "renamed":
            store.set_site(chat_id, now=now, url=d["url"])
            store.add_message(chat_id, "service", f"Renamed: {d['url']}", now)
        elif event.type == "refused":
            store.delete_draft(chat_id)  # at once: every preview link of this chat stops working
            store.add_message(chat_id, "service", f"Refused: {d['reason']}", now)
        elif event.type == "failed":
            store.add_message(chat_id, "service", f"Failed: {d['code']}", now, {"reason": d["reason"]} if d.get("reason") else None)

    return app


_UNREAD = "I couldn't read your live site, so I changed nothing and you weren't charged. Try again in a minute."


def _check_key(agentack: AgenTackClient) -> dict:
    try:
        return agentack.verify_key()
    except AgenTackError as exc:
        if exc.status == 401:
            raise ApiError(401, "unauthorized", "invalid or expired AgenTack key or token", {"WWW-Authenticate": "Bearer"}) from None
        log.warning("agentack.account_check_failed code=%s", exc.code)
        raise ApiError(502, "agentack_unavailable", "could not check the key with AgenTack; try again") from None


def _live_files(agentack: AgenTackClient, site_id: str) -> tuple[int, list[SiteFile]]:
    """The live version and its files; an ApiError for a site that is gone, someone else's or can't be read."""
    try:
        version, files = agentack.read_site(site_id)
    except AgenTackError as exc:
        log.warning("build.not_started code=live_site_unread status=%d reason=%s", exc.status, exc.code[:64])
        if exc.status == 401:
            raise ApiError(401, "unauthorized", "invalid or expired AgenTack key or token", {"WWW-Authenticate": "Bearer"}) from None
        if exc.status == 404:
            raise ApiError(404, "not_found", "This site is no longer on AgenTack, so it can't be changed.") from None
        raise ApiError(502, "agentack_unavailable", _UNREAD) from None
    return version, [owner_edits.as_ours(f) for f in files]


def _start_from_live(agentack: AgenTackClient, site_id: str, site_limits: checks.Limits) -> dict:
    """A new chat, as the store returns one, that starts from the caller's live site."""
    version, files = _live_files(agentack, site_id)
    if found := site_start.problem(files, site_limits):
        log.info("build.not_started code=site_not_supported reason=%s", found[0])
        raise ApiError(422, "site_not_supported", found[1], reason=found[0])
    try:
        url = agentack.site_url(site_id)
    except AgenTackError as exc:
        log.warning("build.not_started code=site_url_unread status=%d", exc.status)
        raise ApiError(502, "agentack_unavailable", _UNREAD) from None
    return {"site_id": site_id, "site_url": url, "site_version": version, "files": files, "messages": [], "made_up": [], "pending": None,
            "owner_edits": owner_edits.of_unknown_site(files).as_dict()}


def _read_live(agentack: AgenTackClient, chat: dict) -> tuple[int, list[SiteFile], owner_edits.Edits]:
    """The live version, its files, and what the owner changed there since this chat last published."""
    version, files = _live_files(agentack, chat["site_id"])
    # The same version: whatever differs from what we sent (a cleaned SVG) is AgenTack's own doing.
    ours = files if version == chat["site_version"] or not chat["files"] else [owner_edits.as_ours(f) for f in chat["files"]]
    return version, files, owner_edits.compare(ours, files, owner_edits.Edits.from_dict(chat["owner_edits"]))


def _bearer(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip() or len(token) > MAX_TOKEN_CHARS:
        raise ApiError(401, "unauthorized", "send your AgenTack API key as a Bearer token", {"WWW-Authenticate": "Bearer"})
    return token.strip()


def _client_ip(request: Request, settings: Settings) -> str:
    header = settings.agent_client_ip_header.strip()
    if header and (value := request.headers.get(header)):
        return value.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _error(status: int, code: str, message: str, headers: dict | None = None, reason: str = "") -> JSONResponse:
    error = {"code": code, "message": message, **({"reason": reason} if reason else {})}
    return JSONResponse({"error": error}, status_code=status, headers=headers)


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


_MESSAGE_EXTRAS = ("questions", "made_up", "suggestions", "images", "reason")


def _message_json(m: dict) -> dict:
    out = {"role": m["role"], "text": m["text"], "at": _iso(m["at"])}
    out.update({k: m[k] for k in _MESSAGE_EXTRAS if k in m})
    return out


def _load_images(stored: list[dict]) -> list[tuple[SiteFile, ImageNote]]:
    return [(SiteFile(**i["file"]), ImageNote(**i["note"])) for i in stored]


def _title(first_message: str | None) -> str:
    text = " ".join((first_message or "").split())
    return text if len(text) <= TITLE_CHARS else text[: TITLE_CHARS - 1].rstrip() + "…"


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds")


def serve() -> None:
    """`agentack-agents-service`: one uvicorn worker, logs to stdout, no access log (it would hold IPs).

    Refuses to start, one line per setting, when the settings are unsafe or incomplete.
    """
    import uvicorn

    logging.basicConfig(
        level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings, problems = load_service_settings()
    if problems:
        for problem in problems:
            print(f"error: {problem}", file=sys.stderr)
        sys.exit(2)
    try:
        app = create_app(settings)
    except (RuntimeError, OSError, sqlite3.Error) as exc:
        print(f"error: AGENT_DATA_DIR: cannot open the database ({exc})", file=sys.stderr)
        sys.exit(2)

    class GracefulServer(uvicorn.Server):
        def handle_exit(self, sig, frame) -> None:
            app.state.begin_shutdown()  # 503 busy for new builds while running ones finish
            super().handle_exit(sig, frame)

    config = uvicorn.Config(
        app,
        host=settings.agent_host,
        port=settings.agent_port,
        workers=1,
        access_log=False,
        log_config=None,
        timeout_graceful_shutdown=settings.agent_shutdown_grace_seconds,
    )
    GracefulServer(config).run()
