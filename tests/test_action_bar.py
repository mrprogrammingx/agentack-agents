"""The small phone action bar (agent/action_bar.py, base.css) and its drawn checks (agent/render.py).
Tests named test_real_* use the real browser (skipped where Chromium can't take a screenshot): run them in the server image."""

import re

from agent import checks, quality, render
from tests.fakes import TRIAL_LIMITS
from agent.pipeline import base_css
from tests.site_helpers import TODAY, get, run, site
from tests.test_drawn_page import details, measured, real_site
from tests.test_layout_checks import rtl
from tests.test_phone_hero import NO_PICTURE, SPLIT, fold_problems

WA = '<a class="button" href="https://wa.me/989121234567">WhatsApp</a>'
TEL = '<a href="tel:+989121234567"><bdi dir="ltr">+98 912 123 4567</bdi></a>'
MAP = '<a href="https://maps.google.com/?q=Valiasr+Street">Map</a>'
MAIL = '<a href="mailto:hello@example.test">hello@example.test</a>'


def bar_of(files, path="index.html"):
    m = re.search(r'<nav class="action-bar".*?</nav>', get(files, path).content, re.S)
    return m.group(0) if m else None


def hrefs(bar):
    return re.findall(r'<a href="([^"]+)"', bar)


# ---- what goes in the bar ----------------------------------------------------------------------------

def test_whatsapp_call_and_map_make_a_three_action_bar_in_that_order_with_icons_and_labels():
    out, notes = run(site(f"<main>{WA}{TEL}{MAP}</main>"))
    bar = bar_of(out)
    assert hrefs(bar) == ["https://wa.me/989121234567", "tel:+989121234567", "https://maps.google.com/?q=Valiasr+Street"]
    assert [t for t in re.findall(r"<span>([^<]+)</span>", bar)] == ["WhatsApp", "Call", "Map"]
    assert [i for i in re.findall(r'data-icon="([a-z-]+)"', bar)] == ["chat", "phone", "map-pin"]
    assert bar.count("<svg") == 3 and 'aria-label="Quick contact"' in bar
    assert "added the phone action bar" in notes


def test_at_most_three_and_the_message_comes_from_whatsapp_then_telegram_then_email():
    out, _ = run(site(f"{MAIL}{TEL}{MAP}<a href='https://t.me/padaria'>t</a>{WA}"))
    assert hrefs(bar_of(out))[0] == "https://wa.me/989121234567" and len(hrefs(bar_of(out))) == 3
    out, _ = run(site(f"{MAIL}{TEL}<a href='https://t.me/padaria'>t</a>"))
    assert hrefs(bar_of(out)) == ["https://t.me/padaria", "tel:+989121234567"]
    out, _ = run(site(f"{MAIL}{TEL}"))
    assert hrefs(bar_of(out)) == ["mailto:hello@example.test", "tel:+989121234567"] and "Email" in bar_of(out)


def test_one_link_is_enough_and_nothing_to_link_means_no_bar():
    out, _ = run(site(TEL))
    assert hrefs(bar_of(out)) == ["tel:+989121234567"]
    for body in ("<p>No contact</p>", '<a href="https://wa.me/">w</a><a href="tel:">t</a><a href="https://example.test/x">x</a>'):
        out, _ = run(site(body))
        assert bar_of(out) is None and "action-bar" not in get(out, "index.html").content


def test_labels_follow_the_pages_language_and_the_order_is_the_dom_order_the_css_mirrors():
    out, _ = run(site(f"{WA}{TEL}{MAP}", lang="fa"), language="fa")
    bar = bar_of(out)
    assert re.findall(r"<span>([^<]+)</span>", bar) == ["WhatsApp", "تماس", "نقشه"] and 'aria-label="ارتباط سریع"' in bar
    assert "row-reverse" not in base_css().content.split(".action-bar {")[1].split("@keyframes")[0]
    out, _ = run(site(f"{TEL}", lang="de"), language="de")
    assert "Anrufen" in bar_of(out)
    out, _ = run(site(f"{TEL}", lang="xx"), language="xx")
    assert "Call" in bar_of(out)


def test_a_page_with_its_own_action_bar_is_left_alone_and_a_site_without_base_css_gets_none():
    own = '<nav class="action-bar"><a href="tel:+1">mine</a></nav>'
    out, _ = run(site(f"{TEL}{own}"))
    assert get(out, "index.html").content.count("action-bar") == 1 and 'data-auto="bar"' not in get(out, "index.html").content
    files = [f for f in site(TEL) if f.path != "base.css"]
    out, _ = run(files)
    assert bar_of(out) is None


def test_a_second_run_changes_nothing_and_a_follow_up_with_a_new_number_rewrites_the_bar():
    first, _ = run(site(f"{WA}{TEL}"))
    second, notes = run(first)
    assert [f.model_dump() for f in second] == [f.model_dump() for f in first]
    assert "added the phone action bar" not in notes
    changed = [f.model_copy(update={"content": f.content.replace("989121234567", "989351112233")}) if f.path == "index.html" else f for f in first]
    third, _ = run(changed)
    assert "989121234567" not in get(third, "index.html").content and hrefs(bar_of(third))[1] == "tel:+989351112233"
    assert get(third, "index.html").content.count('class="action-bar"') == 1


