"""Right-to-left pages follow the text direction: the Builder's CSS is fixed in code (agent/rtl_fix.py, run by
autofix on sites with base.css and a right-to-left language), base.css has an FAQ that mirrors by itself, and
the drawn-page check catches text or a question row drawn left to right. Tests named test_real_* use the
real_browser fixture (skipped where Chromium can't run): run them in the server image."""

from datetime import date

from agent import render, rtl_fix
from agent.autofix import autofix
from agent.pipeline import base_css
from agent.schemas import SiteFile
from tests.test_drawn_page import measured

TODAY = date(2026, 12, 11)
NOTE = "left-to-right rules for a right-to-left page"


def f(path: str, content: str) -> SiteFile:
    return SiteFile(path=path, content=content, encoding="utf8")


def page(body: str, lang: str = "fa") -> str:
    rtl = ' dir="rtl"' if lang == "fa" else ""
    return (f'<!doctype html><html lang="{lang}"{rtl}><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1"><title>T</title>'
            '<link rel="stylesheet" href="base.css"><link rel="stylesheet" href="styles.css"></head>'
            f"<body>{body}</body></html>")


def site(body: str, css: str, *, lang: str = "fa", with_base: bool = True) -> list[SiteFile]:
    files = [f("index.html", page(body, lang)), f("styles.css", css)]
    return files + [base_css()] if with_base else files


def fixed(files, lang="fa"):
    return autofix(files, site_name="X", logos=set(), uploaded=set(), today=TODAY, language=lang)


def styles(files) -> str:
    return next(x.content for x in files if x.path == "styles.css")


# The live cause (a Persian clinic site): the FAQ row was already right to left, and a "fix for RTL"
# reversed it once more, so the question sat at the left and the "+" at the right.
LIVE_FAQ_CSS = """
.faq-question { width: 100%; padding: 1rem 1.5rem; display: flex; align-items: center;
  justify-content: space-between; gap: .75rem; text-align: right; background: none; border: none; font: inherit; }
.faq-icon { font-size: 1.5rem; flex: none; }
/* Adjusted for RTL */
[dir="rtl"] .faq-question {
  flex-direction: row-reverse;
  text-align: right;
}
"""
LIVE_FAQ_HTML = """<main><section class="section" id="faq"><div class="container"><div class="accordion">
<div class="faq-item"><button class="faq-question" aria-expanded="false" aria-controls="faq-1">
<span class="faq-q">هزینه مشاوره اولیه چقدر است؟</span><span class="faq-icon" aria-hidden="true">+</span></button>
<div id="faq-1" class="faq-answer" hidden><p>پاسخ</p></div></div></div></div></section></main>"""


# ---- the CSS fixes (no browser) ------------------------------------------------------------------

def test_the_live_faq_cause_row_reverse_in_an_rtl_rule_is_removed():
    css, n = rtl_fix.fix_css(LIVE_FAQ_CSS)
    assert "row-reverse" not in css and n >= 1


def test_direction_ltr_on_a_block_is_removed_and_on_bdi_or_tel_kept():
    css, _ = rtl_fix.fix_css(".contact-box { padding: 1rem; direction: ltr; unicode-bidi: embed; }\n"
                             "bdi { direction: ltr; }\ninput[type=tel] { direction: ltr; }\n"
                             "@media (min-width: 860px) { .split--reverse { direction: ltr; } }")
    assert ".contact-box { padding: 1rem;" in css and "embed" not in css
    assert "bdi { direction: ltr; }" in css and "input[type=tel] { direction: ltr; }" in css
    assert ".split--reverse {" in css and css.count("direction: ltr") == 2


def test_direction_ltr_kept_only_on_an_element_holding_just_a_number():
    css = ".whatsapp-number { direction: ltr; } .tel { direction: ltr; }"
    files = site('<div class="whatsapp-number">شماره واتساپ: <bdi dir="ltr">+374 55456223</bdi></div>'
                 '<a class="tel" href="tel:+37455456223">+374 55 456 223</a>', css)
    out = styles(fixed(files)[0])
    assert "direction" not in out.split(".tel")[0]  # it holds Persian words too: the <bdi> keeps the number
    assert ".tel { direction: ltr; }" in out


