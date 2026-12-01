"""Agent 2: MasterPlan [+ issues] [+ current files] -> SiteFiles."""

from pathlib import Path

from agent.schemas import Issue, MasterPlan, SiteFile, SiteFiles

PROMPT = (Path(__file__).parent / "prompts" / "builder.md").read_text(encoding="utf-8")
MAX_ISSUES = 30


def build(
    llm,
    model: str,
    plan: MasterPlan,
    request: str,
    issues: list[Issue] | None = None,
    current_files: list[SiteFile] | None = None,
) -> list[SiteFile]:
    parts = [
        f"## User request\n{request}",
        f"## Master plan\n{plan.model_dump_json(indent=2, exclude={'refusal'})}",
    ]
    if current_files:
        parts.append("## Current files\n" + format_files(current_files))
    if issues:
        lines = [f"- [{i.category}] {i.path or '(site)'}: {i.detail}" for i in issues[:MAX_ISSUES]]
        parts.append("## Issues to fix\n" + "\n".join(lines))
        task = "Fix every issue above and return the complete corrected site."
    elif current_files:
        task = "Apply the user's request to the current site and return the complete site."
    else:
        task = "Build the site described by the plan and return all of its files."
    parts.append(f"## Task\n{task}")
    data = llm.chat(model, PROMPT, [{"role": "user", "content": "\n\n".join(parts)}], SiteFiles)
    return SiteFiles.model_validate(data).files


def format_files(files: list[SiteFile]) -> str:
    """Text files in full; binary files by path only."""
    out = []
    for f in files:
        if f.encoding == "base64":
            out.append(f"=== {f.path} (binary, kept automatically) ===")
        else:
            out.append(f"=== {f.path} ===\n{f.content}")
    return "\n\n".join(out)
