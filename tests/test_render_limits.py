"""The drawn-page check is bounded: a browser that crashes or hangs ends in RenderError within
render.DEADLINE_S, never a hang, and the next drawing is not blocked. Tests named test_real_* use the
real_browser fixture (skipped where Chromium can't run): run them in the server image."""

import time

import pytest

from agent import render
from tests.test_drawn_page import f, html


def files():
    return [f("index.html", html()), f("styles.css", "")]


def test_a_drawing_past_the_deadline_is_a_render_error_and_frees_the_lock(monkeypatch):
    monkeypatch.setattr(render, "DEADLINE_S", 0.3)
    monkeypatch.setattr(render, "_draw", lambda files, pages: time.sleep(1.0) or [])
    started = time.monotonic()
    with pytest.raises(render.RenderError, match="longer than"):
        render.check_pages(files())
    assert time.monotonic() - started < 1.0 + 5  # the deadline, plus the short wait for the worker
    monkeypatch.setattr(render, "DEADLINE_S", 5)
    monkeypatch.setattr(render, "_draw", lambda files, pages: [])
    assert render.check_pages(files()) == []  # the lock is free again


def test_a_browser_error_is_a_render_error(monkeypatch):
    def crash(files, pages):
        raise RuntimeError("Target crashed")

    monkeypatch.setattr(render, "_draw", crash)
    with pytest.raises(render.RenderError, match="Target crashed"):
        render.check_and_fix_pages(files())
    monkeypatch.setattr(render, "_draw", lambda files, pages: [])
    assert render.check_pages(files()) == []


def test_real_a_stuck_page_is_killed_at_the_deadline(real_browser, monkeypatch):
    monkeypatch.setattr(render, "DEADLINE_S", 10)
    measure = render._MEASURE
    monkeypatch.setattr(render, "_MEASURE", "() => { for (;;) {} }")  # page.evaluate has no timeout of its own
    started = time.monotonic()
    with pytest.raises(render.RenderError):
        render.check_pages(files())
    assert time.monotonic() - started < 10 + 6
    monkeypatch.setattr(render, "_MEASURE", measure)
    assert render.check_pages(files()) == []  # the next drawing works, nothing left holding it
