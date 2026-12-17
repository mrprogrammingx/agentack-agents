"""The header on phones: the name, at most one compact button and the menu button on one row (the nav opens from
the menu button: tests/test_menu_button.py), at most about 120 px high and not sticky. A sticky or fixed header taller than 15% of the screen is
broken (agent/render.py), and a button whose white text fails on its background gets a darker background
rather than dark text (agent/contrast_fix.py). Tests named test_real_* use the real_browser fixture
(skipped where Chromium can't take a screenshot): run them in the server image."""

import pathlib

from agent import contrast_fix, render
from agent.quality import BROKEN
from agent.schemas import SiteFile
from tests.test_drawn_page import measured, real_site
from tests.test_layout_checks import rtl
from tests.test_menu_button import without_menu_button

BEFORE = (pathlib.Path(__file__).parent / "fixtures" / "base_before_phone_header.css").read_text(encoding="utf-8")
WHATSAPP_SVG = ('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20l1.5-4A8 8 0 1 1 8 18.5z"/></svg>')

# Today's header: a Persian clinic's name, five nav links and a WhatsApp button, all in the header.
HEADER = (
    '<header class="site-header"><div class="container">'
    '<a class="brand" href="index.html">کلینیک دندان‌پزشکی لبخند سپید</a>'
    '<nav class="site-nav"><ul><li><a href="#services">خدمات</a></li><li><a href="#team">تیم ما</a></li>'
    '<li><a href="#prices">تعرفه‌ها</a></li><li><a href="#faq">سوالات</a></li><li><a href="#contact">تماس</a></li></ul></nav>'
    f'<a class="button" href="#whatsapp">{WHATSAPP_SVG}<span>واتس‌اپ</span></a>'
    '</div></header>'
)
MAIN = '<main><section class="hero"><div class="container"><h1>لبخند شما</h1><p>متن</p></div></section>' + (
    '<section class="section"><div class="container"><p>متن</p></div></section>' * 4) + '</main>'


def site(header: str = HEADER, base: str | None = None, toggle: bool = True) -> list[SiteFile]:
    files = rtl(real_site(header + MAIN))
    if not toggle:  # as before the menu button (tests/test_menu_button.py)
        files = [without_menu_button(x) for x in files]
    if base is not None:
        files = [SiteFile(path=x.path, content=base, encoding="utf8") if x.path == "base.css" else x for x in files]
    return files


def drawn(files) -> dict[str, dict]:
    return {size: d for _, size, d in render._draw(files, ["index.html"])}


def header_problems(files) -> list[str]:
    return [i.detail for i in render.check_pages(files) if i.category == BROKEN and "header" in i.detail]


# ---- the check (no browser) -----------------------------------------------------------------------

def test_a_tall_pinned_header_is_broken_and_named_with_its_share():
    found = render.problems(measured(width=390, height=844, scroll_width=390, headers=[{"where": "header.site-header", "share": 36, "px": 304}]), "phone")
    assert len(found) == 1 and "the header takes 36% of the phone screen" in found[0]


def test_no_header_entry_no_problem():
    assert render.problems(measured(), "desktop") == []


# ---- the button's background, not its text (no browser) ------------------------------------------

def test_white_on_teal_button_gets_a_darker_teal_and_keeps_white_text():
    fail = {"where": "a.button", "text": "واتس‌اپ", "fg": "#ffffff", "bg": "#3f9b8f", "ratio": 3.4, "need": 4.5,
            "selector": "header a.button", "large": False, "button": {"selector": "header a.button", "bg": "#3f9b8f"}}
    rules = contrast_fix.plan_rules([("index.html", "phone", measured(contrast=[fail], colours={"ink": "#2b2420"}))])
    value = rules["index.html"]["header a.button"]
    assert value.startswith(contrast_fix.BG)
    new = value[len(contrast_fix.BG):]
    assert new != "#3f9b8f" and contrast_fix.ratio("#ffffff", new) >= 4.5
    assert contrast_fix.ratio("#ffffff", "#3f9b8f") < 4.5
    r, g, b = contrast_fix._rgb(new)
    assert g > r and b > r  # still teal
    line = contrast_fix.rule("index.html", "header a.button", value)
    assert f"background-color: {new} !important" in line and "color: #" not in line.replace("background-color", "").replace("border-color", "")


def test_text_in_a_button_on_a_light_background_falls_back_to_the_text_colour():
    # Dark text on a light button: darkening the background makes it worse, so the text is recoloured.
    fail = {"where": "a.button", "text": "x", "fg": "#888888", "bg": "#cccccc", "ratio": 1.6, "need": 4.5,
            "selector": "a.button", "large": False, "button": {"selector": "a.button", "bg": "#cccccc"}}
    rules = contrast_fix.plan_rules([("index.html", "phone", measured(contrast=[fail], colours={"ink": "#2b2420"}))])
    assert rules == {"index.html": {"a.button": "#2b2420"}}