def test_physical_sides_become_logical():
    css, _ = rtl_fix.fix_css(".a { margin-left: 1rem; padding-right: 2px; border-left: 1px solid; text-align: left; float: right; }"
                             ".b { position: absolute; right: 0; top: 0; }")
    assert "margin-inline-start: 1rem" in css and "padding-inline-end: 2px" in css
    assert "border-inline-start: 1px solid" in css and "text-align: start" in css and "float: inline-end" in css
    assert "inset-inline-end: 0" in css and "right:" not in css


def test_centring_and_skip_link_hiding_are_kept():
    css, _ = rtl_fix.fix_css(".m { position: absolute; left: 50%; transform: translateX(-50%); }"
                             ".skip-link { position: absolute; left: -999px; } .skip-link:focus { left: 1rem; }")
    assert "left: 50%" in css and "left: -999px" in css
    assert ".skip-link:focus { inset-inline-start: 1rem; inset-inline-end: auto; }" in css


def test_rtl_scoped_rules_keep_their_physical_sides():
    css, _ = rtl_fix.fix_css('[dir="rtl"] .x { margin-right: 1rem; }')
    assert css == '[dir="rtl"] .x { margin-right: 1rem; }'


def test_row_reverse_on_split_reverse_is_removed_but_kept_elsewhere():
    css, _ = rtl_fix.fix_css(".split--reverse { flex-direction: row-reverse; } .chips { display: flex; flex-direction: row-reverse; }")
    assert ".split--reverse {" in css and css.count("row-reverse") == 1


def test_style_blocks_in_pages_are_fixed_too():
    body = ('<style>[dir="rtl"] .faq-question { flex-direction: row-reverse; } .a { margin-left: 1rem; }</style>'
            + LIVE_FAQ_HTML)
    out, notes = fixed(site(body, ""))
    html = next(x.content for x in out if x.path == "index.html")
    assert "row-reverse" not in html and "margin-inline-start: 1rem" in html and "margin-left" not in html
    assert "fixed 2 " + NOTE in notes
    en, _ = fixed(site(body, "", lang="en"), lang="en")
    assert "row-reverse" in next(x.content for x in en if x.path == "index.html")


def test_autofix_writes_a_note_and_leaves_base_css_alone():
    files = site(LIVE_FAQ_HTML, LIVE_FAQ_CSS)
    out, notes = fixed(files)
    assert any(n.startswith("fixed ") and n.endswith(NOTE) for n in notes)
    assert next(x for x in out if x.path == "base.css").content == base_css().content


def test_an_english_site_is_untouched():
    css = LIVE_FAQ_CSS + ".a { margin-left: 1rem; direction: ltr; }"
    out, notes = fixed(site(LIVE_FAQ_HTML, css, lang="en"), lang="en")
    assert styles(out).startswith(css) and not any(NOTE in n for n in notes)


def test_an_uploaded_site_without_base_css_is_untouched():
    out, notes = fixed(site(LIVE_FAQ_HTML, LIVE_FAQ_CSS, with_base=False))
    assert styles(out).startswith(LIVE_FAQ_CSS) and not any(NOTE in n for n in notes)


# ---- the drawn check's words (no browser) --------------------------------------------------------

def test_ltr_text_and_faq_rows_are_broken():
    found = render.problems(measured(ltr_text=[{"where": "div.whatsapp-number", "text": "شماره"}],
                                     faq_rows=[{"where": "button.faq-question", "text": "سوال"}]), "desktop")
    assert any(p.startswith("text runs left to right on a right-to-left page: div.whatsapp-number") for p in found)
    assert any("question row runs left to right" in p for p in found)


# ---- in a real browser ---------------------------------------------------------------------------

def _boxes(files, selectors: list[str], width: int = 1280) -> dict[str, dict]:
    from playwright.sync_api import sync_playwright

    served = {x.path: x for x in files}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            ctx = browser.new_context(viewport={"width": width, "height": 800}, java_script_enabled=True)
            ctx.route("**/*", lambda route: render._serve(route, served))
            pg = ctx.new_page()
            pg.goto(render._ORIGIN + "index.html", wait_until="load")
            return pg.evaluate("""(sels) => Object.fromEntries(sels.map(s => {
                const r = document.querySelector(s).getBoundingClientRect();
                return [s, { left: r.left, right: r.right, cx: r.left + r.width / 2 }];
            }))""", selectors)
        finally:
            browser.close()


