"""The drawn-page check, second set: unreadable text (contrast, text on a photo without a shade), an icon
not centred in its box, and headlines that break badly. Tests named test_real_* use the real_browser
fixture (skipped where Chromium can't take a screenshot)."""

from agent import render
from agent.quality import BROKEN
from tests.test_drawn_page import details, f, html, measured, real_site

# ---- what counts as broken (no browser) ----------------------------------------------------------


def low(where="h2.title", fg="#1b2a4a", bg="#0d0f14", ratio=1.3, need=4.5, text="Our services"):
    return {"where": where, "fg": fg, "bg": bg, "ratio": ratio, "need": need, "text": text}


def test_low_contrast_text_names_the_element_and_both_colours():
    found = [d for d, _ in render.contrast_problems(measured(contrast=[low()]))]
    assert len(found) == 1
    assert "h2.title" in found[0] and "#1b2a4a" in found[0] and "#0d0f14" in found[0]
    assert "1.3:1" in found[0] and "4.5:1" in found[0] and "Our services" in found[0]


def test_text_on_a_photo_without_a_shade_is_named():
    found = render.problems(measured(photo_text=[{"where": "h1 in section.hero", "text": "Welcome"}]), "phone")
    assert len(found) == 1 and "h1 in section.hero" in found[0] and "photo" in found[0] and "overlay" in found[0]


def test_an_off_centre_icon_is_named():
    found = render.problems(measured(offcentre=[{"where": "svg in span.icon", "dx": 30, "dy": 0}]), "desktop")
    assert len(found) == 1 and "icon not centred" in found[0] and "span.icon" in found[0]


def test_only_contrast_below_3_to_1_blocks_publishing(monkeypatch):
    def fake_draw(files, pages):
        return [(p, "desktop", measured(contrast=[low(where="a.button", ratio=3.74), low(where="p.foot", ratio=1.0)],
                                        photo_text=[{"where": "h2.over", "text": "x"}])) for p in pages]

    monkeypatch.setattr(render, "_draw", fake_draw)
    found = {i.detail.split(" (")[0].split(": ")[-1]: i.category for i in render.check_pages([f("index.html", html())])}
    assert found == {"a.button": "quality", "p.foot": BROKEN, "h2.over": BROKEN}


def test_the_faintest_text_is_reported_first(monkeypatch):
    many = [low(where=f"p.t{i}", ratio=4.0 - i / 2) for i in range(6)]
    monkeypatch.setattr(render, "_draw", lambda files, pages: [(p, "desktop", measured(contrast=many)) for p in pages])
    found = render.check_pages([f("index.html", html())])
    assert ["p.t5" in found[0].detail, "p.t4" in found[1].detail, "p.t3" in found[2].detail] == [True] * 3


def test_at_most_three_unreadable_texts_per_page_and_the_same_one_once(monkeypatch):
    many = [low(where=f"p.t{i}") for i in range(6)]

    def fake_draw(files, pages):
        return [(p, size, measured(contrast=many)) for p in pages for size in ("desktop", "phone")]

    monkeypatch.setattr(render, "_draw", fake_draw)
    found = render.check_pages([f("index.html", html())])
    assert len(found) == 3 and all(i.category == BROKEN for i in found)  # 1.3:1 blocks


# ---- a real browser --------------------------------------------------------------------------------

DARK_SECTION = (
    '<section class="section section--dark"><div class="container">'
    '<h2 class="title">خدمات ما</h2><p>متن روشن و خوانا.</p></div></section>'
)


def contrast_found(found):
    return [d for d in found if "hard to read" in d]


def test_real_dark_text_on_a_dark_section_is_caught(real_browser):
    found = details(real_site(DARK_SECTION, css=":root{--dark:#0d0f14}.title{color:#1b2a4a}"))
    hits = contrast_found(found)
    assert hits and "h2.title" in hits[0] and "#1b2a4a" in hits[0] and "#0d0f14" in hits[0]


def test_real_readable_dark_section_passes(real_browser):
    assert contrast_found(details(real_site(DARK_SECTION, css=":root{--dark:#0d0f14}"))) == []


def test_real_semi_transparent_background_is_blended(real_browser):
    # Grey text on a half-transparent black box over white: about #808080, so grey text fails.
    body = '<div class="box"><p class="t">Grey on grey</p></div>'
    found = details(real_site(body, css=".box{background:rgba(0,0,0,.5)}.t{color:#777}"))
    assert any("p.t" in d for d in contrast_found(found))


def test_real_large_text_needs_only_3_to_1(real_browser):
    # #949494 on white is about 3.0:1: fine for a 32 px heading, not for body text.
    body = '<h2 class="big">Large</h2><p class="small">Small</p>'
    found = contrast_found(details(real_site(body, css=".big{font-size:32px;color:#8f8f8f}.small{color:#8f8f8f}")))
    assert any("p.small" in d for d in found) and not any("h2.big" in d for d in found)


PHOTO = "images/p.png"


def photo_file():
    import base64
    import io

    from PIL import Image

    from agent.schemas import SiteFile

    out = io.BytesIO()
    Image.new("RGB", (400, 300), (200, 180, 150)).save(out, "PNG")
    return SiteFile(path=PHOTO, content=base64.b64encode(out.getvalue()).decode(), encoding="base64")


