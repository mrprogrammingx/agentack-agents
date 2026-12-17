"""The phone menu button, HTML and CSS only (guest sites have no JavaScript): agent/autofix.menu_toggle writes a checkbox
and its <label> before nav.site-nav on every page, and base.css shows the label on phones only (name, the one Order
button, then the menu button on one row) and opens the nav below the header, one link per row, when it is checked.
Tests named test_real_* use Chromium (skipped where it can't take a screenshot): run them in the server image."""

import re

import pytest

from agent import autofix, render
from agent.design import styles
from agent.pipeline import base_css
from agent.schemas import SiteFile

TG = "https://t.me/example"
CHAT = '<span class="icon" data-icon="chat"></span>'

# ---- the pages: a 5-page shop and a right-to-left Persian site ---------------------------------------------------

SHOP_PAGES = [("index.html", "Home"), ("products.html", "Products"), ("how-to-order.html", "How to order"),
              ("about.html", "About us"), ("contact.html", "Contact")]
FA_PAGES = [("index.html", "خانه"), ("services.html", "خدمات"), ("prices.html", "تعرفه‌ها"),
            ("team.html", "تیم ما"), ("contact.html", "تماس")]


def page(pages, here: str, *, lang: str = "en", name: str = "Lumen & Clay", order: str = "Order",
         header_extra: str = "") -> str:
    items = "".join(f'<li><a href="{p}"{" aria-current=\"page\"" if p == here else ""}>{t}</a></li>' for p, t in pages)
    title = dict(pages)[here]
    sections = "".join(f'<section class="section"><div class="container"><h2>{title} {i}</h2><p>{"Text. " * 30}</p>'
                       "</div></section>" for i in range(3))
    return (
        f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" '
        f'content="width=device-width, initial-scale=1"><title>{title}</title><link rel="stylesheet" href="base.css">'
        '<link rel="stylesheet" href="styles.css"></head><body>'
        f'<header class="site-header"><div class="container"><a class="brand" href="index.html">{name.replace("&", "&amp;")}</a>'
        f'{header_extra}<nav class="site-nav" aria-label="Main"><ul>{items}</ul></nav>'
        f'<a class="button" href="{TG}">{CHAT}{order}</a></div></header><main>'
        f'<section class="hero"><div class="container"><h1>{title}</h1><p class="lead">Hello.</p>'
        f'<div class="actions"><a class="button" href="{TG}">{order}</a></div></div></section>{sections}</main>'
        '<footer class="site-footer"><div class="container"><p class="footer-bottom">© 2026</p></div></footer></body></html>')


def build(pages, *, style: str = "shop", lang: str = "en", name: str = "Lumen & Clay", order: str = "Order",
          header_extra: str = "", toggle: bool = True) -> list[SiteFile]:
    files = [SiteFile(path=p, content=page(pages, p, lang=lang, name=name, order=order, header_extra=header_extra))
             for p, _ in pages]
    files += [SiteFile(path="styles.css", content=""), base_css(style)]
    files = autofix.autofix(files, site_name=name, logos=set(), uploaded=set(), language=lang)[0]
    return files if toggle else [without_menu_button(f) for f in files]


_OUR_BUTTON = re.compile(r'<input type="checkbox" id="nav-toggle"[^>]*><label for="nav-toggle".*?</label>', re.S)


def without_menu_button(f: SiteFile) -> SiteFile:
    """The page as it was before the menu button: our checkbox and label taken out (a page made before it)."""
    if not f.path.endswith(".html"):
        return f
    return f.model_copy(update={"content": _OUR_BUTTON.sub("", f.content).replace('<nav id="site-nav" ', "<nav ")})


def shop_site(style: str = "shop", **kw) -> list[SiteFile]:
    return build(SHOP_PAGES, style=style, **kw)


def persian_site(**kw) -> list[SiteFile]:
    return build(FA_PAGES, style="clinic", lang="fa", name="کلینیک دندان‌پزشکی لبخند", order="سفارش", **kw)


def html_of(files, path: str = "index.html") -> str:
    return next(f.content for f in files if f.path == path)


# ---- the markup (no browser) ------------------------------------------------------------------------------------

