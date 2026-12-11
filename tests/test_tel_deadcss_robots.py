"""Phone numbers become tel: links, CSS for pieces no page uses is removed, and a robots.txt is added
(agent/autofix.py, agent/dead_css.py). No browser."""

from datetime import date

from agent import dead_css
from agent.autofix import ROBOTS, ROBOTS_TEXT, autofix, link_phones, tel_href
from agent.pipeline import base_css
from tests.test_drawn_page import f, html

TODAY = date(2026, 12, 11)


def fixed(files, language="en"):
    return autofix(files, site_name="X", logos=set(), uploaded=set(), today=TODAY, language=language)


# ---- tel: links --------------------------------------------------------------------------------------

def test_a_plain_international_number_is_linked_with_digits_only_and_its_text_kept():
    out = link_phones("<p>Call +374 98-765 432 today</p>")
    assert out == '<p>Call <a href="tel:+37498765432">+374 98-765 432</a> today</p>'


def test_formats():
    assert tel_href("+1 (555) 123-4567") == "tel:+15551234567"
    assert tel_href("+98 21 1234 5678") == "tel:+982112345678"
    assert tel_href("00374 98765432") == "tel:+37498765432"
    assert tel_href("+44.20.7946.0958") == "tel:+442079460958"


def test_persian_and_arabic_indic_digits_are_normalised_in_the_link_not_in_the_text():
    assert tel_href("۰۹۱۲ ۳۴۵ ۶۷۸۹") == "tel:09123456789"
    assert tel_href("+۹۸ ۹۱۲ ۳۴۵ ۶۷۸۹") == "tel:+989123456789"
    assert tel_href("٠٩١٢٣٤٥٦٧٨٩") == "tel:09123456789"
    out = link_phones("<p>۰۹۱۲ ۳۴۵ ۶۷۸۹</p>")
    assert out == '<p><a href="tel:09123456789">۰۹۱۲ ۳۴۵ ۶۷۸۹</a></p>'


def test_things_that_are_not_phone_numbers_are_skipped():
    for text in ("2026-12-11", "12 000 000", "1 234 567 890", "+12 345", "+1234567890123456789", "(555) 123-4567", "0123"):
        assert tel_href(text) is None, text
        assert link_phones(f"<p>{text}</p>") == f"<p>{text}</p>"


def test_the_bdi_wrapper_stays_inside_the_link():
    out = link_phones('<li>تلفن: <bdi dir="ltr">+374 98765432</bdi></li>')
    assert out == '<li>تلفن: <a href="tel:+37498765432"><bdi dir="ltr">+374 98765432</bdi></a></li>'


def test_a_number_already_in_a_link_is_left_alone():
    for page in (
        '<a href="tel:+37498765432"><bdi dir="ltr">+374 98765432</bdi></a>',
        '<a href="https://wa.me/37498765432">+374 98765432</a>',
        '<a class="button" href="https://wa.me/37498765432"><span>x</span><bdi dir="ltr">+374 98765432</bdi></a>',
        '<button>+374 98765432</button>',
        '<title>+374 98765432</title>',
        '<script>var n = "+374 98765432";</script>',
        '<img alt="+374 98765432" src="a.png">',
    ):
        assert link_phones(page) == page


def test_text_after_a_link_is_still_linked_and_a_second_run_changes_nothing():
    page = '<p><a href="https://wa.me/37498765432">WhatsApp</a> or +374 98765432</p>'
    out = link_phones(page)
    assert out.count("<a ") == 2 and 'tel:+37498765432">+374 98765432</a>' in out
    assert link_phones(out) == out


def test_autofix_links_the_number_on_a_right_to_left_site_and_keeps_the_bdi():
    page = f("index.html", html("<p>+374 98765432</p>"))
    [out, *_], notes = fixed([page, f("styles.css", ""), base_css()], language="fa")
    assert '<a href="tel:+37498765432"><bdi dir="ltr">+374 98765432</bdi></a>' in out.content
    assert "linked phone numbers with tel:" in notes
    again, _ = fixed([out, f("styles.css", ""), base_css()], language="fa")
    assert again[0].content == out.content


# ---- dead CSS ----------------------------------------------------------------------------------------

