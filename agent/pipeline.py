"""Orchestrator: Planner -> Builder -> checks -> Reviewer -> (fix rounds) -> publish.

Yields events: planning, building, checking, reviewing, fixing(n_issues, round),
published(url, site_id, version), renamed(url), refused(reason), failed(code).
Agents never publish; the URL comes only from AgenTack's response.
"""

import logging
import re
import time
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from agent import checks
from agent.agents import builder, planner, reviewer
from agent.llm import LLMClient, LLMError
from agent.publisher import AgenTackClient, AgenTackError
from agent.schemas import Issue, Review, SiteFile

log = logging.getLogger(__name__)

MAX_FIX_ROUNDS = 2
# AgenTack's site-name rule: 3-30 chars, lowercase letters, digits and hyphens, starts with a letter.
NAME_RE = re.compile(r"[a-z][a-z0-9-]{1,28}[a-z0-9]")
# Refusals of the *name* (taken, reserved, blocked, not allowed for this key): publish again without it.
_NAME_REFUSED_STATUSES = (403, 409, 422)
# 422s the Builder cannot fix by changing files.
_UNFIXABLE_422 = {"site_limit_reached", "name_unavailable", "name_not_allowed"}


@dataclass
class Event:
    type: str
    data: dict = field(default_factory=dict)
    # Final files on `published` (for saving). Not part of the public event payload.
    files: list[SiteFile] | None = field(default=None, repr=False)


@dataclass
class Models:
    planner: str
    builder: str
    reviewer: str


@dataclass
class LLMs:
    """One client per agent (they may point at different providers)."""

    planner: object
    builder: object
    reviewer: object


@dataclass
class _Attempt:
    files: list[SiteFile]
    check_issues: list[Issue]
    review: Review | None = None
    rejected: bool = False  # AgenTack refused to publish it

    @property
    def ok(self) -> bool:
        return not self.check_issues and self.review is not None and self.review.passed

    def score(self) -> tuple[int, int, int]:
        """Lower is better."""
        if self.review is None:
            return (len(self.check_issues), 1, 1000)
        return (len(self.check_issues), 0 if self.review.passed else 1, len(self.review.issues))


def run_pipeline(
    request: str,
    *,
    llm,
    agentack: AgenTackClient,
    models: Models,
    site_id: str | None = None,
    current_files: list[SiteFile] | None = None,
    allow_name: bool = True,
) -> Iterator[Event]:
    """Run the whole pipeline.

    `llm` is one client for all agents or an `LLMs`. Pass `site_id` and `current_files` for a
    follow-up (ends in a PUT, or a PATCH for a rename-only message). `allow_name=False` (trial
    keys) never sends a site name on create.
    """
    llms = llm if isinstance(llm, LLMs) else LLMs(llm, llm, llm)
    try:
        if site_id is not None and (name := rename_request(request)):
            result = agentack.rename_site(site_id, name)
            yield Event("renamed", {"url": result.url, "site_id": result.site_id, "name": name})
            return
        yield from _run(request, llms, agentack, models, site_id, current_files, allow_name)
    except LLMError as exc:  # includes QuotaExhausted -> code "quota_exhausted"
        yield Event("failed", {"code": exc.code})
    except AgenTackError as exc:
        yield Event("failed", {"code": exc.code, "status": exc.status})


def make_llms(settings, transport=None) -> LLMs:
    """One LLMClient per agent, each from its optional override or the shared LLM settings."""

    def client(role: str) -> LLMClient:
        base_url, api_key = settings.llm_endpoint(role)
        return LLMClient(
            base_url,
            api_key,
            timeout=settings.llm_timeout_seconds,
            structured_output=settings.llm_structured_output,
            transport=transport,
        )

    return LLMs(client("planner"), client("builder"), client("reviewer"))


