"""Small design fixes in code, for a new site: free, and the same on every plan.

- clear_text: `--muted` and `--on-dark-muted`, which most running text takes, are moved toward the text colour until
  they read easily (CLEAR:1, not just the legal 4.5:1). A live party site was dull grey on dark green.
- fewer_labels: the small label above a section's heading goes, unless it holds a fact (a digit). The first screen
  keeps its own.
- vary_heads: when sections in a row all put a heading above one block of text, every second one gets its heading
  beside the block (.section--aside in base.css).
- told_once: a list whose every line repeats what the page said above it goes with its section ("Good to know: arrive
  from 19:00, bring a gift"), and so does a line of the first screen that repeats its own row of facts.
- join_dark: two bands of the same colour in a row get one gap between them, not two.
- the hours once in the page and once in the footer, dates that never break in the middle (agent/wording.py).
- draw_hero: a first screen left with no picture and no panel gets a drawn pattern (data-motif in base.css).
"""

import re

from agent import bare, quality, structure, wording
from agent.checks import extension
from agent.contrast_fix import _hex, _rgb, ratio
from agent.schemas import SiteFile

CLEAR = 7.0
_ROOT = re.compile(r":root\s*\{([^{}]*)\}")
_TOKEN = re.compile(r"--([\w-]+)\s*:\s*(#[0-9a-fA-F]{6}|#[0-9a-fA-F]{3})(?![0-9a-fA-F])\s*(?=[;}]|$)")
# base.css's own values, for a token the site doesn't set.
_DEFAULTS = {"bg": "#fbf8f3", "surface": "#ffffff", "tint": "#f3ebe0", "ink": "#2b2420", "muted": "#6b5f57",
             "dark": "#2b2420", "on-dark": "#fbf8f3", "on-dark-muted": "#d9cfc6"}


def _toward(colour: str, target: str, backgrounds: list[str]) -> str:
    """`colour` mixed toward `target` in small steps until it reads at CLEAR on every background; the step that
    reads best when none does. It keeps at least 15% of itself, so the two are still told apart."""
    def worst(c: str) -> float:
        return min(ratio(c, b) for b in backgrounds)

    best = colour
    for i in range(18):
        mixed = _hex(tuple(a + (b - a) * i * 0.05 for a, b in zip(_rgb(colour), _rgb(target))))
        if worst(mixed) > worst(best):
            best = mixed
        if worst(best) >= CLEAR:
            break
    return best


def clear_text(css: str) -> str:
    """styles.css with secondary text colours that are easy to read."""
    root = _ROOT.search(css)
    if root is None:
        return css
    own = {m.group(1): m.group(2) for m in _TOKEN.finditer(root.group(1))}
    t = {**_DEFAULTS, **own}
    # A background of this site that isn't a plain hex colour can't be judged: leave its texts alone.
    named = set(re.findall(r"--([\w-]+)\s*:", root.group(1)))
    body = root.group(1)
    for name, target, grounds in (("muted", "ink", ("bg", "surface", "tint")), ("on-dark-muted", "on-dark", ("dark",))):
        if (named & {name, target, *grounds}) - set(own) or not named & {name, target, *grounds}:
            continue
        new = _toward(t[name], t[target], [t[g] for g in grounds])
        if new.lower() == t[name].lower():
            continue
        if name in own:
            body = re.sub(rf"(--{name}\s*:\s*){re.escape(own[name])}", lambda m: m.group(1) + new, body, count=1)
        else:
            body = body.rstrip().rstrip(";") + f"; --{name}: {new};"
    return css if body == root.group(1) else css[:root.start(1)] + body + css[root.end(1):]


def _sections(root) -> list:
    return [s for s in structure.top_sections(root) if "section" in s.classes and "hero" not in s.classes]


def fewer_labels(html: str) -> str:
    edits = []
    for section in _sections(structure.tree(html)):
        if section.find("h1", "h2") is None:
            continue
        for n in section.walk():
            if "eyebrow" in n.classes and n.tag in ("p", "span", "div") and not n.find("a", "img") \
                    and not re.search(r"\d", structure._text(html, n)) \
                    and not any({"card", "tile", "product"} & set(p.classes) for p in structure._ancestors(n)):
                edits.append((n.start, n.end, ""))
    return structure.splice(html, edits)