def test_every_page_gets_the_toggle_once_before_the_nav():
    files = shop_site()
    for path, _ in SHOP_PAGES:
        html = html_of(files, path)
        assert html.count('<input type="checkbox" id="nav-toggle" class="nav-toggle"') == 1, path
        assert html.count('<label for="nav-toggle" class="nav-toggle__button">') == 1, path
        assert html.count("<svg class=\"nav-toggle__icon\"") == 1
        assert re.search(r'</label><nav id="site-nav" class="site-nav"', html), path
        assert html.index('id="nav-toggle"') < html.index('id="site-nav"')


def test_the_word_is_in_the_sites_language():
    assert '<span class="visually-hidden">Menu</span>' in html_of(shop_site())
    fa = html_of(persian_site())
    assert '<span class="visually-hidden">منو</span>' in fa and 'dir="rtl"' in fa
    es = autofix.menu_toggle(page(SHOP_PAGES, "index.html", lang="es"), "es")
    assert '<span class="visually-hidden">Menú</span>' in es
    # A language we have no word for falls back to English.
    assert '<span class="visually-hidden">Menu</span>' in autofix.menu_toggle(page(SHOP_PAGES, "index.html"), "ja")


def test_adding_it_twice_changes_nothing():
    files = shop_site()
    again, notes = autofix.autofix(files, site_name="Lumen & Clay", logos=set(), uploaded=set(), language="en")
    assert [f.content for f in again] == [f.content for f in files]
    assert "added the menu button" not in notes
    html = html_of(files)
    assert autofix.menu_toggle(html, "en") == html


BUILDER_TOGGLES = {
    "checkbox hack": ('<input type="checkbox" id="menu" class="menu-check" hidden>'
                      '<label for="menu" class="menu-icon" aria-label="Open menu">&#9776;</label>'),
    "menu-toggle button": '<button class="menu-toggle" aria-expanded="false" aria-controls="nav"><span></span></button>',
    "hamburger": '<div class="hamburger"><span></span><span></span><span></span></div>',
    "icon-only button": '<button type="button"><svg viewBox="0 0 24 24"><path d="M3 6h18"/></svg></button>',
    "our own, old": ('<input type="checkbox" id="nav-toggle" class="nav-toggle"><label for="nav-toggle" '
                     'class="nav-toggle__button">☰</label>'),
}


@pytest.mark.parametrize("kind", BUILDER_TOGGLES)
def test_a_builder_drawn_toggle_is_replaced(kind):
    files = shop_site(header_extra=BUILDER_TOGGLES[kind])
    html = html_of(files)
    header = html[html.index("<header"):html.index("</header>")]
    assert header.count("<input") == 1 and header.count("<label") == 1
    assert "<button" not in header and "hamburger" not in header and "menu-icon" not in header and "☰" not in header
    assert 'class="brand"' in header and f'<a class="button" href="{TG}"' in header  # the name and Order stay
    assert header.count("<li>") == len(SHOP_PAGES)


def test_a_toggle_inside_the_nav_is_removed_but_link_icons_and_buttons_stay():
    html = page(SHOP_PAGES, "index.html").replace(
        '<nav class="site-nav" aria-label="Main"><ul>',
        '<nav class="site-nav" aria-label="Main"><button class="nav-toggle">Menu</button><ul>'
        '<li><a href="#x"><span class="nav-icon" data-icon="chat"></span>Chat</a></li>'
        '<li><a class="button" href="#book">Book now</a></li>')
    out = autofix.menu_toggle(html, "en")
    assert "<button" not in out and '<span class="nav-icon"' in out and '<a class="button" href="#book">' in out


def test_the_nav_gets_its_id_and_keeps_its_other_attributes():
    html = page(SHOP_PAGES, "index.html").replace('<nav class="site-nav" aria-label="Main">',
                                                    '<nav id="main-menu" class="site-nav" aria-label="Main">')
    out = autofix.menu_toggle(html, "en")
    assert '<nav id="site-nav" class="site-nav" aria-label="Main">' in out and "main-menu" not in out


def test_a_page_without_a_header_nav_is_left_alone():
    html = "<html><body><header class=\"site-header\"><a class=\"brand\">X</a></header><main></main></body></html>"
    assert autofix.menu_toggle(html, "en") == html
    assert autofix.menu_toggle("<p>x</p>", "en") == "<p>x</p>"


def test_a_site_without_base_css_gets_no_toggle():
    files = [SiteFile(path=p, content=page(SHOP_PAGES, p)) for p, _ in SHOP_PAGES]
    out, _ = autofix.autofix(files, site_name="X", logos=set(), uploaded=set())
    assert "nav-toggle" not in html_of(out)


# ---- the CSS (no browser) -----------------------------------------------------------------------------------------

