"""Shared test setup."""

import pytest

from agent import render

# The real browser step, kept for the tests that use it (the real_browser fixture).
REAL_DRAW = render._draw


@pytest.fixture(autouse=True)
def no_aws_calls(monkeypatch):
    """No test may reach AWS, not even with fake keys: a botocore request that gets as far as being sent
    fails the test. (pytest.fail raises a BaseException, so no `except Exception` in the code hides it.)
    A test that wants to see a request may patch Endpoint._send again with its own stand-in."""
    monkeypatch.setattr("botocore.endpoint.Endpoint._send", lambda *a, **k: pytest.fail("tried to call AWS"))


@pytest.fixture(autouse=True)
def no_real_browser(monkeypatch):
    """No test starts Chromium unless it asks for it (real_browser): the drawn-page check measures
    nothing and finds nothing. Tests that need its answers give the pipeline their own `draw`."""
    monkeypatch.setattr(render, "_draw", lambda files, pages: [])


@pytest.fixture
def real_browser(monkeypatch):
    """The real Chromium (skipped where it isn't installed)."""
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page()
                page.set_content("<p>x</p>")
                page.screenshot(timeout=5000)  # some desktops can't take one (a permission pop-up)
            finally:
                browser.close()
    except Exception as exc:  # no browser on this machine
        pytest.skip(f"Chromium not available: {type(exc).__name__}")
    monkeypatch.setattr(render, "_draw", REAL_DRAW)