def test_the_written_site_passes_the_code_checks_and_the_bars_own_text_is_not_a_made_up_fact():
    out, _ = run(site(f"<main><h1>Padaria</h1>{WA}{TEL}{MAP}</main>"))
    assert checks.check_site(out, checks.ACCOUNT_LIMITS) == []
    guest, _ = run(site(f"<main><h1>Padaria</h1>{WA}{TEL}{MAP}</main>"), allow_svg=False, allow_scripts=False)
    assert bar_of(guest) is not None and checks.check_site(guest, TRIAL_LIMITS) == []
    request = "Padaria, WhatsApp +98 912 123 4567, map: Valiasr Street"
    assert quality.check_quality(out, today=TODAY, request=request) == []


# ---- base.css: phone only, small, reduced motion, room at the bottom ------------------------------------

def test_the_css_shows_the_bar_on_phones_only_within_the_size_limits():
    css = base_css().content
    assert re.search(r"\.action-bar \{ display: none; \}", css)
    phone = css[css.index("@media (max-width: 640px) and (min-height: 560px) {"):]
    phone = phone[:phone.index("\n}\n")]
    m = re.search(r"--action-bar-h: clamp\((\d+)px, ([\d.]+)vh, (\d+)px\)", phone)
    low, share, high = int(m.group(1)), float(m.group(2)), int(m.group(3))
    assert high <= render.BAR_MAX_PX and share / 100 < render.BAR_SHARE
    assert low / 560 < render.BAR_SHARE  # the smallest screen the bar is shown on: 560 px high
    assert "position: fixed" in phone and "body:has(> .action-bar) { padding-bottom: calc(var(--action-bar-h) + .5rem); }" in phone
    assert "@media (max-width: 640px) and (min-height: 560px) and (prefers-reduced-motion: no-preference)" in css
    assert "@media print { .action-bar { display: none !important; } }" in css
    assert css.count("animation: bar-in") == 1  # the only animation is inside the no-preference query
    assert "position: fixed" not in css.split(".action-bar { display: none; }")[0].split("/* The quick-contact bar")[-1]


def test_the_combined_header_and_bar_rule_still_has_the_header_at_15_percent():
    assert render.HEADER_SHARE == 0.15 and render.BAR_MAX_PX == 56 and render.BAR_SHARE == 0.08


# ---- the drawn check's words (no browser) ---------------------------------------------------------------

def test_a_bar_over_56_px_or_8_percent_is_named():
    found = render.problems(measured(width=390, height=844, scroll_width=390, bars=[{"where": "nav.action-bar", "px": 70, "ours": True}]), "phone")
    assert len(found) == 1 and "70 px high" in found[0] and "at most 56 px and 8%" in found[0]
    ok = render.problems(measured(width=390, height=844, scroll_width=390, bars=[{"where": "nav.action-bar", "px": 52, "ours": True}]), "phone")
    assert ok == []
    short = render.problems(measured(width=390, height=500, scroll_width=390, bars=[{"where": "nav.action-bar", "px": 52}]), "phone")
    assert len(short) == 1  # 52 px is over 8% of a 500 px screen


def test_the_header_and_the_bar_are_counted_together_not_each():
    bar = {"where": "nav.action-bar", "px": 52}
    # 844 px screen: 15% is 126.6 px. A 90 px pinned header alone is fine, a 52 px bar alone is fine, together 142 px is not.
    alone_h = render.problems(measured(width=390, height=844, scroll_width=390, header_pinned_px=90), "phone")
    alone_b = render.problems(measured(width=390, height=844, scroll_width=390, bars=[bar]), "phone")
    both = render.problems(measured(width=390, height=844, scroll_width=390, header_pinned_px=90, bars=[bar]), "phone")
    assert alone_h == [] and alone_b == [] and len(both) == 1 and "together" in both[0] and "17%" in both[0]
    small = render.problems(measured(width=390, height=844, scroll_width=390, header_pinned_px=60, bars=[bar]), "phone")
    assert small == []  # 112 px: 13%
    # a header over 15% alone is reported by the existing rule, once, not again as a combination
    over = render.problems(measured(width=390, height=844, scroll_width=390, header_pinned_px=140, headers=[{"where": "header", "share": 17, "px": 140}], bars=[bar]), "phone")
    assert len(over) == 1 and "the header takes 17%" in over[0]


