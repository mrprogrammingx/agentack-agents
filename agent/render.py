"""The drawn-page check: open the pages of a site we built in a real browser and stop the build if
something is plainly broken on screen. Only for sites that use base.css (the pipeline decides).

Each page is drawn by Chromium (through Playwright) at a desktop and a phone size, and fails on:
- an icon drawn huge: an <svg> with no width or height of its own, larger than ICON_MAX_PX
  (how an icon looks when base.css, which sizes icons, is not loaded);
- a shape covering the screen: any <svg> over COVER_SHARE of the screen's area;
- something sticking out past the side of the screen (cut off, or the page scrolls sideways);
- something fixed on screen (position: fixed or sticky) covering more than FIXED_SHARE of it;
- a sticky or fixed header taller than HEADER_SHARE of the screen's height (on phone and desktop), and the same
  for a pinned header and the full-width bar fixed to the bottom of the screen taken together (BAR_MAX_PX and
  BAR_SHARE limit the bar alone; the quick-contact bar must not show on desktop; at the end of the page no text, picture
  or control may lie under a bottom bar);
- on a styled site, text closer than MIN_EDGE to the side of the screen (content outside a .container);
- a word of a heading, button or lead broken across two lines (check_and_fix_pages first shrinks that text in code);
- a menu link in the header cut off: not drawn whole inside the screen and every box around it that clips or scrolls;
- on a phone, a first screen too tall: the hero's main button must end above the fold (above the bottom bar, if the page has one),
  and some part (FOLD_VISIBLE px) of the hero's picture, or of the next section's heading when the hero has no picture, must show above it;
- a large solid black area in the screenshot (BLACK_SHARE of one screen), which is how an unstyled
  shape shows; taken with CSS backgrounds off, so a dark theme or a dark section never counts;
- text that is hard to read: below 4.5:1 contrast with the colour drawn behind it (3:1 for large text,
  24 px or 18.66 px bold), the background found by walking down the elements under the text and
  blending any that are see-through (only below BLOCKING_CONTRAST does it block publishing; weaker
  contrast goes back to the Builder as a "quality" issue); text over a photo (an <img> or a background-image) needs a shade
  between them, a background colour or gradient at least OVERLAY_ALPHA opaque (MAX_CONTRAST per page);
- a card alone on the last row of a .grid, a style's list (.products, .steps, .rows, .work) or a row of .card boxes
  of three or more, narrower than the grid, or given the whole row but the only one without a picture under cards
  that have one; and text in cards side by side squeezed into lines under MIN_LINE_CHARS characters (only "quality"
  issues: they go back to the Builder and never block publishing);
- an icon not centred in its .icon box (its centre off by more than OFF_CENTRE of the box);
- text covered by another element: at points along its lines, a picture or a box with a solid background
  (not an ancestor or child of it, not fixed or sticky like the header or a WhatsApp button) drawn on top;
- text cut off by a box that hides what overflows it (overflow: hidden or clip), by more than 2 px; the
  sideways check above skips such boxes on purpose, so this one covers them (boxes that scroll are fine);
- no space: a heading, paragraph or button within MIN_GAP of the header's bottom or of a picture;
- in a card: anything placed outside the card's box, and an icon or badge within MIN_GAP of its edge;
- footer columns side by side whose tops differ by more than MIN_GAP (desktop only);
- a picture that is mostly text (quality.heavy_images) cropped anywhere: object-fit cover (or none) on a box of
  another shape cuts more than CROP_SHARE of it off, and its words with it (only a "quality" issue: autofix shows
  these pictures whole, and text_heavy can take a product photo on white for one, so it never blocks publishing).
- on a right-to-left page: text in Arabic script whose computed direction is ltr (not in a <bdi>), and a
  question row (a summary or button holding words and an icon-only sibling) whose words are drawn to the
  left of the icon.
Skip links and visually hidden text are never on screen on purpose and are not measured. Neither is text that
is not drawn: inside a closed <details> (its summary is measured), a hidden or display: none box, or a box
collapsed to nothing with overflow hidden. Each page with a closed <details> is measured a second time with
them all opened, for covered, cut off, sticking out and faint text in the answers.

The browser has JavaScript off and no network: the site's own files are served from memory, every
other request is refused, except the web fonts we bundle (agent/design/fonts/): a font stylesheet asked of
Google Fonts or Bunny Fonts is answered with @font-face rules for the bundled families, and their files
are served from disk, so text is measured in the font the site will really use. A family not bundled
gets no rule (the browser falls back, as it always did). Problems are Issues of category "broken": they go back to the Builder, and a
site that still has one after the last fix round is not published (agent/pipeline.py).
check_and_fix_pages first recolours text that is hard to read against a plain background, in code
(agent/contrast_fix.py), and draws those pages once more: only text on an unshaded photo goes back.
"""

import base64
import io
import logging
import os
import signal
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from agent import contrast_fix, look, quality
from agent.checks import extension
from agent.design import styles
from agent.preview import CONTENT_TYPES
from agent.schemas import Issue, SiteFile

log = logging.getLogger(__name__)

BROKEN = "broken"  # the Issue category that blocks publishing
VIEWPORTS = (("desktop", 1280, 800), ("phone", 390, 844))
ICON_MAX_PX = 96
COVER_SHARE = 0.5
FIXED_SHARE = 0.3
HEADER_SHARE = 0.15  # the most of the screen's height a sticky or fixed header may take
BAR_MAX_PX = 56  # a full-width bar fixed to the bottom of the screen (the quick-contact bar): at most this high ...
BAR_SHARE = 0.08  # ... and under this share of the screen's height
FOLD_VISIBLE = 48  # px of the hero's picture (or the next heading) that must be above the fold on a phone
BLACK_SHARE = 0.25
OVERLAY_ALPHA = 0.4  # the least opacity of a shade between a photo and the text on it
OFF_CENTRE = 0.2  # an icon's centre may be off its box's centre by this share of the box
MIN_EDGE = 8  # px: the least space between text and the side of the screen
MIN_FIT = 18  # px: a heading is not shrunk below this to keep a word whole
FIT_START, FIT_END = "/* agentack:fit */", "/* end agentack:fit */"
MIN_GAP = 8  # px: the least space between text and the header, a picture, or the edge of its card
MIN_LINE_CHARS = 20  # text in a card side by side with others: fewer characters a line than this is squeezed
CROP_SHARE = 0.02  # the most of a picture with text in it that may be cut off by its box
MAX_CONTRAST = 3  # unreadable-text problems reported per page
BLOCKING_CONTRAST = 3.0  # below this, text blocks publishing; up to 4.5:1 (3:1 large) it goes back as "quality"
QUALITY = "quality"
MAX_PAGES = 8
TIMEOUT_MS = 20_000  # one browser step (launch, load, screenshot)
DEADLINE_S = 120  # one whole check_pages / check_and_fix_pages call: past it, RenderError (never a hang)
MAX_BANDS = 12  # screens of a long page looked at for solid black (one screen-high screenshot at a time)
# Small and few processes: the service draws in a container of 512 MB and 256 processes. One site, one origin,
# so no site isolation; never --single-process (a crash there takes the whole browser down mid-call).
BROWSER_ARGS = ["--disable-dev-shm-usage", "--disable-gpu", "--renderer-process-limit=2", "--disable-extensions",
                "--disable-background-networking", "--no-first-run", "--disable-site-isolation-trials",
                "--disable-features=site-per-process,IsolateOrigins,Translate,BackForwardCache,MediaRouter,OptimizationHints"]
_ORIGIN = "https://site.render.invalid/"
FONT_DIR = Path(__file__).parent / "design" / "fonts"
FONT_STYLE_HOSTS = ("fonts.googleapis.com", "fonts.bunny.net")
_FONT_FILE_ORIGIN = "https://fonts.bundle.invalid/"  # where the generated @font-face rules point
# Bundled families: {family: {weight: file name in FONT_DIR}} (woff2, SIL Open Font License, see the licence file there).
BUNDLED_FONTS: dict[str, dict[int, str]] = {
    "Vazirmatn": {400: "Vazirmatn-Regular.woff2", 500: "Vazirmatn-Medium.woff2",
                  600: "Vazirmatn-SemiBold.woff2", 700: "Vazirmatn-Bold.woff2"},
}
# One browser at a time: the container has a small memory and process limit.
_LOCK = threading.Lock()


class RenderError(Exception):
    """The browser could not draw the site (not installed, crashed or timed out)."""

    code = "render_unavailable"


def check_pages(files: list[SiteFile], pages: list[str] | None = None) -> list[Issue]:
    """Issues for the HTML `pages` (default: all, index.html first) as drawn in a real browser."""
    chosen = _pages(files, pages)
    if not chosen:
        return []
    measured = _measure(files, chosen, time.monotonic() + DEADLINE_S)
    return _issues(measured)


@dataclass
class Drawn:
    """What check_and_fix_pages found: the files (with colours fixed in code), the issues still left, and how
    many texts were recoloured."""

    files: list[SiteFile]
    issues: list[Issue]
    fixed: int = 0


