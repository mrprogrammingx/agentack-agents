"""Agent 2: MasterPlan [+ issues] [+ current files] [+ images] -> SiteFiles (+ made_up, summary).

With `on_file`, the completion is streamed and `on_file(path)` is called once per path as soon as
the path appears in the output (never the contents).
"""

import html
import json
import logging
from collections.abc import Callable
from datetime import date
from pathlib import Path

from agent import patch, quality
from agent.checks import Limits, extension
from agent.design import styles
from agent.design.fonts import script_for
from agent.llm import LLMError
from agent.schemas import Issue, MadeUp, MasterPlan, SiteChanges, SiteFile, SiteFiles, SiteRepair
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
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
CHANGES_ONLY = (
    "\n\n## Return only your changes\n"
    "This overrides every instruction to return the complete site or every file. Code applies your answer to the "
    "current files; whatever you don't mention stays exactly as it is.\n"
    "- `edits`: `find` is copied character for character from the current file, whitespace and line breaks "
    "included, and is long enough to occur there exactly once (a link or button often stands in the menu and the "
    "footer too: take in the line before it). Copy every `find` from the file as shown, not as an earlier edit "
    "leaves it, and never let two overlap.\n"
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
    "- The person reads `made_up`, `summary` and `suggestions` as shown under \"What the person is told\". Return null "
    "for each that is still true. If a fix removes, renames or adds something they mention, or an issue says the "
    "list is incomplete, return that one corrected and whole. If only these need fixing, return no edits."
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
    design: str = "",
) -> SiteFiles:
    """With `changes_only` and a current site, the model is asked for its changes, which are applied here;
    if they don't fit, it is asked once for the whole site as usual. A restyle is always written whole.
    `previous`: in a fix round with `changes_only`, the answer being repaired. Only the issues are then to change,
    its summary, suggestions and made-up list stay unless it corrects them (`_retold`), and base.css (ours, never the
    Builder's to change) is sent only if an issue names it. `design`: a note on a site whose design is not the usual one
    (agent/food/build.CHANGE_NOTE)."""
    repair = bool(issues) and previous is not None
    parts = [
        f"## User request\n{request}",
        f"## Master plan\n{plan.model_dump_json(indent=2, exclude={'refusal', 'request_language', 'interface_texts', 'main_business'})}",
        today_line(),
    ]
    if limits is not None:
        parts.append("## Account limits\n" + limits.describe())
    if (lang_part := language_part(plan.language)) is not None:
        parts.append(lang_part)
    parts.append(person_part(plan))
    if not base_css:
        parts.append(NO_BASE_CSS)
    if design:
        parts.append(design)
    if images:
        parts.append("## The person's images\n" + "\n".join(note.line() for note in images))
    where = len(parts)
    if current_files:
        parts.append("## Current files\n" + format_files(current_files))
    if repair:  # the list to correct is the one of the answer being repaired
        parts.append("## What the person is told\n" + json.dumps(
            previous.model_dump(include={"made_up", "summary", "suggestions"}), ensure_ascii=False, indent=2))
    elif made_up:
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
        whole = parts[where]
        if (repair or design) and base_css and not any("base.css" in i.detail for i in issues or []):
            parts[where] = "## Current files\n" + format_files([f for f in current_files if f.path != "base.css"]) + (
                "\n\n=== base.css (the system's own, linked on every page; not shown, never to change) ===")
        try:
            data = ask(f"{wanted} Return only your changes.", system + CHANGES_ONLY + (FIX_ONLY if repair else ""),
                       SiteRepair if repair else SiteChanges, ("edits", "new_files"))
            changes = (SiteRepair if repair else SiteChanges).model_validate(data)
            told = _retold(previous, changes, current_files, request) if repair else None
            files = patch.apply(current_files, changes, may_be_empty=repair and told(current_files) != previous.model_copy(
                update={"files": current_files}))
            log.info("builder.patch_applied edits=%d new_files=%d deleted=%d", len(changes.edits),
                     len(changes.new_files), len(changes.delete))
            if repair:
                return told(files)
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


def _words(files: list[SiteFile]) -> str:
    """Everything the pages say, for looking a made-up value up."""
    pages = [f.content for f in files if f.encoding == "utf8" and extension(f.path) == "html"]
    return " ".join(f"{quality.page_text(p)} {quality.plain(html.unescape(p))}" for p in pages).casefold()


def _retold(previous: SiteFiles, changes: SiteRepair, current: list[SiteFile], request: str):
    """files -> the repaired answer, with what the person is told kept true whatever the model forgot: a made-up
    detail still on a page stays listed (unless the person gave it), and one that left the pages leaves the list, the
    summary and the suggestions."""

    def seen(value: str, text: str) -> bool:
        value = quality.plain(value).casefold()
        return bool(value) and value in text

    def told(files: list[SiteFile]) -> SiteFiles:
        before, now, asked = _words(current), _words(files), quality.plain(request).casefold()
        gone = [m.value for m in previous.made_up if seen(m.value, before) and not seen(m.value, now)]
        if changes.made_up is None:
            made_up = [m for m in previous.made_up if m.value not in gone]
        else:
            listed = " | ".join(quality.plain(m.value) for m in changes.made_up).casefold()
            made_up = changes.made_up + [m for m in previous.made_up if seen(m.value, now)
                                         and not seen(m.value, listed) and not seen(m.value, asked)]
        summary, suggestions = changes.summary, changes.suggestions
        if summary is None:
            pages_gone = any(extension(path) == "html" for path in changes.delete)
            told_gone = any(seen(v, quality.plain(previous.summary).casefold()) for v in gone)
            summary = "" if pages_gone or told_gone else previous.summary  # empty: the pipeline writes a plain one
        if suggestions is None:
            suggestions = [s for s in previous.suggestions
                           if not any(seen(v, quality.plain(f"{s.label} {s.message}").casefold()) for v in gone)]
        return SiteFiles(files=files, made_up=made_up, summary=summary, suggestions=suggestions)

    return told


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
    """Today's date with its weekday: the copyright year, and real dates for the person's "tonight" or "this Saturday"."""
    today = today or date.today()
    return (f"## Today\n{today.isoformat()}, a {_DAYS[today.weekday()]} (the current year is {today.year}). The site is read on "
            "other days too: count from this date and write a real one, never \"tonight\" or \"tomorrow\".")
