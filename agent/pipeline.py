"""Orchestrator: Planner -> Builder -> checks -> Reviewer -> (fix rounds) -> publish.

Yields events: planning, building, checking, reviewing, fixing(n_issues), published(url, site_id),
refused(reason), failed(code). Agents never publish; the URL comes only from AgenTack's response.
"""

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from agent import checks
from agent.agents import builder, planner, reviewer
from agent.llm import LLMError
from agent.publisher import AgenTackClient, AgenTackError
from agent.schemas import Issue, Review, SiteFile

log = logging.getLogger(__name__)

MAX_FIX_ROUNDS = 2


@dataclass
class Event:
    type: str
    data: dict = field(default_factory=dict)
    # Final files on `published` (for the CLI's --out). Not part of the public event payload.
    files: list[SiteFile] | None = field(default=None, repr=False)


@dataclass
class Models:
    planner: str
    builder: str
    reviewer: str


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
) -> Iterator[Event]:
    """Run the whole pipeline. Pass `site_id` and `current_files` for a follow-up (ends in a PUT)."""
    try:
        yield from _run(request, llm, agentack, models, site_id, current_files)
    except LLMError as exc:  # includes QuotaExhausted -> code "quota_exhausted"
        yield Event("failed", {"code": exc.code})
    except AgenTackError as exc:
        yield Event("failed", {"code": exc.code, "status": exc.status})


def _run(request, llm, agentack, models, site_id, current_files) -> Iterator[Event]:
    follow_up = site_id is not None

    yield Event("planning")
    with _timed("planning"):
        plan = planner.plan(llm, models.planner, request, current_files)
    if plan.refusal.strip():
        yield Event("refused", {"reason": plan.refusal.strip()})
        return

    def do_review(files: list[SiteFile]) -> Review:
        with _timed("reviewing"):
            return reviewer.review(llm, models.reviewer, request, plan, files, follow_up)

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
            files = builder.build(llm, models.builder, plan, request, issues, base)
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
                else:
                    result = agentack.create_site(chosen.files)
        except AgenTackError as exc:
            if exc.status == 422 and rounds < MAX_FIX_ROUNDS:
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
