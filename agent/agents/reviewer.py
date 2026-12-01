"""Agent 3: request + MasterPlan + files -> Review {pass, issues[]}."""

from pathlib import Path

from agent.agents.builder import format_files
from agent.schemas import MasterPlan, Review, SiteFile

PROMPT = (Path(__file__).parent / "prompts" / "reviewer.md").read_text(encoding="utf-8")


def review(
    llm,
    model: str,
    request: str,
    plan: MasterPlan,
    files: list[SiteFile],
    follow_up: bool = False,
) -> Review:
    kind = "a change to an existing site" if follow_up else "a new site"
    parts = [
        f"## User request ({kind})\n{request}",
        f"## Master plan\n{plan.model_dump_json(indent=2, exclude={'refusal'})}",
        f"## Site files\n{format_files(files)}",
    ]
    data = llm.chat(model, PROMPT, [{"role": "user", "content": "\n\n".join(parts)}], Review)
    result = Review.model_validate(data)
    if result.issues:
        result.passed = False  # any reported issue blocks a pass
    return result