CSS = """:root { --accent: #a4581f; }
/* questions */
.faq { max-width: 40rem; }
.faq summary, .faq details { padding: 1rem; }
.faq__answer { color: red; }
.card { border: 0; }
@media (max-width: 600px) { .faq { gap: 1rem; } }
@media (max-width: 600px) { .faq { gap: 1rem; } .card { gap: 2rem; } }
.reveal { opacity: 0; }
@keyframes rise { from { opacity: 0; } }
"""


def site_with(body: str, css: str = CSS, script: str | None = None):
    files = [f("index.html", html(body)), f("styles.css", css), base_css()]
    return files + ([f("script.js", script)] if script else [])


def styles(files):
    return next(x.content for x in files if x.path == "styles.css")


def test_faq_and_reveal_rules_go_when_no_page_has_them():
    out, notes = fixed(site_with('<p class="card">x</p>'))
    css = styles(out)
    assert ".faq" not in css and ".reveal" not in css and "questions" not in css
    assert ".card { border: 0; }" in css and ".card { gap: 2rem; }" in css
    assert "@keyframes rise" in css and ":root" in css
    assert css.count("@media") == 1  # the media block that held only .faq is gone
    assert "removed CSS rules no page uses" in notes


def test_rules_stay_when_a_page_uses_the_class():
    out, _ = fixed(site_with('<div class="faq"><details><summary>Q</summary><div class="faq__answer"><p>A</p></div></details></div>'))
    css = styles(out)
    assert ".faq { max-width" in css and ".faq__answer" in css and ".faq summary, .faq details" in css
    assert ".reveal" not in css  # only the unused family goes


def test_rules_stay_when_a_script_may_add_the_class():
    out, _ = fixed(site_with("<p>x</p>", script="el.classList.add('reveal'); box.className = 'faq-' + n;"))
    css = styles(out)
    assert ".reveal" in css and ".faq" in css


def test_unsure_rules_stay():
    css = ":not(.faq) { color: red; }\n.faq, .card { margin: 0; }\n.misc { top: 0; }\n.faqs-page { x: 1; }\n"
    out, _ = fixed(site_with("<p>x</p>", css=css))
    kept = styles(out)
    assert ":not(.faq)" in kept and ".faq, .card" in kept and ".misc" in kept
    assert ".faqs-page" in kept  # not a family class name (faqs-...), so never judged


def test_a_class_used_on_another_page_keeps_its_rules():
    files = site_with("<p>x</p>") + [f("about.html", html('<div class=\'faq\'></div>'))]
    out, _ = fixed(files)
    assert ".faq { max-width" in styles(out)


def test_the_contrast_block_markers_are_never_cut():
    css = "p{x:1}\n\n/* agentack:contrast */\nbody.ac-page--index .faq { color: red !important; }\n/* end agentack:contrast */\n"
    out = dead_css.prune(css, set(), "")
    assert "/* agentack:contrast */" in out and "/* end agentack:contrast */" in out


def test_nothing_changes_when_nothing_is_dead_and_base_css_is_never_touched():
    css = ".card { a: b; }\n"
    files = site_with('<p class="card">x</p>', css=css)
    out, changed = dead_css.remove_dead_css(files)
    assert out == files and not changed
    assert dead_css.remove_dead_css([base_css()])[1] is False


def test_braces_and_strings_in_css_do_not_confuse_it():
    css = '.faq::after { content: "}{"; }\n.card { content: "/* .faq { x } */"; }\n'
    out = dead_css.prune(css, set(), "")
    assert out == '\n.card { content: "/* .faq { x } */"; }\n'


# ---- robots.txt --------------------------------------------------------------------------------------

def test_a_site_we_built_gets_a_robots_txt_with_no_address_in_it():
    out, notes = fixed(site_with("<p>x</p>", css="p{x:1}"))
    robots = next(x for x in out if x.path == ROBOTS)
    assert robots.content == ROBOTS_TEXT == "User-agent: *\nAllow: /\n"
    assert "http" not in robots.content and "Sitemap" not in robots.content
    assert "added robots.txt" in notes


def test_an_existing_robots_txt_is_kept_and_a_site_without_base_css_gets_none():
    mine = f("robots.txt", "User-agent: *\nDisallow: /private/\n")
    out, _ = fixed(site_with("<p>x</p>") + [mine])
    assert [x.content for x in out if x.path == ROBOTS] == [mine.content]
    plain = [f("index.html", html("<p>x</p>")), f("styles.css", "")]
    assert not any(x.path == ROBOTS for x in fixed(plain)[0])
