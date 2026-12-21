"""Find file paths in the Builder's output while it is still being written.

The Builder answers `{"files": [{"path": "...", "content": "...", ...}, ...], ...}`. `FilePaths`
reads that text piece by piece and reports each `files[i].path` as soon as the string is complete.
It is a small JSON tokenizer: it tracks strings (with escapes), objects and arrays, so a `"path"`
inside a file's content (escaped as `\\"path\\"`) or anywhere else is never mistaken for one. Content
strings are skipped, not buffered. Anything before the first `{` (a code fence) is ignored.
"""

import json
from collections.abc import Callable

MAX_PATH_CHARS = 1100  # longer than any allowed path (1024 bytes); longer strings are not paths


class FilePaths:
    def __init__(self, on_path: Callable[[str], None], lists: tuple[str, ...] = ("files",)):
        self._on_path = on_path
        self._lists = lists  # the top-level arrays whose items' "path" is reported
        self.reset()

    def reset(self) -> None:
        """Start over (a new attempt of the completion)."""
        self._stack: list[dict] = []
        self._started = False
        self._in_string = False
        self._escape = False
        self._is_key = False
        self._buffer: list[str] | None = None  # only for keys and for the value of files[i].path

    def feed(self, text: str) -> None:
        for ch in text:
            self._char(ch)

    def _char(self, ch: str) -> None:
        if self._in_string:
            if self._escape:
                self._escape = False
                self._keep(ch)
            elif ch == "\\":
                self._escape = True
                self._keep(ch)
            elif ch == '"':
                self._in_string = False
                self._end_string()
            else:
                self._keep(ch)
            return
        if not self._started:
            if ch != "{":
                return
            self._started = True
        top = self._stack[-1] if self._stack else None
        if ch == "{":
            self._stack.append({"type": "obj", "key": None, "expect_key": True})
        elif ch == "[":
            self._stack.append({"type": "arr"})
        elif ch in "}]":
            if self._stack:
                self._stack.pop()
        elif ch == ",":
            if top and top["type"] == "obj":
                top["expect_key"], top["key"] = True, None
        elif ch == '"':
            self._in_string = True
            self._is_key = bool(top and top["type"] == "obj" and top["expect_key"])
            self._buffer = [] if self._is_key or self._at_path() else None

    def _keep(self, ch: str) -> None:
        if self._buffer is not None:
            if len(self._buffer) >= MAX_PATH_CHARS:
                self._buffer = None
            else:
                self._buffer.append(ch)

    def _at_path(self) -> bool:
        s = self._stack
        return (
            len(s) == 3
            and s[0]["type"] == "obj"
            and s[0]["key"] in self._lists
            and s[1]["type"] == "arr"
            and s[2]["type"] == "obj"
            and s[2]["key"] == "path"
        )

    def _end_string(self) -> None:
        raw, self._buffer = self._buffer, None
        if self._is_key:
            top = self._stack[-1]
            top["key"] = _decode(raw) if raw is not None else None
            top["expect_key"] = False
        elif raw is not None:
            path = _decode(raw)
            if path:
                self._on_path(path)


def _decode(raw: list[str]) -> str | None:
    try:
        return json.loads('"' + "".join(raw) + '"')
    except ValueError:
        return None
