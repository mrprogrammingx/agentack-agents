"""Fixes from the Yerevan Blooms review: icons, dead messaging links, owner notes, phone layout. No network."""

from datetime import date

from agent import checks
from agent.autofix import autofix
from agent.design.icons import ICONS, svg
from agent.pipeline import base_css
from agent.quality import check_quality
from agent.schemas import SiteFile
from tests.fakes import FONTS

TODAY = date(2026, 12, 5)


def page(body: str) -> SiteFile:
    html = (f'<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width">'
            f'<link rel="stylesheet" href="{FONTS}"></head><body>{body}</body></html>')
    return SiteFile(path="index.html", content=html, encoding="utf8")


def issues(body: str):
    return [i.detail for i in check_quality([page(body)], today=TODAY)]


def test_every_icon_is_a_valid_svg():
    import xml.dom.minidom

    for name in ICONS:
        xml.dom.minidom.parseString(svg(name))


def test_named_icons_are_drawn_from_the_set_and_pass():
    # A site we build always has base.css (it sizes the icons); autofix links it on the page.
    files, notes = autofix([page('<span data-icon="phone"><svg><path d="M0 0"/></svg></span>'), base_css()],
                           site_name="X", logos=set(), uploaded=set(), today=TODAY)
    out = files[0].content
    assert ICONS["phone"] in out and 'class="icon"' in out and 'd="M0 0"' not in out
    assert '<link rel="stylesheet" href="base.css">' in out
    assert "drew the icons from our set" in notes and "linked base.css" in notes
    assert check_quality(files, today=TODAY) == []


def test_hand_drawn_or_unknown_icons_are_reported():
    found = issues('<span class="icon"><svg><path d="M1 1"/></svg></span><span class="icon" data-icon="unicorn"></span>')
    assert any("drawn by hand" in d and "unicorn" in d for d in found)


def test_messaging_links_without_a_number_are_dead():
    for href in ("https://wa.me/", "https://api.whatsapp.com/", "https://api.whatsapp.com/send?text=hi", "https://t.me/"):
        assert any("no number" in d for d in issues(f'<a class="button" href="{href}">Reserve</a>')), href
    for href in ("https://wa.me/37491000000", "https://api.whatsapp.com/send?phone=37491000000", "https://t.me/yerevanblooms"):
        assert issues(f'<a href="{href}">Write</a>') == [], href


def test_notes_about_missing_numbers_are_placeholders():
    text = "<p>The WhatsApp number is not yet configured. Contact us to reserve.</p>"
    assert any("placeholder" in i.detail for i in checks.check_site([page(text)]))


def test_base_css_keeps_phones_from_scrolling_sideways_and_sizes_loose_svgs():
    css = base_css().content
    assert "overflow-x: clip" in css and "overflow-x: hidden" in css
    assert "svg:not([width]):not([height])" in css
    assert ".nav-toggle:checked ~ .site-nav" in css and "position: relative !important" in css
    assert ".card .button { margin-top: auto; align-self: flex-start; }" in css
