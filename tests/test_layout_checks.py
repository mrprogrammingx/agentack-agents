"""The drawn-page check, third set: layout. Text covered by another element or cut off by a box that hides
what overflows it, no space between text and the header or a picture, badges and icons outside or against
the edge of their card, and footer columns that don't start at the same height.

The test_real_* tests use the real_browser fixture (skipped where Chromium can't take a screenshot). Each
reproduction page (REPRO_*) is a right-to-left page the way the Builder wrote it: with the base.css before
this change it was reported broken; with the current base.css it passes."""

from agent import render
from agent.schemas import SiteFile
from tests.test_drawn_checks import PHOTO, photo_file
from tests.test_drawn_page import details, measured, real_site

AT = "desktop"

# ---- the words (no browser) ------------------------------------------------------------------------


def test_covered_text_names_the_text_and_what_covers_it():
    found = render.problems(measured(covered=[{"where": "p in div.split__text", "by": "img in div.split__media",
                                               "text": "چرا ما"}]), AT)
    assert len(found) == 1 and found[0].startswith("text is covered by img in div.split__media")
    assert "p in div.split__text" in found[0] and "چرا ما" in found[0]


def test_cut_off_text_names_the_box_that_hides_it():
    found = render.problems(measured(cut=[{"where": "h3 in article.card", "by": "section.section", "px": 172,
                                           "text": "جرم‌گیری"}]), AT)
    assert len(found) == 1 and found[0].startswith("text is cut off by section.section") and "172 px" in found[0]


def test_no_space_names_both_sides():
    found = render.problems(measured(tight=[{"where": "h1 in div.container", "other": "the header"}]), AT)
    assert len(found) == 1 and found[0].startswith("no space between h1 in div.container and the header")


def test_card_problems_and_footer_columns_are_named():
    found = render.problems(measured(
        card_out=[{"where": "span.step-badge", "card": "article.card", "px": 18}],
        card_edge=[{"where": "span.icon", "card": "article.card", "px": 0}],
        footer=[{"low": "nav.footer-nav", "high": "div.footer-brand", "dy": 40}],
    ), AT)
    assert len(found) == 3
    assert "span.step-badge sits 18 px outside its card" in found[0]
    assert "span.icon touches the edge of its card" in found[1]
    assert "footer columns are misaligned" in found[2] and "nav.footer-nav starts 40 px lower" in found[2]


def test_layout_problems_block_publishing(monkeypatch):
    data = measured(covered=[{"where": "p", "by": "img", "text": "x"}], footer=[{"low": "a", "high": "b", "dy": 9}])
    monkeypatch.setattr(render, "_draw", lambda files, pages: [(p, "desktop", data) for p in pages])
    found = render.check_pages([SiteFile(path="index.html", content="<p>x</p>", encoding="utf8")])
    assert len(found) == 2 and {i.category for i in found} == {render.BROKEN}


# ---- reproduction pages (a real browser) ------------------------------------------------------------

HEADER = ('<header class="site-header"><div class="container"><a class="brand" href="index.html">لبخند</a>'
          '<nav class="site-nav"><ul><li><a href="index.html" aria-current="page">خانه</a></li>'
          '<li><a href="#services">خدمات</a></li></ul></nav></div></header>')
TEXT = ("ما در مطب خود با جدیدترین تجهیزات، درمانی آرام و بدون درد را برای همه‌ی اعضای خانواده فراهم می‌کنیم "
        "و هر مراجعه را با دقت و حوصله برنامه‌ریزی می‌کنیم تا با لبخندی مطمئن به خانه برگردید.")
IMG = f'<img src="{PHOTO}" width="400" height="300" alt="مطب">'


def rtl(files: list[SiteFile]) -> list[SiteFile]:
    """The same site as a Persian page: <html lang="fa" dir="rtl">."""
    return [SiteFile(path=x.path, content=x.content.replace('<html lang="en">', '<html lang="fa" dir="rtl">'),
                     encoding=x.encoding) if x.path == "index.html" else x for x in files]