# What can stand beside its heading: text and lists. Rows of pictures, cards and steps need the whole width.
_BESIDE = {"rows", "menu", "work", "tick-list", "run-order", "feature-list", "faq", "contact-list"}


def _stacked(section) -> bool:
    """A heading block and exactly one more block, in the section's container."""
    box = next((c for c in section.children if "container" in c.classes), None)
    return box is not None and len(box.children) == 2 and "section__head" in box.children[0].classes


def vary_heads(html: str) -> str:
    edits, run = [], 0
    for section in _sections(structure.tree(html)):
        if "section--aside" in section.classes or not _stacked(section):
            run = 0
            continue
        run += 1
        box = next(c for c in section.children if "container" in c.classes)
        block = box.children[1]
        # Times and short lines never fill a wide row: their heading always stands beside them.
        if (run % 2 == 0 or {"run-order", "tick-list"} & set(block.classes)) and _BESIDE & set(block.classes) and block.find("img", "picture", "video") is None:
            tag = html[section.start:section.inner]
            edits.append((section.start, section.inner, structure._with_class(tag, " ".join([*section.classes, "section--aside"]))))
    return structure.splice(html, edits)


_NUMBER = re.compile(r"\d+")


def _numbers(text: str) -> set[str]:
    """The numbers of a text, with "19:00" and "19" the same."""
    return {n.lstrip("0") for n in _NUMBER.findall(text)} - {""}


def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[^\W\d_]{4,}", text.casefold())}


def told_once(html: str) -> str:
    root, edits = structure.tree(html), []
    hero = next((n for n in root.walk() if "hero" in n.classes), None)
    row = next((n for n in hero.walk() if "fact-row" in n.classes), None) if hero is not None else None
    if row is not None:
        facts = _numbers(structure.text_of(html, row))
        for n in hero.walk():
            text = structure.text_of(html, n)
            if n.tag == "p" and len(text) <= 60 and n.find("a", "img") is None and _numbers(text) and _numbers(text) <= facts:
                edits.append((n.start, n.end, ""))
    sections = _sections(root)
    for section in sections[1:]:
        box = next((c for c in section.children if "container" in c.classes), None)
        lists = [n for n in section.walk() if n.tag in ("ul", "ol")]
        if box is None or len(lists) != 1 or "tick-list" not in lists[0].classes or section.find("a", "img", "p", "dl") is not None:
            continue
        above = quality.plain(html[max(0, html.find("<body")):section.start])
        numbers, stems = _numbers(above), _stems(above)

        def repeats(text: str) -> bool:
            own, words = _numbers(text), _stems(text)
            return own <= numbers if own else bool(words) and len(words & stems) * 2 >= len(words)

        items = [structure.text_of(html, li) for li in lists[0].children]
        if len(items) >= 2 and all(map(repeats, items)) and f'href="#{section.attrs.get("id")}"' not in html:
            edits.append((section.start, section.end, ""))
    return structure.splice(html, edits)


def sure_accent(css: str) -> str:
    """The accent a shade darker (or lighter) when the words on its buttons miss 4.5:1 by a little: free here, two paid
    rounds in the fix loop (a live build: 4.48)."""
    root = _ROOT.search(css)
    own = {m.group(1): m.group(2) for m in _TOKEN.finditer(root.group(1))} if root else {}
    if not {"accent", "on-accent"} <= own.keys() or not 3 <= ratio(own["accent"], own["on-accent"]) < 4.55:
        return css
    hexes = own["accent"].lstrip("#")
    rgb = [int(c * 2 if len(hexes) == 3 else c, 16) for c in (hexes if len(hexes) == 3 else re.findall("..", hexes))]
    for step in range(1, 40):
        for to in (0, 255):
            new = "#" + "".join(f"{round(c + (to - c) * step / 60):02x}" for c in rgb)
            if ratio(new, own["on-accent"]) >= 4.6:
                changed = re.sub(r"(--accent\s*:\s*)" + re.escape(own["accent"]) + r"(?![0-9a-fA-F])", rf"\g<1>{new}", root.group(0), count=1)
                return css.replace(root.group(0), changed, 1)
    return css