def check_and_fix_pages(files: list[SiteFile], pages: list[str] | None = None) -> Drawn:
    """check_pages, then text too faint to read recoloured in code (agent/contrast_fix.py, sites with base.css
    only): the pages given a colour are drawn once more, and a colour that didn't make its text easier to read
    is taken back. The issues are those of the final drawing; text on an unshaded photo stays for the Builder."""
    chosen = _pages(files, pages)
    if not chosen:
        return Drawn(files, [])
    deadline = time.monotonic() + DEADLINE_S
    ours = contrast_fix.has_base(files)
    # Drawn without the rules and hooks of an earlier fix: a fix is planned from the page itself, so drawing
    # the same site again gives the same rules and changes nothing.
    base = contrast_fix.clear(files, set(chosen)) if ours else files
    first = _measure(base, chosen, deadline)
    if not ours:
        return Drawn(files, _issues(first))
    fitted = fit_words(base, first)
    if fitted is not base:
        base = fitted
        first = _measure(base, chosen, deadline)
    shaped = put_in_shape(base, first)
    if shaped is not base:
        base = shaped
        first = _measure(base, chosen, deadline)
    files = base
    base, first = contrast_fix.add_hooks(base, first)  # a stable data-ac hook for an element with no id or class
    rules = contrast_fix.plan_rules(first)
    fixed_files = contrast_fix.apply(base, rules, drawn=set(chosen))
    written = {p: r for p, r in rules.items() if any(
        contrast_fix.rule(p, s, c) in f.content for f in fixed_files if f.path == contrast_fix.STYLES for s, c in r.items())}
    if not written:
        return Drawn(_steady(fixed_files, chosen), _issues(first))
    again = {(p, size): d for p, size, d in _measure(fixed_files, sorted(written, key=_page_order), deadline)}
    # Take back a colour that made its text, or text inside it, no easier to read.
    before = {(p, size, t["selector"]): t["ratio"] for p, size, d in first for t in d.get("contrast", [])}
    dropped: dict[str, set[str]] = {}
    for (p, size), d in again.items():
        for t in d.get("contrast", []):
            sel = t.get("selector", "")
            btn = (t.get("button") or {}).get("selector")
            owner = sel if sel in written[p] else btn if btn in written[p] else next(
                (s for s in written[p] if sel.startswith(s + " > ")), None)
            if owner is None:
                continue
            was = before.get((p, size, sel))
            if was is None or t["ratio"] <= was:
                dropped.setdefault(p, set()).add(owner)
    kept = {p: {s: c for s, c in r.items() if s not in dropped.get(p, set())} for p, r in written.items()}
    final_files = contrast_fix.apply(base, {p: r for p, r in kept.items() if r}, drawn=set(chosen))
    final = []
    for p, size, d in first:
        if (p, size) not in again:
            final.append((p, size, d))
            continue
        gone = dropped.get(p, set())
        under = lambda sel: any(sel == s or sel.startswith(s + " > ") for s in gone)  # noqa: E731
        d2 = dict(again[(p, size)])
        d2["contrast"] = [t for t in d2.get("contrast", []) if not under(t.get("selector", ""))] + [
            t for t in d.get("contrast", []) if under(t.get("selector", ""))]
        final.append((p, size, d2))
    count = sum(len(r) for r in kept.values())
    return Drawn(_steady(final_files, chosen), _issues(final), count)


def _steady(files: list[SiteFile], pages: list[str]) -> list[SiteFile]:
    """Links and buttons that stay readable under the pointer, the keyboard and a press (agent/states.py)."""
    from agent import states

    try:
        return states.fix(files, pages)
    except Exception as exc:  # a finer check: the drawn page itself has passed
        log.warning("render.states_failed error=%s", type(exc).__name__)
        return files


def fit_words(files: list[SiteFile], measured: list[tuple[str, str, dict]]) -> list[SiteFile]:
    """`files` with a smaller font, in styles.css, for each text holding a word broken across lines, so the
    whole word fits (phones and wider screens apart), and one column for a list the page set in two that leaves an
    item alone beside an empty space. `files` itself if there is nothing to do."""
    rules: dict[tuple[str, str, str], int] = {}
    for page, size, data in measured:
        for w in data.get("words", []):
            if w["fit"] >= MIN_FIT and not w["selector"].startswith("@") and "data-ac" not in w["selector"]:
                key = (page, size, w["selector"])
                rules[key] = min(w["fit"], rules.get(key, w["fit"]))
    columns = sorted({(size, g["selector"]) for _page, size, data in measured for g in data.get("orphans", [])
                      if g.get("own") and g.get("across") == 2 and not g["selector"].startswith("@") and "data-ac" not in g["selector"]})
    if not rules and not columns:
        return files
    lines = []
    for (page, size, selector), px in sorted(rules.items()):
        media = "max-width: 640px" if size == "phone" else "min-width: 641px"
        up = "body " if selector.startswith("#") else "html body "
        lines.append(f"@media ({media}) {{ {up}{selector} {{ font-size: {px}px !important; }} }}")
    for size, selector in columns:
        media = "max-width: 640px" if size == "phone" else "min-width: 641px"
        lines.append(f"@media ({media}) {{ html body {selector} {{ grid-template-columns: minmax(0, 1fr) !important; }} }}")
    block = f"{FIT_START}\n" + "\n".join(lines) + f"\n{FIT_END}\n"
    if not any(f.path == contrast_fix.STYLES for f in files):
        return files
    return [f.model_copy(update={"content": f.content.rstrip() + "\n" + block}) if f.path == contrast_fix.STYLES else f
            for f in files]


def _page_order(p: str) -> tuple[bool, str]:
    return (p != "index.html", p)


def _pages(files: list[SiteFile], pages: list[str] | None) -> list[str]:
    html = [f.path for f in files if f.encoding == "utf8" and extension(f.path) == "html"]
    chosen = [p for p in (pages if pages is not None else html) if p in html]
    return sorted(chosen, key=_page_order)[:MAX_PAGES]


def _measure(files: list[SiteFile], pages: list[str], deadline: float) -> list[tuple[str, str, dict]]:
    """_draw in a worker thread, bounded by `deadline` (time.monotonic()). Past it, the browser and its
    driver (this process's new child processes) are killed and RenderError is raised: a crashed or stuck
    renderer never holds the build, or the lock the next build waits on."""
    if not _LOCK.acquire(timeout=max(0.0, deadline - time.monotonic())):
        raise RenderError("another drawing is still running")
    result: dict = {}
    children = _children()

    def work() -> None:
        try:
            result["out"] = _draw(files, pages)
        except BaseException as exc:  # noqa: BLE001 - reported by the waiting thread
            result["error"] = exc
        finally:
            _LOCK.release()

    worker = threading.Thread(target=work, name="render", daemon=True)
    worker.start()
    worker.join(max(0.0, deadline - time.monotonic()))
    if worker.is_alive():
        _kill(_children() - children)
        worker.join(5)
        log.warning("render.timeout seconds=%d", DEADLINE_S)
        raise RenderError(f"drawing the pages took longer than {DEADLINE_S} s")
    if "error" in result:
        exc = result["error"]  # Playwright's own errors, a missing browser, a crash, a timeout
        log.warning("render.error error=%s", type(exc).__name__)
        raise RenderError(str(exc)) from exc
    sizes = _heavy_sizes(files)
    for _page, _size, data in result["out"]:
        data["cropped"] = cropped(data.pop("images", []), sizes)
    if not styles.of_site(files):  # a site from before styles: no code here adds its containers, so it isn't blocked
        for _page, _size, data in result["out"]:
            data["edge"] = []
    return result["out"]


def _children() -> set[int]:
    """Process ids descended from this one (Linux /proc; empty elsewhere)."""
    try:
        parents = {}
        for entry in os.listdir("/proc"):
            if entry.isdigit():
                try:
                    with open(f"/proc/{entry}/stat", "rb") as fh:
                        parents[int(entry)] = int(fh.read().rsplit(b")", 1)[1].split()[1])
                except (OSError, IndexError, ValueError):
                    continue
    except OSError:
        return set()
    found, todo = set(), [os.getpid()]
    while todo:
        pid = todo.pop()
        for child, parent in parents.items():
            if parent == pid and child not in found:
                found.add(child)
                todo.append(child)
    return found


def _kill(pids: set[int]) -> None:
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def _issues(measured: list[tuple[str, str, dict]]) -> list[Issue]:
    issues: list[Issue] = []
    unreadable: dict[str, int] = {}
    for page, size, data in measured:
        for detail, category in [*((d, BROKEN) for d in problems(data, size)), *contrast_problems(data),
                                 *((d, QUALITY) for d in orphan_problems(data, size)),
                                 *((d, QUALITY) for d in cropped_problems(data, size))]:
            issue = Issue(category=category, path=page, detail=detail)
            if issue in issues:
                continue
            if detail.startswith(_UNREADABLE):
                if unreadable.get(page, 0) >= MAX_CONTRAST:
                    continue
                unreadable[page] = unreadable.get(page, 0) + 1
            issues.append(issue)
    return issues


_UNREADABLE = ("text is hard to read", "text sits on a photo")


def cropped_problems(data: dict, size: str) -> list[str]:
    """Pictures with text in them cut off by their box: worth fixing, never blocking (see the module notes)."""
    return [
        f"{c['path']} has large text in it and is cropped at {size} size ({data['width']} px wide): {c['share']}% "
        f"of it is cut off ({c['where']}, object-fit: {c['fit']}), so its words are cut; show it whole "
        "(object-fit: contain, or a box of its own shape) or don't use it there"
        for c in data.get("cropped", [])
    ]


def orphan_problems(data: dict, size: str) -> list[str]:
    """Cards left alone on a row, and text in cards squeezed into lines of a few words: untidy, not broken, so
    it never blocks publishing (9, 10 or 13 cards may have no tidy layout the Builder finds)."""
    out = []
    for g in data.get("orphans", []):
        if g.get("mixed"):
            out.append(
                f"the last card of {g['where']} ({g['n']} cards) has no picture and sits alone on its row under cards "
                f"that have one, at {size} size ({data['width']} px wide); give every card a picture or none (in a shop "
                "only the person's own photo of that product, never a stock photo)")
        else:
            out.append(
                f"one card sits alone on the last row of {g['where']} ({g['n']} cards) at {size} size ({data['width']} px "
                "wide); use base.css's .grid with no columns, display or gap of your own (it balances 3 to 8 cards), or "
                "change the number of cards")
    for t in data.get("short_lines", []):
        out.append(
            f"text in the cards of {t['where']} is squeezed into lines of about {t['chars']} characters (\"{t['text']}\", "
            f"{t['lines']} lines) at {size} size ({data['width']} px wide); put fewer cards side by side there (one "
            "column on a phone: no columns of your own on base.css's .grid, .products or .steps) or shorten the text")
    return out


