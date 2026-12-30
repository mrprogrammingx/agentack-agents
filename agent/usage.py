"""Token counts of one build's model calls, for costing. Numbers, model ids and step names only:
never prompts, outputs, keys or anything about the person.

The clients call `record` after every reply that reports usage, retries and cut-off answers included
(Bedrock bills them). A call that fails or whose stream drops reports none, so it is not counted.
`input` is what was sent minus what was read from or written to the prompt cache.
"""

import logging
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

log = logging.getLogger(__name__)

FIELDS = ("input", "output", "cache_read", "cache_write")

# (build id, {model: counts}) of the build running in this context; the step is its current stage.
_build: ContextVar[tuple[str, dict] | None] = ContextVar("usage_build", default=None)
_step: ContextVar[str] = ContextVar("usage_step", default="-")


@contextmanager
def build(kind: str, on_done: Callable[[str, dict], None] | None = None) -> Iterator[None]:
    """Collect one build ("new" or "follow_up"), log its totals per model when it ends and hand
    `on_done(build id, {model: counts})` the same totals, if any call was counted."""
    ident, totals = secrets.token_hex(8), {}
    token = _build.set((ident, totals))
    try:
        yield
    finally:
        _build.reset(token)
        for model, counts in totals.items():
            log.info("build.usage build=%s kind=%s model=%s calls=%d %s", ident, kind, model, counts["calls"],
                     _line(counts))
        if on_done and totals:
            try:
                on_done(ident, totals)
            except Exception as exc:  # bookkeeping never fails a build
                log.error("usage.save_failed build=%s error=%s", ident, type(exc).__name__)


_finishing: ContextVar[bool] = ContextVar("usage_finishing", default=False)


@contextmanager
def finishing() -> Iterator[None]:
    """The calls a build still makes after its limit, to publish what it has: the safety review and the fact check.
    Whoever enforces a limit lets these through (finishing_now)."""
    token = _finishing.set(True)
    try:
        yield
    finally:
        _finishing.reset(token)


def finishing_now() -> bool:
    return _finishing.get()


@contextmanager
def step(name: str) -> Iterator[None]:
    token = _step.set(name)
    try:
        yield
    finally:
        _step.reset(token)


def record(model: str, **counts) -> None:
    """Log one call's counts (`FIELDS`; missing or None = 0) and add them to the current build."""
    counts = {name: int(counts.get(name) or 0) for name in FIELDS}
    current = _build.get()
    log.info("llm.usage build=%s step=%s model=%s %s", current[0] if current else "-", _step.get(), model,
             _line(counts))
    if current:
        total = current[1].setdefault(model, dict.fromkeys(("calls", *FIELDS), 0))
        total["calls"] += 1
        for name in FIELDS:
            total[name] += counts[name]


def _line(counts: dict) -> str:
    return " ".join(f"{name}={counts[name]}" for name in FIELDS)
