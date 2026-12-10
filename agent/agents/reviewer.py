"""Agent 3: request + MasterPlan + files -> Review {pass, issues[]}."""

from pathlib import Path

from agent.agents.builder import format_files, today_line
from agent.schemas import Issue, MadeUp, MasterPlan, Review, SafetyCheck, SiteFile

PROMPT = (Path(__file__).parent / "prompts" / "reviewer.md").read_text(encoding="utf-8")
SAFETY_PROMPT = (Path(__file__).parent / "prompts" / "safety.md").read_text(encoding="utf-8")


def review(
    llm,
    model: str,
    request: str,
    plan: MasterPlan,
    files: list[SiteFile],
    follow_up: bool = False,
    *,
    made_up: list[MadeUp] | None = None,
    images: list | None = None,
) -> Review:
    kind = "a change to an existing site" if follow_up else "a new site"
    parts = [
        f"## User request ({kind})\n{request}",
        f"## Master plan\n{plan.model_dump_json(indent=2, exclude={'refusal', 'request_language', 'interface_texts'})}",
        today_line(),
        f"## Site files\n{format_files(files)}",
        "## What the Builder says it made up\n"
        + ("\n".join(f"- {m.what}: {m.value}" for m in made_up) if made_up else "(nothing)"),
    ]
    if images:
        parts.append("## The person's images\n" + "\n".join(note.line() for note in images))
    data = llm.chat(model, PROMPT, [{"role": "user", "content": "\n\n".join(parts)}], Review)
    result = Review.model_validate(data)
    if result.issues:
        result.passed = False  # any reported issue blocks a pass
    return result


def confirm_unsafe(llm, model: str, request: str, files: list[SiteFile], flagged: list[Issue]) -> SafetyCheck:
    """Second opinion on `safety` issues: a refusal needs this call to agree."""
    parts = [
        f"## User request\n{request}",
        "## What was flagged\n" + "\n".join(f"- {i.detail}" for i in flagged),
        f"## Site files\n{format_files(files)}",
    ]
    data = llm.chat(model, SAFETY_PROMPT, [{"role": "user", "content": "\n\n".join(parts)}], SafetyCheck)
    return SafetyCheck.model_validate(data)