def draw(body: str, css: str = "") -> list[str]:
    return details(rtl(real_site(body, css=css)) + [photo_file()])


def having(found: list[str], *words: str) -> list[str]:
    return [d for d in found if all(w in d for w in words)]


LAYOUT = ("text is covered", "text is cut off", "no space between", "outside its card", "touches the edge",
          "footer columns are misaligned", "sticks out")


def layout(found: list[str]) -> list[str]:
    return [d for d in found if any(w in d for w in LAYOUT)]


# 1. The hero headline against the header: the page's `padding` shorthand took away the hero's space.
REPRO_H1_TOUCHES_HEADER = (
    HEADER + '<main><section class="hero"><div class="container"><h1>لبخند سالم، زندگی بهتر</h1>'
    f'<p class="lead">{TEXT}</p></div></section></main>',
    ".hero{padding:0 1rem;min-height:0}",
)


def test_real_a_hero_headline_against_the_header_passes_with_base_css(real_browser):
    assert layout(draw(*REPRO_H1_TOUCHES_HEADER)) == []


# 2. Text under the photo in a split section: the photo column lifted out of the grid over the text.
REPRO_TEXT_UNDER_PHOTO = (
    '<main><section class="section"><div class="container"><div class="split">'
    f'<div class="split__text"><h2>چرا مطب ما</h2><p>{TEXT}</p></div>'
    f'<div class="split__media">{IMG}</div></div></div></section></main>',
    ".section{position:relative}.split__media{position:absolute;inset-block:0;left:0;width:60%}"
    ".split__media img{width:100%;height:100%;object-fit:cover}",
)


def test_real_text_under_a_photo_in_a_split_passes_with_base_css(real_browser):
    assert layout(draw(*REPRO_TEXT_UNDER_PHOTO)) == []


# 3. A step number hung half outside the top of its card.
CARD = '<article class="card"><span class="step-badge">{n}</span><h3>{t}</h3><p>{TEXT}</p></article>'
STEPS = "".join(CARD.format(n=n, t=t, TEXT=TEXT[:90]) for n, t in (("۱", "پیام بدهید"), ("۲", "وقت بگیرید"),
                                                                     ("۳", "با لبخند بروید")))
REPRO_BADGE_OUTSIDE_CARD = (
    f'<main><section class="section"><div class="container"><div class="grid">{STEPS}</div></div></section></main>',
    ".card{position:relative}.step-badge{position:absolute;top:-18px;right:24px;width:36px;height:36px;"
    "border-radius:50%;background:#0f766e;color:#fff;display:grid;place-items:center}",
)


def test_real_a_badge_outside_its_card_passes_with_base_css(real_browser):
    assert layout(draw(*REPRO_BADGE_OUTSIDE_CARD)) == []


# 4. A fixed-width row of three cards in a section that hides what overflows: the third is cut off.
SERVICES = "".join(f'<article class="card"><h3>{t}</h3><p>{TEXT[:120]}</p></article>'
                   for t in ("معاینه", "ترمیم و زیبایی", "جرم‌گیری"))
REPRO_THIRD_CARD_CUT_OFF = (
    f'<main><section class="section"><div class="container"><div class="grid">{SERVICES}</div></div></section></main>',
    ".section{overflow:hidden}.grid{grid-template-columns:repeat(3,460px)}",
)


def test_real_a_third_card_cut_off_passes_with_base_css(real_browser):
    assert layout(draw(*REPRO_THIRD_CARD_CUT_OFF)) == []


