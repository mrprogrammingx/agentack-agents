"""Fixes from the shop redesign screenshots: the phone menu cut "Contact" off at 390 px (it was one row that scrolled
sideways), the footer listed fewer pages than the menu, and the contact section repeated the order band's buttons
right under it. Tests named test_real_* use Chromium (skipped where it can't take a screenshot): run them in the
server image."""

import re

import pytest

from agent import autofix, render, structure
from agent.pipeline import base_css
from agent.schemas import SiteFile
from tests import shop_redesign_pages as pages
from tests.test_site_fixes_4 import en_page, f, fixed

PHONE = (("phone", 390, 844),)
TG = "https://t.me/example"
TEL = "tel:+37410000000"

# ---- 1. every menu link seen whole on a phone ----------------------------------------------------------------------

BASE = base_css("shop").content


def phone_rules() -> str:
    start = BASE.index("@media (max-width: 640px) {\n  .site-header { position: relative")
    return BASE[start:BASE.index("\n}\n", start)]


def test_the_phone_menu_stacks_and_never_scrolls_or_hides_links():
    rules = phone_rules()
    nav = rules[rules.index(".site-header .site-nav ul {"):][:600]
    assert "flex-direction: column !important" in nav and "overflow: visible !important" in nav
    assert "overflow-x: auto" not in nav
    assert "min-height: 48px" in rules  # one link per row, each a full tap target


def test_a_cut_menu_link_is_broken_and_named():
    found = render.problems({"width": 390, "height": 844, "scroll_width": 390, "icons": [], "covers": [], "fixed": [],
                             "wide": [], "black": 0.0, "nav_cut": [{"text": "Contact", "seen": 31, "w": 78}]}, "phone")
    assert found == ['a menu link is cut off at phone size (390 px wide): "Contact" shows 31 of its 78 px; every menu '
                     "link must be seen whole (base.css stacks the menu on phones, one link per row: don't make it one row that scrolls "
                     "or hides what overflows)"]


def nav(*names: str) -> str:
    return ('<nav class="site-nav" aria-label="Main"><ul>'
            + "".join(f'<li><a href="#s{i}">{n}</a></li>' for i, n in enumerate(names)) + "</ul></nav>")


MENUS = {
    "four-kinds": None,  # the generated shop page itself
    "plain": None,
    "six-long": nav("Home", "What we carry", "How to order", "Delivery and returns", "About us", "Contact"),
    "persian": nav("خانه", "محصولات ما", "نحوه سفارش", "ارسال", "درباره ما", "تماس"),
}


def menu_site(name: str, toggle: bool = True) -> list[SiteFile]:
    if name == "four-kinds":
        return pages.kinds_site()
    if name == "plain":
        return pages.plain_site()
    page = en_page('<section class="hero"><div class="container"><h1>Small shop</h1><p>Hello.</p></div></section>',
                   MENUS[name] + f'<a class="button" href="{TG}">Order</a>')
    if name == "persian":
        page = page.replace('<html lang="en">', '<html lang="fa" dir="rtl">')
    if toggle:
        page = autofix.menu_toggle(page, "fa" if name == "persian" else "en")
    return [f("index.html", page), base_css("shop")]


def drawn_phone(files: list[SiteFile], monkeypatch) -> dict:
    monkeypatch.setattr(render, "VIEWPORTS", PHONE)
    [(_, _, data)] = render._draw(files, ["index.html"])
    return data


LINKS = """() => [...document.querySelectorAll('.site-header nav a')].map((a) => {
  const r = a.getBoundingClientRect(); return [a.textContent.trim(), r.left, r.right, r.width]; })"""


@pytest.mark.parametrize("name", MENUS)
def test_real_every_menu_link_is_seen_whole_at_390(real_browser, monkeypatch, name):
    from playwright.sync_api import sync_playwright

    files = menu_site(name)
    data = drawn_phone(files, monkeypatch)
    assert data["nav_cut"] == [] and data["scroll_width"] <= 390
    assert not [p for p in render.problems(data, "phone") if "menu link" in p]
    served = {x.path: x for x in files}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=render.BROWSER_ARGS)
        try:
            tab = browser.new_page(viewport={"width": 390, "height": 844})
            tab.route("**/*", lambda route: render._serve(route, served))
            tab.goto(render._ORIGIN + "index.html")
            tab.click(".nav-toggle__button")  # the menu opens from its button on phones
            links = tab.evaluate(LINKS)
        finally:
            browser.close()
    assert len(links) >= 3
    assert all(left >= 0 and right <= 390 and width > 20 for _, left, right, width in links), links


