"""A page the Builder never finished. Inside its JSON answer a straight quote in visible text ends the file there: a guest
house's home page stopped at 'Dilijan is sometimes called the "', twice, and went out like that. The one repair round asks
for the whole page again; where that stops too, this closes the page after its last whole part, so that a visitor never
reads half a sentence."""

import re
from html import escape

from agent.schemas import SiteFile

_WHOLE = re.compile(r"</(?:p|li|dd|ul|ol|dl|h[1-6]|figure|article|section|div|header|nav|main|footer)\s*>", re.I)
_VOID = frozenset("area base br col embed hr img input link meta source track wbr".split())


def _open(html: str) -> list[str]:
    """The elements still open at the end, outermost first."""
    left: list[str] = []
    for m in re.finditer(r"<!--.*?-->|<(script|style)\b.*?</\1\s*>|<(/?)([a-z][\w-]*)((?:[^>\"']|\"[^\"]*\"|'[^']*')*)>", html, re.I | re.S):
        tag = (m[3] or "").lower()
        if not tag or tag in _VOID or (m[4] or "").rstrip().endswith("/"):
            continue
        if not m[2]:
            left.append(tag)
        elif tag in left:
            del left[len(left) - 1 - left[::-1].index(tag):]
    return left


def close_up(html: str, name: str = "") -> str:
    """The page up to its last whole part, every open element closed, with the slim foot a page of ours ends in. A page that
    ends as it should, or that has no whole part yet, comes back as it is."""
    if re.search(r"</html>\s*(?:<!--.*?-->\s*)*\Z", html, re.I | re.S):
        return html
    at = html.lower().rfind("<main")
    ends = [m.end() for m in _WHOLE.finditer(html) if m.end() > at >= 0]
    if not ends:
        return html
    body = html[:ends[-1]]
    left = _open(body)
    inner = [t for t in left if t not in ("html", "body")]
    foot = "" if re.search(r"<footer\b", body, re.I) else (
        f'\n<footer class="site-footer"><div class="container"><div><a class="brand" href="index.html">{name}</a></div></div></footer>' if name else "")
    return body + "".join(f"</{t}>" for t in reversed(inner)) + foot + "\n</body>\n</html>\n"


def closed(files: list[SiteFile], name: str = "") -> list[SiteFile]:
    return [f.model_copy(update={"content": new}) if f.encoding == "utf8" and f.path.lower().endswith(".html")
            and (new := close_up(f.content, escape(name) if name else "")) != f.content else f for f in files]
