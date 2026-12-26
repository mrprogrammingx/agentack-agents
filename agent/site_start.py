"""Starting a chat from a site that has none: its chat was deleted, or the owner uploaded the site. `problem` says why a
site can't be changed by the AI, before anything is counted, charged or asked of a model."""

import re

from agent import checks, owner_edits
from agent.checks import Limits, extension, file_bytes
from agent.schemas import SiteFile

# The pages and stylesheets of an uploaded site go to the models in full: about 60,000 tokens a call. A site this
# service built has no such limit: a change in its old chat had none either.
MAX_WRITTEN_BYTES = 200_000
MIN_WORDS = 20  # fewer in all pages, with a script: the script writes the pages, and the AI can't see their words
_SCRIPT = re.compile(r"<script\b", re.I)

_OTHERWISE = " Nothing was changed and you weren't charged. You can still change the site the way you made it."
REASONS = {
    "too_many_files": "This site has more files than your plan allows for AI changes.",
    "too_large": "This site, or one of its files, is too big for AI changes on your plan.",
    "scripts_or_forms": "This site uses scripts, forms or embedded pages, which your plan doesn't allow, so the AI can't publish a change to it.",
    "file_type": "This site has files of a type that your plan doesn't allow, so the AI can't publish a change to it.",
    "encoding": "The AI can't read this site's pages, because they are not saved as UTF-8 text.",
    "too_much_text": "This site's pages are too long for the AI to work on.",
    "script_app": "This site's pages are written by a script when they open, so the AI can't see or change their words.",
    "not_supported": "The AI can't change this site.",
}


def problem(files: list[SiteFile], limits: Limits) -> tuple[str, str] | None:
    """(reason, sentence for the owner), or None when the AI can change this site."""
    reason = _reason(files, limits)
    return (reason, REASONS[reason] + _OTHERWISE) if reason else None


def _reason(files: list[SiteFile], limits: Limits) -> str:
    pages = [f for f in files if extension(f.path) == "html"]
    written = [f for f in files if extension(f.path) in ("html", "css")]
    if len(files) > limits.max_files:
        return "too_many_files"
    if sum(map(file_bytes, files)) > limits.max_site_bytes or any(file_bytes(f) > limits.max_file_bytes for f in files):
        return "too_large"
    if any(f.encoding != "utf8" for f in written):
        return "encoding"
    if limits.trial_rules and (any(extension(f.path) == "js" for f in files) or any(checks._scan(f.content).trial_tags for f in pages)):
        return "scripts_or_forms"
    if any(extension(f.path) not in limits.extensions for f in files):
        return "file_type"
    if checks.upload_problems(files, limits):
        return "not_supported"
    if not owner_edits.built_here(files):
        if sum(map(file_bytes, written)) > MAX_WRITTEN_BYTES:
            return "too_much_text"
        words = sum(len(owner_edits.said(f.content).split()) for f in pages)
        if words < MIN_WORDS and any(_SCRIPT.search(f.content) for f in pages):
            return "script_app"
    return ""
