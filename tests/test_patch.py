"""Changes-only edits: applying them, and falling back to a full rewrite."""

import json
import logging

import pytest

from agent import patch
from agent.agents import builder
from agent.llm import LLMError, fits_bedrock_limits, json_schema_for
from agent.schemas import Issue, MasterPlan, Review, SiteChanges, SiteFile, SiteFiles, SiteRepair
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
    assert fits_bedrock_limits(json_schema_for(SiteChanges)) and fits_bedrock_limits(json_schema_for(SiteRepair))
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


def test_spaces_and_line_breaks_may_differ_but_words_may_not():
    current = [SiteFile(path="index.html", content='<div class="a">\n    <p>Open\n    late</p>\n</div><p>Open now</p>')]

    def edit(find):
        return patch.apply(current, changes(edits=[{"path": "index.html", "find": find, "replace": "X"}]))[0].content

    assert edit('<div class="a">\n  <p>Open late</p>') == "X\n</div><p>Open now</p>"
    with pytest.raises(patch.PatchRejected, match="not_found"):
        edit("<p>Open  early</p>")
    with pytest.raises(patch.PatchRejected, match="not_found"):
        edit(" \n ")
    twice = [SiteFile(path="index.html", content="<p>a\nb</p><p>a\tb</p>")]
    with pytest.raises(patch.PatchRejected, match="ambiguous"):
        patch.apply(twice, changes(edits=[{"path": "index.html", "find": "a b", "replace": "X"}]))


ISSUE = Issue(category="quality", path="index.html", detail="wrong hours")
FIRST = SiteFiles(files=[], summary="A bakery site", made_up=[{"what": "nickname", "value": "aaa"}])


def test_a_repair_keeps_the_first_words_and_is_not_sent_our_css():
    llm = FakeLLM([(SiteRepair, {"edits": [HOURS]})])
    built = build(llm, issues=[ISSUE], changes_only=True, previous=FIRST)
    assert (built.summary, built.made_up) == (FIRST.summary, FIRST.made_up) and "8-7" in built.files[0].content
    assert "body{}" not in llm.calls[0].prompt and "=== base.css (the system's own" in llm.calls[0].prompt


def test_a_repair_that_does_not_fit_is_written_whole_with_every_file_shown():
    llm = FakeLLM([(SiteRepair, {"edits": [{**HOURS, "find": "nope"}]}), (SiteFiles, site("Whole"))])
    assert build(llm, issues=[ISSUE], changes_only=True, previous=FIRST).files
    assert "body{}" in llm.calls[1].prompt


def test_the_service_repairs_with_changes_by_default_and_writes_edits_whole(tmp_path):
    env = Env(tmp_path, agent_ask_questions=False)
    failed = review(passed=False, issues=[{"category": "request", "path": "index.html", "detail": "say warm rolls"}])
    env.llm.add((MasterPlan, plan()), (SiteFiles, site("Fresh bread daily")), (Review, failed),
                (SiteRepair, {"edits": [{"path": "index.html", "find": "Fresh bread daily", "replace": "Warm rolls"}]}),
                (Review, review()))
    _, events = env.build()
    assert events[-1][0] == "published" and "Warm rolls" in env.llm.calls[-1].prompt
    env.llm.add((MasterPlan, plan()), (SiteFiles, site("Cakes")), (Review, review()))
    _, events = env.build("now say cakes", chat_id=events[0][1]["chat_id"])
    assert events[-1][0] == "published" and env.llm.script == []


def test_edits_are_found_in_the_file_as_shown_else_one_after_another():
    current = [SiteFile(path="index.html", content="<b>one</b><i>two</i>")]

    def edited(*pairs):
        return patch.apply(current, changes(edits=[{"path": "index.html", "find": a, "replace": b} for a, b in pairs]))[0].content

    assert edited(("one", "two"), ("two", "three")) == "<b>two</b><i>three</i>"
    assert edited(("one", "four"), ("four</b>", "five</b>")) == "<b>five</b><i>two</i>"  # the second edits the first


TOLD = SiteFiles(
    files=[], summary="Hours 9-5 and an About page.",
    made_up=[{"what": "Hours", "value": "9-5"}, {"what": "Nickname", "value": "aaa"}],
    suggestions=[{"label": "Hours", "message": "Change the hours 9-5 to:"}, {"label": "Photos", "message": "Use mine"}],
)


def repair(answer, **kwargs):
    llm = FakeLLM([(SiteRepair, answer)])
    built = build(llm, issues=[ISSUE], changes_only=True, previous=TOLD, **kwargs)
    return built, llm.calls[0].prompt


def values(built):
    return [m.value for m in built.made_up]


def test_what_a_repair_takes_off_the_site_the_person_is_no_longer_told():
    gone = {"edits": [{**HOURS, "find": "Open 9-5", "replace": "Ask us"}]}
    built, prompt = repair(gone)  # the model forgot to say so
    assert (values(built), built.summary, [s.label for s in built.suggestions]) == (["aaa"], "", ["Photos"])
    assert '"value": "9-5"' in prompt and "Made up so far" not in prompt  # it is shown what to correct
    built, _ = repair({**gone, "made_up": [], "summary": "Ask for the hours.", "suggestions": []})
    assert (built.summary, built.suggestions) == ("Ask for the hours.", [])
    assert values(built) == ["aaa"]  # still on the page, so still listed


def test_a_repair_that_lists_only_what_it_changed_loses_nothing_still_on_the_site():
    built, _ = repair({"edits": [HOURS], "made_up": [{"what": "Hours", "value": "8-7"}]})
    assert values(built) == ["8-7", "aaa"]


def test_a_repair_that_deletes_a_page_does_not_keep_a_summary_that_names_it():
    assert repair({"delete": ["about.html"]})[0].summary == ""


def test_a_repair_may_correct_only_the_list():
    more = [*TOLD.model_dump()["made_up"], {"what": "Title", "value": "Hi"}]
    built, _ = repair({"made_up": more})
    assert values(built) == ["9-5", "aaa", "Hi"] and {f.path for f in built.files} == {"index.html", "about.html"}
    llm = FakeLLM([(SiteRepair, {}), (SiteFiles, site("Whole"))])  # nothing at all is still no answer
    build(llm, issues=[ISSUE], changes_only=True, previous=TOLD)
    assert len(llm.calls) == 2


def test_base_css_is_sent_when_an_issue_names_it():
    llm = FakeLLM([(SiteRepair, {"edits": [HOURS]})])
    named = Issue(category="quality", detail="use base.css's .grid with no columns of your own")
    build(llm, issues=[named], changes_only=True, previous=TOLD)
    assert "body{}" in llm.calls[0].prompt
