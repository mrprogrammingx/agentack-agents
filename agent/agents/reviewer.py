"""Agent 3: request + MasterPlan + files -> Review {pass, issues[]}."""

import re
from pathlib import Path

from agent.agents.builder import format_files, today_line
from agent.design import styles
from agent.schemas import Issue, MadeUp, MasterPlan, Review, SafetyCheck, SiteFile

PROMPT = (Path(__file__).parent / "prompts" / "reviewer.md").read_text(encoding="utf-8")
SAFETY_PROMPT = (Path(__file__).parent / "prompts" / "safety.md").read_text(encoding="utf-8")
_ABSENT = (r"(?:missing|absent|undefined|unused|unlinked|(?:not|never|\w+n['’]t|no longer) (?:\w+ )?(?:exist|there|found|linked|loaded|"
           r"included|used|provided|present|defined|supplied|referenced)\w*|not in the)")
_NO_BASE = re.compile(rf"base\.css\b[^.;]{{0,40}}\b{_ABSENT}|\b{_ABSENT}[^.;]{{0,40}}\bbase\.css|\bno `?base\.css", re.I)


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
    restyle: bool = False,
    doubts: list[str] | None = None,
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
    if note := styles.REVIEWER_NOTES.get(plan.style):
        changed = " The person asked for this new look, so a changed layout and styling is right." if restyle else ""
        parts.append(f"## Design style: {plan.style}\n{note}{changed}")
    if doubts:
        parts.append("## Sections code could not judge\nThese may hold facts the person never gave, or may be exactly "
                     "what they asked for. Decide each from the request and answers; report one only if it is invented.\n"
                     + "\n".join(f"- {d}" for d in doubts))
    data = llm.chat(model, PROMPT, [{"role": "user", "content": "\n\n".join(parts)}], Review)
    result = Review.model_validate(data)
    if any(f.path == "base.css" for f in files):
        # The system adds and links base.css itself; a live review called it missing and paid for a rewrite.
        # Only that complaint: "styles.css overrides base.css and hides the button" is a real fault.
        kept = [i for i in result.issues if i.category.strip().lower() == "safety"
                or not (i.path.strip() == "base.css" or _NO_BASE.search(i.detail))]
        if result.issues and not kept:
            result.passed = True
        result.issues = kept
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
