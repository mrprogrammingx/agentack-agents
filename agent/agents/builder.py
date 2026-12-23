"""Agent 2: MasterPlan [+ issues] [+ current files] [+ images] -> SiteFiles (+ made_up, summary).

With `on_file`, the completion is streamed and `on_file(path)` is called once per path as soon as
the path appears in the output (never the contents).
"""

import logging
from collections.abc import Callable
from datetime import date
from pathlib import Path

from agent import patch
from agent.checks import Limits
from agent.design import styles
from agent.design.fonts import script_for
from agent.llm import LLMError
from agent.schemas import Issue, MadeUp, MasterPlan, SiteChanges, SiteFile, SiteFiles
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
CHANGES_ONLY = (
    "\n\n## Return only your changes\n"
    "This overrides every instruction to return the complete site or every file. Code applies your answer to the "
    "current files; whatever you don't mention stays exactly as it is.\n"
    "- `edits`: `find` is copied character for character from the current file, whitespace and line breaks "
    "included, and is long enough to occur there exactly once. Edits apply in order.\n"
    "- `new_files`: the whole content of a new file, or of a file you are mostly rewriting. Never edit and "
    "rewrite the same file.\n"
    "- `delete`: files to remove.\n"
    "- Never change base.css.\n"
    "- A change that belongs on several pages (the menu, the footer) needs its edit on each of them."
)
FIX_ONLY = (
    "\n- This is a repair of a finished site. Make the smallest edits that fix the issues listed, and nothing else: "
    "never reword, restyle, reorder or swap a picture the issues don't name. An issue that names a class or a "
    "wording may stand on several pages: fix each.\n"
    "- Leave `summary` and `suggestions` empty: the ones already written are kept. Fill `made_up` (the whole list) "
    "only if a fix changes it."
)
log = logging.getLogger(__name__)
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
    changes_only: bool = False,
    previous: SiteFiles | None = None,
) -> SiteFiles:
    """With `changes_only` and a current site, the model is asked for its changes, which are applied here;
    if they don't fit, it is asked once for the whole site as usual. A restyle is always written whole.
    `previous`: in a fix round with `changes_only`, the answer being repaired. Only the issues are then to change,
    its summary, suggestions and made-up list stay, and base.css (ours, never the Builder's to change) isn't sent."""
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
    where = len(parts)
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
    system = PROMPT + styles.prompt(plan.style) if base_css else PROMPT

    def ask(task: str, system: str, schema, lists: tuple[str, ...]) -> dict:
        messages = [{"role": "user", "content": "\n\n".join([*parts, f"## Task\n{task}"])}]
        if on_file is None:
            return llm.chat(model, system, messages, schema)
        return llm.chat(model, system, messages, schema, on_text=_watch(on_file, lists))

    if changes_only and current_files and not restyle:
        wanted = "Fix every issue above." if issues else "Apply the user's request to the current site."
        repair = bool(issues) and previous is not None
        whole = parts[where]
        if repair and base_css:
            parts[where] = "## Current files\n" + format_files([f for f in current_files if f.path != "base.css"]) + (
                "\n\n=== base.css (the system's own, linked on every page; not shown, never to change) ===")
        try:
            data = ask(f"{wanted} Return only your changes.", system + CHANGES_ONLY + (FIX_ONLY if repair else ""),
                       SiteChanges, ("edits", "new_files"))
            changes = SiteChanges.model_validate(data)
            files = patch.apply(current_files, changes)
            log.info("builder.patch_applied edits=%d new_files=%d deleted=%d", len(changes.edits),
                     len(changes.new_files), len(changes.delete))
            if repair:
                return SiteFiles(files=files, made_up=changes.made_up or previous.made_up,
                                 summary=previous.summary or changes.summary,
                                 suggestions=previous.suggestions or changes.suggestions)
            return SiteFiles(files=files, made_up=changes.made_up, summary=changes.summary,
                             suggestions=changes.suggestions)
        except patch.PatchRejected as exc:
            log.warning("builder.patch_rejected reason=%s", exc)
        except LLMError as exc:
            if exc.code != "llm_invalid_output":
                raise
            log.warning("builder.patch_rejected reason=%s", exc.code)
        parts[where] = whole
    return SiteFiles.model_validate(ask(task, system, SiteFiles, ("files",)))


def _watch(on_file: Callable[[str], None], lists: tuple[str, ...]):
    """An `on_text` for one call that reports each path once, as soon as the answer names it."""
    seen: set[str] = set()

    def found(path: str) -> None:
        if path not in seen:
            seen.add(path)
            on_file(path)

    watcher = FilePaths(found, lists)

    def on_text(delta: str, new: bool) -> None:
        if new:
            watcher.reset()  # a retried completion starts over; paths already reported stay reported
        watcher.feed(delta)

    return on_text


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