# 5. The footer's columns at different heights (the old base.css centred them), copyright beside them.
REPRO_FOOTER = (
    '<main><p>x</p></main><footer class="site-footer"><div class="container">'
    '<div><a class="brand" href="index.html">لبخند</a><p>مطب دندان‌پزشکی در ایروان</p></div>'
    '<nav aria-label="پاورقی"><h3>صفحه‌ها</h3><ul><li><a href="index.html">خانه</a></li>'
    '<li><a href="#services">خدمات</a></li><li><a href="#about">درباره ما</a></li><li><a href="#book">رزرو</a></li></ul></nav>'
    '<div><h3>تماس</h3><ul class="contact-list"><li><span class="icon" data-icon="chat"></span>'
    '<a href="https://wa.me/37498765432"><bdi dir="ltr">+374 98765432</bdi></a></li></ul></div>'
    '<p class="footer-bottom">© ۲۰۲۶ لبخند</p></div></footer>',
    "",
)


def test_real_footer_columns_start_at_the_same_height_with_base_css(real_browser):
    assert layout(draw(*REPRO_FOOTER)) == []


# The same faults written by a page that base.css can't undo: still caught.


def test_real_a_footer_the_page_centres_itself_is_caught(real_browser):
    found = draw(REPRO_FOOTER[0], ".site-footer .container{align-items:center}")
    assert having(found, "footer columns are misaligned", "at desktop size")


def test_real_text_running_under_a_picture_is_covered(real_browser):
    body = (f'<main><div class="pair"><p class="words">{TEXT}</p>{IMG.replace("<img", "<img class=over")}</div></main>')
    css = ".pair{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.words{width:900px}.over{position:relative}"
    assert having(draw(body, css), "text is covered by img.over", "p.words")


def test_real_text_cut_off_by_a_box_that_hides_overflow(real_browser):
    body = f'<main><div class="frame"><p class="words">{TEXT}</p></div></main>'
    css = ".frame{height:40px;overflow:hidden}"
    assert having(draw(body, css), "text is cut off by div.frame", "p.words")


def test_real_a_headline_under_a_fixed_header_is_caught(real_browser):
    body = REPRO_H1_TOUCHES_HEADER[0]
    css = REPRO_H1_TOUCHES_HEADER[1] + ".site-header{position:fixed;inset-inline:0}"
    assert having(draw(body, css), "no space between h1", "the header")


def test_real_a_button_against_a_photo_is_caught(real_browser):
    body = (f'<main><section class="banner"><a class="button" href="#book">رزرو</a><div class="pic">{IMG}</div>'
            '</section></main>')
    css = ".banner{display:grid}.pic img{width:100%}"
    assert having(draw(body, css), "no space between a.button", "div.pic")


def test_real_a_button_and_a_hero_photo_have_space_with_base_css(real_browser):
    body = (HEADER + '<main><section class="hero hero--split"><div class="container"><div class="hero__content">'
            '<h1>لبخند سالم</h1><div class="actions"><a class="button" href="#book">رزرو</a></div></div></div>'
            f'<div class="hero__media">{IMG}</div></section></main>')
    assert layout(draw(body)) == []


def test_real_an_icon_in_the_corner_of_a_card_is_caught(real_browser):
    body = ('<main><div class="grid"><article class="card"><span class="icon" data-icon="shield"></span>'
            f'<h3>بهداشت</h3><p>{TEXT[:80]}</p></article></div></main>')
    found = draw(body, ".card{padding:0}")
    assert having(found, "span.icon touches the edge of its card", "article.card")
    assert having(draw(body), "touches the edge") == []  # the base.css padding keeps it in


# ---- no false alarms --------------------------------------------------------------------------------


