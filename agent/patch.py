"""Apply the Builder's changes-only answer to the current site: all of it, or none."""

import re

from agent.autofix import BASE_CSS
from agent.schemas import SiteChanges, SiteFile


class PatchRejected(Exception):
    """The changes don't fit the current files. The message is a fixed code, safe to log."""


def _place(text: str, find: str) -> tuple[int, int]:
    """Where `find` stands in `text`, exactly once: as written, else with other spaces or line breaks between the
    same words (a model often copies the words and re-indents them)."""
    start = text.find(find)
    if start >= 0:
        if text.find(find, start + 1) >= 0:
            raise PatchRejected("ambiguous")
        return start, start + len(find)
    words = find.split()
    if not words:
        raise PatchRejected("not_found")
    loose = re.compile(r"\s+".join(map(re.escape, words)))
    found = loose.search(text)
    if found is None:
        raise PatchRejected("not_found")
    if loose.search(text, found.start() + 1):
        raise PatchRejected("ambiguous")
    return found.span()


def _edited(text: str, edits: list) -> str:
    """`text` with the edits made. Each `find` was copied from the file as shown, so it is looked up there: an
    earlier replacement never hides it or adds a second copy. If one isn't there, or two overlap, they apply in
    order instead, each to the result of the one before."""
    try:
        places = sorted((*_place(text, e.find), i) for i, e in enumerate(edits))
    except PatchRejected:
        places = []
    if places and all(a[1] <= b[0] for a, b in zip(places, places[1:])):
        for start, end, i in reversed(places):
            text = text[:start] + edits[i].replace + text[end:]
        return text
    for e in edits:
        start, end = _place(text, e.find)
        text = text[:start] + e.replace + text[end:]
    return text


def apply(current: list[SiteFile], changes: SiteChanges, *, may_be_empty: bool = False) -> list[SiteFile]:
    """The site's text files after `changes`. base.css and binary files are never changed or returned
    (the pipeline carries them). `may_be_empty`: no change to any file is an answer too."""
    kept = {f.path for f in current if f.encoding != "utf8"} | {BASE_CSS}
    files = {f.path: f.content for f in current if f.path not in kept}
    new = [f.path for f in changes.new_files]
    deleted = set(changes.delete)
    edited = {e.path for e in changes.edits}
    if not (changes.edits or new or deleted or may_be_empty):
        raise PatchRejected("empty")
    if len(set(new)) != len(new) or edited & (set(new) | deleted) or deleted & set(new):
        raise PatchRejected("conflict")
    if any(path in kept for path in new) or any(f.encoding != "utf8" for f in changes.new_files):
        raise PatchRejected("kept_file")
    if "index.html" in deleted or not deleted <= files.keys():
        raise PatchRejected("delete")
    for edit in changes.edits:
        if edit.path not in files:
            raise PatchRejected("unknown_file")
        if not edit.find:
            raise PatchRejected("empty_find")
    for path in dict.fromkeys(e.path for e in changes.edits):
        files[path] = _edited(files[path], [e for e in changes.edits if e.path == path])
    files.update({f.path: f.content for f in changes.new_files})
    return [SiteFile(path=path, content=content) for path, content in files.items() if path not in deleted]
