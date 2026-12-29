"""Links and buttons stay readable when pointed at, tabbed to and pressed. The drawn check sees a page at rest; here
each state is switched on in the browser and measured, and a state that hides its words is taken back in code (it
looks as at rest). Sites with base.css only. Free: no model."""

from agent import render
from agent.schemas import SiteFile

START, END = "/* agentack:states */", "/* end agentack:states */"
STATES = {"hover": ["hover"], "focus": ["focus", "focus-visible"], "pressed": ["hover", "active"]}
_PICK = """() => {
  const seen = new Map();
  for (const el of document.querySelectorAll('a, button, summary, label.nav-toggle__button')) {
    if (el.closest('.skip-link, .action-bar') || el.matches('.skip-link') || !el.getClientRects().length || !el.textContent.trim()) continue;
    const region = el.closest('.site-header') ? '.site-header' : el.closest('.site-footer') ? '.site-footer'
      : el.closest('.section--dark') ? '.section--dark' : el.closest('.section--tint') ? '.section--tint' : el.closest('.hero') ? '.hero' : 'main';
    const name = el.tagName.toLowerCase() + [...el.classList].map((c) => '.' + CSS.escape(c)).join('')
      + (el.getAttribute('aria-current') ? '[aria-current]' : '');
    const sel = region + ' ' + name;
    if (!seen.has(sel)) { el.setAttribute('data-ac-state', seen.size); seen.set(sel, seen.size); }
  }
  return [...seen.keys()];
}"""
_LOOK = """(i) => {
  const el = document.querySelector(`[data-ac-state="${i}"]`);
  const c = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
  const rgba = (v) => { c.clearRect(0, 0, 1, 1); c.fillStyle = v; c.fillRect(0, 0, 1, 1); const d = c.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const layers = [];
  for (let p = el; p; p = p.parentElement) {
    const s = getComputedStyle(p);
    if (s.backgroundImage.includes('url(') || p.matches('.hero--photo')) return null;  // on a photo: the shade's job
    const bg = rgba(s.backgroundColor);
    if (bg[3] > 0) layers.push(bg);
    if (bg[3] >= .999) break;
  }
  let under = [255, 255, 255];
  for (const [r, g, b, a] of layers.reverse()) under = under.map((u, k) => [r, g, b][k] * a + u * (1 - a));
  const s = getComputedStyle(el), f = rgba(s.color);
  const fg = under.map((u, k) => f[k] * f[3] + u * (1 - f[3]));
  const lum = (x) => x.map((v) => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }).reduce((t, v, k) => t + v * [.2126, .7152, .0722][k], 0);
  const [hi, lo] = [lum(fg), lum(under)].sort((a, b) => b - a);
  const big = parseFloat(s.fontSize) >= 24 || (parseFloat(s.fontSize) >= 18.66 && parseInt(s.fontWeight) >= 700);
  return { ratio: (hi + .05) / (lo + .05), need: big ? 3 : 4.5, color: s.color, background: s.backgroundColor, border: s.borderTopColor, image: s.backgroundImage };
}"""


def measure(page) -> list[dict]:
    """Each kind of link and button of the drawn page whose words can't be read in some state."""
    names = page.evaluate(_PICK)[:40]
    if not names:
        return []
    cdp = page.context.new_cdp_session(page)
    cdp.send("DOM.enable")
    cdp.send("CSS.enable")
    root = cdp.send("DOM.getDocument", {"depth": -1})["root"]["nodeId"]
    out = []
    for i, selector in enumerate(names):
        node = cdp.send("DOM.querySelector", {"nodeId": root, "selector": f'[data-ac-state="{i}"]'})["nodeId"]
        rest = page.evaluate(_LOOK, i)
        for state, pseudo in STATES.items():
            cdp.send("CSS.forcePseudoState", {"nodeId": node, "forcedPseudoClasses": pseudo})
            now = page.evaluate(_LOOK, i)
            cdp.send("CSS.forcePseudoState", {"nodeId": node, "forcedPseudoClasses": []})
            # Only a state that makes it worse: words faint at rest are the drawn check's own.
            if rest and now and now["ratio"] < now["need"] - .05 and now["ratio"] < rest["ratio"] - .05:
                out.append({"selector": selector, "state": state, "ratio": round(now["ratio"], 2), "rest": rest})
    cdp.detach()
    return out


def failures(files: list[SiteFile], pages: list[str]) -> list[tuple[str, str, str, float]]:
    return [(p, f["selector"], f["state"], f["ratio"]) for p, found in _draw(files, pages) for f in found]


def _draw(files: list[SiteFile], pages: list[str]) -> list[tuple[str, list[dict]]]:
    from playwright.sync_api import sync_playwright

    served = {f.path: f for f in files}
    out = []
    with sync_playwright() as p:
        browser = p.chromium.launch(timeout=render.TIMEOUT_MS, args=render.BROWSER_ARGS)
        try:
            context = browser.new_context(viewport={"width": 1280, "height": 800}, reduced_motion="reduce", java_script_enabled=False, service_workers="block")
            context.route("**/*", lambda route: render._serve(route, served))
            context.set_default_timeout(render.TIMEOUT_MS)
            for path in pages:
                page = context.new_page()
                page.goto(render._ORIGIN + path, wait_until="load")
                out.append((path, measure(page)))
                page.close()
        finally:
            browser.close()
    return out


def rules(found: list[dict]) -> str:
    pseudo = {"hover": ":hover", "focus": ":focus-visible", "pressed": ":active"}
    out = {}
    for f in found:
        r = f["rest"]
        out[f"html body {f['selector']}{pseudo[f['state']]}"] = (f"color: {r['color']} !important; background-color: {r['background']} !important; "
                                                               f"background-image: {r['image']} !important; border-color: {r['border']} !important; filter: none !important")
    return "\n".join(f"{s} {{ {v}; }}" for s, v in out.items())


def apply(files: list[SiteFile], found: list[dict]) -> list[SiteFile]:
    """`files` with the states in `found` taken back, in a block at the end of styles.css."""
    block = rules(found)
    if not block:
        return files
    return [f.model_copy(update={"content": f"{f.content.rstrip()}\n{START}\n{block}\n{END}\n"}) if f.path == "styles.css" else f for f in files]


def fix(files: list[SiteFile], pages: list[str]) -> list[SiteFile]:
    return apply(files, [x for _, found in _draw(files, pages) for x in found])
