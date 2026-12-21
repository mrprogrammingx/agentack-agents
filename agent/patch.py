"""Apply the Builder's changes-only answer to the current site: all of it, or none."""

from agent.autofix import BASE_CSS
from agent.schemas import SiteChanges, SiteFile


class PatchRejected(Exception):
    """The changes don't fit the current files. The message is a fixed code, safe to log."""


def apply(current: list[SiteFile], changes: SiteChanges) -> list[SiteFile]:
    """The site's text files after `changes`. base.css and binary files are never changed or returned
    (the pipeline carries them)."""
    kept = {f.path for f in current if f.encoding != "utf8"} | {BASE_CSS}
    files = {f.path: f.content for f in current if f.path not in kept}
    new = [f.path for f in changes.new_files]
    deleted = set(changes.delete)
    edited = {e.path for e in changes.edits}
    if not (changes.edits or new or deleted):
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
        start = files[edit.path].find(edit.find)
        if start < 0:
            raise PatchRejected("not_found")
        if files[edit.path].find(edit.find, start + 1) >= 0:
            raise PatchRejected("ambiguous")
        files[edit.path] = files[edit.path][:start] + edit.replace + files[edit.path][start + len(edit.find):]
    files.update({f.path: f.content for f in changes.new_files})
    return [SiteFile(path=path, content=content) for path, content in files.items() if path not in deleted]
