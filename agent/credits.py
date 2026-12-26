"""AI credits: AgenTack keeps the balances; this service asks before a run calls a model and says how the
run ended (docs/API.md, "AI credits").

`Credits` is the HTTP client for AgenTack's internal credits app (Docker network only). `Settlements` makes
sure each reservation is settled exactly once and, when AgenTack can't be reached, keeps the settlement in
the database and retries it, also after a restart.

Nothing the browser sends reaches these calls: the account id is the one AgenTack returned for the
caller's key, the request id is made here, the outcome and the cost come from this service's own run.
The secret is never logged; failures log the exception class or the status and code only.
"""

import logging
import secrets
import threading
from collections.abc import Callable

import httpx

from agent import prices
from agent.store import Store

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 5.0
ACTIONS = ("build", "edit")
OUTCOMES = ("charged", "failed", "cancelled", "questions")
# The only refusals a reserve call may answer with, by status. Anything else is "unavailable".
REFUSALS = {402: "no_credits", 429: "too_many_failures", 503: "daily_cap"}
MESSAGE_CHARS = 300
# AgenTack gives an unsettled reservation back after 15 minutes; a settlement is retried for an hour at most.
GIVE_UP_SECONDS = 3600
BACKOFF_FIRST, BACKOFF_MAX = 30.0, 600.0
RETRY_EVERY_SECONDS = 15.0
# A settle answer that retrying can't change: the request id is unknown (given back already) or the body is refused.
PERMANENT = (400, 404, 409, 410, 422)


class CreditsRefused(Exception):
    """AgenTack said no: 402 no_credits, 429 too_many_failures, 503 daily_cap, or 404 unknown_account."""

    def __init__(self, status: int, code: str, message: str, retry_after: int | None = None):
        super().__init__(f"{status} {code}")
        self.status, self.code, self.message, self.retry_after = status, code, message, retry_after


class CreditsUnavailable(Exception):
    """No usable answer (timeout, connection error, 401, 5xx, a redirect, a reply that isn't the contract)."""


class Credits:
    def __init__(self, base_url: str, secret: str, *, transport: httpx.BaseTransport | None = None,
                 timeout: float = TIMEOUT_SECONDS):
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {secret}"},
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,  # never through a proxy from the environment: the secret goes to AgenTack only
            transport=transport,
        )

    def reserve(self, account_id: str, action: str) -> str:
        """The new reservation's request id. Raises CreditsRefused or CreditsUnavailable (fail closed)."""
        assert action in ACTIONS
        request_id = secrets.token_urlsafe(24)  # 32 characters of A-Za-z0-9_-
        try:
            response = self._http.post(
                "/internal/v1/credits/reserve",
                json={"account_id": account_id, "request_id": request_id, "action": action},
            )
        except Exception as exc:
            log.error("credits.reserve_failed error=%s", type(exc).__name__)
            raise CreditsUnavailable from None
        data = _json(response)
        if response.status_code == 200:
            if isinstance(data, dict) and data.get("allowed") is True:
                return request_id
        elif response.status_code in (*REFUSALS, 404):
            error = data.get("error") if isinstance(data, dict) else None
            code = error.get("code") if isinstance(error, dict) else None
            message = error.get("message") if isinstance(error, dict) else None
            expected = REFUSALS.get(response.status_code, "unknown_account")
            if code == expected and isinstance(message, str) and message.strip():
                raise CreditsRefused(
                    response.status_code, code, message.strip()[:MESSAGE_CHARS], _retry_after(response)
                )
        log.error("credits.reserve_unexpected status=%d", response.status_code)
        raise CreditsUnavailable

    def settle(self, request_id: str, outcome: str, cost_micros: int | None) -> str:
        """"ok" (AgenTack has it), "retry" (try again later) or "drop" (retrying can't help)."""
        body: dict = {"request_id": request_id, "outcome": outcome}
        if cost_micros is not None:
            body["cost_usd"] = cost_micros / 1_000_000
        try:
            response = self._http.post("/internal/v1/credits/settle", json=body)
        except Exception as exc:
            log.warning("credits.settle_failed error=%s", type(exc).__name__)
            return "retry"
        if response.status_code == 200:
            return "ok"
        log.warning("credits.settle_status status=%d", response.status_code)
        return "drop" if response.status_code in PERMANENT else "retry"


class SitesUnknown(Exception):
    """AgenTack did not say which sites are gone: nothing may be deleted on a guess."""


SITES_BATCH = 200  # site ids in one question
SITE_STATES = ("live", "deleted", "expired", "unknown")  # expired: a guest site AgenTack's own clean-up removed


