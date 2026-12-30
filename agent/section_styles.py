"""A change never leaves a section without its styles. `keep` puts back the rules the old styles.css had for classes the
page still uses; `unstyled` names a new or rewritten section whose classes no stylesheet knows. Free, no model."""

import re

from agent import structure
from agent.schemas import Issue, SiteFile

_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_BLOCK = re.compile(r"(@(?:media|supports)[^{]*)\{((?:[^{}]*\{[^{}]*\})*)\s*\}|([^{}@]+)\{([^{}]*)\}")
_CLASS = re.compile(r"\.(-?[A-Za-z_][\w-]*)")
_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")


def _rules(css: str) -> list[tuple[str, str, str]]:
    """(the @media around it or "", selector, body) of every rule."""
    out = []
    for m in _BLOCK.finditer(_COMMENT.sub("", css)):
        if m[1]:
            out += [(m[1].strip(), r[1].strip(), r[2].strip()) for r in _RULE.finditer(m[2])]
        else:
            out.append(("", m[3].strip(), m[4].strip()))
    return out


def _styled(css: str) -> set[str]:
    return {c for _, selector, _ in _rules(css) for c in _CLASS.findall(selector)}


def _text(files: list[SiteFile], path: str) -> str:
    return next((f.content for f in files if f.path == path and f.encoding == "utf8"), "")


def _used(files: list[SiteFile]) -> set[str]:
    return {c for f in files if f.encoding == "utf8" and f.path.endswith(".html") for m in re.finditer(r'class="([^"]*)"', f.content) for c in m[1].split()}


def keep(files: list[SiteFile], before: dict[str, str]) -> list[SiteFile]:
    old, new = before.get("styles.css", ""), _text(files, "styles.css")
    if not old or not any(f.path == "styles.css" for f in files):
        return files
    used = _used(files)
    lost = (used & _styled(old)) - _styled(new) - _styled(_text(files, "base.css"))
    if not lost:
        return files
    back = []
    for media, selector, body in _rules(old):
        parts = [s.strip() for s in selector.split(",") if set(_CLASS.findall(s)) & lost and set(_CLASS.findall(s)) <= used]
        if parts:
            rule = f"{', '.join(parts)} {{ {body} }}"
            back.append(f"{media} {{ {rule} }}" if media else rule)
    block = "/* kept: the styles of parts that are still on the site */\n" + "\n".join(back) + "\n"
    return [f.model_copy(update={"content": f.content.rstrip() + "\n" + block}) if f.path == "styles.css" else f for f in files]


def unstyled(files: list[SiteFile], before: dict[str, str]) -> list[Issue]:
    if not before:
        return []
    styled = _styled(_text(files, "styles.css")) | _styled(_text(files, "base.css"))
    issues = []
    for f in files:
        if f.encoding != "utf8" or not f.path.endswith(".html"):
            continue
        was = before.get(f.path, "")
        for section in structure.top_sections(structure.tree(f.content)):
            if f.content[section.start:section.end] in was:
                continue
            bare = [n for n in section.walk() if n.classes and not set(n.classes) & styled]
            names = sorted({c for n in bare for c in n.classes})
            if len(bare) >= 3:
                issues.append(Issue(category="broken", path=f.path, detail=(
                    f"a section has no styles: nothing in base.css or styles.css styles .{', .'.join(names[:6])}; "
                    "use base.css's classes (.fact-row > div > dt + dd for hours and address) or write their rules in styles.css")))
    return issues
