"""Agent 1: user request -> MasterPlan (and, for a new chat, maybe questions); answers -> revised plan."""

from pathlib import Path

from agent.agents.builder import today_line
from agent.design import fonts
from agent.questions import clean_questions, ensure_name_question
from agent.schemas import MasterPlan, PlanWithQuestions, SiteFile

PROMPT = (Path(__file__).parent / "prompts" / "planner.md").read_text(encoding="utf-8") + (
    "\n## Fonts by script\n" + fonts.describe() + "\n"
)
_INDEX_PREVIEW_CHARS = 12_000


def plan(llm, model: str, request: str, current_files: list[SiteFile] | None = None) -> MasterPlan:
    data = llm.chat(model, PROMPT, [{"role": "user", "content": _request_parts(request, current_files)}], MasterPlan)
    return MasterPlan.model_validate(data)


def plan_or_ask(llm, model: str, request: str) -> tuple[MasterPlan, list[dict]]:
    """First message of a new chat: one call that returns the plan and 0 to 3 cleaned questions."""
    content = _request_parts(request, None) + (
        "\n\n## Task\nWrite the complete plan. You may ask questions (see \"Questions\"): only if the "
        "request is vague; a detailed request gets an empty `questions` list."
    )
    data = llm.chat(model, PROMPT, [{"role": "user", "content": content}], PlanWithQuestions)
    result = PlanWithQuestions.model_validate(data)
    questions = []
    if not result.refusal.strip():
        questions = clean_questions(result.questions)
        questions = ensure_name_question(questions, request, result.site_name, result.name_suggestions)
    return MasterPlan.model_validate(result.model_dump(exclude={"questions", "name_suggestions"})), questions


def revise(llm, model: str, request: str, draft: MasterPlan, answers: list[dict]) -> MasterPlan:
    """The plan after the person answered (or skipped) the questions: one more Planner call."""
    lines = [
        f"- {a['question']} -> {a['answer']}" + (" (the person's own words)" if a["own"] else "") for a in answers
    ]
    content = "\n\n".join(
        [
            f"## User request\n{request}",
            today_line(),
            f"## Your draft plan\n{draft.model_dump_json(indent=2)}",
            "## The person's answers to your questions\n" + "\n".join(lines),
            "## Task\nUpdate the draft plan so it follows every answer (names, goal, style) and return the "
            "complete plan. Keep the rest of the draft unless an answer changes it. Details the person wrote "
            "(WhatsApp or phone number, address, opening hours, prices) are facts: put them in `content_notes` exactly "
            "as written, so the site shows them and uses them for its buttons. Do not ask anything.",
        ]
    )
    data = llm.chat(model, PROMPT, [{"role": "user", "content": content}], MasterPlan)
    return MasterPlan.model_validate(data)


def _request_parts(request: str, current_files: list[SiteFile] | None) -> str:
    parts = [f"## User request\n{request}", today_line()]
    if current_files:
        listing = "\n".join(f"- {f.path}" for f in current_files)
        parts.append(f"## Existing site: current files\n{listing}")
        index = next((f for f in current_files if f.path == "index.html" and f.encoding == "utf8"), None)
        if index:
            parts.append(f"## Existing site: index.html\n{index.content[:_INDEX_PREVIEW_CHARS]}")
    return "\n\n".join(parts)
