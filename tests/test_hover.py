"""Pointing at, tabbing to and pressing a link or button never hides its words (a live dark bakery: cream on cream)."""

import re

import pytest

from agent import finish, states
from agent.contrast_fix import ratio
from agent.design import styles
from agent.pipeline import base_css
from agent.schemas import SiteFile

DARK = "--bg:#1e120d; --surface:#2a1a14; --tint:#f5ebe0; --ink:#f5ede0; --muted:#c4a98e; --accent:#b05a26; --on-accent:#fff8f2; --dark:#2a1a14; --on-dark:#f5ede0; --on-dark-muted:#c4a98e"
LIGHT = "--bg:#fbf8f3; --surface:#ffffff; --tint:#2b2420; --ink:#2b2420; --muted:#6b5f57; --accent:#a4581f; --on-accent:#ffffff; --dark:#2b2420; --on-dark:#fbf8f3; --on-dark-muted:#d9cfc6"


def token(css, name):
    return re.findall(rf"--{name}\s*:\s*(#[0-9a-fA-F]{{3,6}})", css)[-1]


@pytest.mark.parametrize("palette", [DARK, LIGHT])
def test_a_tint_the_text_cannot_be_read_on_is_corrected(palette):
    files = [base_css("local", 2), SiteFile(path="styles.css", content=f":root {{ {palette}; }}")]
    out = finish.sure_tint(files)
    css = out[1].content
    assert ratio(token(css, "tint"), token(css, "ink")) >= 4.5
    assert finish.sure_tint(out) == out


def test_a_good_tint_and_a_tint_never_set_on_a_light_site_stay():
    for own in (":root { --tint:#efe6d8; --ink:#2b2420 }", ":root { --accent:#a4581f }"):
        files = [base_css("local", 2), SiteFile(path="styles.css", content=own)]
        assert finish.sure_tint(files) == files
    dark = [base_css("local", 2), SiteFile(path="styles.css", content=":root { --bg:#111111; --ink:#eeeeee }")]  # base.css's own light tint
    assert ratio(token(finish.sure_tint(dark)[1].content, "tint"), "#eeeeee") >= 4.5


def page(palette, style, extra=""):
    html = ('<!doctype html><html lang="en"><head><link rel="stylesheet" href="base.css"><link rel="stylesheet" href="styles.css"></head><body>'
            '<header class="site-header"><div class="container"><a class="brand" href="index.html">Crumb</a><nav class="site-nav"><ul><li><a href="#a">Find us</a></li>'
            '<li><a href="index.html" aria-current="page">Home</a></li></ul></nav><a class="button" href="#a">Call</a></div></header><main id="main">'
            '<section class="section" id="a"><div class="container"><p><a href="#a">a link</a></p><div class="actions"><a class="button" href="#a">Menu</a>'
            '<a class="button button--ghost" href="#a">Hours</a></div></div></section><section class="section section--tint"><div class="container"><a href="#a">in a tint</a></div></section>'
            '<section class="section section--dark"><div class="container"><a href="#a">in the dark</a><a class="button button--ghost" href="#a">More</a></div></section></main>'
            '<footer class="site-footer"><div class="container"><a href="#a">footer link</a></div></footer></body></html>')
    return [SiteFile(path="index.html", content=html), base_css(style, 3), SiteFile(path="styles.css", content=f":root {{ {palette}; }}{extra}")]


@pytest.mark.parametrize("style", styles.STYLES)
@pytest.mark.parametrize("palette", [DARK, LIGHT])
def test_real_every_state_is_readable_in_every_style(style, palette):
    files = finish.sure_tint(page(palette, style))
    assert states.failures(files, ["index.html"]) == []


def test_real_a_hover_that_hides_its_words_is_taken_back():
    files = page(DARK, "local", "\n.site-nav a:hover { background: #f5ede0 }\n.button:hover { color: #b05a26 }")
    assert states.failures(files, ["index.html"])
    assert states.failures(states.fix(files, ["index.html"]), ["index.html"]) == []