def test_base_css_draws_the_button_and_drops_the_old_rules():
    css = styles.css("")
    phone = css[css.index("@media (max-width: 640px) {\n  .site-header { position: relative"):]
    phone = phone[:phone.index("\n}\n")]
    assert ".nav-toggle, .nav-toggle__button { display: none; }" in css  # desktop
    assert ".nav-toggle:not(:checked) ~ .site-nav { display: none !important; }" in phone
    assert ".nav-toggle:focus-visible + .nav-toggle__button { outline:" in phone
    assert "width: 44px; height: 44px" in phone and "color: var(--ink)" in phone
    assert "min-height: 48px" in phone and "border-top: 1px solid var(--line)" in phone
    toggle_rule = phone[phone.index(".site-header .nav-toggle {"):][:400]
    assert "display: none" not in toggle_rule  # stays focusable
    assert ".menu-toggle" not in css and 'input[type="checkbox"] { display: none' not in css
    assert "flex-wrap: wrap !important; width: auto" not in phone  # the two-row nav is gone
    assert ".site-header .button ~ .button" in phone  # a second header button stays hidden
    assert not re.search(r"\b(?:left|right)\s*:", phone)  # logical sides only, so right-to-left mirrors


def test_the_builder_is_told_to_write_only_the_plain_nav():
    from pathlib import Path

    prompt = (Path(autofix.__file__).parent / "agents" / "prompts" / "builder.md").read_text(encoding="utf-8")
    assert "scrolls sideways" not in prompt and "No menu button" not in prompt and "(no menu button)" not in prompt
    assert "the code adds the menu button" in prompt


# ---- the real browser -----------------------------------------------------------------------------------------------

MEASURE = """() => {
  const box = (el) => { const r = el.getBoundingClientRect(); return { l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width, h: r.height }; };
  const hd = document.querySelector('.site-header'), lb = document.querySelector('.nav-toggle__button');
  const shown = (el) => getComputedStyle(el).display !== 'none' && el.getBoundingClientRect().width > 0;
  const lines = [...document.querySelectorAll('.nav-toggle__line')].map((l) => getComputedStyle(l).opacity);
  return {
    header: box(hd), brand: box(document.querySelector('.site-header .brand')),
    order: box(document.querySelector('.site-header > .container > .button')),
    label: lb ? { ...box(lb), shown: shown(lb), color: getComputedStyle(lb).color } : null,
    ink: getComputedStyle(document.documentElement).getPropertyValue('--ink').trim(),
    links: [...document.querySelectorAll('.site-nav a')].map((a) => ({ ...box(a), shown: shown(a) && box(a).h > 0,
      text: a.textContent.trim(), current: a.getAttribute('aria-current') === 'page',
      start: getComputedStyle(a)[document.dir === 'rtl' ? 'borderRightColor' : 'borderLeftColor'],
      border: getComputedStyle(a.parentElement).borderTopWidth })),
    nav: box(document.querySelector('.site-nav')),
    scroll: document.documentElement.scrollWidth, lines,
    dir: getComputedStyle(document.documentElement).direction,
  };
}"""


def browse(files, width: int, height: int, steps=()):
    """What MEASURE finds, after each step (a function given the page): one result per step, the first before any."""
    from playwright.sync_api import sync_playwright

    served = {x.path: x for x in files}
    out = []
    with sync_playwright() as p:
        browser = p.chromium.launch(args=render.BROWSER_ARGS)
        try:
            tab = browser.new_page(viewport={"width": width, "height": height}, reduced_motion="reduce")
            tab.route("**/*", lambda route: render._serve(route, served))
            tab.goto(render._ORIGIN + "index.html")
            out.append(tab.evaluate(MEASURE))
            for step in steps:
                step(tab)
                out.append(tab.evaluate(MEASURE))
        finally:
            browser.close()
    return out


def click_menu(tab):
    tab.click(".nav-toggle__button")
    tab.wait_for_timeout(250)


SITES = {"five-page shop": shop_site, "persian rtl": persian_site}


