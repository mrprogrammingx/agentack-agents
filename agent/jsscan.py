"""A small JavaScript scanner: finds what makes a classic script fail to parse in a browser.

Not a full parser. It walks strings, template literals, comments, regular-expression literals and
brackets, and reports an unterminated string, comment or template, a closing bracket that doesn't
match, or brackets left open at the end (e.g. the tail of the model's JSON leaking into a file:
`});"}],`). The first problem found, as a short sentence; None when the script looks whole.
"""

import re

_PAIRS = {")": "(", "]": "[", "}": "{"}
# After these, a "/" starts a regular expression rather than a division.
_REGEX_AFTER_PUNCT = set("(,=:[!&|?{};+-*%<>~^")
_REGEX_AFTER_WORDS = {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw", "yield", "await"}
_WORD = re.compile(r"[A-Za-z_$][\w$]*")


def problem(code: str) -> str | None:
    stack: list[tuple[str, int]] = []  # (bracket, line) or ("${", line) inside templates
    i, n, line = 0, len(code), 1
    last = ""  # the last significant character or word, to tell a regex from a division

    while i < n:
        c = code[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        if c.isspace():
            i += 1
            continue
        if code.startswith("//", i):
            j = code.find("\n", i)
            i = n if j < 0 else j
            continue
        if code.startswith("/*", i):
            j = code.find("*/", i + 2)
            if j < 0:
                return f"a comment that starts on line {line} never ends"
            line += code.count("\n", i, j)
            i = j + 2
            continue
        if c in "'\"":
            j = i + 1
            while j < n and code[j] != c:
                if code[j] == "\\":
                    j += 1
                elif code[j] == "\n":
                    return f"a string on line {line} is not closed"
                j += 1
            if j >= n:
                return f"a string on line {line} is not closed"
            i, last = j + 1, "a"
            continue
        if c == "`" or (c == "}" and stack and stack[-1][0] == "${"):
            if c == "}":
                stack.pop()
            start = line
            j = i + 1
            while j < n:
                if code[j] == "\\":
                    j += 2
                    continue
                if code[j] == "`":
                    break
                if code.startswith("${", j):
                    break
                if code[j] == "\n":
                    line += 1
                j += 1
            if j >= n:
                return f"a template string on line {start} is not closed"
            if code[j] == "`":
                i, last = j + 1, "a"
            else:
                stack.append(("${", line))
                i, last = j + 2, "{"
            continue
        if c == "/" and (last == "" or last in _REGEX_AFTER_PUNCT or last in _REGEX_AFTER_WORDS):
            j, in_class = i + 1, False
            while j < n and code[j] != "\n":
                if code[j] == "\\":
                    j += 2
                    continue
                if code[j] == "[":
                    in_class = True
                elif code[j] == "]":
                    in_class = False
                elif code[j] == "/" and not in_class:
                    break
                j += 1
            if j >= n or code[j] != "/":
                return f"a regular expression on line {line} is not closed"
            j += 1
            while j < n and code[j].isalpha():
                j += 1
            i, last = j, "a"
            continue
        if c in "([{":
            stack.append((c, line))
            i, last = i + 1, c
            continue
        if c in ")]}":
            if not stack or stack[-1][0] != _PAIRS[c]:
                return f'"{c}" on line {line} closes nothing that is open'
            stack.pop()
            i, last = i + 1, c
            continue
        m = _WORD.match(code, i)
        if m:
            i, last = m.end(), m.group(0)
            continue
        i, last = i + 1, c
    if stack:
        bracket, opened = stack[-1]
        return f'"{bracket}" opened on line {opened} is never closed'
    return None
