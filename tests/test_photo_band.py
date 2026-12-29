"""A photo with big words on it, the check for strips and empty sections, and one header button that repeats nothing."""

from agent import look, render
from agent.pipeline import base_css
from agent.schemas import SiteFile

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
# What the builder wrote for a live bakery: the wrapper fills its positioned parent, which the scroll animation made the container.
BROKEN = """<section class="section section--statement" aria-label="Good bread takes time"><div class="container">
  <div class="statement-photo-wrap"><img class="statement-photo" src="images/a.png" width="1280" height="853" alt="Croissants" loading="lazy"></div>
  <div class="statement-words reveal"><p class="big-words">Good bread takes time.</p></div>
</div></section>"""
CSS = """.section--statement { position: relative; overflow: hidden; min-height: 60vh; display: flex; align-items: flex-end; }
.statement-photo-wrap { position: absolute; inset: 0; overflow: hidden; }
.statement-photo { width: 100%; height: 110%; object-fit: cover; display: block; }
.statement-words { position: relative; width: 100%; padding: 4rem 2rem; background: linear-gradient(to top, rgba(0,0,0,.9), transparent); }
.other { color: red; }
"""


def site(body, css=""):
    html = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>T</title><link rel="stylesheet" href="base.css"><link rel="stylesheet" href="styles.css"></head><body><main id="main">'
            f'<section class="section"><div class="container"><h1>Bread</h1></div></section>{body}'
            '<section class="section"><div class="container"><p>' + "Fresh bread every day. " * 60 + "</p></div></section></main></body></html>")
    return [SiteFile(path="index.html", content=html), base_css("local", 3), SiteFile(path="styles.css", content=css or ":root{}"),
            SiteFile(path="images/a.png", content=PNG, encoding="base64")]


def heights(files, selector):
    from playwright.sync_api import sync_playwright

    served = {f.path: f for f in files}
    out = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for width in (1440, 390):
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.route("**/*", lambda route: render._serve(route, served))
            page.goto(render._ORIGIN + "index.html", wait_until="load")
            page.evaluate("document.querySelector('%s').scrollIntoView()" % selector)
            out.append(page.evaluate("""s => { const e = document.querySelector(s), i = e.querySelector('img').getBoundingClientRect(),
                r = e.getBoundingClientRect(); return [i.width / r.width, i.height / r.height, r.height]; }""", selector))
        browser.close()
    return out


def test_real_the_scroll_animation_is_no_frame_for_a_full_photo():
    for wide, tall, height in heights(site(BROKEN, CSS), ".section--statement"):
        assert wide > .99 and tall > .99 and height > 300


def test_real_the_ready_class_fills_its_band():
    body = ('<section class="photo-words"><img src="images/a.png" width="1280" height="853" alt="Croissants">'
            '<div class="container"><p class="big-words">Good bread takes time.</p></div></section>')
    for wide, tall, height in heights(site(body), ".photo-words"):
        assert wide > .99 and tall > .99 and height >= 350


def test_a_hand_made_photo_section_becomes_the_ready_one():
    html, css = look.ready_photo_words(f"<main>{BROKEN}</main>", CSS)
    assert 'class="photo-words"' in html and "statement" not in html and "Good bread takes time." in html and "images/a.png" in html
    assert "statement" not in css and ".other { color: red; }" in css
    assert look.ready_photo_words(html, css) == (html, css)
    split = '<section class="section"><div class="container"><div class="split"><div><p>Hi</p></div><img src="a.png" alt=""></div></div></section>'
    assert look.ready_photo_words(split, CSS) == (split, CSS)


def test_real_a_thin_strip_and_an_empty_section_are_found_and_put_right(real_browser):
    strip = '<section class="section thin"><div class="container"><img src="images/a.png" alt="x" style="width:100%;height:120px"></div></section>'
    hollow = '<section class="section hollow" style="min-height:700px"><div class="container"><p>One line.</p></div></section>'
    for body, word in ((strip, "thin strip"), (hollow, "mostly empty")):
        files = site(body)
        found = render.check_pages(files)
        assert any(word in i.detail for i in found), (word, [i.detail for i in found])
        drawn = render.check_and_fix_pages(files)
        assert not any(word in i.detail for i in drawn.issues), drawn.issues
    assert not any("strip" in i.detail or "mostly empty" in i.detail for i in render.check_pages(site("")))


def header(button, *links):
    lis = "".join(f'<li><a href="{h}">{t}</a></li>' for h, t in links)
    return (f'<header class="site-header"><div class="container"><a class="brand" href="index.html">C</a><nav class="site-nav"><ul>{lis}</ul></nav>'
            f'{button}</div></header><main><section class="hero"><a class="button" href="#menu">See the menu</a></section></main>')


NAV = (("#menu", "Menu"), ("#visit", "Visit"))
OWN = '<a class="button button--header" href="#menu">Menu</a>'


def test_the_header_button_never_repeats_a_link():
    assert "button--header" not in look.header_button(header(OWN, *NAV))
    assert "button--header" not in look.header_button(header("", *NAV))
    for extra, href, label in (('<a href="https://wa.me/37400000000">w</a><a href="tel:+37400000000">c</a>', "https://wa.me/37400000000", "WhatsApp"),
                               ('<a href="tel:+37400000000">c</a>', "tel:+37400000000", "Call"),
                               ('<a href="https://maps.google.com/?q=x">m</a>', "https://maps.google.com/?q=x", "Find us")):
        out = look.header_button(header(OWN, *NAV) + extra)
        assert f'<a class="button button--header" href="{href}">{label}</a>' in out and ">Menu</a></div></header>" not in out
        assert look.header_button(out) == out
    kept = '<a class="button button--header" href="https://x.example/book">Book</a>'
    assert kept in look.header_button(header(kept, *NAV))


def test_a_button_somebody_asked_for_is_no_fact_and_nothing_is_put_back_twice():
    """A live test build showed "Find us." five times where the opening hours belong."""
    from agent import facts
    from agent.schemas import OwnerFact

    page = [SiteFile(path="index.html", content='<main><section class="section"><div class="container"><div class="visit"><p>Come in.</p></div></div></section></main>')]
    button = OwnerFact(kind="feature", said="a 'Find us' button", label="Find us button")
    assert facts.restore(page, [button])[0] == page
    asked = OwnerFact(kind="contact", said='a "Find us" button', label="Find us")
    assert facts.restore(page, [asked])[0] == page
    nameless = OwnerFact(kind="contact", said="we answer on Facebook", label="Message us on Facebook")
    after = page
    for _ in range(3):
        after, _ = facts.restore(after, [nameless.model_copy()])
    assert after[0].content.count("Message us on Facebook.") == 1
    dogs = OwnerFact(kind="feature", said="dogs are welcome", label="Dogs welcome")
    once, _ = facts.restore(page, [dogs])
    twice, _ = facts.restore(once, [dogs.model_copy()])
    assert once[0].content.count("Dogs welcome.") == 1 and twice[0].content.count("Dogs welcome.") == 1