def test_real_a_finished_page_raises_no_layout_alarm(real_browser):
    """A deliberate sideways scroller, a skip link, visually hidden text, a fixed WhatsApp button over
    the content, a photo hero under the sticky header, cards with pictures and a footer: all fine."""
    cards = "".join(f'<article class="card"><img class="card__media" src="{PHOTO}" width="400" height="300" alt="">'
                    f'<h3>خدمت {n}</h3><p>{TEXT[:100]}</p></article>' for n in range(3))
    strip = "".join(f'<div class="slide"><h3>نظر {n}</h3><p>{TEXT[:60]}</p></div>' for n in range(6))
    body = (
        '<a class="skip-link" href="#main">پرش به محتوا</a>' + HEADER
        + '<main id="main"><section class="hero hero--photo">'
        f'<img class="hero__bg" src="{PHOTO}" width="400" height="300" alt="">'
        '<div class="container"><p class="eyebrow">دندان‌پزشکی · ایروان</p><h1>لبخند سالم</h1>'
        f'<p class="lead">{TEXT[:100]}</p><div class="actions"><a class="button" href="#book">رزرو</a></div></div></section>'
        '<section class="section"><div class="container"><div class="section__head"><h2>خدمات</h2>'
        f'<span class="sr-only">سه خدمت</span></div><div class="grid">{cards}</div></div></section>'
        f'<section class="section section--tint"><div class="container"><div class="strip">{strip}</div></div></section>'
        '<section class="section"><div class="container"><div class="split">'
        f'<div><h2>چرا ما</h2><p>{TEXT}</p><a class="button" href="#book">رزرو</a></div><div>{IMG}</div></div></div></section>'
        f'<section class="section"><div class="container">{"".join(f"<p>{TEXT}</p>" for _ in range(6))}</div></section>'
        '</main>' + REPRO_FOOTER[0].split("</main>", 1)[1]
        + '<a class="wa" href="https://wa.me/37498765432">واتساپ</a>'
    )
    css = (".sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}"
           ".strip{display:flex;gap:1rem;overflow-x:auto}.slide{flex:0 0 300px;background:#fff;padding:1rem}"
           ".wa{position:fixed;bottom:16px;left:16px;background:#0f766e;color:#fff;padding:.8rem 1rem;"
           "border-radius:999px;z-index:9}")
    assert layout(draw(body, css)) == []


# ---- the Builder is told ----------------------------------------------------------------------------


def test_the_builder_is_told_how_to_lay_out_cards_splits_and_the_footer():
    from pathlib import Path

    text = (Path(render.__file__).parent / "agents" / "prompts" / "builder.md").read_text()
    for rule in ("no `position: absolute`, no negative `top`/`margin`", "never fixed-width columns",
                 'class="footer-bottom"', "use this pattern and base.css's footer styles", "Two columns",
                 "never set `padding` or `margin` to 0 on `.hero`"):
        assert rule in text, rule


def test_real_a_split_the_builder_sizes_on_purpose_keeps_its_columns(real_browser):
    """base.css stops columns from overlapping, but a deliberate `grid-template-columns: 2fr 1fr` stays."""
    from playwright.sync_api import sync_playwright

    body = (f'<main><section class="section"><div class="container"><div class="split">'
            f'<div class="a"><h2>چرا ما</h2><p>{TEXT}</p></div><div class="b">{IMG}</div></div></div></section></main>')
    files = rtl(real_site(body, css=".split{grid-template-columns:2fr 1fr;gap:2rem}")) + [photo_file()]
    assert layout(details(files)) == []
    served = {x.path: x for x in files}
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            page.route("**/*", lambda route: render._serve(route, served))
            page.goto(render._ORIGIN + "index.html")
            a, b = (page.locator(s).bounding_box()["width"] for s in (".a", ".b"))
        finally:
            browser.close()
    assert abs(a / b - 2) < 0.05, (a, b)


# ---- text that is not drawn (a closed <details>, a collapsed box) is not measured ---------------------

QUESTIONS = ["چقدر طول می‌کشد؟", "آیا درمان درد دارد؟", "هزینه چقدر است؟"]
ANSWER = ("پاسخ این پرسش را در اینجا می‌نویسیم و آن را با دقت و حوصله برای همه‌ی بیماران توضیح می‌دهیم "
          "تا هیچ ابهامی باقی نماند و هر کس بداند چه انتظاری داشته باشد.")


