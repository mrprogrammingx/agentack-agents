"""Token counts per call and per build: numbers only."""

import logging

from agent import usage
from agent.pipeline import _build_streaming, _timed
from agent.schemas import Review
from tests.test_bedrock import MODEL, make, reply


def lines(caplog, start):
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith(start)]


def test_build_totals_include_retries_and_cache(caplog):
    caplog.set_level(logging.INFO)
    cached = reply('{"pass": true, "issues": []}')
    cached["usage"] = {"inputTokens": 3, "outputTokens": 2, "cacheReadInputTokens": 5, "cacheWriteInputTokens": 4}
    llm, _, _ = make(reply("{not json SECRET-OUTPUT"), cached)
    with usage.build("follow_up"), _timed("reviewing"):
        llm.chat(MODEL, "SECRET-SYSTEM", [{"role": "user", "content": "SECRET-PROMPT"}], Review)
    [first, second] = lines(caplog, "llm.usage")
    assert "step=reviewing" in first and "input=11 output=7 cache_read=0 cache_write=0" in first
    assert "input=3 output=2 cache_read=5 cache_write=4" in second
    [total] = lines(caplog, "build.usage")
    assert f"kind=follow_up model={MODEL} calls=2 input=14 output=9 cache_read=5 cache_write=4" in total
    assert "SECRET" not in caplog.text


def test_builder_thread_counts_toward_the_build(caplog):
    caplog.set_level(logging.INFO)
    llm, _, _ = make(reply('{"pass": true, "issues": []}'))
    with usage.build("new"), _timed("building"):
        list(_build_streaming(lambda on_file: llm.chat(MODEL, "s", [{"role": "user", "content": "p"}], Review), 0))
    assert "step=building" in lines(caplog, "llm.usage")[0]
    assert "calls=1 input=11 output=7" in lines(caplog, "build.usage")[0]