def problems(data: dict, size: str) -> list[str]:
    """What is broken in one drawn page, from the browser's measurements and the screenshot."""
    at = f"at {size} size ({data['width']} px wide)"
    out: list[str] = []
    for t in data.get("edge", []):
        out.append(
            f"text touches the side of the screen {at}: {t['where']} (\"{t['text']}\") is {t['px']} px from the edge; "
            "put the content of the header, hero, section or footer in a <div class=\"container\">"
        )
    for w in data.get("words", []):
        out.append(
            f"the word \"{w['word']}\" in {w['where']} is broken across two lines {at}: make that text smaller "
            "there (a smaller clamp() for the heading) or use a shorter word"
        )
    for icon in data["icons"]:
        out.append(
            f"an icon ({icon['where']}) is drawn {icon['w']}×{icon['h']} px {at}, covering the page; "
            'icons are sized by base.css: link <link rel="stylesheet" href="base.css"> before styles.css'
        )
    for shape in data["covers"]:
        out.append(f"a shape ({shape['where']}) covers {shape['share']}% of the screen {at}; size it or remove it")
    if data["wide"] or data["scroll_width"] > data["width"] + 2:
        culprits = ", ".join(w["where"] for w in data["wide"]) or "an element"
        out.append(
            f"something sticks out past the side of the screen {at} ({culprits}), so it is cut off or the "
            "page scrolls sideways; keep everything inside the page width"
        )
    for el in data["fixed"]:
        out.append(f"{el['where']} stays fixed on screen and covers {el['share']}% of it {at}; make it small or not fixed")
    for h in data.get("headers", []):
        out.append(
            f"the header takes {h['share']}% of the {size} screen ({h['px']} px high, {h['where']}) and stays on it "
            f"while scrolling ({data['width']} px wide); keep the header to the name, the nav and at most one short "
            "button, and don't make it sticky or fixed on phones"
        )
    for a in data.get("nav_cut", []):
        out.append(
            f"a menu link is cut off {at}: \"{a['text']}\" shows {a['seen']} of its {a['w']} px; every menu link must "
            "be seen whole (base.css stacks the menu on phones, one link per row: don't make it one row that scrolls or hides what overflows)"
        )
    for t in data.get("fold", []) if size == "phone" else []:
        out.append(
            f"the first screen is too tall {at}: {t['what']} ({t['where']}) is {t['px']} px too low, below the fold; "
            + (f"(the bottom bar takes the last {t['bar']} px of the screen, so it counts as the fold) " if t.get("bar") else "")
            + "shorten the hero (a shorter headline and text, a smaller picture) and don't set a min-height or large "
            "padding on .hero or its buttons: base.css sizes the first screen on phones"
        )
    height = data.get("height") or 1
    bars = data.get("bars", [])
    for b in bars:
        if b["px"] > BAR_MAX_PX or b["px"] > BAR_SHARE * height:
            out.append(
                f"the bar fixed to the bottom ({b['where']}) is {b['px']} px high, {round(100 * b['px'] / height)}% of the "
                f"{size} screen {at}; keep it to at most {BAR_MAX_PX} px and {round(BAR_SHARE * 100)}% of the screen"
            )
    pinned = data.get("header_pinned_px", 0)
    if bars and pinned <= HEADER_SHARE * height and pinned + sum(b["px"] for b in bars) > HEADER_SHARE * height:
        total = pinned + sum(b["px"] for b in bars)
        out.append(
            f"the header and the bar fixed to the bottom together stay on {round(100 * total / height)}% of the {size} "
            f"screen ({round(pinned)} + {sum(b['px'] for b in bars)} px, {at}); together they may take at most "
            f"{round(HEADER_SHARE * 100)}%: don't make the header sticky or fixed on phones"
        )
    for b in data.get("bar_on_desktop", []):
        out.append(f"the phone-only action bar ({b['where']}) shows {at}; it is for phones only (base.css hides it above 640 px)")
    for c in data.get("bar_covers", []):
        out.append(
            f"the bar fixed to the bottom covers the end of the page {at}: {c['where']}"
            + (f" (\"{c['text']}\")" if c.get("text") else "")
            + f" lies {c['px']} px under it when scrolled to the end; leave room at the bottom of the page (padding on the body)"
        )
    if data.get("black", 0) >= BLACK_SHARE:
        out.append(
            f"{round(data['black'] * 100)}% of one screen is solid black {at}, usually a shape or icon "
            "drawn without its styles; check that base.css and styles.css are linked"
        )
    for t in data.get("photo_text", []):
        out.append(
            f"text sits on a photo with nothing to shade it: {t['where']} (\"{t['text']}\"); put an overlay "
            f"between the photo and the text (a background colour or gradient at least {round(OVERLAY_ALPHA * 100)}% "
            "opaque), or use .hero--photo, whose shade is built in"
        )
    for icon in data.get("offcentre", []):
        out.append(
            f"icon not centred: {icon['where']} sits {icon['dx']} px across and {icon['dy']} px down from the "
            f"middle of its .icon box {at}; let base.css place it (no padding, place-items or position on .icon svg)"
        )
    for t in data.get("covered", []):
        out.append(
            f"text is covered by {t['by']}: {t['where']} (\"{t['text']}\") is drawn under it {at}; give each column "
            "its own space (base.css .split, a grid with a gap) instead of letting one run under the other"
        )
    for t in data.get("cut", []):
        out.append(
            f"text is cut off by {t['by']}: {t['where']} (\"{t['text']}\") runs {t['px']} px past its edge {at}; "
            "let the text wrap inside its box (no fixed widths or heights, no overflow: hidden on a box that holds text)"
        )
    for t in data.get("tight", []):
        out.append(
            f"no space between {t['where']} and {t['other']} {at}: they touch; keep at least {MIN_GAP} px between "
            "them (base.css spaces .hero and .section content: don't set padding or margins to 0 there)"
        )
    for c in data.get("card_out", []):
        out.append(
            f"{c['where']} sits {c['px']} px outside its card ({c['card']}) {at}; keep badges, icons and text inside "
            "the card: no negative margins, no absolute offsets, no fixed-width rows of cards (use .grid)"
        )
    for c in data.get("card_edge", []):
        out.append(
            f"{c['where']} touches the edge of its card ({c['card']}, {c['px']} px away) {at}; put icons and badges "
            "inside the card's padding (base.css .card), not in its corner"
        )
    for t in data.get("ltr_text", []):
        out.append(
            f"text runs left to right on a right-to-left page: {t['where']} (\"{t['text']}\") {at}; remove "
            "direction: ltr and unicode-bidi from it and its boxes (a phone number stays in order inside <bdi dir=\"ltr\">)"
        )
    for t in data.get("faq_rows", []):
        out.append(
            f"a question row runs left to right on a right-to-left page: {t['where']} (\"{t['text']}\") is drawn to "
            f"the left of its icon {at}; use base.css's .faq (<details><summary>) and no row-reverse or direction: ltr"
        )
    for t in data.get("strips", []):
        out.append(f"a photo is squeezed into a thin strip {at}: section {t['at']} shows it {t['w']}×{t['h']} px; use "
                   '<section class="photo-words"><img><div class="container"><p class="big-words"> or a .photo-band, and no CSS of your own on the photo')
    for t in data.get("hollow", []):
        out.append(f"a section is mostly empty {at}: section {t['at']} is {t['px']} px high with {t['gap']} px of nothing in it; "
                   "give it no height of its own and no absolutely placed boxes")
    for c in data.get("footer", []):
        out.append(
            f"footer columns are misaligned {at}: {c['low']} starts {c['dy']} px lower than {c['high']}; use the "
            "base.css footer (.site-footer .container holding the columns, then .footer-bottom) and don't restyle it"
        )
    return out


def contrast_problems(data: dict) -> list[tuple[str, str]]:
    """(detail, category) for text with too little contrast, faintest first: below BLOCKING_CONTRAST it is
    broken, otherwise quality. No size in the words, so the desktop and phone reports are one."""
    out = []
    for t in sorted(data.get("contrast", []), key=lambda t: t["ratio"]):
        detail = (
            f"text is hard to read: {t['where']} (\"{t['text']}\") is {t['fg']} on {t['bg']}, contrast "
            f"{t['ratio']}:1 where at least {t['need']}:1 is needed; change the text colour or the background"
        )
        out.append((detail, BROKEN if t["ratio"] < BLOCKING_CONTRAST else QUALITY))
    return out


def _draw(files: list[SiteFile], pages: list[str]) -> list[tuple[str, str, dict]]:
    from playwright.sync_api import sync_playwright

    served = {f.path: f for f in files}
    out: list[tuple[str, str, dict]] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(timeout=TIMEOUT_MS, args=BROWSER_ARGS)
        try:
            for size, width, height in VIEWPORTS:
                context = browser.new_context(
                    viewport={"width": width, "height": height},
                    device_scale_factor=1,
                    is_mobile=size == "phone",
                    reduced_motion="reduce",  # entrance animations measured at their end, not half faded
                    java_script_enabled=False,
                    service_workers="block",
                )
                try:
                    context.route("**/*", lambda route: _serve(route, served))
                    context.set_default_timeout(TIMEOUT_MS)
                    for path in pages:
                        page = context.new_page()  # a fresh tab per page: the last page's pictures are let go
                        try:
                            page.goto(_ORIGIN + path, wait_until="load")
                            data = page.evaluate(_MEASURE, _LIMITS)
                            data["images"] = page.evaluate(_IMAGES)
                            # A phone browser widens its own window to fit a page that sticks out, which would
                            # hide the sideways scroll: always compare with the real screen width.
                            data["width"] = width
                            data["black"] = _black_unstyled(page, width, height)
                            _measure_opened(page, data)
                            data.update(_shapes(page))
                        finally:
                            page.close()
                        out.append((path, size, data))
                finally:
                    context.close()
        finally:
            browser.close()
    return out


# Read with motion on: what a moving box does to the things placed in it shows only then.
_SHAPES = """() => {
  const sections = [...document.querySelectorAll('main > section')].filter((s) => !s.classList.contains('hero'));
  const at = (s) => [...s.parentElement.children].filter((c) => c.tagName === 'SECTION').indexOf(s) + 1;
  const seen = (e) => !e.checkVisibility || e.checkVisibility({ visibilityProperty: true });
  const strips = [], hollow = [];
  for (const s of sections) {
    const box = s.getBoundingClientRect(), spans = [];
    if (!seen(s) || box.height < 1) continue;
    for (const i of s.querySelectorAll('img')) {
      const r = i.getBoundingClientRect();
      if (seen(i) && r.width >= 200 && r.height > 1 && r.width / r.height >= 4.5 && !i.closest('[class*="logo"], figure figcaption'))
        strips.push({ at: at(s), w: Math.round(r.width), h: Math.round(r.height) });
    }
    if (box.height < 360) continue;
    for (const e of s.querySelectorAll('img, video, iframe, input, textarea, select, .button, svg, .tile, .card, .product')) {
      const r = e.getBoundingClientRect();
      if (seen(e) && r.width >= 24 && r.height >= 24) spans.push([r.top, r.bottom]);
    }
    const walker = document.createTreeWalker(s, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      if (!n.textContent.trim() || !seen(n.parentElement)) continue;
      const range = document.createRange(); range.selectNodeContents(n);
      for (const r of range.getClientRects()) if (r.width > 1) spans.push([r.top, r.bottom]);
    }
    spans.sort((a, b) => a[0] - b[0]);
    let end = box.top, gap = 0;
    for (const [top, bottom] of spans) { gap = Math.max(gap, Math.min(top, box.bottom) - end); end = Math.max(end, bottom); }
    gap = Math.max(gap, box.bottom - end);
    if (gap >= Math.max(300, .45 * box.height)) hollow.push({ at: at(s), gap: Math.round(gap), px: Math.round(box.height) });
  }
  return { strips, hollow };
}"""


