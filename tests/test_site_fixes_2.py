"""Second review: details question, broken scripts, full first screen, card pictures. No network."""

from agent import checks, jsscan
from agent.pipeline import Models, base_css, run_pipeline
from agent.questions import DETAILS, MAX_QUESTIONS, clean_questions, resolve_answers
from agent.schemas import MasterPlan, Question, Review, SiteFile, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, page, plan, review, site


def q(qid):
    return Question.model_validate({
        "id": qid, "text": f"Question {qid}?", "recommended": "a", "allow_custom": False,
        "options": [{"value": "a", "label": "A", "description": ""}, {"value": "b", "label": "B", "description": ""}],
    })


def test_details_is_always_the_last_question_within_the_limit():
    out = clean_questions([q("one"), q("two"), q("three")])
    assert [x["id"] for x in out] == ["one", "two", "details"] and len(out) == MAX_QUESTIONS
    assert clean_questions([]) == []  # no questions from the Planner: build straight away, as before
    [resolved] = resolve_answers([DETAILS], {"details": "WhatsApp +374 91 123456, Abovyan St 10, 9:00-20:00"})
    assert resolved["own"] and "+374 91 123456" in resolved["answer"]


def test_a_number_from_the_answers_is_a_given_fact_not_a_made_up_one():
    body = '<p>Reserve: <a class="button" href="https://wa.me/37491123456">WhatsApp</a></p>'
    built = site()
    built["files"][0]["content"] = page("Yerevan Blooms", body)
    answers = [{"id": "details", "question": DETAILS["text"], "answer": "WhatsApp +374 91 123456", "own": True}]
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, built), (Review, review())])
    events = list(run_pipeline("a flower shop in Yerevan, reservations on WhatsApp", llm=llm,
                               agentack=FakeAgenTack().client(), models=Models("p", "b", "r"),
                               draft_plan=MasterPlan.model_validate(plan()), answers=answers))
    checks_event = next(e for e in events if e.type == "checks")
    assert checks_event.data["problems"] == [] and events[-1].type == "published"


def test_a_script_with_the_models_json_tail_is_rejected():
    leaked = "document.addEventListener('DOMContentLoaded', function () {\n  x();\n});\"}],"
    assert "line 3" in jsscan.problem(leaked)
    found = checks.check_site([SiteFile(path="index.html", content=page("x", "<p>x</p>"), encoding="utf8"),
                               SiteFile(path="script.js", content=leaked, encoding="utf8")])
    assert any("does not run" in i.detail for i in found)
    assert jsscan.problem("var a = 4 / 2; var r = /[/]\\d+/g; const t = `a ${b ? `c` : '}'}`;") is None


def test_first_screen_fills_the_screen_and_card_pictures_fill_the_card():
    css = base_css().content
    assert "min-height: calc(100svh - 4.5rem)" in css
    assert "img.card__media { width: calc(100% + 2 * var(--space-3)); max-width: none;" in css


def test_promises_of_details_later_are_placeholders():
    for text in ("Our WhatsApp number will be shared here soon.", "Prices coming soon", "Hours to be added soon"):
        found = checks.check_site([SiteFile(path="index.html", content=page("x", f"<p>{text}</p>"), encoding="utf8")])
        assert any("placeholder" in i.detail for i in found), text
    assert ".site-footer ul { list-style: none;" in base_css().content