def check_phone(closed: dict, opened: dict, rtl: bool) -> None:
    # Closed: one row about 64 px high: the name, the Order button, the menu button.
    assert 56 <= closed["header"]["h"] <= 72, closed["header"]
    row = [closed["brand"], closed["order"], closed["label"]]
    mid = [(b["t"] + b["b"]) / 2 for b in row]
    assert max(mid) - min(mid) <= 8, row
    assert closed["label"]["shown"] and round(closed["label"]["w"]) == 44 and round(closed["label"]["h"]) == 44
    if rtl:  # mirrored: name on the right, the menu button on the left
        assert closed["label"]["r"] <= closed["order"]["l"] and closed["order"]["r"] <= closed["brand"]["l"] + 1
    else:
        assert closed["brand"]["r"] <= closed["order"]["l"] + 1 and closed["order"]["r"] <= closed["label"]["l"]
    assert not any(a["shown"] for a in closed["links"]), closed["links"]
    assert closed["scroll"] <= 390
    assert closed["lines"] == ["1", "1", "1"]
    # Open: every link shown, one per row, below the header, at full width, at least 48 px high, separated.
    links = opened["links"]
    assert len(links) == 5 and all(a["shown"] for a in links), links
    assert opened["nav"]["t"] >= closed["header"]["b"] - 1 and opened["nav"]["l"] <= 0.5 and opened["nav"]["r"] >= 389.5
    tops = [a["t"] for a in links]
    assert tops == sorted(tops) and all(b["t"] >= a["b"] - 0.5 for a, b in zip(links, links[1:])), links
    assert all(a["h"] >= 48 and a["w"] >= 388 and a["l"] >= -0.5 and a["r"] <= 390.5 for a in links), links
    assert [a["border"] for a in links[1:]] == ["1px"] * 4
    current = [a for a in links if a["current"]]
    assert len(current) == 1 and current[0]["start"] != "rgba(0, 0, 0, 0)"  # marked by a bar at its start
    assert all(a["start"] == "rgba(0, 0, 0, 0)" for a in links if not a["current"])
    assert opened["lines"][1] == "0"  # the X: the middle line goes, the other two cross
    assert opened["scroll"] <= 390
    assert opened["dir"] == ("rtl" if rtl else "ltr")


@pytest.mark.parametrize("name", SITES)
def test_real_phone_menu_opens_from_its_button(real_browser, name):
    closed, opened, again = browse(SITES[name](), 390, 844, [click_menu, click_menu])
    check_phone(closed, opened, rtl=name == "persian rtl")
    assert not any(a["shown"] for a in again["links"])  # a second tap closes it


@pytest.mark.parametrize("name", SITES)
def test_real_desktop_hides_the_button_and_keeps_the_nav(real_browser, name):
    [new] = browse(SITES[name](), 1280, 800)
    [old] = browse(SITES[name](toggle=False), 1280, 800)
    assert not new["label"]["shown"]
    assert all(a["shown"] for a in new["links"])
    assert [(a["text"], round(a["l"]), round(a["t"]), round(a["w"])) for a in new["links"]] == \
           [(a["text"], round(a["l"]), round(a["t"]), round(a["w"])) for a in old["links"]]
    assert round(new["header"]["h"]) == round(old["header"]["h"])


def test_real_the_keyboard_reaches_and_opens_the_menu(real_browser):
    def tab_to_toggle(tab):
        for _ in range(12):
            tab.keyboard.press("Tab")
            if tab.evaluate("document.activeElement.id") == "nav-toggle":
                break
        assert tab.evaluate("document.activeElement.id") == "nav-toggle"
        ring = tab.evaluate("getComputedStyle(document.querySelector('.nav-toggle__button')).outlineStyle")
        assert ring == "solid"

    def space(tab):
        tab.keyboard.press("Space")
        tab.wait_for_timeout(250)

    _, focused, opened = browse(shop_site(), 390, 844, [tab_to_toggle, space])
    assert not any(a["shown"] for a in focused["links"])
    assert all(a["shown"] for a in opened["links"])


@pytest.mark.parametrize("style", styles.STYLES)
def test_real_every_style_has_a_one_row_header_and_a_working_menu(real_browser, style):
    closed, opened = browse(shop_site(style), 390, 844, [click_menu])
    check_phone(closed, opened, rtl=False)


def test_real_the_drawn_check_finds_nothing_wrong_with_the_header(real_browser):
    for files in (shop_site(), persian_site()):
        found = [i.detail for i in render.check_pages(files) if "header" in i.detail or "menu link" in i.detail]
        assert found == [], found


def test_real_a_page_made_before_the_button_keeps_its_nav_shown(real_browser):
    [closed] = browse(shop_site(toggle=False), 390, 844)
    assert all(a["shown"] for a in closed["links"]) and closed["scroll"] <= 390