def faq(classes: str = "faq reveal", extra: str = "", answer: str = f"<p>{ANSWER}</p>", before: str = "") -> str:
    rows = "".join(f'<details><summary>{q}</summary><div class="faq__answer">{answer}</div></details>'
                   for q in QUESTIONS)
    return (HEADER + '<main><section class="section"><div class="container"><h2>پرسش‌ها</h2>'
            f'{before}<div class="{classes}">{rows}{extra}</div></div></section></main>')


def test_real_a_faq_with_closed_answers_passes_with_base_css(real_browser):
    # The exact markup that failed every build: base.css's .faq with .reveal, three closed <details>.
    assert layout(draw(faq())) == []


def test_real_a_faq_whose_details_clip_their_corners_passes(real_browser):
    assert layout(draw(faq(), ".faq details{overflow:hidden}")) == []
    assert layout(draw(faq("faq"), ".faq details{overflow:hidden}")) == []


def test_real_reveal_does_not_hide_text_from_the_checks(real_browser):
    # .reveal is only an entrance animation (and only for people who allow motion): its text is drawn and
    # measured where it ends up, so text really under a picture is still caught.
    body = (f'<main><div class="pair"><p class="words reveal">{TEXT}</p>{IMG.replace("<img", "<img class=over")}</div></main>')
    css = ".pair{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.words{width:900px}.over{position:relative}"
    assert having(draw(body, css), "text is covered by img.over", "p.words")


def test_real_an_answer_covered_when_opened_is_caught(real_browser):
    over = f'<img class="over" src="{PHOTO}" width="400" height="300" alt="">'
    found = draw(faq(answer=f"<p>{ANSWER}</p>{over}"),
                 ".over{position:absolute;width:100%;height:80px;margin-top:-50px}")
    assert having(found, "text is covered by img", "p in div.faq__answer", "with its question opened")


def test_real_an_answer_cut_off_when_opened_is_caught(real_browser):
    found = draw(faq(), ".faq__answer{max-height:14px;overflow:hidden}")
    assert having(found, "text is cut off", "p in div.faq__answer", "with its question opened")


def test_real_a_covered_question_is_still_caught(real_browser):
    over = f'<img class="over" src="{PHOTO}" width="400" height="300" alt="">'
    found = draw(faq(extra=over), ".faq{position:relative}.over{position:absolute;top:0;width:100%;height:60px}")
    assert having(found, "text is covered by img", "summary")


def test_real_boxes_that_are_not_drawn_are_not_measured(real_browser):
    # A tab panel (hidden, display: none), an accordion collapsed with max-height: 0 and overflow: hidden, and a
    # box kept at height 0: their text is on no screen, so it cannot be covered or cut off.
    over = f'<img class="over" src="{PHOTO}" width="400" height="300" alt="">'
    panels = (f'<div class="tab" hidden><p>{TEXT}</p></div><div class="tab2"><p>{TEXT}</p></div>'
              f'<div class="fold"><p>{TEXT}</p></div><div class="zero"><p>{TEXT}</p></div>')
    body = (HEADER + '<main><section class="section"><div class="container"><div class="stage">'
            f'{panels}{over}</div></div></section></main>')
    css = (".tab{display:block}.tab[hidden]{display:none}.tab2{display:none}"
           ".fold{max-height:0;overflow:hidden}.zero{height:0;overflow:hidden}"
           ".stage{position:relative;min-height:300px}.stage .over{position:absolute;inset:0;width:100%;height:100%}")
    assert layout(draw(body, css)) == []


def test_real_text_hidden_from_screen_readers_but_drawn_is_still_measured(real_browser):
    over = f'<img class="over" src="{PHOTO}" width="400" height="300" alt="">'
    body = (HEADER + '<main><section class="section"><div class="container">'
            f'<div class="stage"><p aria-hidden="true">{TEXT}</p>{over}</div></div></section></main>')
    css = ".stage{position:relative;min-height:300px}.stage .over{position:absolute;inset:0;width:100%;height:100%}"
    assert having(draw(body, css), "text is covered")