def test_the_bar_on_desktop_and_content_under_it_are_named():
    found = render.problems(measured(bar_on_desktop=[{"where": "nav.action-bar"}]), "desktop")
    assert len(found) == 1 and "phone-only action bar" in found[0]
    found = render.problems(measured(width=390, height=844, scroll_width=390, bars=[{"where": "nav.action-bar", "px": 52}],
                                     bar_covers=[{"where": "p.footer-bottom", "px": 30, "text": "© 2026 X"}]), "phone")
    assert len(found) == 1 and "p.footer-bottom" in found[0] and "30 px under it" in found[0] and "padding on the body" in found[0]


def test_with_a_bar_the_fold_is_its_top_edge():
    fold = [{"what": "the main button", "where": "a.button", "px": 20, "bar": 52}]
    found = render.problems(measured(width=390, height=844, scroll_width=390, fold=fold), "phone")
    assert len(found) == 1 and "the bottom bar takes the last 52 px" in found[0] and "20 px too low" in found[0]
    plain = render.problems(measured(width=390, height=844, scroll_width=390, fold=[dict(fold[0], bar=0)]), "phone")
    assert "bottom bar" not in plain[0]


# ---- the real browser ----------------------------------------------------------------------------------

FOOTER = (f'<footer class="site-footer"><div class="container"><div><a class="brand" href="index.html">X</a></div>'
          f'<div><ul class="contact-list"><li>{WA}</li><li>{TEL}</li><li>{MAP}</li></ul></div>'
          '<p class="footer-bottom">© 2026 X</p></div></footer>')


def phone_and_desktop(body, css=""):
    files = rtl(real_site(body, css=css))
    return files, {size: d for _, size, d in render._draw(files, ["index.html"])}


def test_real_the_bar_is_small_fixed_at_the_bottom_on_a_phone_and_absent_on_desktop(real_browser):
    files, d = phone_and_desktop(SPLIT.replace("</main>", "</main>") + FOOTER)
    assert 'class="action-bar"' in get(files, "index.html").content
    [bar] = d["phone"]["bars"]
    assert bar["ours"] and 44 <= bar["px"] <= 52 and bar["px"] <= 0.08 * 844
    assert d["desktop"]["bars"] == [] and d["desktop"]["bar_on_desktop"] == []
    # (the fixture's own eyebrow colour is a hair under 4.5:1 on its tint: only what the bar adds is judged here)
    assert [x for x in details(files) if "hard to read" not in x] == []


def test_real_the_phone_hero_still_passes_with_the_bar_present(real_browser):
    files, d = phone_and_desktop(SPLIT + FOOTER)
    assert d["phone"]["bars"] and d["phone"]["fold"] == [] and fold_problems(details(files)) == []
    files, d = phone_and_desktop(NO_PICTURE + FOOTER)
    assert d["phone"]["bars"] and d["phone"]["fold"] == []
    # the same hero pushed down behind the bar's top edge is caught, and the words name the bar
    low = SPLIT.replace('<div class="actions">', '<div style="height:%dpx"></div><div class="actions">' % 100)
    found = fold_problems(details(rtl(real_site(low + FOOTER))))
    assert all("bottom bar" in d for d in found if "the main button" in d)


def test_real_the_footer_and_last_lines_are_clear_of_the_bar_at_the_end_of_the_page(real_browser):
    files, d = phone_and_desktop(SPLIT + FOOTER)
    assert d["phone"]["bar_covers"] == []
    # a page that removes the bottom padding is caught
    files, d = phone_and_desktop(SPLIT + FOOTER, css="body{padding-bottom:0 !important}")
    assert d["phone"]["bar_covers"] and any("covers the end of the page" in x for x in details(files))


def test_real_a_bar_the_builder_made_too_tall_or_with_a_sticky_header_is_caught(real_browser):
    files, _ = phone_and_desktop(SPLIT + FOOTER, css="@media(max-width:640px){.action-bar{height:90px !important}}")
    assert any("high" in x and "at most 56 px" in x for x in details(files))
    head = ('<header class="site-header"><div class="container"><a class="brand" href="index.html">X</a>'
            '<nav class="site-nav"><ul><li><a href="#a">A</a></li></ul></nav></div></header>')
    files, d = phone_and_desktop(head + SPLIT + FOOTER, css="@media(max-width:640px){.site-header{position:sticky !important;min-height:80px}}")
    assert d["phone"]["header_pinned_px"] > 0 and any("together" in x for x in details(files))


def test_real_the_bars_own_text_is_measured_for_contrast_where_it_is(real_browser):
    files, d = phone_and_desktop(SPLIT + FOOTER)
    assert d["phone"]["contrast"] == [] or all("action-bar" not in c.get("selector", "") for c in d["phone"]["contrast"])


def test_real_faint_text_in_the_bar_is_measured_where_the_bar_is(real_browser):
    faint = "@media(max-width:640px){.action-bar a:not(:first-child){color:#e8e8e8 !important}}"
    files, d = phone_and_desktop(SPLIT + FOOTER, css=faint)
    bar_text = [c for c in d["phone"]["contrast"] if c["text"] in ("Call", "Map", "تماس", "نقشه")]
    assert bar_text and all(c["ratio"] < 2 for c in bar_text)
