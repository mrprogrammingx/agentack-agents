"""Agent 2: MasterPlan [+ issues] [+ current files] [+ images] -> SiteFiles (+ made_up, summary).

With `on_file`, the completion is streamed and `on_file(path)` is called once per path as soon as
the path appears in the output (never the contents).
"""

from collections.abc import Callable
from datetime import date
from pathlib import Path

from agent.checks import Limits
from agent.design import styles
from agent.design.fonts import script_for
from agent.schemas import Issue, MadeUp, MasterPlan, SiteFile, SiteFiles
from agent.stream_paths import FilePaths

PROMPT = (Path(__file__).parent / "prompts" / "builder.md").read_text(encoding="utf-8")
# For a site the person made themselves (uploaded without our base.css): the prompt's base.css rules don't apply.
NO_BASE_CSS = (
    "## This site has no base.css\n"
    "The person made this site themselves, so it has no base.css and none is added. Ignore what the "
    "instructions say about base.css: do not link it, and do not use its class names (.site-nav, .section, "
    ".grid, .card, .button, .icon and the rest) or <span class=\"icon\"> icons unless the site's own CSS "
    "already styles them. Style anything new in the site's own stylesheet, matching its look. Give any "
    "<svg> a width and height."
)
MAX_ISSUES = 30
RESTYLE = (
    "## New design style\n"
    "The person asked for a different look. This overrides \"keep the style\": rebuild every page in the structure "
    "of the design style in your instructions and rewrite styles.css for it. Keep all the text, facts, links, "
    "pages and pictures."
)


def build(
    llm,
    model: str,
    plan: MasterPlan,
    request: str,
    issues: list[Issue] | None = None,
    current_files: list[SiteFile] | None = None,
    *,
    limits: Limits | None = None,
    images: list | None = None,
    made_up: list[MadeUp] | None = None,
    on_file: Callable[[str], None] | None = None,
    base_css: bool = True,
    restyle: bool = False,
) -> SiteFiles:
    parts = [
        f"## User request\n{request}",
        f"## Master plan\n{plan.model_dump_json(indent=2, exclude={'refusal', 'request_language', 'interface_texts'})}",
        today_line(),
    ]
    if limits is not None:
        parts.append("## Account limits\n" + limits.describe())
    if (lang_part := language_part(plan.language)) is not None:
        parts.append(lang_part)
    parts.append(person_part(plan))
    if not base_css:
        parts.append(NO_BASE_CSS)
    if images:
        parts.append("## The person's images\n" + "\n".join(note.line() for note in images))
    if current_files:
        parts.append("## Current files\n" + format_files(current_files))
    if made_up:
        parts.append("## Made up so far (previous list)\n" + "\n".join(f"- {m.what}: {m.value}" for m in made_up))
    if restyle:
        parts.append(RESTYLE)
    if issues:
        lines = [f"- [{i.category}] {i.path or '(site)'}: {i.detail}" for i in issues[:MAX_ISSUES]]
        parts.append("## Issues to fix\n" + "\n".join(lines))
        task = "Fix every issue above and return the complete corrected site."
    elif current_files:
        task = "Apply the user's request to the current site and return the complete site."
    else:
        task = "Build the site described by the plan and return all of its files."
    parts.append(f"## Task\n{task}")

    on_text = None
    if on_file is not None:
        seen: set[str] = set()

        def found(path: str) -> None:
            if path not in seen:
                seen.add(path)
                on_file(path)

        watcher = FilePaths(found)

        def on_text(delta: str, new: bool) -> None:
            if new:
                watcher.reset()  # a retried completion starts over; paths already reported stay reported
            watcher.feed(delta)

    messages = [{"role": "user", "content": "\n\n".join(parts)}]
    system = PROMPT + styles.prompt(plan.style) if base_css else PROMPT
    data = llm.chat(model, system, messages, SiteFiles, on_text=on_text) if on_text else llm.chat(
        model, system, messages, SiteFiles
    )
    return SiteFiles.model_validate(data)


def format_files(files: list[SiteFile]) -> str:
    """Text files in full; binary files by path only."""
    out = []
    for f in files:
        if f.encoding == "base64":
            out.append(f"=== {f.path} (binary, kept automatically) ===")
        else:
            out.append(f"=== {f.path} ===\n{f.content}")
    return "\n\n".join(out)


def language_part(language: str) -> str | None:
    """Fonts and direction for a site whose language is not written in Latin letters."""
    script = script_for(language)
    if script.name == "latin":
        return None
    lines = [
        f"## Language and fonts\nThis site is in `{language}` ({script.name} script). Use only fonts that contain its "
        f"letters: {', '.join(script.fonts)} (default: headings {script.heading}, text {script.body}). "
        f'Every page has `<html lang="{language}"'
        + (' dir="rtl">`: the whole layout runs right to left. Never add letter-spacing or uppercase to text in this '
           "script (its letters are joined). Write numbers, prices and phone numbers as the person gave them."
           if script.rtl else '>`.')
    ]
    return "\n".join(lines)


def person_part(plan: MasterPlan) -> str:
    """The language the person reads: the summary, made_up and suggestions are for them, not for the site."""
    person = plan.request_language or plan.language
    return (f"## The person's language\n`{person}`: write `summary`, `suggestions` and each `made_up` `what` in it"
            + (f" (the site itself is in `{plan.language}`)." if person != plan.language else "."))


def today_line(today: date | None = None) -> str:
    """Today's date, so the copyright line never guesses the year."""
    today = today or date.today()
    return f"## Today\n{today.isoformat()} (the current year is {today.year})"