def _shapes(page) -> dict:
    """Measured at 1440 and 390 px."""
    page.set_viewport_size({"width": 1440 if page.viewport_size["width"] > 640 else 390, "height": page.viewport_size["height"]})
    page.emulate_media(reduced_motion="no-preference")
    return page.evaluate(_SHAPES)


def put_in_shape(files: list[SiteFile], measured: list[tuple[str, str, dict]]) -> list[SiteFile]:
    """Code's repair of a photo squeezed into a strip and of a mostly empty section: the ready photo section where the
    section is a photo with a few words, else no forced height and a full-sized photo."""
    bad = {}
    for page, _size, data in measured:
        for found in (*data.get("strips", []), *data.get("hollow", [])):
            bad.setdefault(page, set()).add(found["at"])
    if not bad or not any(f.path == contrast_fix.STYLES for f in files):
        return files
    out, _ = look.ready_photo_sections(files, {p: frozenset(v) for p, v in bad.items()})
    rules = []
    for page, size, data in measured:
        for found in data.get("hollow", []):
            rules.append(f"html body main > section:nth-of-type({found['at']}):not(.photo-words) {{ min-height: 0 !important; height: auto !important; }}")
        for found in data.get("strips", []):
            rules.append(f"html body main > section:nth-of-type({found['at']}):not(.photo-words) img "
                         "{ width: 100%; height: clamp(16rem, 40vw, 36rem) !important; max-height: none !important; object-fit: cover; }")
    block = "/* agentack:shape */\n" + "\n".join(dict.fromkeys(rules)) + "\n/* end agentack:shape */\n"
    return [f.model_copy(update={"content": f.content.rstrip() + "\n" + block}) if f.path == contrast_fix.STYLES else f for f in out]


def _serve(route, served: dict[str, SiteFile]) -> None:
    url = route.request.url
    if _serve_font(route, url):
        return
    if not url.startswith(_ORIGIN):
        route.abort()  # no network: fonts, trackers and anything else stay out
        return
    path = unquote(urlsplit(url).path).lstrip("/")
    f = served.get(path)
    if f is None:
        route.fulfill(status=404, body="")
        return
    body = f.content.encode("utf-8") if f.encoding == "utf8" else base64.b64decode(f.content)
    route.fulfill(status=200, body=body, content_type=CONTENT_TYPES.get(extension(path), "application/octet-stream"))


def font_css(url: str) -> str:
    """The @font-face rules for the bundled families a Google Fonts / Bunny Fonts stylesheet `url` asks for
    (css2 `family=Name:wght@400;700` or css `family=Name:400,700|Other`), limited to the weights asked for
    (all bundled weights when none is given). Families not bundled get nothing."""
    query = parse_qs(urlsplit(url).query)
    rules = []
    for spec in query.get("family", []):
        for part in spec.split("|"):
            name, _, axes = part.partition(":")
            name = name.replace("+", " ").strip()
            files = BUNDLED_FONTS.get(name)
            if not files:
                continue
            wanted: set[int] = set()
            for lo, hi in re.findall(r"(\d{3})(?:\.\.(\d{3}))?", axes):
                wanted.update(w for w in files if int(lo) <= w <= int(hi or lo))
            for weight in sorted(wanted or files):
                rules.append(
                    f"@font-face{{font-family:'{name}';font-style:normal;font-weight:{weight};font-display:swap;"
                    f"src:url({_FONT_FILE_ORIGIN}{files[weight]}) format('woff2');}}")
    return "\n".join(rules)


def _serve_font(route, url: str) -> bool:
    """Answer a font stylesheet or a bundled font file request; False for anything else (it stays blocked)."""
    parts = urlsplit(url)
    if parts.scheme == "https" and parts.hostname in FONT_STYLE_HOSTS:
        route.fulfill(status=200, body=font_css(url), content_type="text/css",
                      headers={"access-control-allow-origin": "*"})
        return True
    if url.startswith(_FONT_FILE_ORIGIN):
        name = unquote(parts.path).lstrip("/")
        if name in {n for files in BUNDLED_FONTS.values() for n in files.values()}:  # only the bundle, never a path
            route.fulfill(status=200, body=(FONT_DIR / name).read_bytes(), content_type="font/woff2",
                          headers={"access-control-allow-origin": "*"})
            return True
        route.abort()
        return True
    return False


# Every <img> drawn with a size: its file's path, its box and how it fills the box (pictures not loaded yet,
# lazy ones below the fold, still have their box).
_IMAGES = """() => [...document.images].map((img) => {
  const r = img.getBoundingClientRect(), cs = getComputedStyle(img);
  if (r.width < 1 || r.height < 1 || cs.visibility === 'hidden') return null;
  let path = '';
  try { path = decodeURIComponent(new URL(img.getAttribute('src') || '', document.baseURI).pathname).replace(/^\\//, ''); } catch (e) { return null; }
  const box = img.closest('[class]');
  return { path, fit: cs.objectFit, w: r.width, h: r.height,
           where: box ? box.tagName.toLowerCase() + '.' + String(box.className).trim().split(/\\s+/).join('.') : 'img' };
}).filter(Boolean)"""


def _heavy_sizes(files: list[SiteFile]) -> dict[str, tuple[int, int]]:
    """Width and height of each picture that is mostly text."""
    from PIL import Image

    heavy = quality.heavy_images(files)
    out = {}
    for f in files:
        if f.path in heavy:
            try:
                with Image.open(io.BytesIO(base64.b64decode(f.content))) as img:
                    out[f.path] = img.size
            except (OSError, ValueError):
                continue
    return out


def cropped(images: list[dict], sizes: dict[str, tuple[int, int]]) -> list[dict]:
    """The pictures with text in them (`sizes`) whose box cuts off more than CROP_SHARE of them."""
    out = []
    for i in images:
        size = sizes.get(i["path"])
        if not size or not all(size):
            continue
        (nw, nh), w, h = size, i["w"], i["h"]
        if i["fit"] == "cover":
            scale = max(w / nw, h / nh)
        elif i["fit"] == "none":
            scale = 1.0
        else:  # fill, contain and scale-down show all of it
            continue
        share = 1 - min(1.0, w / (nw * scale)) * min(1.0, h / (nh * scale))
        if share > CROP_SHARE:
            entry = {"path": i["path"], "where": i["where"], "fit": i["fit"], "share": round(share * 100)}
            if entry not in out:
                out.append(entry)
    return out


_OPENED = " (with its question opened)"

# A closed <details> with something besides its summary in it (an answer to measure once it is opened).
_HAS_CLOSED = """() => [...document.querySelectorAll('details:not([open])')].some(
  (d) => [...d.children].some((c) => c.tagName !== 'SUMMARY' && c.textContent.trim()))"""
_OPEN_ALL = "() => { document.querySelectorAll('details').forEach((d) => { d.open = true; }); }"


def _measure_opened(page, data: dict) -> None:
    """Text inside a closed <details> is not drawn, so the first measurement skips it. Open them all on the
    same loaded page (no new load, picture or screenshot: about one more measurement) and add what is wrong
    with the answers now: text covered by or cut off by something, sticking out sideways, too faint. Problems
    already found in the first measurement are not repeated."""
    if not page.evaluate(_HAS_CLOSED):
        return
    page.evaluate(_OPEN_ALL)
    opened = page.evaluate(_MEASURE, _LIMITS)
    for key in ("covered", "cut", "wide"):
        have = {e["where"] for e in data[key]}
        for e in opened[key]:
            if e["where"] not in have and len(data[key]) < 3:
                data[key].append({**e, "where": e["where"] + _OPENED})
    have = {c["selector"] for c in data["contrast"]}
    data["contrast"].extend(c for c in opened["contrast"] if c["selector"] not in have)


# A dark theme or a near-black section is a choice, and its text is judged by the contrast check. What shows an
# unstyled shape is paint no stylesheet gave a box: an SVG's default black fill. So CSS backgrounds are taken off
# for the screenshots, and put back.
_NO_BACKGROUNDS = ("html, body { background: #fff !important; } "
                   "body *:not(svg *), body *:not(svg *)::before, body *:not(svg *)::after { background-color: transparent !important; } "
                   "body::before, body::after { background: none !important; }")


def _black_unstyled(page, width: int, height: int) -> float:
    # Not page.add_style_tag: it waits for an event that never comes with the page's scripts off.
    page.evaluate("css => { const s = document.createElement('style'); s.id = 'ac-nobg'; s.textContent = css; "
                  "document.head.appendChild(s); }", _NO_BACKGROUNDS)
    try:
        return _black(page, width, height)
    finally:
        page.evaluate("() => document.getElementById('ac-nobg')?.remove()")


def _black(page, width: int, height: int) -> float:
    """black_share of the page, one screen-high screenshot at a time (at most MAX_BANDS screens), so a long
    page never becomes one huge image in the browser or here."""
    total = page.evaluate("() => Math.max(document.documentElement.scrollHeight, document.body ? document.body.scrollHeight : 0)")
    worst = 0.0
    for top in range(0, min(int(total), MAX_BANDS * height), height):
        clip = {"x": 0, "y": top, "width": width, "height": min(height, int(total) - top)}
        worst = max(worst, black_share(page.screenshot(full_page=True, clip=clip, type="png"), height))
    return worst


def black_share(png: bytes, screen_height: int) -> float:
    """The largest share of solid-black pixels in any one screen-high band of the screenshot."""
    from PIL import Image, ImageChops

    with Image.open(io.BytesIO(png)) as img:
        r, g, b = img.convert("RGB").split()
    # Each pixel's brightest channel: a pixel is solid black only if that is still near 0.
    brightest = ImageChops.lighter(ImageChops.lighter(r, g), b)
    width, height = brightest.size
    worst = 0.0
    for top in range(0, height, max(1, screen_height)):
        band = brightest.crop((0, top, width, min(height, top + screen_height)))
        pixels = band.width * band.height
        if pixels:
            worst = max(worst, sum(band.histogram()[:_BLACK_LEVEL + 1]) / pixels)
    return worst


_LIMITS = {"fold": FOLD_VISIBLE, "icon": ICON_MAX_PX, "cover": COVER_SHARE, "fixed": FIXED_SHARE, "header": HEADER_SHARE, "overlay": OVERLAY_ALPHA,
           "offcentre": OFF_CENTRE, "gap": MIN_GAP, "edge": MIN_EDGE, "line": MIN_LINE_CHARS}