def test_real_text_on_a_photo_with_the_hero_shade_passes(real_browser):
    body = (f'<section class="hero hero--photo"><img class="hero__bg" src="{PHOTO}" alt="">'
            '<div class="container"><h1>Welcome</h1></div></section>')
    assert [d for d in details(real_site(body) + [photo_file()]) if "photo" in d] == []


def test_real_text_on_a_photo_without_a_shade_is_caught(real_browser):
    body = (f'<section class="banner"><img class="bg" src="{PHOTO}" alt="">'
            '<h2 class="over">On the photo</h2></section>')
    css = (".banner{position:relative;min-height:300px}.bg{position:absolute;inset:0;width:100%;height:100%;"
           "object-fit:cover}.over{position:relative;color:#fff}")
    found = details(real_site(body, css=css) + [photo_file()])
    assert any("photo" in d and "h2.over" in d for d in found)


def test_real_text_on_a_background_image_with_a_gradient_overlay_passes(real_browser):
    body = '<section class="banner"><h2 class="over">On the photo</h2></section>'
    css = (f".banner{{background:linear-gradient(rgba(0,0,0,.55),rgba(0,0,0,.55)),url({PHOTO}) center/cover;"
           "min-height:300px}.over{color:#fff}")
    assert [d for d in details(real_site(body, css=css) + [photo_file()]) if "photo" in d or "hard to read" in d] == []


def test_real_text_on_a_background_image_without_overlay_is_caught(real_browser):
    body = '<section class="banner"><h2 class="over">On the photo</h2></section>'
    css = f".banner{{background:url({PHOTO}) center/cover;min-height:300px}}.over{{color:#fff}}"
    assert any("photo" in d and "h2.over" in d for d in details(real_site(body, css=css) + [photo_file()]))


# ---- icon in a button ------------------------------------------------------------------------------

def test_real_icon_inside_a_button_is_centred_and_plain(real_browser):
    body = ('<a class="button" href="#c"><span class="icon" data-icon="phone"></span>تماس بگیرید</a>')
    assert [d for d in details(real_site(body)) if "icon" in d] == []


def test_real_an_icon_pushed_off_centre_in_its_box_is_caught(real_browser):
    body = '<ul class="feature-list"><li><span class="icon" data-icon="phone"></span><div>x</div></li></ul>'
    css = ".icon{place-items:start !important}"
    found = details(real_site(body, css=css))
    assert any("icon not centred" in d for d in found)


# ---- headlines -------------------------------------------------------------------------------------

def test_real_a_two_part_persian_headline_breaks_into_balanced_lines(real_browser):
    """The headline from the Yerevan dentist site: with text-wrap: balance (base.css) the second line
    is not a single word left alone."""
    from playwright.sync_api import sync_playwright

    from agent.pipeline import base_css

    page_html = (
        '<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8"><style>'
        + base_css().content
        + '</style></head><body><section class="hero"><div class="container">'
        '<h1 id="h">لبخندی سالم، تجربه‌ای آرام و بی‌دغدغه</h1></div></section></body></html>'
    )
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.set_content(page_html)
            widths = page.evaluate(
                """() => {
                  const h = document.getElementById('h'), r = document.createRange();
                  r.selectNodeContents(h);
                  const lines = new Map();
                  for (const b of r.getClientRects()) {
                    const k = Math.round(b.top);
                    lines.set(k, (lines.get(k) || 0) + b.width);
                  }
                  return [...lines.values()];
                }"""
            )
        finally:
            browser.close()
    assert len(widths) >= 2  # it does wrap at phone size
    assert min(widths) / max(widths) > 0.5, widths


# ---- base.css: text in dark places takes the light colours -------------------------------------------

def test_base_css_gives_text_in_the_footer_and_dark_sections_the_light_colours():
    import re

    from agent.pipeline import base_css

    css = re.sub(r"\s+", " ", base_css().content)
    for place in (".site-footer", ".section--dark"):
        assert re.search(re.escape(place) + r" \.brand[^{]*\{[^}]*color: var\(--on-dark\)", css), place
        for cls in (".muted", ".lead", ".eyebrow"):
            assert re.search(re.escape(place) + " " + re.escape(cls) + r"[^{]*\{[^}]*color: var\(--on-dark-muted\)", css) or (
                cls == ".lead" and ".section--dark .lead { color: var(--on-dark-copy)" in css), (place, cls)


def test_real_a_plain_brand_and_muted_text_in_the_footer_are_readable(real_browser):
    body = ('<footer class="site-footer"><div class="container"><div class="brand">Smile</div>'
            '<p class="muted">Yerevan</p><p class="eyebrow">Open daily</p></div></footer>'
            + DARK_SECTION.replace("<h2", '<p class="brand">Smile</p><p class="eyebrow">Why us</p><h2'))
    assert contrast_found(details(real_site(body))) == []


def test_real_muted_text_in_a_card_inside_a_dark_section_keeps_the_card_colours(real_browser):
    body = ('<section class="section section--dark"><div class="container"><div class="card">'
            '<p class="eyebrow">Price</p><h3>Cleaning</h3><p class="muted">30 minutes</p><p class="lead">Gentle</p>'
            '</div></div></section>')
    assert contrast_found(details(real_site(body))) == []