def test_real_a_menu_made_to_scroll_sideways_is_caught(real_browser, monkeypatch):
    files = menu_site("six-long", toggle=False)  # shown without opening it, as on a page made before the menu button
    files = [f("index.html", files[0].content.replace(
        "</head>", "<style>.site-nav.site-nav ul{flex-direction:row!important;flex-wrap:nowrap!important;"
                   "overflow-x:auto!important}</style></head>")),
        files[1]]
    data = drawn_phone(files, monkeypatch)
    assert data["nav_cut"] and data["nav_cut"][0]["seen"] < data["nav_cut"][0]["w"]
    assert any("a menu link is cut off" in p for p in render.problems(data, "phone"))


# ---- 2. the footer lists the same pages as the menu ----------------------------------------------------------------

MENU = ('<nav class="site-nav"><ul><li><a href="index.html" aria-current="page" class="active">Home</a></li>'
        '<li><a href="#carry">What we carry</a></li><li><a href="#how">How to order</a></li>'
        f'<li><a href="#contact">Contact</a></li><li><a class="button" href="{TG}">Order</a></li></ul></nav>')


def footer(items: str, contact: bool = True) -> str:
    card = (f'<div><h3>Contact</h3><ul class="contact-list"><li><a href="{TG}">@example on Telegram</a></li></ul></div>'
            if contact else "")
    return (f'<footer class="site-footer"><div class="container"><nav aria-label="Footer"><h3>Pages</h3><ul>{items}</ul>'
            f'</nav>{card}</div></footer>')


def page_with(foot: str) -> str:
    body = '<section class="section" id="how"><div class="container"><h2>How</h2></div></section>'
    return en_page(body, MENU).replace("</body>", foot + "</body>")


def footer_links(html: str) -> list[tuple[str, str]]:
    ul = structure.footer_pages(html)
    return [(a.attrs["href"], structure.text_of(html, a)) for a in ul.walk() if a.tag == "a"]


def test_a_short_footer_gets_every_menu_link_in_the_menus_order():
    html = page_with(footer('<li><a href="index.html">Home</a></li><li><a href="privacy.html">Privacy</a></li>'))
    out = structure.same_footer_pages(html, "index.html")
    assert footer_links(out) == [("index.html", "Home"), ("#carry", "What we carry"), ("#how", "How to order"),
                                 ("#contact", "Contact"), ("privacy.html", "Privacy")]  # its own extra link stays
    ul = out[out.index('<nav aria-label="Footer">'):]
    assert "aria-current" not in ul and "active" not in ul and "button" not in ul  # not the menu's state or its button
    assert structure.same_footer_pages(out, "index.html") == out  # once is enough
    assert structure.footer_pages_problems([f("index.html", out)]) == []


def test_the_footer_problem_names_the_missing_pages():
    html = page_with(footer('<li><a href="index.html">Home</a></li><li><a href="index.html#how">How</a></li>'))
    [issue] = structure.footer_pages_problems([f("index.html", html)])
    assert issue.category == "quality" and '"What we carry", "Contact"' in issue.detail
    assert '"How to order"' not in issue.detail  # index.html#how is #how on the home page


def test_a_footer_with_no_list_of_pages_and_the_contact_list_are_left_alone():
    html = page_with('<footer class="site-footer"><div class="container"><ul class="contact-list">'
                     f'<li><a href="{TG}">Telegram</a></li><li><a href="{TEL}">Call</a></li></ul></div></footer>')
    assert structure.footer_pages(html) is None
    assert structure.same_footer_pages(html, "index.html") == html
    assert structure.footer_pages_problems([f("index.html", html)]) == []


def test_on_another_page_the_same_links_count_as_the_same():
    menu = MENU.replace('href="#', 'href="index.html#')
    html = en_page("", menu).replace("</body>", footer(
        '<li><a href="/index.html">Home</a></li><li><a href="./index.html#carry">Carry</a></li>'
        '<li><a href="index.html#how">How</a></li><li><a href="index.html#contact">Contact</a></li>') + "</body>")
    assert structure.missing_footer_pages(html, "about.html")[0] == []


def test_autofix_lists_every_menu_page_in_the_footer():
    out, notes = autofix.autofix([f("index.html", page_with(footer('<li><a href="index.html">Home</a></li>'))),
                                  base_css("shop")], site_name="Parcel Corner", logos=set(), uploaded=set(), language="en")
    html = next(x.content for x in out if x.path == "index.html")
    assert [h for h, _ in footer_links(html)] == ["index.html", "#carry", "#how", "#contact"]
    assert "listed every menu page in the footer" in notes


# ---- 3. after the order band, the contact card --------------------------------------------------------------------

BAND = (f'<section class="order-band"><div class="container"><h2>Order on Telegram</h2><p>Write to us.</p>'
        f'<div class="actions"><a class="button" href="{TG}">Order on Telegram</a><a class="button" href="{TEL}">Call us'
        '</a></div></div></section>')
