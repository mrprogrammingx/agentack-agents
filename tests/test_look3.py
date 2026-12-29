"""The header, buttons, lone sentence and footer phone of new sites (agent/look.py, agent/design/styles/look3.css)."""

import pytest

from agent import look, states
from agent.design import styles
from agent.pipeline import base_css
from agent.schemas import SiteFile

PHOTO = '<div><img src="a.webp" alt="a"></div>'


def test_one_sentence_beside_a_photo_is_said_large_and_more_than_one_block_is_not():
    out = look.one_sentence_large(f'<div class="split split--bleed"><div>\n <p>It all comes from time.</p>\n </div>{PHOTO}</div>')
    assert '<p class="big-words">' in out and look.one_sentence_large(out) == out
    for words in ("<h2>Time</h2><p>It all comes from time.</p>", "<p>One.</p><p>Two.</p>", "<p>" + "long " * 50 + "</p>"):
        html = f'<div class="split"><div>{words}</div>{PHOTO}</div>'
        assert look.one_sentence_large(html) == html


ROW = '<li><span class="icon"><svg viewBox="0 0 24 24"><path d="{2}"/></svg></span><a href="{0}"><bdi dir="ltr">{1}</bdi></a></li>'


def footer(*rows):
    return f'<footer class="site-footer"><ul class="contact-list">{"".join(rows)}</ul></footer>'


def test_one_number_stands_once_with_both_ways():
    out = look.one_number(footer(ROW.format("https://wa.me/37477393112", "+374 77 393 112", "M1"), ROW.format("tel:+37477393112", "+374 77 393 112", "M2")))
    assert out.count("<li>") == 1 and out.count("+374 77 393 112") == 1 and 'href="tel:+37477393112"' in out
    assert 'class="contact-also" href="https://wa.me/37477393112"' in out and "WhatsApp" in out and look.one_number(out) == out
    two = footer(ROW.format("https://wa.me/37411111111", "+374 11 111 111", "M1"), ROW.format("tel:+37477393112", "+374 77 393 112", "M2"))
    assert look.one_number(two) == two


def test_a_header_without_a_button_gets_one_for_computers():
    page = '<header class="site-header"><div class="container"><a class="brand">B</a></div></header><section class="hero"><a class="button" href="#menu">See the menu</a></section>'
    out = look.header_button(page)
    assert '<a class="button button--header" href="#menu">See the menu</a></div></header>' in out and look.header_button(out) == out


def test_only_new_sites_get_the_new_header_and_buttons():
    assert styles.look_of([base_css("local", 3)]) == 3 and styles.look_of([base_css("local", 2)]) == 2
    assert "look 3" not in styles.css("local", 2) and "--button-shape: 999px" in styles.css("local", 3)


NAMES = {"en": ("The Old Lakeside Bakery and Coffee House", ["Menu", "Opening hours", "Find us", "Our story", "Catering", "Questions"], "WhatsApp"),
         "hy": ("Երևանի հին թոնրի հացատուն և սրճարան", ["Ճաշացանկ", "Աշխատանքային ժամեր", "Ինչպես գտնել", "Մեր մասին", "Պատվերներ", "Հարցեր"], "Զանգահարել"),
         "ru": ("Старая пекарня и кофейня у озера", ["Меню", "Часы работы", "Как нас найти", "О пекарне", "Заказы", "Вопросы"], "Позвонить"),
         "ar": ("مخبز البحيرة القديم ومقهى الصباح", ["قائمة الطعام", "ساعات العمل", "موقعنا", "قصتنا", "الطلبات", "الأسئلة"], "اتصل بنا")}
_BOX = """() => { const h = document.querySelector('.site-header'), r = (e) => e.getBoundingClientRect();
  const parts = [...h.querySelectorAll('.brand, .site-nav a, .button')].map(r);
  return { height: r(h).height, out: parts.some((p) => p.left < -1 || p.right > innerWidth + 1), links: new Set([...h.querySelectorAll('.site-nav a')].map((a) => Math.round(r(a).top))).size,
    over: parts.some((a, i) => parts.some((b, j) => i < j && a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1)) }; }"""


@pytest.mark.parametrize("style", styles.STYLES)
def test_real_the_header_is_one_slim_row_and_never_overlaps(style):
    from playwright.sync_api import sync_playwright

    from agent import render

    with sync_playwright() as p:
        browser = p.chromium.launch(args=render.BROWSER_ARGS)
        for lang, (name, links, call) in NAMES.items():
            for count, width in ((3, 1440), (6, 1440), (6, 1024), (3, 768)):
                nav = "".join(f'<li><a href="#a">{t}</a></li>' for t in links[:count])
                html = (f'<!doctype html><html lang="{lang}" dir="{"rtl" if lang == "ar" else "ltr"}"><head><link rel="stylesheet" href="base.css"></head><body><header class="site-header">'
                        f'<div class="container"><a class="brand" href="index.html">{name}</a><nav class="site-nav"><ul>{nav}</ul></nav><a class="button" href="#a">{call}</a></div></header></body></html>')
                files = {f.path: f for f in (SiteFile(path="index.html", content=html), base_css(style, 3))}
                page = browser.new_page(viewport={"width": width, "height": 800})
                page.route("**/*", lambda route: render._serve(route, files))
                page.goto(render._ORIGIN + "index.html")
                box = page.evaluate(_BOX)
                page.close()
                where = f"{style} {lang} {count} links at {width}: {box}"
                assert not box["out"] and not box["over"], where
                if count == 3 and width == 1440:
                    assert 60 <= box["height"] <= 76 and box["links"] == 1, where
                elif width == 1440:
                    assert box["height"] <= 90, where
                else:
                    assert box["height"] <= 130, where
        browser.close()