def test_real_the_live_faq_is_flagged_before_and_mirrored_after(real_browser):
    before = site(LIVE_FAQ_HTML, LIVE_FAQ_CSS)
    b = _boxes(before, [".faq-q", ".faq-icon"])
    assert b[".faq-q"]["cx"] < b[".faq-icon"]["cx"]  # the bug: the question at the left
    assert any("question row runs left to right" in i.detail for i in render.check_pages(before))
    after, _ = fixed(before)
    a = _boxes(after, [".faq-q", ".faq-icon"])
    assert a[".faq-q"]["cx"] > a[".faq-icon"]["cx"]  # question at the right, "+" at the left
    assert not any("left to right" in i.detail for i in render.check_pages(after))


SPLIT = """<main><section class="section"><div class="container"><div class="split split--reverse">
<div class="text"><h2>درباره ما</h2><p>متن کوتاه درباره کلینیک.</p></div>
<div class="media"><div class="photo" style="height:300px;background:#888"></div></div></div></div></section></main>"""
SPLIT_CSS = (".split--reverse { flex-direction: row-reverse; }\n"
             "@media (min-width: 860px) { .split--reverse { direction: ltr; } .split--reverse > * { direction: rtl; } }")


def test_real_split_reverse_puts_the_photo_on_the_right_side_on_rtl(real_browser):
    # LTR .split--reverse: text second, so the photo is at the left; mirrored on RTL: the photo at the right.
    before = site(SPLIT, SPLIT_CSS)
    b = _boxes(before, [".text", ".media"])
    assert b[".media"]["cx"] < b[".text"]["cx"]  # direction: ltr flipped the section: photo on the LTR side
    after, _ = fixed(before)
    a = _boxes(after, [".text", ".media"])
    assert a[".media"]["cx"] > a[".text"]["cx"]
    en, _ = fixed(site(SPLIT, "", lang="en"), lang="en")
    e = _boxes(en, [".text", ".media"])
    assert e[".media"]["cx"] < e[".text"]["cx"]


FAQ = """<main><section class="section"><div class="container"><div class="faq">
<details><summary><span class="q">QUESTION</span></summary><div class="faq__answer"><p>A</p></div></details>
</div></div></section></main>"""


def _marker_side(files, open_details=False) -> tuple[float, float, str]:
    """(question centre, marker centre, marker text) for the base.css FAQ, the marker found by drawing it."""
    from playwright.sync_api import sync_playwright

    served = {x.path: x for x in files}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            ctx.route("**/*", lambda route: render._serve(route, served))
            pg = ctx.new_page()
            pg.goto(render._ORIGIN + "index.html", wait_until="load")
            return pg.evaluate("""(open) => {
              const d = document.querySelector('.faq details'); if (open) d.open = true;
              const s = d.querySelector('summary'), q = s.querySelector('.q').getBoundingClientRect();
              const sr = s.getBoundingClientRect();
              // The marker is the box's ::after: everything in the row that is not the question.
              const leftGap = q.left - sr.left, rightGap = sr.right - q.right;
              const marker = getComputedStyle(s, '::after').content;
              return [q.left + q.width / 2, leftGap > rightGap ? sr.left + leftGap / 2 : sr.right - rightGap / 2, marker];
            }""", open_details)
        finally:
            browser.close()


def test_real_base_faq_marker_sits_at_the_inline_end_in_both_directions(real_browser):
    q, m, text = _marker_side(site(FAQ, ""))
    assert m < q and text == '"+"'  # RTL: "+" at the left, question at the right
    q, m, text = _marker_side(site(FAQ, "", lang="en"))
    assert m > q and text == '"+"'
    _, _, text = _marker_side(site(FAQ, ""), open_details=True)
    assert text == '"−"'
    assert not any("left to right" in i.detail for i in render.check_pages(site(FAQ, "")))


def test_real_persian_text_set_left_to_right_is_flagged(real_browser):
    files = site('<main><div class="box">شماره واتساپ: <bdi dir="ltr">+374 55456223</bdi></div></main>',
                 ".box { direction: ltr; }")
    assert any(i.detail.startswith("text runs left to right on a right-to-left page: div.box")
               for i in render.check_pages(files))
    after, _ = fixed(files)
    assert not any("left to right" in i.detail for i in render.check_pages(after))
