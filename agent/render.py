"""The drawn-page check: open the pages of a site we built in a real browser and stop the build if
something is plainly broken on screen. Only for sites that use base.css (the pipeline decides).

Each page is drawn by Chromium (through Playwright) at a desktop and a phone size, and fails on:
- an icon drawn huge: an <svg> with no width or height of its own, larger than ICON_MAX_PX
  (how an icon looks when base.css, which sizes icons, is not loaded);
- a shape covering the screen: any <svg> over COVER_SHARE of the screen's area;
- something sticking out past the side of the screen (cut off, or the page scrolls sideways);
- something fixed on screen (position: fixed) covering more than FIXED_SHARE of it;
- a large solid black area in the screenshot (BLACK_SHARE of one screen), which is how an unstyled
  shape shows.

The browser has JavaScript off and no network: the site's own files are served from memory, every
other request is refused. Problems are Issues of category "broken": they go back to the Builder, and a
site that still has one after the last fix round is not published (agent/pipeline.py).
"""

import base64
import io
import logging
import threading
from urllib.parse import unquote, urlsplit

from agent.checks import extension
from agent.preview import CONTENT_TYPES
from agent.schemas import Issue, SiteFile

log = logging.getLogger(__name__)

BROKEN = "broken"  # the Issue category that blocks publishing
VIEWPORTS = (("desktop", 1280, 800), ("phone", 390, 844))
ICON_MAX_PX = 96
COVER_SHARE = 0.5
FIXED_SHARE = 0.3
BLACK_SHARE = 0.25
MAX_PAGES = 8
TIMEOUT_MS = 20_000
_ORIGIN = "https://site.render.invalid/"
# One browser at a time: the container has a small memory and process limit.
_LOCK = threading.Lock()


class RenderError(Exception):
    """The browser could not draw the site (not installed, crashed or timed out)."""

    code = "render_unavailable"


def check_pages(files: list[SiteFile], pages: list[str] | None = None) -> list[Issue]:
    """Issues for the HTML `pages` (default: all, index.html first) as drawn in a real browser."""
    html = [f.path for f in files if f.encoding == "utf8" and extension(f.path) == "html"]
    chosen = [p for p in (pages if pages is not None else html) if p in html]
    chosen = sorted(chosen, key=lambda p: (p != "index.html", p))[:MAX_PAGES]
    if not chosen:
        return []
    with _LOCK:
        try:
            measured = _draw(files, chosen)
        except Exception as exc:  # Playwright's own errors, a missing browser, a timeout
            log.warning("render.error error=%s", type(exc).__name__)
            raise RenderError(str(exc)) from exc
    issues: list[Issue] = []
    for page, size, data in measured:
        for detail in problems(data, size):
            issue = Issue(category=BROKEN, path=page, detail=detail)
            if issue not in issues:
                issues.append(issue)
    return issues


def problems(data: dict, size: str) -> list[str]:
    """What is broken in one drawn page, from the browser's measurements and the screenshot."""
    at = f"at {size} size ({data['width']} px wide)"
    out: list[str] = []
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
    if data.get("black", 0) >= BLACK_SHARE:
        out.append(
            f"{round(data['black'] * 100)}% of one screen is solid black {at}, usually a shape or icon "
            "drawn without its styles; check that base.css and styles.css are linked"
        )
    return out


def _draw(files: list[SiteFile], pages: list[str]) -> list[tuple[str, str, dict]]:
    from playwright.sync_api import sync_playwright

    served = {f.path: f for f in files}
    out: list[tuple[str, str, dict]] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(timeout=TIMEOUT_MS, args=["--disable-dev-shm-usage", "--disable-gpu"])
        try:
            for size, width, height in VIEWPORTS:
                context = browser.new_context(
                    viewport={"width": width, "height": height},
                    device_scale_factor=1,
                    is_mobile=size == "phone",
                    java_script_enabled=False,
                    service_workers="block",
                )
                try:
                    context.route("**/*", lambda route: _serve(route, served))
                    page = context.new_page()
                    page.set_default_timeout(TIMEOUT_MS)
                    for path in pages:
                        page.goto(_ORIGIN + path, wait_until="load")
                        data = page.evaluate(_MEASURE, {"icon": ICON_MAX_PX, "cover": COVER_SHARE, "fixed": FIXED_SHARE})
                        # A phone browser widens its own window to fit a page that sticks out, which would
                        # hide the sideways scroll: always compare with the real screen width.
                        data["width"] = width
                        data["black"] = black_share(page.screenshot(full_page=True, type="png"), height)
                        out.append((path, size, data))
                finally:
                    context.close()
        finally:
            browser.close()
    return out


def _serve(route, served: dict[str, SiteFile]) -> None:
    url = route.request.url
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
  const shown = (el) => {
    const s = getComputedStyle(el);
    return s.display !== 'none' && s.visibility !== 'hidden' && parseFloat(s.opacity || '1') > 0;
  };
  const out = { width: W, height: H, scroll_width: document.documentElement.scrollWidth,
                icons: [], covers: [], fixed: [], wide: [] };
  for (const svg of document.querySelectorAll('svg')) {
    if (svg.parentElement && svg.parentElement.closest('svg')) continue;
    if (!shown(svg)) continue;
    const r = svg.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const sized = svg.hasAttribute('width') || svg.hasAttribute('height');
    if (!sized && (r.width > limits.icon || r.height > limits.icon)) {
      out.icons.push({ where: label(svg), w: Math.round(r.width), h: Math.round(r.height) });
    } else if (r.width * r.height > limits.cover * screen) {
      out.covers.push({ where: label(svg), share: Math.round(100 * r.width * r.height / screen) });
    }
  }
  for (const el of document.querySelectorAll('body *')) {
    if (getComputedStyle(el).position !== 'fixed' || !shown(el)) continue;
    const r = el.getBoundingClientRect();
    const w = Math.max(0, Math.min(r.right, W) - Math.max(r.left, 0));
    const h = Math.max(0, Math.min(r.bottom, H) - Math.max(r.top, 0));
    if (w * h > limits.fixed * screen) out.fixed.push({ where: label(el), share: Math.round(100 * w * h / screen) });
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
  return out;
}
"""
