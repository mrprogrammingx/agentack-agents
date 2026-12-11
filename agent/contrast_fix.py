"""Colours fixed in code: text the drawn-page check (agent/render.py) finds hard to read gets a colour that
reads, so a colour never costs a whole build. Sites with base.css only: the person's own uploaded sites are
theirs.

For each failing element the drawn check returns a selector that survives a page script adding elements
(the check draws with JavaScript off): the element's id, or its tag and classes when only it has them, or
the nearest ancestor named that way plus a short path; a full nth-of-type path from body only as a last
resort. It also returns the background it sits on and the contrast it needs (3:1 for large
text, else 4.5:1). The colour chosen is, in this order:
  a) the page's own --ink or --on-dark, whichever passes on every background measured for it;
  b) otherwise #ffffff or #111111, whichever passes;
  c) otherwise the best of those four, if it is better than the colour the page had.
Text on a photo with no shade is not recoloured: that stays a problem for the Builder.

Text in a .button with light text on a solid background of its own (white on teal) keeps its colour: the
button's background is mixed toward black in steps of DARKEN_STEP until the text reaches the contrast it
needs (at most MAX_DARKEN), and that background-color is written instead. Only if no step passes is the
text recoloured as above.

The rules go into one generated block at the end of styles.css, replacing any earlier block:
    /* agentack:contrast */
    body.ac-page--index #contact a.contact-link-phone { color: #fbf8f3 !important; }
    body.ac-page--index header a.button { background-color: #2f746b !important; border-color: #2f746b !important; }
    /* end agentack:contrast */
Each rule is scoped to its page by a class on that page's <body> (added if missing), so the same path on
another page keeps its own colour.
"""

import re

from agent.checks import extension
from agent.quality import BASE_CSS
from agent.schemas import SiteFile

START = "/* agentack:contrast */"
END = "/* end agentack:contrast */"
STYLES = "styles.css"
FALLBACK = ("#ffffff", "#111111")
BG = "background-color:"  # a rule value that starts with this sets the background, not the text colour
DARKEN_STEP = 0.05
MAX_DARKEN = 0.6
_BLOCK = re.compile(r"\n*" + re.escape(START) + r".*?" + re.escape(END) + r"\n?", re.S)
_RULE = re.compile(r"^body\.(ac-page--[a-z0-9-]+)[ >].*\{.*\}\s*$")
_BODY = re.compile(r"<body\b([^>]*)>", re.I)
_CLASS = re.compile(r"""\bclass\s*=\s*(["'])(.*?)\1""", re.I | re.S)


# ---- colour arithmetic (the same as the browser's: WCAG relative luminance) ------------------------

def _rgb(hex_colour: str) -> tuple[int, int, int]:
    h = hex_colour.strip().lstrip("#")
    if len(h) in (3, 4):
        h = "".join(c * 2 for c in h[:3])
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _lum(hex_colour: str) -> float:
    def ch(v: int) -> float:
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = map(ch, _rgb(hex_colour))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(a: str, b: str) -> float:
    x, y = _lum(a), _lum(b)
    return (max(x, y) + 0.05) / (min(x, y) + 0.05)


# ---- choosing ---------------------------------------------------------------------------------------

def choose(backgrounds: list[str], need: float, page_colours: list[str], was: float) -> str | None:
    """The colour that reads on every background, in the order of the module's docstring; None if no
    candidate is better than `was` (the worst ratio the text has now)."""
    def worst(c: str) -> float:
        return min(ratio(c, bg) for bg in backgrounds)

    for tier in (page_colours, FALLBACK):
        passing = [c for c in tier if worst(c) >= need]
        if passing:
            return max(passing, key=worst)
    best = max([*page_colours, *FALLBACK], key=worst)
    return best if worst(best) > was + 0.01 else None


