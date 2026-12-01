"""Agent 1: user request -> MasterPlan."""

from pathlib import Path

from agent.schemas import MasterPlan, SiteFile

PROMPT = (Path(__file__).parent / "prompts" / "planner.md").read_text(encoding="utf-8")
_INDEX_PREVIEW_CHARS = 12_000


def plan(llm, model: str, request: str, current_files: list[SiteFile] | None = None) -> MasterPlan:
    parts = [f"## User request\n{request}"]
    if current_files:
        listing = "\n".join(f"- {f.path}" for f in current_files)
        parts.append(f"## Existing site: current files\n{listing}")
        index = next((f for f in current_files if f.path == "index.html" and f.encoding == "utf8"), None)
        if index:
            parts.append(f"## Existing site: index.html\n{index.content[:_INDEX_PREVIEW_CHARS]}")
    data = llm.chat(model, PROMPT, [{"role": "user", "content": "\n\n".join(parts)}], MasterPlan)
    return MasterPlan.model_validate(data)
