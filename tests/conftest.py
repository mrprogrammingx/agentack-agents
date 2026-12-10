"""Shared test setup."""

import pytest


@pytest.fixture(autouse=True)
def no_aws_calls(monkeypatch):
    """No test may reach AWS, not even with fake keys: a botocore request that gets as far as being sent
    fails the test. (pytest.fail raises a BaseException, so no `except Exception` in the code hides it.)
    A test that wants to see a request may patch Endpoint._send again with its own stand-in."""
    monkeypatch.setattr("botocore.endpoint.Endpoint._send", lambda *a, **k: pytest.fail("tried to call AWS"))
