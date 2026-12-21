"""Lead search jobs: run in a thread of their own, polled by the operator, the CSV downloaded at the end.

A search takes minutes (the 1 request/s geocoder, Overpass queueing, optional website checks), longer
than Cloudflare's 100 s limit, so nothing is streamed: POST answers 202 at once and the job's status is
read with GET (docs/API.md, "Lead searches").

Stages: understanding -> locating -> searching_osm -> [checking_websites] -> writing. Between every
outside request the job checks its cancel flag (a DELETE, or the service stopping) and its deadline
(AGENT_LEADS_MAX_SECONDS). The request text lives only in memory, for this thread.
Logs: job ids, stages, timings, counts and error codes; never the request, places, names or contacts.
"""

import gzip
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from agent.leads import csvout, netguard, overpass
from agent.leads.geocode import GeocodeError, Geocoder
from agent.leads.overpass import Overpass, OverpassError
from agent.leads.understand import LeadError, searched_line, understand
from agent.llm import LLMError
from agent.store import Store

log = logging.getLogger(__name__)

ROLE_SESSION_NAME = "leads"


@dataclass
class LeadDeps:
    """What a job talks to; tests give fakes."""

    llm: object  # .chat(model, system, messages, schema) like LLMClient / BedrockClient
    model: str
    geocoder: Geocoder
    overpass: Overpass
    fetcher: netguard.SafeFetcher | None  # None: no website checks


def make_deps(settings) -> LeadDeps:
    from agent.bedrock import BedrockClient

    ua = settings.leads_user_agent.strip()
    llm = BedrockClient(
        settings.bedrock_region(),
        timeout=settings.llm_timeout_seconds,
        max_tokens=settings.llm_leads_max_tokens,
        structured_output=settings.llm_structured_output == "json_schema",
        role_arn=settings.llm_leads_role_arn,
        role_session_name=ROLE_SESSION_NAME,
    )
    return LeadDeps(
        llm=llm,
        model=settings.llm_model_leads.strip(),
        geocoder=Geocoder(settings.leads_nominatim_url.strip(), ua),
        overpass=Overpass(settings.leads_overpass_list(), ua),
        fetcher=netguard.SafeFetcher(ua) if settings.leads_check_websites else None,
    )


class Busy(Exception):
    pass


class LeadJobs:
    """Lead jobs running in this process: at most `limit`, each with a cancel flag."""

    def __init__(self, limit: int):
        self.limit = limit
        self._lock = threading.Lock()
        self._running: dict[str, threading.Event] = {}
        self._reasons: dict[str, str] = {}
        self.draining = False

    def reserve(self, job_id: str) -> threading.Event:
        with self._lock:
            if self.draining or len(self._running) >= self.limit:
                raise Busy()
            cancel = self._running[job_id] = threading.Event()
            return cancel

    def release(self, job_id: str) -> None:
        with self._lock:
            self._running.pop(job_id, None)
            self._reasons.pop(job_id, None)

    def cancel(self, job_id: str, reason: str) -> bool:
        with self._lock:
            event = self._running.get(job_id)
            if event is None:
                return False
            self._reasons[job_id] = reason
            event.set()
            return True

    def reason(self, job_id: str) -> str:
        with self._lock:
            return self._reasons.get(job_id, "cancelled")

    def running(self) -> list[str]:
        with self._lock:
            return list(self._running)

    def stop_all(self) -> list[str]:
        """Shutdown: no new jobs; every running one is told to stop. Returns their ids."""
        with self._lock:
            self.draining = True
            ids = list(self._running)
        for job_id in ids:
            self.cancel(job_id, "shutdown")
        return ids


class _Stopped(Exception):
    pass


def run_job(
    job_id: str,
    request: str,
    *,
    deps: LeadDeps,
    settings,
    store: Store,
    cancel: threading.Event,
    stop_reason: Callable[[], str] = lambda: "cancelled",
    clock: Callable[[], float] = time.time,
    monotonic: Callable[[], float] = time.monotonic,
) -> str:
    """Run one job to its end and record it. Returns the result (done or the failure code)."""
    started = monotonic()
    deadline = started + settings.agent_leads_max_seconds
    info: dict = {"searched": None, "ignored": [], "notes": [], "counts": {}}

    def stage(name: str) -> None:
        if cancel.is_set():
            raise _Stopped()
        if monotonic() >= deadline:
            raise LeadError("too_long", "The search took longer than the time allowed.")
        store.set_lead_stage(job_id, name, info)
        log.info("leads.stage job=%s stage=%s", job_id, name)

    result = "internal_error"
    try:
        stage("understanding")
        understood = understand(deps.llm, deps.model, request)
        info["ignored"] = understood.ignored

        stage("locating")
        try:
            place = deps.geocoder.find(understood.place)
        except GeocodeError as exc:
            raise LeadError(exc.code, "OpenStreetMap's geocoder could not be reached.") from None
        if place is None:
            raise LeadError("place_not_found", "OpenStreetMap does not know that place.")
        if place.size_km() > settings.leads_max_area_km:
            raise LeadError("area_too_large", "That place is too large; name a city, district or ZIP code.")
        info["searched"] = searched_line(understood, place)
        if place.others:
            info["notes"].append(f"{place.others + 1} places matched; the first one was used.")

        stage("searching_osm")
        query = overpass.build_query(
            understood.categories, place, radius_km=settings.leads_radius_km,
            website_filter=understood.website_filter, limit=settings.leads_max_rows * 2,
        )
        try:
            elements = deps.overpass.run(query, deadline)
        except OverpassError as exc:
            raise LeadError(exc.code, "No Overpass server answered in time.") from None
        rows = overpass.rows_from_osm(
            elements, understood.categories, understood.website_filter, settings.leads_max_rows, place.country
        )
        info["counts"] = {"osm_elements": len(elements), "rows": len(rows)}
        if len(elements) >= settings.leads_max_rows * 2:
            info["notes"].append("OpenStreetMap had more matches than the row limit; name a smaller area for all of them.")

        if deps.fetcher is not None and any(r["website"] and r["website_status"] == "has_site" for r in rows):
            stage("checking_websites")
            checked = 0
            for row in rows:
                if row["website_status"] != "has_site" or not row["website"]:
                    continue
                if checked >= settings.leads_max_website_checks:
                    info["notes"].append(f"Only the first {checked} websites were checked.")
                    break
                stage("checking_websites")  # cancel and deadline between checks
                row["website_check"] = netguard.website_check(deps.fetcher, row["website"])
                checked += 1
            info["counts"]["websites_checked"] = checked

        stage("writing")
        data = gzip.compress(csvout.to_csv(rows))
        if store.finish_lead_job(job_id, now=clock(), info=info, csv=data):
            result = "done"
        else:
            result = "deleted"
    except _Stopped:
        result = stop_reason()
        store.finish_lead_job(job_id, now=clock(), info=info, error=result)
    except LeadError as exc:
        result = exc.code
        info["error_message"] = exc.message
        store.finish_lead_job(job_id, now=clock(), info=info, error=exc.code)
    except LLMError as exc:
        result = exc.code
        store.finish_lead_job(job_id, now=clock(), info=info, error=exc.code)
    except Exception as exc:
        log.error("leads.crashed job=%s error=%s", job_id, type(exc).__name__)
        store.finish_lead_job(job_id, now=clock(), info=info, error="internal_error")
    finally:
        log.info(
            "leads.end job=%s result=%s rows=%s elapsed=%.1fs",
            job_id, result, info["counts"].get("rows", 0), monotonic() - started,
        )
    return result
