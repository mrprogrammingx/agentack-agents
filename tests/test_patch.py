"""Changes-only edits: applying them, and falling back to a full rewrite."""

import json
import logging

import pytest

from agent import patch
from agent.agents import builder
from agent.llm import LLMError, fits_bedrock_limits, json_schema_for
from agent.schemas import MasterPlan, Review, SiteChanges, SiteFile, SiteFiles
from agent.stream_paths import FilePaths
from tests.fakes import FakeLLM, plan, review, site
from tests.test_service import Env

CURRENT = [
    SiteFile(path="index.html", content="<h1>Hi</h1><p>Open 9-5</p><p>aaa</p>"),
    SiteFile(path="about.html", content="<h1>About</h1>"),
    SiteFile(path="base.css", content="body{}"),
    SiteFile(path="images/a.webp", content="AAAA", encoding="base64"),
]
HOURS = {"path": "index.html", "find": "9-5", "replace": "8-7"}


def changes(**kwargs):
    return SiteChanges.model_validate(kwargs)


def test_applies_edits_new_files_and_deletions():
    out = patch.apply(CURRENT, changes(edits=[HOURS], new_files=[{"path": "faq.html", "content": "FAQ"}],
                                       delete=["about.html"]))
    assert {f.path: f.content for f in out} == {"index.html": "<h1>Hi</h1><p>Open 8-7</p><p>aaa</p>",
                                                "faq.html": "FAQ"}


@pytest.mark.parametrize("answer, reason", [
    ({}, "empty"),
    ({"edits": [HOURS, {**HOURS, "find": "missing"}]}, "not_found"),
    ({"edits": [{**HOURS, "find": "aa"}]}, "ambiguous"),
    ({"edits": [{**HOURS, "find": ""}]}, "empty_find"),
    ({"edits": [{**HOURS, "path": "base.css", "find": "body"}]}, "unknown_file"),
    ({"edits": [HOURS], "delete": ["index.html"]}, "conflict"),
    ({"delete": ["index.html"]}, "delete"),
    ({"delete": ["nope.html"]}, "delete"),
    ({"new_files": [{"path": "base.css", "content": "x"}]}, "kept_file"),
])
def test_rejects_what_does_not_fit(answer, reason):
    with pytest.raises(patch.PatchRejected, match=reason):
        patch.apply(CURRENT, changes(**answer))


def test_schema_fits_bedrock_and_paths_stream():
    assert fits_bedrock_limits(json_schema_for(SiteChanges))
    seen = []
    FilePaths(seen.append, ("edits", "new_files")).feed(
        json.dumps({"edits": [HOURS], "new_files": [{"path": "faq.html", "content": "x"}], "delete": []}))
    assert seen == ["index.html", "faq.html"]


def build(llm, **kwargs):
    return builder.build(llm, "m", MasterPlan(site_name="Sol"), "open later", current_files=CURRENT, **kwargs)


def test_good_changes_need_one_call():
    llm = FakeLLM([(SiteChanges, {"edits": [HOURS], "summary": "Later hours"})])
    built = build(llm, changes_only=True)
    assert built.summary == "Later hours" and "8-7" in built.files[0].content and len(llm.calls) == 1


@pytest.mark.parametrize("first", [{"edits": [{**HOURS, "find": "SECRET"}]}, LLMError("llm_invalid_output")])
def test_bad_changes_fall_back_to_the_whole_site(first, caplog):
    caplog.set_level(logging.INFO)
    llm = FakeLLM([(SiteChanges, first), (SiteFiles, site("Whole"))])
    assert build(llm, changes_only=True).files and len(llm.calls) == 2
    assert "builder.patch_rejected" in caplog.text and "SECRET" not in caplog.text


def test_other_errors_do_not_fall_back():
    llm = FakeLLM([(SiteChanges, LLMError("llm_timeout"))])
    with pytest.raises(LLMError):
        build(llm, changes_only=True)


@pytest.mark.parametrize("kwargs", [{}, {"changes_only": True, "restyle": True}])
def test_off_or_restyle_writes_the_whole_site(kwargs):
    llm = FakeLLM([(SiteFiles, site("Whole"))])
    build(llm, **kwargs)
    assert len(llm.calls) == 1


def test_a_follow_up_through_the_service_in_patch_mode(tmp_path):
    env = Env(tmp_path, llm_edit_mode="patch", agent_ask_questions=False)
    env.script_build("Fresh bread daily")  # a new site is still written whole
    _, events = env.build()
    env.llm.add((MasterPlan, plan()),
                (SiteChanges, {"edits": [{"path": "index.html", "find": "Fresh bread daily", "replace": "Warm rolls"}]}),
                (Review, review()))
    _, events = env.build("say warm rolls", chat_id=events[0][1]["chat_id"])
    assert events[-1][0] == "published" and env.llm.script == []
    assert "Warm rolls" in env.llm.calls[-1].prompt  # the Reviewer sees the merged site