def sites_status(credits: Credits, site_ids: list[str]) -> tuple[dict[str, str], list[str]]:
    """What AgenTack knows of each site (one of SITE_STATES; a missing id is unknown), and the ids of the
    accounts deleted lately. Raises SitesUnknown for anything but a clear answer (an AgenTack without the route too)."""
    states: dict[str, str] = {}
    accounts: list[str] = []
    for i in range(0, max(len(site_ids), 1), SITES_BATCH):  # also with no site: accounts may have gone
        batch = site_ids[i : i + SITES_BATCH]
        try:
            response = credits._http.post("/internal/v1/sites/status", json={"site_ids": batch})
        except Exception as exc:
            raise SitesUnknown(type(exc).__name__) from None
        data = _json(response)
        if response.status_code != 200 or not isinstance(data, dict):
            raise SitesUnknown(f"status {response.status_code}")
        found, deleted = data.get("sites"), data.get("deleted_accounts")
        if not isinstance(found, dict) or not set(found) <= set(batch) or not all(v in SITE_STATES for v in found.values()):
            raise SitesUnknown("bad answer: sites")
        if not isinstance(deleted, list) or not all(isinstance(a, str) and a.strip() for a in deleted):
            raise SitesUnknown("bad answer: deleted_accounts")
        states.update({s: found.get(s, "unknown") for s in batch})
        accounts += deleted
    return states, list(dict.fromkeys(accounts))


class Reservation:
    """One run's reservation. `claim()` is true once, so the run is settled exactly once however many
    paths (the build thread, a request that failed early, the shutdown) try."""

    def __init__(self, request_id: str, at: float):
        self.request_id, self.at = request_id, at
        self._lock = threading.Lock()
        self._claimed = False

    def claim(self) -> bool:
        with self._lock:
            if self._claimed:
                return False
            self._claimed = True
            return True


class Settlements:
    def __init__(self, credits: Credits, store: Store, clock: Callable[[], float]):
        self.credits, self.store, self.clock = credits, store, clock
        self._sending: set[str] = set()  # request ids being sent right now: never sent twice at once
        self._lock = threading.Lock()

    def reserve(self, account_id: str, action: str) -> Reservation:
        request_id = self.credits.reserve(account_id, action)
        return Reservation(request_id, self.clock())

    def record(self, reservation: Reservation, outcome: str, cost_micros: int | None = None) -> dict | None:
        """Save how the run ended, once (None if it was settled already). Quick, no network: `send` it next."""
        assert outcome in OUTCOMES
        if not reservation.claim():
            return None
        row = {"request_id": reservation.request_id, "outcome": outcome, "cost_micros": cost_micros,
               "reserved_at": reservation.at, "attempts": 0, "saved": True}
        try:
            self.store.save_settlement(reservation.request_id, outcome, cost_micros, reservation.at, self.clock())
        except Exception as exc:  # `send` still tries once; without a row there is nothing to retry
            log.error("credits.settlement_not_saved error=%s", type(exc).__name__)
            row["saved"] = False
        return row

    def send(self, row: dict | None) -> None:
        """Tell AgenTack. Never raises: what can't be sent now stays saved and `retry_due` sends it later."""
        if row is not None:
            self._send(row)

    def settle(self, reservation: Reservation, outcome: str, cost_micros: int | None = None) -> None:
        self.send(self.record(reservation, outcome, cost_micros))

    def retry_due(self, *, everything: bool = False) -> int:
        """Send the saved settlements that are due (all of them with `everything`); how many were sent."""
        now = self.clock()
        rows = self.store.due_settlements(float("inf") if everything else now)
        for row in rows:
            self._send(row)
        return len(rows)

    def _send(self, row: dict) -> None:
        request_id = row["request_id"]
        with self._lock:
            if request_id in self._sending:
                return  # the build thread and the retry loop (or the shutdown) met on the same row
            self._sending.add(request_id)
        try:
            result = self.credits.settle(request_id, row["outcome"], row["cost_micros"])
            if row.get("saved", True):
                self._after(row, result)
        finally:
            with self._lock:  # only now: the row is deleted or rescheduled, so nobody sends it again
                self._sending.discard(request_id)

    def _after(self, row: dict, result: str) -> None:
        try:
            if result == "retry":
                now = self.clock()
                if now - row["reserved_at"] > GIVE_UP_SECONDS:
                    log.error("credits.settle_given_up outcome=%s", row["outcome"])
                    self.store.delete_settlement(row["request_id"])
                else:
                    delay = min(BACKOFF_FIRST * 2 ** row["attempts"], BACKOFF_MAX)
                    self.store.retry_settlement_at(row["request_id"], now + delay)
            else:
                if result == "drop":
                    log.error("credits.settle_refused outcome=%s", row["outcome"])
                self.store.delete_settlement(row["request_id"])
        except Exception as exc:
            log.error("credits.settlement_bookkeeping_failed error=%s", type(exc).__name__)


def cost_micros(totals: dict) -> int | None:
    """A run's model cost in millionths of a US dollar from its usage totals ({model: counts}): 0 when no
    model was called, None (unknown) when any model has no price."""
    total = 0
    for model, counts in totals.items():
        one = prices.cost_micros(model, counts)
        if one is None:
            return None
        total += one
    return total


def outcome_of(events: set[str]) -> str:
    """How a run ended, from the types of the events it sent."""
    if "published" in events:
        return "charged"
    if events & {"questions", "renamed"}:
        return "questions"  # nothing was built, nothing is charged
    return "failed"  # refused, failed, or no result at all


def _json(response: httpx.Response):
    try:
        return response.json()
    except ValueError:
        return None


def _retry_after(response: httpx.Response) -> int | None:
    value = response.headers.get("retry-after", "").strip()
    return int(value) if value.isdigit() and 0 < int(value) <= 86400 else None
