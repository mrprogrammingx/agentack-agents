"""Who may start a build, answered before any LLM call. All numbers come from Settings.

Counters: per account hash (new sites, follow-ups), per IP hash, and a global count of LLM calls.
Per account, not per key: a new 60-minute browser token must not reset the caps.
Guests (trial keys) have lifetime caps; free (kept) and full (standard) accounts have daily caps.
"""

import hashlib
import hmac
import threading
from datetime import UTC, datetime, timedelta

from agent.store import Store

TRIAL, KEPT, STANDARD = "trial", "kept", "standard"
_lock = threading.Lock()  # check-then-count must be atomic within this process


class LimitExceeded(Exception):
    def __init__(self, status: int, code: str, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after


def hmac_hex(secret: str, value: str) -> str:
    return hmac.new(secret.encode(), value.encode(), hashlib.sha256).hexdigest()


def utc_day(now: float) -> str:
    return datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%d")


def seconds_to_midnight(now: float) -> int:
    moment = datetime.fromtimestamp(now, UTC)
    midnight = (moment + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((midnight - moment).total_seconds()))


def normalize_kind(kind: object) -> str:
    """Unknown kinds get the most restrictive treatment."""
    return kind if kind in (TRIAL, KEPT, STANDARD) else TRIAL


def refuse_guests_if_off(settings, kind: str) -> None:
    """Guest (trial) keys may not build while AGENT_GUEST_BUILDS is off (README, "Data")."""
    if kind == TRIAL and not settings.agent_guest_builds:
        raise LimitExceeded(
            403,
            "guest_builds_off",
            "Building sites with AI needs an account. Sign in to AgenTack and use your account's key.",
        )


def admit_build(
    store: Store, settings, *, kind: str, owner_hash: str, ip_hash: str, follow_up: bool, now: float, count: bool = True
) -> None:
    """Raise LimitExceeded if this build may not start; otherwise count it (even if it later fails).

    `count=False` only checks: a new chat checks before planning and counts when building starts.
    """
    day = utc_day(now)
    action = "follow_up" if follow_up else "new_site"
    with _lock:
        if kind == TRIAL:
            refuse_guests_if_off(settings, kind)
            cap = settings.agent_guest_follow_ups if follow_up else settings.agent_guest_new_sites
            key_day, retry = "all", None  # guest caps are for the account's life, not per day
        elif kind == KEPT:
            cap = settings.agent_free_follow_ups_per_day if follow_up else settings.agent_free_new_sites_per_day
            key_day, retry = day, seconds_to_midnight(now)
        else:
            cap = settings.agent_standard_follow_ups_per_day if follow_up else settings.agent_standard_new_sites_per_day
            key_day, retry = day, seconds_to_midnight(now)
        what = "follow-ups" if follow_up else "new sites"
        if store.usage(key_day, action, owner_hash) >= cap:
            period = "for this guest account" if kind == TRIAL else "today"
            raise LimitExceeded(429, "rate_limited", f"You have used all {cap} AI {what} {period}.", retry)

        if store.usage(day, "ip", ip_hash) >= settings.agent_builds_per_ip_per_day:
            raise LimitExceeded(
                429, "rate_limited", "Too many builds from this network today.", seconds_to_midnight(now)
            )

        _check_budget(store, settings, kind, now)
        if count:
            store.increment(key_day, action, owner_hash)
            store.increment(day, "ip", ip_hash)


def refund_build(store: Store, *, kind: str, owner_hash: str, ip_hash: str, follow_up: bool, now: float) -> None:
    """Give back what `admit_build` counted (same `now`) for a build that AI credits then refused."""
    day = utc_day(now)
    with _lock:
        store.increment("all" if kind == TRIAL else day, "follow_up" if follow_up else "new_site", owner_hash, -1)
        store.increment(day, "ip", ip_hash, -1)


def refund_plan(store: Store, *, owner_hash: str, ip_hash: str, now: float) -> None:
    """Give back what `admit_plan` counted (same `now`) for a plan that AI credits then refused."""
    day = utc_day(now)
    with _lock:
        store.increment(day, "plan", owner_hash, -1)
        store.increment(day, "plan_ip", ip_hash, -1)


def admit_plan(store: Store, settings, *, kind: str, owner_hash: str, ip_hash: str, now: float) -> None:
    """The first message of a new chat runs the Planner, which may only ask questions and stop.

    That call uses no build allowance, so it has its own daily caps per account and per IP, and it
    counts toward the global LLM budget like every call. Raise LimitExceeded, or count one plan.
    """
    day, retry = utc_day(now), seconds_to_midnight(now)
    with _lock:
        if store.usage(day, "plan", owner_hash) >= settings.agent_plans_per_day:
            raise LimitExceeded(
                429, "rate_limited", f"You have started {settings.agent_plans_per_day} new AI chats today.", retry
            )
        if store.usage(day, "plan_ip", ip_hash) >= settings.agent_plans_per_ip_per_day:
            raise LimitExceeded(429, "rate_limited", "Too many new AI chats from this network today.", retry)
        _check_budget(store, settings, kind, now)
        store.increment(day, "plan", owner_hash)
        store.increment(day, "plan_ip", ip_hash)


def _check_budget(store: Store, settings, kind: str, now: float) -> None:
    budget = settings.agent_daily_llm_calls
    if kind != STANDARD:
        budget -= settings.agent_reserved_calls
    if store.usage(utc_day(now), "llm_calls", "global") >= budget:
        raise LimitExceeded(
            503, "busy", "The AI builder has used its capacity for today. Try again tomorrow.",
            seconds_to_midnight(now),
        )


def count_llm_call(store: Store, now: float) -> None:
    store.increment(utc_day(now), "llm_calls", "global")


def admit_lead_job(store: Store, settings, *, owner_hash: str, now: float) -> None:
    """A lead search may start: under the account's daily cap and the lead finder's own LLM budget
    (separate from the builds' AGENT_DAILY_LLM_CALLS, so lead searches never take build capacity).
    Raise LimitExceeded, or count one job."""
    day, retry = utc_day(now), seconds_to_midnight(now)
    with _lock:
        if store.usage(day, "lead_job", owner_hash) >= settings.agent_leads_jobs_per_day:
            raise LimitExceeded(
                429, "rate_limited", f"You have started {settings.agent_leads_jobs_per_day} lead searches today.", retry
            )
        if store.usage(day, "lead_llm_calls", "global") >= settings.agent_leads_daily_llm_calls:
            raise LimitExceeded(503, "busy", "The lead finder has used its capacity for today. Try again tomorrow.", retry)
        store.increment(day, "lead_job", owner_hash)


def count_lead_llm_call(store: Store, now: float) -> None:
    store.increment(utc_day(now), "lead_llm_calls", "global")