def test_darken_gives_up_past_its_limit():
    assert contrast_fix.darken("#ffffff", ["#fefefe"], 4.5) is None


# ---- the real browser ------------------------------------------------------------------------------

def test_real_todays_header_fails_with_the_old_base_css(real_browser):
    found = header_problems(site(base=BEFORE))
    assert any("the header takes" in d and "phone screen" in d for d in found), found
    assert drawn(site(base=BEFORE))["phone"]["header_px"] > 0.15 * 844


def test_real_todays_header_passes_with_the_new_base_css(real_browser):
    files = site()
    assert header_problems(files) == []
    d = drawn(files)
    phone = d["phone"]
    assert phone["header_px"] <= 120, phone["header_px"]
    assert phone["headers"] == []  # not pinned on phones
    [button] = phone["header_buttons"]
    assert button["h"] <= 44 and button["top"] < 60  # compact, on the first row beside the name
    assert phone["scroll_width"] <= 390
    assert d["desktop"]["header_px"] <= 120


def test_real_desktop_header_is_unchanged(real_browser):
    new, old = drawn(site())["desktop"], drawn(site(base=BEFORE, toggle=False))["desktop"]
    assert new["header_px"] == old["header_px"]
    assert new["header_buttons"] == old["header_buttons"]
    assert new["headers"] == old["headers"] == []  # sticky, but well under 15% of the screen


def test_real_a_header_without_a_button(real_browser):
    header = HEADER.split('<a class="button"')[0] + "</div></header>"
    files = site(header)
    assert header_problems(files) == []
    phone = drawn(files)["phone"]
    assert phone["header_px"] <= 120 and phone["header_buttons"] == []


def test_real_extra_header_buttons_are_hidden_on_phones(real_browser):
    two = HEADER.replace("</div></header>", '<a class="button button--ghost" href="tel:+10000000000">تماس</a></div></header>')
    d = drawn(site(two))
    assert len(d["phone"]["header_buttons"]) == 1 and d["phone"]["header_px"] <= 120
    assert len(d["desktop"]["header_buttons"]) == 2


def test_real_a_header_button_in_the_nav_is_in_the_closed_menu(real_browser):
    nav = HEADER.split('<a class="button"')[0].replace(
        '<li><a href="#contact">تماس</a></li>', '<li><a class="button" href="#contact">رزرو نوبت</a></li>') + "</div></header>"
    d = drawn(site(nav))
    assert d["phone"]["header_px"] <= 72 and d["phone"]["header_buttons"] == []  # in the menu, closed on load
    assert len(d["desktop"]["header_buttons"]) == 1


def test_real_a_sticky_tall_header_on_desktop_is_broken(real_browser):
    files = site()
    files = [SiteFile(path=x.path, content=x.content + "\n.site-header .container{padding-block:3rem}", encoding="utf8")
             if x.path == "styles.css" else x for x in files]
    found = header_problems(files)
    assert any("desktop screen" in d for d in found), found


def test_real_white_on_teal_whatsapp_button_is_darkened_not_recoloured(real_browser):
    files = site()
    files = [SiteFile(path=x.path, content=":root{--accent:#3f9b8f;--on-accent:#ffffff}", encoding="utf8")
             if x.path == "styles.css" else x for x in files]
    before = [t for d in drawn(files).values() for t in d["contrast"] if "واتس" in t["text"]]
    assert before and before[0]["fg"] == "#ffffff"
    result = render.check_and_fix_pages(files)
    css = next(x.content for x in result.files if x.path == "styles.css")
    assert "background-color: #" in css
    after = [t for d in drawn(result.files).values() for t in d["contrast"] if "واتس" in t["text"]]
    assert after == []


def test_real_a_long_persian_name_wraps_to_two_lines_beside_the_button(real_browser):
    from playwright.sync_api import sync_playwright

    header = HEADER.replace("کلینیک دندان‌پزشکی لبخند سپید", "کلینیک دندان‌پزشکی نور ایروان")
    files = site(header)
    assert header_problems(files) == []
    assert drawn(files)["phone"]["header_px"] <= 0.15 * 844
    served = {x.path: x for x in files}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.route("**/*", lambda route: render._serve(route, served))
            page.goto(render._ORIGIN + "index.html")
            m = page.evaluate("""() => { const b = document.querySelector('.brand'), r = b.getBoundingClientRect();
              return { sh: b.scrollHeight, ch: b.clientHeight, sw: b.scrollWidth, cw: b.clientWidth, h: r.height,
                       ws: getComputedStyle(b).whiteSpace }; }""")
        finally:
            browser.close()
    assert m["sh"] <= m["ch"] + 1 and m["sw"] <= m["cw"] + 1, m
    assert m["ws"] == "normal" and m["h"] <= 2 * 1.25 * 1.15 * 16 + 2, m  # at most two lines
