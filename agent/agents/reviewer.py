"""Agent 3: request + MasterPlan + files -> Review {pass, issues[]}."""

import re
from pathlib import Path

from agent import dead_ends
from agent.agents.builder import format_files, today_line
from agent.checks import Limits
from agent.design import styles
from agent.schemas import Issue, MadeUp, MasterPlan, Review, SafetyCheck, SiteFile

PROMPT = (Path(__file__).parent / "prompts" / "reviewer.md").read_text(encoding="utf-8")
SAFETY_PROMPT = (Path(__file__).parent / "prompts" / "safety.md").read_text(encoding="utf-8")
_ABSENT = (r"(?:missing|absent|undefined|unused|unlinked|(?:not|never|\w+n['’]t|no longer) (?:\w+ )?(?:exist|there|found|linked|loaded|"
           r"included|used|provided|present|defined|supplied|referenced)\w*|not in the)")
# Complaints that are wrong by our own rules; live builds paid for whole rounds over each of them.
_HOURS_REPEAT = re.compile(r"\bhours\b(?=.{0,200}\bfooter\b).{0,300}\b(?:redundant|repeat\w*|both|duplicate\w*)\b", re.I | re.S)
_STOCK = re.compile(r"\bstock (?:photo|image|picture|imagery)\w*|\bgeneric (?:\w+ )?(?:photo|image|picture)", re.I)
_CSS_NAME = re.compile(r"var\(--[\w-]+\).{0,80}(?:not defined|undefined|without defining)|(?:undefined|not defined).{0,40}(?:--[\w-]+|css variable)", re.I | re.S)
_LD = re.compile(r"json-?ld|structured data|schema\.org|postaladdress", re.I)  # written by agent/jsonld.py, not the Builder
_TASTE = re.compile(r"\b(?:flowery|descriptive (?:language|copy|text)|atmospheric (?:language|copy))\b", re.I)


def wrong_complaint(issue: Issue) -> bool:
    """The hours in the footer as well, a stock photo that is not the owner's own, a colour name base.css defines,
    plain description called invented, a host's "tell us if you are coming"."""
    d = issue.detail
    return bool(_HOURS_REPEAT.search(d) or _STOCK.search(d) and issue.category.strip().lower() == "made_up" or _CSS_NAME.search(d)
                or _TASTE.search(d) and not issue.words.strip() or dead_ends.may_stay(issue.words)
                or _LD.search(d) and not issue.words.strip())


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
    limits: Limits | None = None,
    asked: list[Issue] | None = None,
    design: str = "",
) -> Review:
    """`asked`: after a fix round, what the Builder was told to fix. This look is then about those issues and what the
    fix broke: a fresh opinion at every look sent each live build round twice."""
    kind = "a change to an existing site" if follow_up else "a new site"
    parts = [
        f"## User request ({kind})\n{request}",
        f"## Master plan\n{plan.model_dump_json(indent=2, exclude={'refusal', 'request_language', 'interface_texts', 'main_business'})}",
        today_line(),
        f"## Site files\n{format_files(files)}",
        "## What the Builder says it made up\n"
        + ("\n".join(f"- {m.what}: {m.value}" for m in made_up) if made_up else "(nothing)"),
    ]
    if limits is not None and limits.trial_rules:
        parts.append("## Account limits\nNever ask for something these forbid; the site is right to do without it.\n" + limits.describe())
    if images:
        parts.append("## The person's images\n" + "\n".join(note.line() for note in images))
    if design:
        parts.append(f"## Design\n{design}")
    elif note := styles.REVIEWER_NOTES.get(plan.style):
        changed = " The person asked for this new look, so a changed layout and styling is right." if restyle else ""
        parts.append(f"## Design style: {plan.style}\n{note}{changed}")
    if doubts:
        parts.append("## Sections code could not judge\nThese may hold facts the person never gave, or may be exactly "
                     "what they asked for. Decide each from the request and answers; report one only if it is invented.\n"
                     + "\n".join(f"- {d}" for d in doubts))
    if asked:
        parts.append("## Second look\nThe site was corrected for the issues below. Check that each is fixed and that the correction broke "
                     "nothing: report only what is still wrong of these, a new fault the correction brought, a wrong or invented fact, or a "
                     "safety issue. Bring no new wishes about looks or wording.\n" + "\n".join(f"- {i.detail}" for i in asked[:30]))
    data = llm.chat(model, PROMPT, [{"role": "user", "content": "\n\n".join(parts)}], Review)
    result = Review.model_validate(data)
    if asked and result.issues:
        # Taste, at a second look, is no reason for another round.
        result.issues = [i for i in result.issues if i.category.strip().lower() != "quality" or i.words.strip()]
        result.passed = result.passed or not result.issues
    if any(f.path == "base.css" for f in files):
        # The system adds and links base.css itself; a live review called it missing and paid for a rewrite.
        # Only that complaint: "styles.css overrides base.css and hides the button" is a real fault.
        kept = [i for i in result.issues if i.category.strip().lower() == "safety"
                or not (i.path.strip() == "base.css" or _NO_BASE.search(i.detail) or wrong_complaint(i))]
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
