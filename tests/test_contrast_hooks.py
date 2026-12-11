"""Contrast fixes name an element with no id or class by a generated hook (data-ac="n" in its page's HTML),
never by its position, so reordering or adding sections can't move a fix onto another element. Tests named
test_real_* use the real_browser fixture (skipped where Chromium can't take a screenshot): run them in the
server image."""

import re

from agent import contrast_fix, render
from agent.pipeline import base_css
from tests.test_contrast_fix import colours, fail, f, html, real_site

PALE = '<p style="color:#eeeeee">Pale words</p>'
FINE = "<p>Fine words</p>"


def section(inner: str) -> str:
    return f'<section class="section"><div class="container">{inner}</div></section>'


def page(*sections: str) -> str:
    return html("<main>" + "".join(sections) + "</main>", head='<link rel="stylesheet" href="base.css"><link rel="stylesheet" href="styles.css">')


def site(*sections: str):
    return [f("index.html", page(*sections)), f("styles.css", "p{margin:0}"), base_css()]


def css_of(files):
    return next(x.content for x in files if x.path == "styles.css")


def html_of(files):
    return next(x.content for x in files if x.path == "index.html")


def text_hooked(page_html: str, n: str) -> str | None:
    """The text of the element carrying data-ac="n"."""
    m = re.search(rf'<(\w+)[^>]*\bdata-ac="{n}"[^>]*>(.*?)</\1>', page_html, re.S)
    return m.group(2) if m else None


def measured_placeholder(selector: str):
    return [("index.html", "desktop", colours(contrast=[fail(selector, "#eeeeee", "#ffffff", 1.2)]))]


def hooked_site():
    files = site(section(FINE), section(PALE))
    files, data = contrast_fix.add_hooks(files, measured_placeholder("@p:1"))  # the second <p> of the page
    return files, data


# ---- hooks (no browser) -----------------------------------------------------------------------------

def test_an_element_that_cannot_be_named_gets_a_hook_not_a_position():
    files, data = hooked_site()
    assert data[0][2]["contrast"][0]["selector"] == '[data-ac="1"]'
    assert text_hooked(html_of(files), "1") == "Pale words"
    rules = contrast_fix.plan_rules(data)
    out = contrast_fix.apply(files, rules)
    assert 'body.ac-page--index [data-ac="1"] { color: #2b2420 !important; }' in css_of(out)
    assert "nth-of-type" not in css_of(out)


def test_reordering_sections_after_the_fix_keeps_the_rule_on_the_same_element():
    files, data = hooked_site()
    out = contrast_fix.apply(files, contrast_fix.plan_rules(data))
    page_html = html_of(out)
    first, second = re.findall(r'<section class="section">.*?</section>', page_html, re.S)
    swapped = page_html.replace(first + second, second + first)
    assert swapped != page_html
    assert text_hooked(swapped, "1") == "Pale words"  # the hook went with its element
    assert text_hooked(page_html, "1") == "Pale words"
    # A section added in front doesn't move it either.
    added = page_html.replace("<main>", "<main>" + section("<p>New</p>"))
    assert text_hooked(added, "1") == "Pale words"


def test_hooks_are_numbered_after_the_largest_one_already_on_the_page():
    files = [f("index.html", page(section('<p data-ac="4">Old</p>' + FINE + PALE))), base_css()]
    files, data = contrast_fix.add_hooks(files, measured_placeholder("@p:2"))
    assert data[0][2]["contrast"][0]["selector"] == '[data-ac="5"]'
    assert text_hooked(html_of(files), "5") == "Pale words"


def test_an_element_already_hooked_is_reused_and_a_button_selector_is_rewritten_too():
    files = [f("index.html", page(section('<a class="x" data-ac="2" href="#">Go</a>' + '<a href="#">Pale</a>'))), base_css()]
    row = fail("@a:1", "#ffffff", "#3f9b8f", 3.0)
    row["button"] = {"selector": "@a:0", "bg": "#3f9b8f"}
    files, data = contrast_fix.add_hooks(files, [("index.html", "phone", colours(contrast=[row]))])
    got = data[0][2]["contrast"][0]
    assert got["selector"] == '[data-ac="3"]' and got["button"]["selector"] == '[data-ac="2"]'
    assert html_of(files).count("data-ac=") == 2


def test_adding_hooks_twice_and_applying_twice_change_nothing():
    files, data = hooked_site()
    rules = contrast_fix.plan_rules(data)
    once = contrast_fix.apply(files, rules)
    assert contrast_fix.apply(once, rules) == once
    # The measurements already name the hook: nothing more to add.
    again_files, again = contrast_fix.add_hooks(once, data)
    assert again_files == once and again == data


def test_clear_takes_out_the_rules_and_hooks_and_leaves_the_rest():
    original = site(section(FINE), section(PALE))
    files, data = contrast_fix.add_hooks(original, measured_placeholder("@p:1"))
    fixed = contrast_fix.apply(files, contrast_fix.plan_rules(data))
    cleared = contrast_fix.clear(fixed, {"index.html"})
    assert "data-ac" not in html_of(cleared) and contrast_fix.START not in css_of(cleared)
    assert html_of(cleared).replace(' class="ac-page--index"', "") == html_of(original)  # the page's own class stays: harmless
    assert css_of(cleared).strip() == css_of(original).strip()


def test_clear_changes_nothing_on_a_site_with_no_fix():
    original = site(section(FINE))
    assert contrast_fix.clear(original, {"index.html"}) == original


def test_a_hook_no_rule_uses_is_taken_out():
    files, data = hooked_site()
    out = contrast_fix.apply(files, {}, drawn={"index.html"})
    assert "data-ac" not in html_of(out)


def test_an_element_that_is_not_in_the_page_text_is_skipped_not_guessed():
    files = site(section(FINE))
    out, data = contrast_fix.add_hooks(files, measured_placeholder("@p:7"))
    assert out == files and data[0][2]["contrast"] == []


def test_selectors_that_name_by_id_or_class_are_left_as_they_are():
    files = site(section(FINE))
    data = measured_placeholder("#contact a.contact-link-phone")
    assert contrast_fix.add_hooks(files, data) == (files, data)


# ---- the real browser -------------------------------------------------------------------------------

def body_of(*sections):
    return "<main>" + "".join(sections) + "</main>"


def test_real_an_unnamed_element_is_fixed_by_hook_and_survives_reordering(real_browser):
    files = real_site(body_of(section(FINE), section(PALE)))
    result = render.check_and_fix_pages(files)
    css, page_html = css_of(result.files), html_of(result.files)
    assert result.fixed == 1 and "nth-of-type" not in css and re.search(r'\[data-ac="\d+"\] \{ color', css)
    assert not [i for i in result.issues if "Pale" in i.detail]
    # Swap the two sections and draw: still readable, so the rule still hits the right element.
    first, second = re.findall(r'<section class="section">.*?</section>', page_html, re.S)
    swapped = [x.model_copy(update={"content": page_html.replace(first + second, second + first)}) if x.path == "index.html" else x
               for x in result.files]
    drawn = [d for _, _, d in render._draw(swapped, ["index.html"])]
    assert all(not d["contrast"] for d in drawn)


def test_real_running_the_fix_twice_changes_nothing(real_browser):
    files = real_site(body_of(section(FINE), section(PALE)))
    once = render.check_and_fix_pages(files)
    twice = render.check_and_fix_pages(once.files)
    assert twice.files == once.files and twice.issues == once.issues
    assert render.check_and_fix_pages(twice.files).files == once.files
