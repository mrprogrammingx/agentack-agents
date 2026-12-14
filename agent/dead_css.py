"""Dead CSS removed in code: the Builder writes rules for the pieces base.css offers (.faq, .reveal, ...) whether
or not the pages use them. A rule is removed when every one of its selectors needs a class from the families
below that no page uses.

Conservative: if unsure, the rule stays. A selector is only judged if it is a plain one (no :not, :is, :where,
:has: those can match without the class); a rule with any selector that might match stays whole; a family whose
word appears in any script is kept (script.js may add the class); at-rules other than @media, @supports and
@layer (keyframes, font-face, ...) are never touched; a rule is never judged for a class outside the families.
Only the site's own stylesheets (never base.css) are looked at, and nothing is written if nothing is removed.
"""

import re

from agent import contrast_fix
from agent.checks import extension
from agent.quality import BASE_CSS
from agent.schemas import SiteFile

# The pieces of base.css a Builder styles on its own page: the word at the start of the class name.
FAMILIES = ("faq", "reveal", "gallery", "quote", "badge")
_NESTED = ("@media", "@supports", "@layer", "@container")
_UNSURE = re.compile(r":(?:not|is|where|has|matches|-webkit-any|-moz-any|global|host)\(|\\|\{", re.I)
_CLASS_ATTR = re.compile(r"""\bclass\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>"']+))""", re.I)
_CLASS = re.compile(r"\.(-?[_a-zA-Z][\w-]*)")
_STRINGS = re.compile(r'"[^"]*"|\'[^\']*\'')
_ATTRS = re.compile(r"\[[^\]]*\]")


def _family(name: str) -> str | None:
    low = name.lower()
    return next((f for f in FAMILIES if re.match(rf"{f}(?:$|[-_])", low)), None)


def used_classes(files: list[SiteFile]) -> set[str]:
    out: set[str] = set()
    for f in files:
        if f.encoding == "utf8" and extension(f.path) == "html":
            for m in _CLASS_ATTR.finditer(f.content):
                out.update((m.group(1) or m.group(2) or m.group(3) or "").split())
    return {c.lower() for c in out}


def script_text(files: list[SiteFile]) -> str:
    return "\n".join(f.content for f in files if f.encoding == "utf8" and extension(f.path) == "js").lower()


def _dead_selector(sel: str, used: set[str], scripts: str) -> bool:
    """True if this one selector can match nothing: it needs a family class no page has and no script mentions."""
    if _UNSURE.search(sel):
        return False
    plain = _ATTRS.sub("", _STRINGS.sub("", sel))
    for name in _CLASS.findall(plain):
        fam = _family(name)
        if fam and name.lower() not in used and fam not in scripts:
            return True
    return False


def _dead_rule(prelude: str, used: set[str], scripts: str) -> bool:
    sels = [s.strip() for s in re.sub(r"/\*.*?\*/", "", prelude, flags=re.S).split(",")]
    return bool(sels) and all(s and _dead_selector(s, used, scripts) for s in sels)


def _skip(css: str, j: int) -> int:
    """The index after the comment or string that starts at j, or j if none does."""
    if css.startswith("/*", j):
        k = css.find("*/", j + 2)
        return len(css) if k < 0 else k + 2
    if css[j] in "\"'":
        k = j + 1
        while k < len(css) and css[k] != css[j]:
            k += 2 if css[k] == "\\" else 1
        return k + 1
    return j


def _blocks(css: str) -> list[tuple[str, str | None]]:
    """The top-level pieces of `css` as (prelude, body): body is None for a statement (@import ...) or text
    left at the end. prelude + "{" + body + "}" gives a block back exactly. Braces in comments and strings
    don't count; an unbalanced block is kept whole as text."""
    out: list[tuple[str, str | None]] = []
    i, n = 0, len(css)
    while i < n:
        j = i
        while j < n and css[j] not in "{;":
            j = _skip(css, j) if css[j] in "/\"'" else j + 1
        if j >= n:
            out.append((css[i:], None))
            break
        if css[j] == ";":
            out.append((css[i:j + 1], None))
            i = j + 1
            continue
        depth, k = 1, j + 1
        while k < n and depth:
            if css[k] in "/\"'":
                nk = _skip(css, k)
                if nk != k:
                    k = nk
                    continue
            depth += (css[k] == "{") - (css[k] == "}")
            k += 1
        if depth:
            out.append((css[i:], None))
            break
        out.append((css[i:j], css[j + 1:k - 1]))
        i = k
    return out


def prune(css: str, used: set[str], scripts: str) -> str:
    """`css` without the dead rules (nested rules in @media, @supports, @layer and @container too)."""
    parts = []
    for prelude, body in _blocks(css):
        if body is None:
            parts.append(prelude)
            continue
        if contrast_fix.START in prelude:  # the generated colour block: its first rule kept whole, never judged
            parts.append(f"{prelude}{{{body}}}")
            continue
        head = re.sub(r"/\*.*?\*/", "", prelude, flags=re.S).strip().lower()
        if head.startswith(_NESTED):
            inner = prune(body, used, scripts)
            if inner.strip() == "" and body.strip() != "":
                continue  # nothing left in it
            parts.append(f"{prelude}{{{inner}}}")
        elif head.startswith("@") or not _dead_rule(prelude, used, scripts):
            parts.append(f"{prelude}{{{body}}}")
    return "".join(parts)


def remove_dead_css(files: list[SiteFile]) -> tuple[list[SiteFile], bool]:
    """The files with the dead rules gone from their own stylesheets, and whether anything changed."""
    used, scripts = used_classes(files), script_text(files)
    out, changed = [], False
    for f in files:
        if f.encoding == "utf8" and extension(f.path) == "css" and f.path != BASE_CSS:
            new = prune(f.content, used, scripts)
            if new != f.content:
                new = re.sub(r"\n{3,}", "\n\n", new)
                f, changed = f.model_copy(update={"content": new}), True
        out.append(f)
    return out, changed