CONTACT = ('<section class="section section--contact" id="contact"><div class="container"><h2>Get in touch</h2>'
           '<p>Write or call us any day.</p><div class="actions">'
           f'<a class="button" href="{TG}" target="_blank" rel="noopener"><span class="icon" data-icon="chat"></span>'
           f'Telegram</a><a class="button button--ghost" href="{TEL}"><span class="icon" data-icon="phone"></span>'
           '<bdi dir="ltr">+374 10 000000</bdi></a></div></div></section>')


def contact_of(html: str) -> str:
    s = structure.contact_section(html)
    return html[s.start:s.end]


def test_the_contact_section_after_the_band_shows_the_contact_list_not_its_buttons():
    html = en_page(BAND + CONTACT)
    assert len(structure.repeated_band_buttons(html)) == 2
    out = autofix.contact_card(html, "en")
    card = contact_of(out)
    assert 'class="button' not in card and '<div class="actions">' not in card
    assert card.count("<li>") == 2 and '<ul class="contact-list">' in card
    assert f'<a href="{TG}" target="_blank" rel="noopener">Telegram: <bdi dir="ltr">@example</bdi></a>' in card
    assert f'<a href="{TEL}"><bdi dir="ltr">+374 10 000000</bdi></a>' in card  # the number as the page wrote it
    assert 'data-icon="chat"' in card and 'data-icon="phone"' in card
    assert "Write or call us any day." in card and out.count("Order on Telegram") == html.count("Order on Telegram")
    assert autofix.contact_card(out, "en") == out and structure.band_repeat_problems([f("index.html", out)]) == []


def test_buttons_join_a_contact_list_the_section_already_has():
    contact = CONTACT.replace('<div class="actions">', '<ul class="contact-list"><li><a href="mailto:hi@example.test">'
                              'hi@example.test</a></li></ul><div class="actions">')
    out = autofix.contact_card(en_page(BAND + contact), "en")
    card = contact_of(out)
    assert card.count('<ul class="contact-list">') == 1 and card.count("<li>") == 3 and 'class="button' not in card


def test_a_button_the_band_lacks_joins_the_card_too():
    # the band has Telegram only; the section's Telegram and WhatsApp both become entries, never half and half
    band = BAND.replace(f'<a class="button" href="{TEL}">Call us</a>', "")
    contact = CONTACT.replace(f'href="{TEL}"', 'href="https://wa.me/37410000000"').replace(
        '<bdi dir="ltr">+374 10 000000</bdi></a>', "WhatsApp</a>")
    out = autofix.contact_card(en_page(band + contact), "en")
    card = contact_of(out)
    assert 'class="button' not in card and card.count("<li>") == 2
    assert 'WhatsApp: <bdi dir="ltr">+37410000000</bdi>' in card


def test_contact_buttons_none_of_which_the_band_has_stay():
    band = BAND.replace(TG, "https://wa.me/37410000001").replace(TEL, "tel:+37410000001")
    html = en_page(band + CONTACT)
    assert autofix.contact_card(html, "en") == html


def test_with_a_section_between_them_the_contact_buttons_stay():
    between = '<section class="section"><div class="container"><h2>Delivery</h2><p>Two days.</p></div></section>'
    html = en_page(BAND + between + CONTACT)
    assert structure.repeated_band_buttons(html) == [] and autofix.contact_card(html, "en") == html


def test_the_repeat_is_a_named_quality_issue():
    [issue] = structure.band_repeat_problems([f("index.html", en_page(BAND + CONTACT))])
    assert issue.category == "quality" and "repeats 2 of the order band's buttons" in issue.detail
    assert 'ul class="contact-list"' in issue.detail


def test_in_persian_the_service_word_is_persian():
    out = autofix.contact_card(en_page(BAND + CONTACT).replace('lang="en"', 'lang="fa"'), "fa")
    assert "تلگرام: <bdi" in contact_of(out)


def test_autofix_shows_the_contact_card_after_the_band():
    out, notes = autofix.autofix([f("index.html", en_page(BAND + CONTACT)), base_css("shop")], site_name="Parcel Corner",
                                 logos=set(), uploaded=set(), language="en")
    html = next(x.content for x in out if x.path == "index.html")
    assert 'class="button' not in contact_of(html) and "contact-list" in contact_of(html)
    assert "showed the contact card after the order band, not its buttons again" in notes
    assert fixed(html) == fixed(fixed(html))


def test_the_generated_shop_shows_the_card_and_a_full_footer():
    files = pages.kinds_site()
    html = next(x.content for x in files if x.path == "index.html")
    assert structure.band_repeat_problems(files) == [] and structure.footer_pages_problems(files) == []
    assert re.search(r'id="contact".*?<ul class="contact-list">', html, re.S)
    assert len(footer_links(html)) == 4