def _run(request, llms: LLMs, agentack, models, site_id, current_files, allow_name) -> Iterator[Event]:
    follow_up = site_id is not None

    yield Event("planning")
    with _timed("planning"):
        plan = planner.plan(llms.planner, models.planner, request, current_files)
    if plan.refusal.strip():
        yield Event("refused", {"reason": plan.refusal.strip()})
        return
    name = site_name(plan.site_name) if allow_name and not follow_up else None

    def do_review(files: list[SiteFile]) -> Review:
        with _timed("reviewing"):
            return reviewer.review(llms.reviewer, models.reviewer, request, plan, files, follow_up)

    attempts: list[_Attempt] = []
    issues: list[Issue] = []
    base = current_files
    rounds = 0
    while True:
        if rounds == 0:
            yield Event("building")
        else:
            yield Event("fixing", {"n_issues": len(issues), "round": rounds})
        with _timed("building"):
            files = builder.build(llms.builder, models.builder, plan, request, issues, base)
        files = _keep_binaries(files, base)

        yield Event("checking")
        attempt = _Attempt(files, checks.check_site(files))
        attempts.append(attempt)
        if not attempt.check_issues:
            yield Event("reviewing")
            attempt.review = do_review(files)
            if reason := _safety_reason(attempt.review):
                yield Event("refused", {"reason": reason})
                return

        if attempt.ok:
            chosen = attempt
        elif rounds < MAX_FIX_ROUNDS:
            issues = attempt.check_issues or attempt.review.issues or [_vague_fail()]
            base, rounds = files, rounds + 1
            continue
        else:
            chosen = min(
                (a for a in attempts if not a.rejected),
                key=lambda a: (*a.score(), -attempts.index(a)),
            )
            log.info("pipeline.cap_reached attempts=%d", len(attempts))
            if chosen.review is None:
                # Never publish anything the Reviewer has not seen (safety gate).
                yield Event("reviewing")
                chosen.review = do_review(chosen.files)
                if reason := _safety_reason(chosen.review):
                    yield Event("refused", {"reason": reason})
                    return

        try:
            with _timed("publishing"):
                if follow_up:
                    result = agentack.replace_site(site_id, chosen.files)
                elif name:
                    try:
                        result = agentack.create_site(chosen.files, name=name)
                    except AgenTackError as exc:
                        if exc.status not in _NAME_REFUSED_STATUSES or exc.code == "site_limit_reached":
                            raise
                        # Maybe the name, maybe the files: try once without the name, then never again.
                        log.info("pipeline.name_refused code=%s", exc.code)
                        name = None
                        result = agentack.create_site(chosen.files)
                else:
                    result = agentack.create_site(chosen.files)
        except AgenTackError as exc:
            if exc.status == 422 and exc.code not in _UNFIXABLE_422 and rounds < MAX_FIX_ROUNDS:
                log.warning("pipeline.publish_rejected code=%s", exc.code)
                chosen.rejected = True
                issues = [Issue(category="agentack", detail=f"Upload rejected ({exc.code}): {exc.message}")]
                base, rounds = chosen.files, rounds + 1
                continue
            raise

        yield Event(
            "published",
            {"url": result.url, "site_id": result.site_id, "version": result.version},
            files=chosen.files,
        )
        return


_RENAME_PATTERNS = [
    re.compile(
        r"^(?:please\s+)?(?:rename|change\s+the\s+(?:site\s+)?(?:name|address))"
        r"(?:\s+(?:it|the\s+site|my\s+site|this\s+site))?\s+to\s+(?P<name>.+?)\s*[.!]?$",
        re.I,
    ),
    re.compile(
        r"^(?:please\s+)?(?:call|name)\s+(?:it|the\s+site|my\s+site|this\s+site)\s+(?P<name>.+?)\s*[.!]?$",
        re.I,
    ),
]


def rename_request(message: str) -> str | None:
    """The new name if the message only asks to rename the site ("call it sweet-lisbon"), else None.

    Deliberately strict: the name must be one slug-like word or quoted, so "call it a blue
    bakery site" is a normal follow-up, not a rename.
    """
    text = message.strip()
    for pattern in _RENAME_PATTERNS:
        m = pattern.match(text)
        if not m:
            continue
        raw = m.group("name").strip()
        quoted = re.fullmatch(r"""["'`“”‘’](.+)["'`“”‘’]""", raw)
        if quoted:
            raw = quoted.group(1)
        elif not re.fullmatch(r"[A-Za-z0-9-]+", raw):
            return None
        return site_name(raw)
    return None


def site_name(text: str) -> str | None:
    """A valid AgenTack site name from free text ("Padaria Sol" -> "padaria-sol"), or None."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    slug = slug[:30].rstrip("-")
    slug = re.sub(r"^[0-9-]+", "", slug)
    return slug if NAME_RE.fullmatch(slug) and "--" not in slug else None


def _safety_reason(review: Review) -> str | None:
    for issue in review.issues:
        if issue.category.strip().lower() == "safety":
            return issue.detail or "This request can't be built: it looks unsafe."
    return None


def _vague_fail() -> Issue:
    return Issue(category="other", detail="The reviewer did not approve the site. Re-check it against the request.")


def _keep_binaries(files: list[SiteFile], base: list[SiteFile] | None) -> list[SiteFile]:
    """Binary files of the current site are not shown to the Builder; carry them over unchanged."""
    if not base:
        return files
    paths = {f.path for f in files}
    return files + [f for f in base if f.encoding == "base64" and f.path not in paths]


@contextmanager
def _timed(stage: str):
    started = time.monotonic()
    try:
        yield
    finally:
        log.info("stage=%s elapsed=%.1fs", stage, time.monotonic() - started)
