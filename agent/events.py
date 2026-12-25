"""The public SSE events: names, fields, types and length limits, in one place.

docs/API.md documents exactly this (tests/test_api_doc.py compares them), and every event the
service sends is checked against it (`validate`). Helpers here cut model-written text to its
limit, so an event can never carry more than the contract allows.
"""

import re

# Field types: "string", "integer", "boolean", "string[]", or the name of an object in OBJECTS
# with "[]" for a list of them. A limit is the maximum length of a string, or of each string in a
# list; `items` is the maximum number of list entries.
FIELD = tuple  # (name, type, max_length | None, max_items | None, required)

OBJECTS: dict[str, list[tuple]] = {
    "Question": [
        ("id", "string", 30, None, True),
        ("text", "string", 120, None, True),
        ("options", "Option[]", None, 4, True),
        ("recommended", "string", 60, None, True),
        ("allow_custom", "boolean", None, None, True),
    ],
    "Option": [
        ("value", "string", 60, None, True),
        ("label", "string", 60, None, True),
        ("description", "string", 160, None, True),
    ],
    "MadeUp": [
        ("what", "string", 60, None, True),
        ("value", "string", 200, None, True),
    ],
    "Suggestion": [
        ("label", "string", 40, None, True),
        ("message", "string", 200, None, True),
    ],
}

EVENTS: dict[str, list[tuple]] = {
    "chat": [("chat_id", "string", 64, None, True)],
    "questions": [("questions", "Question[]", None, 3, True)],
    "planning": [],
    "plan": [
        ("summary", "string", 300, None, True),
        ("pages", "string[]", 60, 8, True),
        ("style", "string", 100, None, True),
    ],
    "building": [],
    "file": [("path", "string", 200, None, True), ("round", "integer", None, None, True)],
    "preview": [("url", "string", 2048, None, True), ("round", "integer", None, None, True)],
    "checking": [],
    "checks": [("problems", "string[]", 160, 5, True)],
    "reviewing": [],
    "review": [("issues", "string[]", 160, 5, True), ("round", "integer", None, None, True)],
    "fixing": [("n_issues", "integer", None, None, True), ("round", "integer", None, None, True)],
    "summary": [
        ("text", "string", 400, None, True),
        ("made_up", "MadeUp[]", None, 30, True),
        ("suggestions", "Suggestion[]", None, 3, True),
    ],
    "published": [
        ("url", "string", 2048, None, True),
        ("site_id", "string", 200, None, True),
        ("version", "integer", None, None, True),
    ],
    "renamed": [
        ("url", "string", 2048, None, True),
        ("site_id", "string", 200, None, True),
        ("name", "string", 30, None, True),
    ],
    "refused": [("reason", "string", 300, None, True)],
    "failed": [("code", "string", 64, None, True), ("status", "integer", None, None, False),
               ("problems", "string[]", 160, 5, False), ("reason", "string", 500, None, False)],
}

# Events after which the stream ends.
TERMINAL = ("questions", "published", "renamed", "refused", "failed")


def clip(text: object, limit: int) -> str:
    """Whitespace collapsed, cut to `limit` characters at a word boundary with an ellipsis."""
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    cut = value[: limit - 1]
    if " " in cut[limit // 2 :]:
        cut = cut[: cut.rfind(" ")]
    return cut.rstrip(" ,.;:-") + "…"


def clip_list(items, limit: int, max_items: int) -> list[str]:
    out = [clip(item, limit) for item in items or []]
    return [item for item in out if item][:max_items]


def validate(name: str, data: dict) -> list[str]:
    """Contract violations of one event (empty when it conforms)."""
    if name not in EVENTS:
        return [f"unknown event {name!r}"]
    return _check_fields(name, EVENTS[name], data)


def _check_fields(where: str, fields: list[tuple], data: object) -> list[str]:
    if not isinstance(data, dict):
        return [f"{where}: not an object"]
    problems = []
    names = {f[0] for f in fields}
    for extra in set(data) - names:
        problems.append(f"{where}: unexpected field {extra!r}")
    for fname, ftype, max_len, max_items, required in fields:
        if fname not in data:
            if required:
                problems.append(f"{where}: missing {fname!r}")
            continue
        problems += _check_value(f"{where}.{fname}", ftype, max_len, max_items, data[fname])
    return problems


def _check_value(where: str, ftype: str, max_len, max_items, value) -> list[str]:
    if ftype.endswith("[]"):
        if not isinstance(value, list):
            return [f"{where}: not a list"]
        if max_items is not None and len(value) > max_items:
            return [f"{where}: {len(value)} items, max {max_items}"]
        problems = []
        for i, item in enumerate(value):
            problems += _check_value(f"{where}[{i}]", ftype[:-2], max_len, None, item)
        return problems
    if ftype in OBJECTS:
        return _check_fields(where, OBJECTS[ftype], value)
    if ftype == "string":
        if not isinstance(value, str):
            return [f"{where}: not a string"]
        if max_len is not None and len(value) > max_len:
            return [f"{where}: {len(value)} characters, max {max_len}"]
        return []
    if ftype == "integer":
        return [] if isinstance(value, int) and not isinstance(value, bool) else [f"{where}: not an integer"]
    if ftype == "boolean":
        return [] if isinstance(value, bool) else [f"{where}: not a boolean"]
    raise ValueError(f"unknown type {ftype}")


QUESTION_ID = re.compile(r"[a-z][a-z0-9_]{0,29}")