def sure_tint(files: list[SiteFile]) -> list[SiteFile]:
    """A --tint the text colour reads on. A live dark bakery got a cream tint under cream words: the header's
    link vanished under the pointer. The page colour with a little of the text colour in it, else the page colour."""
    css = "\n".join(f.content for f in sorted(files, key=lambda f: f.path != "base.css") if f.encoding == "utf8" and extension(f.path) == "css")
    own = dict(_DEFAULTS)
    for root in _ROOT.finditer(css):
        own.update({m[1]: m[2] for m in _TOKEN.finditer(root[1])})
    if ratio(own["tint"], own["ink"]) >= 4.5:
        return files
    bg, ink = _rgb(own["bg"]), _rgb(own["ink"])
    new = next((c for t in (.08, .05, .03, 0) if ratio(c := _hex(tuple(a + (b - a) * t for a, b in zip(bg, ink))), own["ink"]) >= 4.5), None)
    if new is None:  # the text does not read on the page either: the drawn check's job
        return files
    out = []
    for f in files:
        if f.path == "styles.css" and f.encoding == "utf8":
            content, n = re.subn(r"(--tint\s*:\s*)[^;}]+", lambda m: m[1] + new, f.content)
            f = f.model_copy(update={"content": content if n else f"{content.rstrip()}\n:root {{ --tint: {new}; }}\n"})
        out.append(f)
    return out


# Sections with a background of the site's own: they don't stand on the page colour, so nothing runs together.
_OWN_GROUND = re.compile(r"(?:^|[},;\s])\.section(?![\w-])[^{},]*\{[^}]*\bbackground", re.I)


def join_dark(css: str) -> str:
    """For a site whose dark bands have (nearly) its page colour."""
    root = _ROOT.search(css)
    own = {**_DEFAULTS, **{m.group(1): m.group(2) for m in _TOKEN.finditer(root.group(1))}} if root else _DEFAULTS
    rule = (".section:not([class*='section--']) + .section--dark, .section--dark + .section:not([class*='section--']) "
            "{ padding-block-start: 0; }")
    if ratio(own["bg"], own["dark"]) > 1.15 or rule in css or _OWN_GROUND.search(css):
        return css
    return f"{css.rstrip()}\n{rule}\n"


_MOTIF = {"event": "confetti", "local": "tiles", "portfolio": "arcs", "clinic": "arcs"}


def draw_hero(html: str, style: str) -> str:
    """The home page's first screen with a pattern, when it holds only words."""
    if style not in _MOTIF:
        return html
    hero = next((n for n in structure.tree(html).walk() if "hero" in n.classes), None)
    if hero is None or "data-motif" in hero.attrs or "hero--photo" in hero.classes or hero.find("img", "picture", "video") \
            or any("hero__panel" in n.classes for n in hero.walk()):
        return html
    tag = html[hero.start:hero.inner]
    return structure.splice(html, [(hero.start, hero.inner, tag[:-1].rstrip() + f' data-motif="{_MOTIF[style]}">')])


def finish(files: list[SiteFile], style: str, said: str = "") -> tuple[list[SiteFile], list[str]]:
    """The files of a new site with all of the above, and a line per kind of fix (for the log)."""
    out, notes = [], []
    for f in files:
        content = f.content
        if f.encoding == "utf8" and extension(f.path) == "css" and f.path != "base.css":
            content = join_dark(clear_text(sure_accent(content)))
            if content != f.content:
                notes.append("made secondary text easier to read")
        elif f.encoding == "utf8" and extension(f.path) == "html":
            once = (lambda h: h) if style == "event" else (lambda h: wording.hours_once(h, said))
            for change, note in ((bare.notes, "removed notes left where a photo should be"), (told_once, "left out what the page had already said"), (once, "said the hours once"),
                                 (wording.keep_dates, "kept dates on one line"), (fewer_labels, "left out labels above section headings"), (vary_heads, "varied the section headings"),
                                 (lambda h: draw_hero(h, style), "drew a first screen without a photo")):
                before, content = content, change(content)
                if content != before and wording.hollowed(f.content, before, content):
                    content = before  # saying a thing twice is better than a hole
                if content != before:
                    notes.append(note)
        out.append(f.model_copy(update={"content": content}) if content != f.content else f)
    return out, notes