_BLACK_LEVEL = 6  # 0-255: darker than this on every channel counts as solid black


# Measured in the page (JavaScript runs here even though the page's own scripts are off).
_MEASURE = """
(limits) => {
  const W = window.innerWidth, H = window.innerHeight, screen = W * H;
  const label = (el) => {
    const owner = el.closest('[class], [id]') || el;
    const tag = owner.tagName.toLowerCase();
    const id = owner.id ? '#' + owner.id : '';
    const cls = typeof owner.className === 'string' && owner.className.trim()
      ? '.' + owner.className.trim().split(/\\s+/).slice(0, 2).join('.') : '';
    return (owner === el ? '' : el.tagName.toLowerCase() + ' in ') + tag + id + cls;
  };
  // Drawn at all: not display: none, hidden or see-through itself, and not inside a box that isn't drawn (a
  // closed <details> hides its answer with content-visibility: hidden, which still leaves the answer a
  // layout rectangle to measure; a tab panel or a hidden parent). checkVisibility reads all of it. A see-through
  // parent alone does not count: a page that fades its sections in with a script shows them in the end.
  const shown = (el) => {
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity || '1') <= 0) return false;
    if (s.display === 'contents') return !el.parentElement || shown(el.parentElement);  // no box of its own
    return typeof el.checkVisibility !== 'function'
      || el.checkVisibility({ visibilityProperty: true });
  };
  const out = { width: W, height: H, scroll_width: document.documentElement.scrollWidth,
                icons: [], covers: [], fixed: [], wide: [], headers: [], bars: [], header_pinned_px: 0 };
  for (const svg of document.querySelectorAll('svg')) {
    if (svg.parentElement && svg.parentElement.closest('svg')) continue;
    if (!shown(svg)) continue;
    let r = svg.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const poster = svg.closest('.hero--type .hero__art') && svg.closest('.hero');  // the food design's drawing: cut off on purpose, so what shows counts
    if (poster) { const h = poster.getBoundingClientRect();
      r = { width: Math.max(0, Math.min(r.right, h.right, W) - Math.max(r.left, h.left, 0)), height: Math.max(0, Math.min(r.bottom, h.bottom) - Math.max(r.top, h.top)) }; }
    const sized = svg.hasAttribute('width') || svg.hasAttribute('height');
    if (!sized && (r.width > limits.icon || r.height > limits.icon)) {
      out.icons.push({ where: label(svg), w: Math.round(r.width), h: Math.round(r.height) });
    } else if (r.width * r.height > limits.cover * screen) {
      out.covers.push({ where: label(svg), share: Math.round(100 * r.width * r.height / screen) });
    }
  }
  for (const el of document.querySelectorAll('body *')) {
    const pos = getComputedStyle(el).position;
    if ((pos !== 'fixed' && pos !== 'sticky') || !shown(el)) continue;
    const r = el.getBoundingClientRect();
    const w = Math.max(0, Math.min(r.right, W) - Math.max(r.left, 0));
    const h = Math.max(0, Math.min(r.bottom, H) - Math.max(r.top, 0));
    if (w * h > limits.fixed * screen) out.fixed.push({ where: label(el), share: Math.round(100 * w * h / screen) });
    // A header that stays on screen: the page's header (or a full-width bar at the top) pinned there.
    const isHeader = el.matches('header, .site-header, [role="banner"]') || (r.top <= 1 && w >= 0.9 * W);
    if (isHeader && !el.parentElement.closest('header, .site-header, [role="banner"]') && r.top < H / 2) {
      out.header_pinned_px += h;
      if (h > limits.header * H) out.headers.push({ where: label(el), share: Math.round(100 * h / H), px: Math.round(h) });
    }
    // A full-width bar fixed to the bottom edge (the quick-contact bar, a cookie strip): its height is judged alone
    // and, with a pinned header, together.
    if (!isHeader && h > 0 && w >= 0.9 * W && r.bottom >= H - 1 && r.top > H / 2 && !el.parentElement.closest('.action-bar')) {
      out.bars.push({ where: label(el), px: Math.round(h), ours: el.classList.contains('action-bar') });
    }
  }
  // The header's height and its buttons, whether pinned or not (for tests and reports).
  const hd = document.querySelector('.site-header, body > header');
  out.header_px = hd ? Math.round(hd.getBoundingClientRect().height) : 0;
  out.header_buttons = hd ? [...hd.querySelectorAll('.button')].filter(shown).map((b) => {
    const r = b.getBoundingClientRect(); return { w: Math.round(r.width), h: Math.round(r.height), top: Math.round(r.top) };
  }).filter((b) => b.w > 0) : [];
  // Menu links cut off: each link in the header's nav must be drawn whole, inside the screen and inside every
  // box around it that clips or scrolls (a nav row that scrolls sideways hides its last links). A closed phone
  // menu is not drawn, so it is not measured.
  out.nav_cut = [];
  for (const a of hd ? hd.querySelectorAll('nav a, .site-nav a') : []) {
    if (!shown(a)) continue;
    const r = a.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) continue;
    let left = Math.max(r.left, 0), right = Math.min(r.right, W);
    for (let p = a.parentElement; p && p !== document.body; p = p.parentElement) {
      if (getComputedStyle(p).overflowX === 'visible') continue;
      const c = p.getBoundingClientRect(); left = Math.max(left, c.left); right = Math.min(right, c.right);
    }
    const seen = Math.max(0, right - left);
    if (seen < r.width - 1) out.nav_cut.push({ text: (a.textContent || '').trim().slice(0, 40), seen: Math.round(seen), w: Math.round(r.width) });
  }
  // The first screen on a phone: the hero's main button ends above the fold, and some of its picture (or, with
  // no picture, the next section's heading) shows above it.
  out.fold = [];
  const hero0 = document.querySelector('.hero');
  out.hero_buttons = hero0 ? [...hero0.querySelectorAll('.button')].filter(shown).map((b) => {
    const r = b.getBoundingClientRect(); return { left: Math.round(r.left), top: Math.round(r.top + window.scrollY), w: Math.round(r.width), h: Math.round(r.height) };
  }).filter((b) => b.w > 0) : [];
  if (W <= 640 && hero0 && shown(hero0)) {
    const y0 = window.scrollY;
    const topOf = (el) => el.getBoundingClientRect().top + y0, bottomOf = (el) => el.getBoundingClientRect().bottom + y0;
    // A bar fixed to the bottom takes the last of the screen: the fold is its top edge.
    const barPx = Math.max(0, ...out.bars.map((b) => b.px));
    const F = H - barPx;
    const btn = [...hero0.querySelectorAll('.button')].find((b) => shown(b) && b.getBoundingClientRect().height > 0);
    if (btn && bottomOf(btn) > F) out.fold.push({ what: 'the main button', where: label(btn), px: Math.round(bottomOf(btn) - F), bar: barPx });
    const pic = [...hero0.querySelectorAll('img, picture, video, .hero__art')].find((m) => {
      const r = m.getBoundingClientRect(); return shown(m) && r.width >= 64 && r.height >= 64; });
    if (pic) {
      if (topOf(pic) > F - limits.fold) out.fold.push({ what: 'the picture', where: label(pic), px: Math.round(topOf(pic) - (F - limits.fold)), bar: barPx });
    } else {
      let n = hero0.nextElementSibling;
      while (n && !n.matches('h1, h2, h3') && !n.querySelector('h1, h2, h3')) n = n.nextElementSibling;
      const h = n && (n.matches('h1, h2, h3') ? n : n.querySelector('h1, h2, h3'));
      if (h && topOf(h) > F - limits.fold) out.fold.push({ what: 'the next heading', where: label(h), px: Math.round(topOf(h) - (F - limits.fold)), bar: barPx });
    }
  }
  // The quick-contact bar is for phones only; and with a bar fixed to the bottom, scrolled to the very end of the page
  // nothing (text, picture, control) may lie under it: the footer and the last lines stay clear.
  out.bar_on_desktop = W > 640 ? [...document.querySelectorAll('.action-bar')].filter(shown).map((b) => ({ where: label(b) })) : [];
  out.bar_covers = [];
  if (out.bars.length) {
    const y0 = window.scrollY;
    window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' });
    const barEls = [...document.querySelectorAll('body *')].filter((e) => {
      const p = getComputedStyle(e).position, r = e.getBoundingClientRect();
      return (p === 'fixed' || p === 'sticky') && shown(e) && r.height > 0 && r.width >= 0.9 * W && r.bottom >= H - 1 && r.top > H / 2
        && !e.matches('header, .site-header, [role="banner"]');
    });
    const barTop = Math.min(H, ...barEls.map((e) => e.getBoundingClientRect().top));
    const inBar = (e) => barEls.some((b) => b === e || b.contains(e));
    const under = (e) => { for (let p = e; p && p !== document.documentElement; p = p.parentElement) {
      const ps = getComputedStyle(p).position; if (ps === 'fixed' || ps === 'sticky') return true; } return false; };
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n && out.bar_covers.length < 3; n = walker.nextNode()) {
      const e = n.parentElement;
      if (!n.textContent.trim() || !e || e.closest('script, style, svg, noscript, template') || !shown(e) || inBar(e) || under(e)) continue;
      const range = document.createRange(); range.selectNodeContents(n);
      const r = range.getBoundingClientRect();
      if (r.width >= 2 && r.height >= 2 && r.top < H && r.bottom > barTop + 1) {
        out.bar_covers.push({ where: label(e), px: Math.round(r.bottom - barTop), text: n.textContent.trim().replace(/\\s+/g, ' ').slice(0, 40) });
      }
    }
    for (const e of document.querySelectorAll('img, video, button, input, select, textarea')) {
      if (out.bar_covers.length >= 3) break;
      const r = e.getBoundingClientRect();
      if (shown(e) && !inBar(e) && !under(e) && r.width >= 2 && r.height >= 2 && r.top < H && r.bottom > barTop + 1) {
        out.bar_covers.push({ where: label(e), px: Math.round(r.bottom - barTop), text: '' });
      }
    }
    window.scrollTo({ top: y0, behavior: 'instant' });
  }
  // Something sticking out past the side of the screen: cut off (base.css clips the page sideways) or,
  // without base.css, making the page scroll sideways. Skipped: anything inside a box that clips or
  // scrolls on purpose (a carousel, the hero), and anything placed wholly off screen (a skip link).
  const clipped = (el) => {
    for (let p = el.parentElement; p && p !== document.body && p !== document.documentElement; p = p.parentElement) {
      if (getComputedStyle(p).overflowX !== 'visible') return true;
    }
    return false;
  };
  const wide = [];
  for (const el of document.querySelectorAll('body *')) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || r.right <= 0 || r.left >= W) continue;
    const over = Math.max(r.right - W, -r.left);
    if (over > 2 && shown(el) && !clipped(el)) wide.push([over, el]);
  }
  // The outermost elements that stick out: a child of one already listed adds nothing.
  wide.sort((a, b) => b[0] - a[0]);
  const kept = [];
  for (const [, el] of wide) {
    if (kept.some((k) => k.contains(el) || el.contains(k))) continue;
    kept.push(el);
    if (kept.length === 3) break;
  }
  out.wide = kept.map((el) => ({ where: label(el), px: Math.round(Math.max(el.getBoundingClientRect().right - W, -el.getBoundingClientRect().left)) }));
  // An icon off the middle of its .icon box (a tile drawn with the glyph in a corner).
  out.offcentre = [];
  for (const box of document.querySelectorAll('.icon')) {
    const svg = box.querySelector(':scope > svg');
    if (!svg || !shown(box)) continue;
    const b = box.getBoundingClientRect(), r = svg.getBoundingClientRect();
    if (!b.width || !b.height || !r.width) continue;
    const dx = (r.left + r.width / 2) - (b.left + b.width / 2), dy = (r.top + r.height / 2) - (b.top + b.height / 2);
    const size = Math.max(b.width, b.height);
    if (Math.abs(dx) > limits.offcentre * size || Math.abs(dy) > limits.offcentre * size) {
      out.offcentre.push({ where: label(svg), dx: Math.round(dx), dy: Math.round(dy) });
      if (out.offcentre.length === 3) break;
    }
  }

  // ---- Layout: text clipped by a box, no space around headings and buttons, cards, footer columns.
  const sy = window.scrollY;
  const box = (el) => { const r = el.getBoundingClientRect();
    return { left: r.left, right: r.right, top: r.top + sy, bottom: r.bottom + sy, width: r.width, height: r.height }; };
  const textRect = (el) => {  // the union of the boxes of an element's own lines of text
    let u = null;
    for (const n of el.childNodes) {
      if (n.nodeType !== 3 || !n.textContent.trim()) continue;
      const range = document.createRange(); range.selectNodeContents(n);
      for (const r of range.getClientRects()) {
        if (r.width < 2 || r.height < 2) continue;
        u = u ? { left: Math.min(u.left, r.left), right: Math.max(u.right, r.right), top: Math.min(u.top, r.top + sy),
                  bottom: Math.max(u.bottom, r.bottom + sy) }
              : { left: r.left, right: r.right, top: r.top + sy, bottom: r.bottom + sy };
      }
    }
    return u;
  };
  const snippet = (el) => el.textContent.trim().replace(/\\s+/g, ' ').slice(0, 40);
  const hiddenText = (el) => {  // a skip link or visually hidden text: never on screen on purpose
    if (el.closest('.skip-link, .sr-only, .visually-hidden, [class*="screen-reader"]')) return true;
    for (let p = el; p && p !== document.body; p = p.parentElement) {
      const s = getComputedStyle(p);
      if ((s.clip && s.clip !== 'auto') || (s.clipPath && s.clipPath !== 'none')) return true;
      if (s.overflow !== 'visible' && (p.clientWidth <= 2 || p.clientHeight <= 2)) return true;
    }
    return false;
  };
  const SKIP = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'OPTION', 'TITLE']);
  const texts = [];  // [element, its text box] for every visible element with text of its own
  for (const el of document.querySelectorAll('body *')) {
    if (SKIP.has(el.tagName) || el.closest('svg') || !shown(el)) continue;
    const u = textRect(el);
    if (!u || u.right <= 0 || u.left >= W || hiddenText(el)) continue;
    texts.push([el, u]);
  }

  // Text cut off by a box that hides what overflows it (overflow: hidden or clip). Only a box that
  // scrolls (auto, scroll) may hold more than it shows: what is past its edge can be scrolled to.
  out.cut = [];
  for (const [el, u] of texts) {
    let hit = null;
    for (let p = el.parentElement; p && p !== document.body && p !== document.documentElement; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (/auto|scroll/.test(s.overflowX + s.overflowY)) break;
      const hx = /hidden|clip/.test(s.overflowX), hy = /hidden|clip/.test(s.overflowY);
      if (!hx && !hy) continue;
      const r = box(p);
      const left = r.left + p.clientLeft, top = r.top + p.clientTop;
      const px = Math.max(hx ? Math.max(left - u.left, u.right - (left + p.clientWidth)) : 0,
                          hy ? Math.max(top - u.top, u.bottom - (top + p.clientHeight)) : 0);
      if (px > 2) { hit = { where: label(el), by: label(p), px: Math.round(px), text: snippet(el) }; break; }
    }
    if (hit && !out.cut.some((c) => c.where === hit.where)) out.cut.push(hit);
    if (out.cut.length === 3) break;
  }

  // No space: a heading, paragraph or button against the header's bottom or against a picture.
  out.tight = [];
  const BLOCKS = 'h1, h2, h3, h4, h5, h6, p, .button, button';
  const header = document.querySelector('.site-header, body > header');
  const blocks = [...document.querySelectorAll(BLOCKS)].filter((el) => shown(el) && !el.closest('svg')
    && !(header && header.contains(el)) && !el.closest('footer') && el.getBoundingClientRect().height > 0
    && !hiddenText(el));
  const tight = (where, other) => {
    if (out.tight.length < 3 && !out.tight.some((t) => t.where === where)) out.tight.push({ where, other });
  };
  // Measured at the top of the page, where a sticky or fixed header sits over the start of the content.
  if (header && shown(header)) {
    const h = box(header);
    for (const el of blocks) {
      const r = box(el);
      if (r.top >= h.top && r.top < h.bottom + limits.gap && r.right > h.left && r.left < h.right) {
        tight(label(el), 'the header');
      }
    }
  }
  const pictures = [...document.querySelectorAll('img, picture, video, canvas, iframe')].filter((m) => {
    if (!shown(m)) return false;
    const r = m.getBoundingClientRect();
    return r.width >= 64 && r.height >= 64 && !(header && header.contains(m));
  });
  for (const m of pictures) {
    const p = box(m);
    for (const el of blocks) {
      if (el.contains(m) || m.contains(el)) continue;
      const r = box(el);
      // The space between them across and down: below 0 where they overlap on that axis.
      const gx = Math.max(p.left - r.right, r.left - p.right), gy = Math.max(p.top - r.bottom, r.top - p.bottom);
      // One above the other or side by side, closer than the least gap (overlaps are the covered check's).
      if ((gx < -1 && gy > -1 && gy < limits.gap) || (gy < -1 && gx > -1 && gx < limits.gap)) tight(label(el), label(m));
    }
  }

  // Cards: nothing placed outside the card, and icons and badges inside its padding, off its edges.
  out.card_out = []; out.card_edge = [];
  const isCard = (el) => typeof el.className === 'string' && el.className.split(/\\s+/).some((c) => /^([\\w-]+-)?card$/.test(c));
  const BADGE = /(^|[-_])(icon|badge|step|num|number|count|index)($|[-_])/;
  const cards = [...document.querySelectorAll('[class*="card"]')].filter((c) => isCard(c) && shown(c)
    && c.getBoundingClientRect().width >= 80 && !(c.parentElement && c.parentElement.closest('[class*="card"]') && isCard(c.parentElement.closest('[class*="card"]'))));
  for (const card of cards) {
    const c = box(card);
    let worst = null;
    for (const el of card.querySelectorAll('*')) {
      if (el.closest('svg') !== null && el.tagName.toLowerCase() !== 'svg') continue;
      if (!shown(el)) continue;
      const r = box(el);
      if (!r.width || !r.height) continue;
      const px = Math.max(c.left - r.left, r.right - c.right, c.top - r.top, r.bottom - c.bottom);
      if (px > 2 && (!worst || px > worst.px)) worst = { where: label(el), card: label(card), px: Math.round(px) };
    }
    if (worst && out.card_out.length < 3) { out.card_out.push(worst); continue; }
    for (const el of card.querySelectorAll('*')) {
      const cls = typeof el.className === 'string' ? el.className : '';
      if (!cls.split(/\\s+/).some((x) => BADGE.test(x)) || !shown(el) || (el.parentElement && el.parentElement.closest('.icon'))) continue;
      if (el.closest('.button, a.button')) continue;  // an icon in a button sits in the button, not the card
      const r = box(el);
      if (!r.width || !r.height) continue;
      const px = Math.min(r.left - c.left, c.right - r.right, r.top - c.top, c.bottom - r.bottom);
      if (px < limits.gap && out.card_edge.length < 3) { out.card_edge.push({ where: label(el), card: label(card), px: Math.round(px) }); break; }
    }
  }

  // Footer columns side by side start at the same height (wide screens only: phones stack them).
  out.footer = [];
  const footer = document.querySelector('.site-footer, body > footer, footer');
  const blockKids = (el) => [...el.children].filter((k) => {
    if (!shown(k)) return false;
    const r = k.getBoundingClientRect(), p = getComputedStyle(k).position;
    return r.width > 0 && r.height >= 24 && p !== 'absolute' && p !== 'fixed';
  });
  const misaligned = (cols) => {
    for (let i = 0; i < cols.length; i++) {
      for (let j = i + 1; j < cols.length; j++) {
        const a = box(cols[i]), b = box(cols[j]);
        const side = a.right <= b.left + 1 || b.right <= a.left + 1;  // next to each other, not stacked
        const level = a.top < b.bottom && b.top < a.bottom;
        if (side && level && Math.abs(a.top - b.top) > limits.gap) {
          const [hi, lo] = a.top < b.top ? [cols[i], cols[j]] : [cols[j], cols[i]];
          return { low: label(lo), high: label(hi), dy: Math.round(Math.abs(a.top - b.top)) };
        }
      }
    }
    return null;
  };
  // Footer columns side by side start at the same height (wide screens only: phones stack them). The
  // columns are the children of the first box in the footer holding more than one, or, where one of
  // those is itself a row of columns (a wrapper the page added), its children.
  if (footer && W >= 1000 && shown(footer)) {
    let row = footer;
    for (let kids = blockKids(row); kids.length === 1; kids = blockKids(row)) row = kids[0];
    const rows = [row, ...blockKids(row).filter((k) => /grid|flex/.test(getComputedStyle(k).display))];
    for (const r of rows) {
      const hit = misaligned(blockKids(r));
      if (hit) { out.footer.push(hit); break; }
    }
  }

  // Text contrast. Any CSS colour (rgb, color(srgb ...), color-mix) is read by painting it on a canvas.
  const canvas = document.createElement('canvas'); canvas.width = canvas.height = 1;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  const colours = new Map();
  const rgba = (css) => {
    if (colours.has(css)) return colours.get(css);
    ctx.clearRect(0, 0, 1, 1); ctx.fillStyle = 'rgba(0,0,0,0)'; ctx.fillStyle = css; ctx.fillRect(0, 0, 1, 1);
    const d = ctx.getImageData(0, 0, 1, 1).data;
    const c = [d[0], d[1], d[2], d[3] / 255];
    colours.set(css, c);
    return c;
  };
  const over = (top, under) => {  // top (with alpha) blended over an opaque colour
    const a = top[3];
    return [0, 1, 2].map((i) => top[i] * a + under[i] * (1 - a)).concat(1);
  };
  const lum = (c) => {
    const ch = c.slice(0, 3).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
    return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
  };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const hex = (c) => '#' + c.slice(0, 3).map((v) => Math.round(v).toString(16).padStart(2, '0')).join('');
  const COLOUR = /rgba?\\([^)]*\\)|color\\([^)]*\\)|#[0-9a-f]{3,8}\\b|\\btransparent\\b/gi;
  // One painted layer of an element (or its ::before/::after): a colour, a shade (gradient) or a photo.
  const layers = (s) => {
    const out = [];
    const img = s.backgroundImage || 'none';
    if (img !== 'none') {
      if (/url\\(/i.test(img)) {
        // Gradients listed before the url() are painted on top of it.
        const first = img.search(/url\\(/i);
        const shades = img.slice(0, first).match(COLOUR) || [];
        const stops = shades.map(rgba);
        if (stops.length && Math.min(...stops.map((c) => c[3])) >= limits.overlay) out.push({ shade: true, stops });
        out.push({ photo: true });
      } else {
        const stops = (img.match(COLOUR) || []).map(rgba);
        if (stops.length) out.push({ gradient: true, stops });
      }
    }
    const bg = rgba(s.backgroundColor);
    if (bg[3] > 0) out.push({ colour: bg });
    return out;
  };
  const pseudo = (el) => ['::after', '::before'].map((p) => getComputedStyle(el, p))
    .filter((s) => s.content !== 'none' && s.content !== 'normal' && (s.position === 'absolute' || s.position === 'fixed')
                   && s.display !== 'none' && parseFloat(s.opacity || '1') > 0);
  const MEDIA = new Set(['IMG', 'VIDEO', 'PICTURE', 'CANVAS']);
  const skipTags = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'OPTION', 'TITLE']);
  out.contrast = []; out.photo_text = []; out.covered = [];
  const coverSeen = new Set();
  const pinnedMemo = new Map();
  const pinned = (e) => {  // fixed or sticky (the header, a WhatsApp button), or inside such a box
    if (!e || e === document.body || e === document.documentElement) return false;
    if (pinnedMemo.has(e)) return pinnedMemo.get(e);
    const p = getComputedStyle(e).position;
    const v = p === 'fixed' || p === 'sticky' || pinned(e.parentElement);
    pinnedMemo.set(e, v);
    return v;
  };
  // A selector for exactly this element that survives sections being added, removed or reordered (and a page
  // script adding elements: the check draws with JavaScript off): its id; else its tag and classes if only it
  // has them; else the page's own hook ([data-ac="n"], added to the HTML by contrast_fix); else the nearest
  // ancestor named by id or classes plus the element's tag and classes. Never a position: an element that
  // can't be named is returned as "@tag:k" (it is the k-th <tag> in the page) for the code to give a hook.
  const only = (sel, el) => { try { const m = document.querySelectorAll(sel); return m.length === 1 && m[0] === el; } catch (e) { return false; } };
  const named = (e) => {
    const tag = e.tagName.toLowerCase();
    if (e.id && only('#' + CSS.escape(e.id), e)) return '#' + CSS.escape(e.id);
    const cls = typeof e.className === 'string' ? e.className.trim().split(/\\s+/).filter((c) => c && !c.startsWith('ac-page--')) : [];
    if (cls.length) { const sel = tag + cls.map((c) => '.' + CSS.escape(c)).join(''); if (only(sel, e)) return sel; }
    return null;
  };
  const hooked = (e) => {
    const v = e.getAttribute('data-ac');
    return v && /^\\d+$/.test(v) && only('[data-ac="' + v + '"]', e) ? '[data-ac="' + v + '"]' : null;
  };
  const path = (el) => {
    const own = named(el) || hooked(el);
    if (own) return own;
    const tag = el.tagName.toLowerCase();
    const cls = typeof el.className === 'string' ? el.className.trim().split(/\\s+/).filter((c) => c && !c.startsWith('ac-page--')) : [];
    const self = tag + cls.map((c) => '.' + CSS.escape(c)).join('');
    for (let e = el.parentElement, depth = 0; e && e !== document.body && depth < 6; e = e.parentElement, depth++) {
      const anchor = named(e);
      if (anchor && only(anchor + ' ' + self, el)) return anchor + ' ' + self;
    }
    return '@' + tag + ':' + Array.prototype.indexOf.call(document.getElementsByTagName(tag), el);
  };
  const seen = new Set();
  const startY = window.scrollY;
  for (const el of document.querySelectorAll('body *')) {
    if (skipTags.has(el.tagName) || el.closest('svg')) continue;
    const node = [...el.childNodes].find((n) => n.nodeType === 3 && n.textContent.trim());
    if (!node) continue;
    const s = getComputedStyle(el);
    if (!shown(el)) continue;
    const range = document.createRange(); range.selectNodeContents(node);
    const rects = [...range.getClientRects()].filter((r) => r.width >= 2 && r.height >= 2);
    if (!rects.length) continue;
    const r0 = rects[0];
    if (r0.right <= 0 || r0.left >= W) continue;  // a skip link placed off screen
    let fg = rgba(s.webkitTextFillColor || s.color);
    if (fg[3] === 0) continue;  // gradient text (background-clip: text): not measured
    // The point in the middle of the text's first line, brought to the middle of the screen.
    const pageY = r0.top + window.scrollY + r0.height / 2;
    // Text in the quick-contact bar stays where it is on screen, wherever the page is scrolled: look there.
    const stuck = !!el.closest('.action-bar');
    if (!stuck) window.scrollTo(0, Math.max(0, pageY - H / 2));
    const x = Math.min(W - 1, Math.max(0, r0.left + Math.min(r0.width, 40) / 2));
    const y = stuck ? r0.top + r0.height / 2 : pageY - window.scrollY;
    // Covered: at points along the text's lines, something else drawn on top of it (a picture, or a box
    // with a solid background), other than the header or a button fixed on screen.
    if (!coverSeen.has(el) && s.pointerEvents !== 'none' && !hiddenText(el)) {
      coverSeen.add(el);
      const top = window.scrollY;
      for (const r of [...range.getClientRects()].filter((q) => q.width >= 2 && q.height >= 2).slice(0, 3)) {
        const py = r.top + r.height / 2;
        if (py < 0 || py >= H) continue;
        let by = null;
        for (const px of [r.left + 3, (r.left + r.right) / 2, r.right - 3]) {
          if (px < 0 || px >= W) continue;
          for (const e of document.elementsFromPoint(px, py)) {
            if (e === el || el.contains(e)) break;
            if (e.contains(el) || pinned(e)) continue;
            if (MEDIA.has(e.tagName) || rgba(getComputedStyle(e).backgroundColor)[3] >= 0.9
                || /url\\(/i.test(getComputedStyle(e).backgroundImage)) { by = e; break; }
          }
          if (by) break;
        }
        if (by) {
          if (out.covered.length < 3) out.covered.push({ where: label(el), by: label(by), text: node.textContent.trim().replace(/\\s+/g, ' ').slice(0, 40) });
          break;
        }
      }
      if (window.scrollY !== top) window.scrollTo(0, top);
    }
    const stack = document.elementsFromPoint(x, y);
    const at = stack.findIndex((e) => e === el || el.contains(e) || e.contains(el));
    if (at < 0 || !(stack[at] === el || el.contains(stack[at]))) continue;  // covered by something else
    // Walk down from the text: shades and colours until the first opaque colour or a photo.
    const below = [];  // top first
    let photo = false, shaded = false;
    // Positioned ::before/::after of the elements under the text (e.g. a hero's shade) lie above the
    // element's own background and children that come before them.
    for (const e of stack.slice(at)) {
      for (const ps of pseudo(e)) {
        for (const l of layers(ps)) {
          if ((l.colour && l.colour[3] >= limits.overlay) || (l.gradient && Math.min(...l.stops.map((c) => c[3])) >= limits.overlay)) shaded = true;
        }
      }
      if (MEDIA.has(e.tagName) && e !== el) { photo = true; break; }
      let done = false;
      for (const l of layers(getComputedStyle(e))) {
        if (l.photo) { photo = true; done = true; break; }
        if (l.shade) { shaded = true; below.push(...l.stops.map((c) => ({ colour: c }))); continue; }
        if (l.gradient) {
          if (Math.min(...l.stops.map((c) => c[3])) >= limits.overlay) shaded = true;
          // A gradient counts as the average of its stops.
          const n = l.stops.length;
          below.push({ colour: [0, 1, 2, 3].map((i) => l.stops.reduce((t, c) => t + c[i], 0) / n) });
          continue;
        }
        below.push(l);
        if (l.colour[3] >= 0.999) { done = true; break; }
      }
      if (done) break;
    }
    // A shade drawn by an ancestor's ::before/::after (base.css's .hero--photo::after) covers the photo too.
    if (photo && !shaded) {
      for (const e of stack.slice(at)) {
        if (!e.contains(el)) continue;
        for (const ps of pseudo(e)) {
          for (const l of layers(ps)) {
            if ((l.colour && l.colour[3] >= limits.overlay) || (l.gradient && Math.min(...l.stops.map((c) => c[3])) >= limits.overlay)) shaded = true;
          }
        }
      }
    }
    const text = node.textContent.trim().replace(/\\s+/g, ' ').slice(0, 40);
    const where = label(el);
    if (photo) {
      if (!shaded) {
        const key = 'photo|' + where;
        if (!seen.has(key)) { seen.add(key); out.photo_text.push({ where, text }); }
      }
      continue;
    }
    let bg = [255, 255, 255, 1];  // the canvas under everything
    for (const l of below.slice().reverse()) bg = over(l.colour, bg);
    if (fg[3] < 1) fg = over(fg, bg);
    const size = parseFloat(s.fontSize), bold = parseInt(s.fontWeight, 10) >= 700;
    const need = size >= 24 || (size >= 18.66 && bold) ? 3 : 4.5;
    const got = ratio(fg, bg);
    if (got < need) {
      const selector = path(el);
      if (seen.has(selector) || out.contrast.length >= 80) continue;
      seen.add(selector);
      // Text in a .button with a solid background of its own: the button may be darkened instead (contrast_fix).
      const btn = el.closest('.button');
      const btnBg = btn ? rgba(getComputedStyle(btn).backgroundColor) : null;
      const button = btn && btnBg[3] > 0.99 ? { selector: path(btn), bg: hex(btnBg) } : null;
      out.contrast.push({ where, text, fg: hex(fg), bg: hex(bg), ratio: Math.floor(got * 100) / 100, need,
                          selector, large: need === 3, button });
    }
  }
  window.scrollTo(0, startY);
  // Right-to-left pages: text in Arabic script drawn left to right (not in a <bdi>), and a question row
  // (a summary or button holding words and an icon) whose words are drawn to the left of the icon.
  out.ltr_text = []; out.faq_rows = [];
  if (getComputedStyle(document.body).direction === 'rtl') {
    const arabic = /[\\u0600-\\u06FF\\u0750-\\u077F\\u08A0-\\u08FF\\uFB50-\\uFDFF\\uFE70-\\uFEFF]/;
    const visible = (el) => { const r = el.getBoundingClientRect(); return shown(el) && r.width > 0 && r.height > 0; };
    for (const el of document.body.querySelectorAll('*')) {
      if (out.ltr_text.length >= 5) break;
      if (el.closest('bdi, script, style, noscript, svg') || !visible(el)) continue;
      const own = [...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join(' ').trim();
      if (!own || !arabic.test(own) || getComputedStyle(el).direction !== 'ltr') continue;
      out.ltr_text.push({ where: label(el), text: own.replace(/\\s+/g, ' ').slice(0, 40) });
    }
    const iconOnly = (el) => !/[\\p{L}\\p{N}]/u.test(el.textContent) &&
      (el.querySelector('svg') || el.textContent.trim().length > 0 && el.textContent.trim().length <= 2);
    for (const row of document.body.querySelectorAll('summary, button')) {
      if (out.faq_rows.length >= 3) break;
      const s = getComputedStyle(row);
      if (!visible(row) || !s.display.includes('flex') || s.direction !== 'rtl') continue;
      const kids = [...row.children].filter(visible);
      const words = kids.findIndex(k => /\\p{L}/u.test(k.textContent) && !iconOnly(k));
      if (words < 0) continue;
      const icon = kids.slice(words + 1).find(iconOnly);
      if (!icon) continue;
      const a = kids[words].getBoundingClientRect(), b = icon.getBoundingClientRect();
      if (a.left + a.width / 2 < b.left + b.width / 2) {
        out.faq_rows.push({ where: label(row), text: kids[words].textContent.trim().replace(/\\s+/g, ' ').slice(0, 40) });
      }
    }
  }
  // A card alone on the last row because of the column count: the rows above hold several, this one holds one
  // card that does not span the grid. The style's own lists (.products, .steps, .rows, .work) are rows of cards
  // too. A last card given the whole row on purpose (shop.css, .steps) is fine, unless it is the one card without
  // a picture under cards that have one: then it reads as a different thing left over ("mixed").
  // In the same rows: text in a card squeezed into lines of a few words (fewer than limits.line characters a line).
  out.orphans = []; out.short_lines = [];
  const pictured = (k) => [...k.querySelectorAll('img, picture, video')].some((m) => {
    const r = m.getBoundingClientRect(); return shown(m) && r.width >= 48 && r.height >= 48; });
  const lineCount = (el) => {
    const range = document.createRange(); range.selectNodeContents(el);
    const tops = [];
    for (const r of range.getClientRects()) {
      if (r.width < 2 || r.height < 2) continue;
      if (!tops.some((t) => Math.abs(t - r.top) < r.height / 2)) tops.push(r.top);
    }
    return tops.length;
  };
  for (const g of document.body.querySelectorAll('*')) {
    if (out.orphans.length >= 3 && out.short_lines.length >= 3) break;
    const s = getComputedStyle(g);
    const rows = /grid/.test(s.display) || (/flex/.test(s.display) && s.flexWrap === 'wrap');
    if (!rows || !shown(g) || g.closest('nav, footer, header')) continue;
    const kids = [...g.children].filter((k) => shown(k) && !['absolute', 'fixed'].includes(getComputedStyle(k).position)
      && k.getBoundingClientRect().height > 0);
    const list = g.matches('.grid, .products, .tiles, .steps, .rows, .work, .menu, .feature-list, .tick-list') || kids.every((k) => k.classList.contains('card'));
    // A list the page lays out in columns of its own (never a row of chips or links, which is a flex row).
    const own = !list && /grid/.test(s.display) && g.matches('ul, ol, dl') && kids.every((k) => k.textContent.trim().length > 12 && !k.querySelector('img'));
    if (kids.length < 2 || !(list || own)) continue;
    const boxes = kids.map((k) => k.getBoundingClientRect());
    const first = Math.min(...boxes.map((b) => b.top));
    const sideBySide = boxes.filter((b) => Math.abs(b.top - first) < 8).length > 1;
    if (sideBySide && out.short_lines.length < 3) {
      found: for (const k of kids) {
        for (const el of k.querySelectorAll('p, li, dd')) {
          if (!shown(el) || el.querySelector('p, li, div, ul, ol')) continue;
          const text = el.textContent.replace(/\\s+/g, ' ').trim();
          if (text.length < 2 * limits.line) continue;
          const lines = lineCount(el);
          if (lines >= 3 && text.length / lines < limits.line) {
            out.short_lines.push({ where: label(g), text: text.slice(0, 40), chars: Math.round(text.length / lines), lines });
            break found;
          }
        }
      }
    }
    if (kids.length < 3 || out.orphans.length >= 3) continue;
    const last = Math.max(...boxes.map((b) => b.top));
    const inLast = boxes.filter((b) => Math.abs(b.top - last) < 8);
    if (inLast.length !== 1 || !sideBySide) continue;
    // A card beside a taller card that reaches down to it (a bento grid) shares that row: not alone.
    if (boxes.some((b) => b !== inLast[0] && b.top < last - 8 && b.bottom >= inLast[0].bottom - 8)) continue;
    const lone = kids[boxes.indexOf(inLast[0])];
    if (inLast[0].width < 0.8 * g.getBoundingClientRect().width) {
      const across = boxes.filter((b) => Math.abs(b.top - first) < 8).length;
      out.orphans.push({ where: label(g), n: kids.length, across, own, selector: own ? path(g) : '' });
    } else if (!pictured(lone) && kids.filter((k) => k !== lone).every(pictured)) {
      out.orphans.push({ where: label(g), n: kids.length, mixed: true });
    }
  }
  // Text against the side of the screen (no container), and a word broken across two lines.
  out.edge = []; out.words = [];
  const aside = (el) => {  // in a box that scrolls or clips on purpose, or one fixed to the screen
    for (let p = el; p && p !== document.body && p !== document.documentElement; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (s.position === 'fixed' || (p !== el && /auto|scroll/.test(s.overflowX))) return true;
    }
    return false;
  };
  for (const el of document.querySelectorAll('body *')) {
    if (out.edge.length >= 3) break;
    if (el.closest('svg, script, style, noscript') || !shown(el) || hiddenText(el) || aside(el)) continue;
    const r = textRect(el);
    if (!r || r.right <= 0 || r.left >= W) continue;
    const gap = Math.min(r.left, W - r.right);
    if (gap < limits.edge) out.edge.push({ where: label(el), px: Math.max(0, Math.round(gap)), text: snippet(el) });
  }
  const probe = document.createElement('span');
  for (const el of document.querySelectorAll('h1, h2, h3, h4, .brand, .button, .lead, .menu__name, .footer-big, .footer-big a')) {
    if (out.words.length >= 6) break;
    if (!shown(el) || hiddenText(el) || el.hasAttribute('data-hyphens')) continue;  // one very long word, broken at a syllable on purpose
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let found = false;
    for (let n = walker.nextNode(); n && !found; n = walker.nextNode()) {
      for (const m of n.textContent.matchAll(/[^\\s\\-\\u2010-\\u2015\\/\\u00ad]+/g)) {
        const word = m[0];
        if (word.length < 4 || word.length > 40 || /[@.:]|[\\u3040-\\u30ff\\u3400-\\u9fff\\u0e00-\\u0e7f]/.test(word)) continue;
        const range = document.createRange(); range.setStart(n, m.index); range.setEnd(n, m.index + word.length);
        const tops = [...range.getClientRects()].filter((r) => r.width > 1).map((r) => r.top);
        const size = parseFloat(getComputedStyle(n.parentElement).fontSize);
        if (!tops.length || Math.max(...tops) - Math.min(...tops) < size * 0.6) continue;
        probe.textContent = word; probe.style.cssText = 'white-space:nowrap;position:absolute;visibility:hidden';
        n.parentElement.appendChild(probe);
        const need = probe.getBoundingClientRect().width;
        probe.remove();
        const cs = getComputedStyle(el);
        const block = cs.display === 'inline' ? el.parentElement : el;
        const bs = getComputedStyle(block);
        const room = block.clientWidth - parseFloat(bs.paddingLeft) - parseFloat(bs.paddingRight);
        out.words.push({ where: label(el), selector: path(el), word, size, fit: Math.floor(size * Math.min(1, room / need) * 0.97) });
        found = true;
        break;
      }
    }
  }
  // The page's own text colours (base.css tokens), for colours fixed in code (agent/contrast_fix.py).
  const root = getComputedStyle(document.documentElement);
  out.colours = {};
  for (const [k, v] of [['ink', '--ink'], ['on_dark', '--on-dark']]) {
    const css = root.getPropertyValue(v).trim();
    if (css && rgba(css)[3] > 0.99) out.colours[k] = hex(rgba(css));
  }
  return out;
}
"""