def _hex(rgb: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{round(v):02x}" for v in rgb)


def darken(bg: str, fgs: list[str], need: float) -> str | None:
    """`bg` mixed toward black in steps until every colour in `fgs` reaches `need` on it; None if lighter
    text gains nothing from it or no step up to MAX_DARKEN passes."""
    if not fgs or any(_lum(fg) <= _lum(bg) for fg in fgs):
        return None
    steps = round(MAX_DARKEN / DARKEN_STEP)
    for i in range(1, steps + 1):
        keep = 1 - i * DARKEN_STEP
        c = _hex(tuple(v * keep for v in _rgb(bg)))
        if all(ratio(fg, c) >= need for fg in fgs):
            return c
    return None


def plan_rules(measured: list[tuple[str, str, dict]]) -> dict[str, dict[str, str]]:
    """page -> {selector: colour} for every contrast failure that can be fixed, from the drawn pages. A
    button darkened instead has the value BG + its new background."""
    found: dict[tuple[str, str], dict] = {}
    buttons: dict[tuple[str, str], dict] = {}
    palette: dict[str, list[str]] = {}
    for page, _size, data in measured:
        vars_ = data.get("colours") or {}
        palette.setdefault(page, [c for c in (vars_.get("ink"), vars_.get("on_dark")) if c])
        for t in data.get("contrast", []):
            if not t.get("selector"):
                continue
            entry = found.setdefault((page, t["selector"]), {"bgs": [], "need": 0.0, "was": 99.0})
            entry["bgs"].append(t["bg"])
            entry["need"] = max(entry["need"], float(t["need"]))
            entry["was"] = min(entry["was"], float(t["ratio"]))
            btn = t.get("button")
            if btn and btn.get("selector") and btn.get("bg"):
                b = buttons.setdefault((page, btn["selector"]), {"bg": btn["bg"], "fgs": set(), "need": 0.0, "texts": set()})
                b["fgs"].add(t["fg"])
                b["need"] = max(b["need"], float(t["need"]))
                b["texts"].add(t["selector"])
    rules: dict[str, dict[str, str]] = {}
    done: set[tuple[str, str]] = set()
    for (page, selector), b in buttons.items():
        bg = darken(b["bg"], sorted(b["fgs"]), b["need"])
        if bg:
            rules.setdefault(page, {})[selector] = BG + bg
            done |= {(page, t) for t in b["texts"]}
    for (page, selector), e in found.items():
        if (page, selector) in done:
            continue
        colour = choose(e["bgs"], e["need"], palette.get(page, []), e["was"])
        if colour:
            rules.setdefault(page, {})[selector] = colour
    return rules


# ---- writing ----------------------------------------------------------------------------------------

def page_class(path: str) -> str:
    stem = path.rsplit(".", 1)[0] if path.lower().endswith((".html", ".htm")) else path
    return "ac-page--" + (re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-") or "page")


def has_base(files: list[SiteFile]) -> bool:
    return any(f.path == BASE_CSS for f in files)


def _with_class(html: str, cls: str) -> str | None:
    """The page with `cls` on its <body>; None if it has no <body> tag."""
    m = _BODY.search(html)
    if not m:
        return None
    attrs = m.group(1)
    c = _CLASS.search(attrs)
    if c:
        if cls in c.group(2).split():
            return html
        q = c.group(1)
        attrs = attrs[: c.start()] + f"class={q}{(c.group(2) + ' ' + cls).strip()}{q}" + attrs[c.end():]
    else:
        attrs = f' class="{cls}"' + attrs
    return html[: m.start()] + f"<body{attrs}>" + html[m.end():]


def _links_styles(html: str) -> bool:
    return re.search(r"""<link\b[^>]*href\s*=\s*["'](?:\.\./|\./)*styles\.css["']""", html, re.I) is not None


def rule(page: str, selector: str, colour: str) -> str:
    scope = "body." + page_class(page)
    sel = scope + selector[4:] if selector.startswith("body") else f"{scope} {selector}"
    if colour.startswith(BG):
        bg = colour[len(BG):]
        return f"{sel} {{ background-color: {bg} !important; border-color: {bg} !important; }}"
    return f"{sel} {{ color: {colour} !important; }}"


def current_rules(css: str) -> list[str]:
    m = _BLOCK.search(css)
    if not m:
        return []
    return [line for line in m.group(0).splitlines() if _RULE.match(line.strip())]


def apply(
    files: list[SiteFile], rules: dict[str, dict[str, str]], drawn: set[str] | None = None
) -> list[SiteFile]:
    """The files with the generated block in styles.css: `rules` for their pages, earlier rules kept only
    for pages not in `drawn` (default: the pages in `rules`). Unchanged without base.css."""
    if not has_base(files):
        return files
    drawn = set(rules) if drawn is None else drawn | set(rules)
    pages = {f.path: f for f in files if f.encoding == "utf8" and extension(f.path) == "html"}
    out_html: dict[str, str] = {}
    lines: list[str] = []
    for page, chosen in sorted(rules.items()):
        f = pages.get(page)
        if f is None or not chosen or not _links_styles(f.content):
            continue
        marked = _with_class(f.content, page_class(page))
        if marked is None:
            continue
        out_html[page] = marked
        lines += [rule(page, s, c) for s, c in chosen.items()]
    styles = next((f for f in files if f.path == STYLES and f.encoding == "utf8"), None)
    css = styles.content if styles else ""
    redrawn = {page_class(p) for p in drawn}
    kept = [r for r in current_rules(css) if _RULE.match(r.strip()).group(1) not in redrawn]
    body = _BLOCK.sub("\n", css).rstrip()
    all_rules = kept + lines
    if all_rules:
        body = (body + "\n\n" if body else "") + START + "\n" + "\n".join(all_rules) + "\n" + END + "\n"
    elif body:
        body += "\n"
    if styles is None and not all_rules:
        return files
    out = [
        f.model_copy(update={"content": out_html[f.path]}) if f.path in out_html
        else f.model_copy(update={"content": body}) if f is styles
        else f
        for f in files
    ]
    if styles is None:
        out.append(SiteFile(path=STYLES, content=body, encoding="utf8"))
    return out
