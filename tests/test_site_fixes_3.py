"""Fixes from a live Persian dentist site: the stuck nav underline, orphan cards, the WhatsApp label and
colour, the crushed hero photo, claims nobody made, and the details a person can still add.
Tests named test_real_* use Chromium (skipped where it can't take a screenshot)."""

import base64
import io
from collections import defaultdict

import pytest

from agent import action_bar, autofix, checks, details, images, llm as llm_mod, quality, render
from agent.agents import builder
from agent.pipeline import Models, base_css, run_pipeline
from agent.schemas import MasterPlan, Review, SiteFile, SiteFiles
from tests.fakes import FONTS, FakeAgenTack, FakeLLM, plan, review

MODELS = Models("m-plan", "m-build", "m-review")


def f(path: str, content: str) -> SiteFile:
    return SiteFile(path=path, content=content, encoding="utf8")


def fa_page(body: str, header: str = '<a class="brand" href="index.html">کلینیک نور</a>') -> str:
    return (
        '<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>کلینیک نور</title>'
        f'<link rel="stylesheet" href="{FONTS}"><link rel="stylesheet" href="base.css"></head>'
        f'<body><header class="site-header"><div class="container">{header}</div></header><main>{body}</main></body></html>'
    )


def fixed(html: str, **kwargs) -> str:
    out, _ = autofix.autofix([f("index.html", html), base_css()], site_name="Nour", logos=set(), uploaded=set(),
                             language="fa", **kwargs)
    return out[0].content


# ---- aria-current --------------------------------------------------------------------------------

def test_aria_current_leaves_in_page_links_only():
    out = fixed(fa_page(
        '<nav class="site-nav"><ul><li><a href="#services" aria-current="page">خدمات</a></li>'
        '<li><a aria-current="true" href="index.html#why">چرا</a></li>'
        '<li><a href="index.html" aria-current="page">خانه</a></li></ul></nav>'
    ))
    assert '<a href="#services">' in out and '<a href="index.html#why">' in out
    assert '<a href="index.html" aria-current="page">' in out


# ---- WhatsApp label ------------------------------------------------------------------------------

def bar(body: str, lang: str = "fa") -> str:
    html = f'<html lang="{lang}"><body>{body}</body></html>'
    return action_bar.add_bar(html, lang).split('data-auto="bar">')[1]


@pytest.mark.parametrize("lang, word", [("fa", "واتساپ"), ("ar", "واتساب"), ("en", "WhatsApp"), ("ru", "WhatsApp"),
                                        ("hy", "WhatsApp")])
def test_the_whatsapp_label_follows_the_language(lang, word):
    assert f"<span>{word}</span>" in bar('<a href="https://wa.me/37400000000">+374 00 000000</a>', lang)


def test_the_pages_own_short_link_text_wins():
    assert "<span>پیام در واتساپ</span>" in bar('<a href="https://wa.me/37400000000"><span></span>پیام در واتساپ</a>')


def test_a_long_link_text_is_not_a_label():
    long = '<a href="https://wa.me/37400000000">برای رزرو نوبت در واتساپ پیام بدهید</a>'
    assert "<span>واتساپ</span>" in bar(long)


# ---- WhatsApp green ------------------------------------------------------------------------------

GREEN = fa_page('<a class="button button--whatsapp-green" href="https://wa.me/37400000000">واتساپ</a>')


def test_the_green_button_becomes_the_accent_button_unless_asked():
    assert "button--whatsapp-green" not in fixed(GREEN)
    assert 'class="button" href' in fixed(GREEN)
    assert "button--whatsapp-green" in fixed(GREEN, whatsapp_green=True)


@pytest.mark.parametrize("text, asked", [
    ("دکمه واتساپ سبز باشد", True),
    ("Use WhatsApp's brand colour for the button", True),
    ("a green WhatsApp button please", True),
    ("A dentist site with WhatsApp booking", False),
    ("a green, leafy bakery theme. Orders by WhatsApp", False),
    ("رنگ سایت سبز باشد. رزرو با واتساپ", False),
])
def test_asking_for_the_green(text, asked):
    assert autofix.asks_whatsapp_green(text) is asked


def test_the_prompt_keeps_the_builder_off_its_own_overlay_and_claims():
    for words in ("write no overlay of your own", "At most two sections", "years of experience", "no doctor's name"):
        assert words in builder.PROMPT


@pytest.mark.parametrize("text, asked", [
    ("WhatsApp advertising for my shop", False),
    ("a WhatsApp button for my greengrocer", False),
    ("سبزی فروشی با سفارش در واتساپ", False),
    ("Заказ зелени в WhatsApp", False),
    ("WhatsApp պատվեր՝ թարմ կանաչի", False),
    ("Verduras por WhatsApp", False),
    ("دکمه واتساپ سبزرنگ", True),
    ("دکمه‌ی واتساپ سبز‌رنگ باشد", True),
    ("زر واتساب باللون الأخضر", True),
    ("Зелёная кнопка WhatsApp", True),
    ("WhatsApp կոճակը կանաչ լինի", True),
    ("Un bouton WhatsApp vert", True),
    ("Botón de WhatsApp verde", True),
])
def test_colour_words_are_whole_words(text, asked):
    assert autofix.asks_whatsapp_green(text) is asked


# ---- claims nobody made --------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "با سال‌ها تجربه در خدمت شما", "مطابق استانداردهای بین‌المللی", "مشاوره رایگان", "درمان بدون درد",
    "10 years of experience", "International standards", "Free consultation", "Painless treatment",
    "Мы гарантируем результат: гарантия 5 лет", "عيادة حاصلة على جائزة", "Անվճար խորհրդատվություն",
])
def test_an_unprovided_claim_is_flagged(text):
    found = quality.unprovided_claims([f("index.html", fa_page(f"<p>{text}</p>"))], "سایت برای مطب دندانپزشکی")
    assert found and all(i.category == "quality" and i.path == "index.html" for i in found)


@pytest.mark.parametrize("text", ["Feel free to ask. Gluten-free bread.", "مطب دندانپزشکی در ایروان", "Painful? Call us."])
def test_ordinary_words_are_not_claims(text):
    assert quality.unprovided_claims([f("index.html", fa_page(f"<p>{text}</p>"))], "") == []


@pytest.mark.parametrize("text", [
    "بی‌دردسر", "رزرو بدون دردسر", "بدون درد سر", "بی دردسرترین راه", "مرخصی", "بیمار مرخص می‌شود", "معتمد محل، دکتر معتمدی",
    "امسال تجربه‌ای تازه", "گواهینامه رانندگی", "Բուժումն անցավ հաջող", "Մեկ տարվա փորձարկում", "Ընկերությունն անվճարունակ է",
    "We renew your SSL certificate", "Buy a gift certificate", "Photos licensed under CC", "Call our toll-free quote line",
    "Sugar-free delivery boxes", "مجانین", "بدون المواد الحافظة", "Подарочный сертификат", "SSL-сертификат", "билет опытного",
])
def test_a_wording_inside_another_word_is_not_a_claim(text):
    page = [f("index.html", fa_page(f"<p>{text}</p>"))]
    assert [i.detail for i in quality.unprovided_claims(page, "")] == []


@pytest.mark.parametrize("kind, text", [
    ("painless", "درمان بی‌درد"), ("painless", "کاشت بدون درد و خونریزی"), ("painless", "علاج بدون ألم"),
    ("painless", "Անցավ բուժում"), ("painless", "Բուժում առանց ցավի"), ("painless", "Лечение без боли"),
    ("certificates", "طبيب مرخّص"), ("certificates", "عيادة معتمدة"), ("certificates", "المرخصة من وزارة الصحة"),
    ("certificates", "دارای گواهینامه‌های معتبر"), ("certificates", "Our certificates"), ("certificates", "Есть сертификат"),
    ("something free", "استشارة مجاناً"), ("something free", "الاستشارة المجانية"), ("something free", "ویزیت رایگان است"),
    ("years of experience", "۱۰سال سابقه"), ("years of experience", "10 տարվա փորձառություն"),
    ("awards", "Award-winning care"), ("awards", "حائزة على الجائزة"), ("a guarantee", "با ضمانت‌نامه"),
])
def test_real_claims_still_match(kind, text):
    assert quality.claim(kind, quality.plain(text))


@pytest.mark.parametrize("kind, text", [
    ("person", "بعد. تماس بگیرید"), ("person", "Regular doctor visits matter"), ("address", "جرم و پلاک دندان"),
    ("address", "غذای خیابانی"), ("address", "гул. машин"), ("prices", "5 рубашек"), ("prices", "5 драматических"),
    ("reviews", '<form class="quote-form">'), ("reviews", '<a class="button get-quote">'),
])
def test_a_detail_is_not_found_inside_another_word(kind, text):
    assert details.missing([kind], [f("index.html", fa_page(f"<p>x</p>{text}" if "<" in text else f"<p>{text}</p>"))], "") == [kind]


@pytest.mark.parametrize("kind, text", [
    ("person", "دکتر رضایی"), ("person", "Doctor Smith"), ("address", "پلاک ۱۲"), ("address", "خیابان آزادی"),
    ("address", "ул. Мира"), ("prices", "500 рублей"), ("prices", "5000 драм"), ("reviews", '<div class="card quote">x</div>'),
])
def test_a_detail_that_is_there_is_found(kind, text):
    assert details.missing([kind], [f("index.html", fa_page(text))], "") == []


def test_a_claim_the_person_made_or_the_page_already_had_is_left():
    page = [f("index.html", fa_page("<p>مشاوره رایگان با ۱۰ سال تجربه</p>"))]
    assert quality.unprovided_claims(page, "مشاوره رایگان داریم و ۱۰ سال سابقه دارم") == []
    assert quality.unprovided_claims(page, "رنگ را آبی کن", {"index.html": page[0].content}) == []


def test_the_description_is_read_too():
    page = fa_page("<p>x</p>").replace("</head>", '<meta name="description" content="درمان بدون درد"></head>')
    assert quality.unprovided_claims([f("index.html", page)], "")


# ---- details still missing -----------------------------------------------------------------------

def test_only_missing_details_are_listed():
    page = [f("index.html", fa_page('<p>خیابان آزادی، پلاک ۱۲</p><p>شنبه تا چهارشنبه ۹:۰۰ تا ۱۷:۰۰</p>'))]
    found = details.missing(list(details.KINDS), page, "")
    assert found == ["person", "prices", "reviews", "experience"]
    assert details.missing(list(details.KINDS), page, "دکتر رضایی، ۱۰ سال سابقه، ویزیت ۵۰۰ هزار تومان") == ["reviews"]


def test_at_most_five_and_nothing_when_nothing_suits():
    empty = [f("index.html", fa_page("<p>x</p>"))]
    assert len(details.missing(list(details.KINDS), empty, "")) == 5
    assert details.missing([], empty, "") == []
    contact = [f("index.html", fa_page('<a href="https://wa.me/37400000000">واتساپ</a>'))]
    assert details.missing([], contact, "") == list(details.DEFAULT_KINDS)


def test_the_line_is_in_the_pages_language():
    assert details.line(["person", "hours"], "fa") == (
        "جزئیاتی که می‌توانید اضافه کنید: نام و سمت، ساعات کاری. در پیام بعدی بفرستید تا صفحه به‌روز شود.")
    assert details.line(["hours"], "en-US").startswith("Details you can add: opening hours.")
    assert details.line(["hours"], "ja") == "" and details.line([], "fa") == ""


# ---- the whole path: build, list, follow-up --------------------------------------------------------

def built(body: str, summary: str = "یک صفحه برای کلینیک نور.") -> dict:
    return {"files": [{"path": "index.html", "content": fa_page(body), "encoding": "utf8"}], "summary": summary}


FA_PLAN = plan(language="fa", useful_details=["address", "hours"])


def test_the_published_reply_lists_missing_details_and_a_follow_up_adds_them():
    agentack = FakeAgenTack()
    llm = FakeLLM([(MasterPlan, FA_PLAN), (SiteFiles, built("<p>دندانپزشکی</p>", "الف " * 200)), (Review, review())])
    first = list(run_pipeline("سایت دندانپزشکی", llm=llm, agentack=agentack.client(), models=MODELS))
    text = next(e.data["text"] for e in first if e.type == "summary")
    # nothing to reach them by: what helps most, and a sentence to send (details.most_useful); no sample on the site
    assert len(text) <= 400 and "شمارهٔ تلفن، واتساپ یا ایمیل، نشانی و ساعات کاری" in text and "مثلاً بنویسید: «تلفن ما 555 0100 است" in text
    assert "555 0100" not in first[-1].files[0].content
    assert "جزئیاتی" not in first[-1].files[0].content  # never on the page

    message = "نشانی: خیابان آزادی ۱۲. ساعات کاری ۹ تا ۱۷"
    llm.add((MasterPlan, FA_PLAN), (SiteFiles, built("<p>خیابان آزادی ۱۲</p><p>ساعات کاری ۹ تا ۱۷</p>")), (Review, review()))
    second = list(run_pipeline(message, llm=llm, agentack=agentack.client(), models=MODELS, site_id="site_1",
                               current_files=first[-1].files))
    builder_call = llm.calls[4].prompt
    assert message in builder_call and "## Current files" in builder_call  # the Builder gets both
    assert second[-1].type == "published"
    assert "خیابان آزادی ۱۲" in next(x for x in second[-1].files if x.path == "index.html").content
    assert "جزئیاتی" not in next(e.data["text"] for e in second if e.type == "summary")


def test_an_unprovided_claim_in_a_heading_is_cut_and_costs_no_round():
    llm = FakeLLM([(MasterPlan, FA_PLAN), (SiteFiles, built("<h2>مشاوره رایگان</h2>")), (Review, review())])
    events = list(run_pipeline("سایت دندانپزشکی", llm=llm, agentack=FakeAgenTack().client(), models=MODELS))
    assert events[-1].type == "published"
    assert llm.schemas.count("SiteFiles") == 1 and "رایگان" not in "".join(f.content for f in events[-1].files if f.path == "index.html")


# ---- real browser: orphan cards ------------------------------------------------------------------

def cards(n: int) -> str:
    one = '<div class="card"><h3>خدمت دندانپزشکی</h3><p>توضیح کوتاه دربارهٔ این خدمت برای مراجعان.</p></div>'
    return f'<section class="section"><div class="container"><h2>خدمات</h2><div class="grid">{one * n}</div></div></section>'


def rows(html: str, css: str, width: int) -> list[int]:
    """Cards per row of the first .grid, drawn at `width`."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=render.BROWSER_ARGS)
        try:
            page = browser.new_page(viewport={"width": width, "height": 800})
            page.route("**/*", lambda r: r.abort())
            page.set_content(html.replace("</head>", f"<style>{base_css().content}{css}</style></head>"))
            tops = page.evaluate("[...document.querySelector('.grid').children].map(c => Math.round(c.offsetTop))")
        finally:
            browser.close()
    return [tops.count(t) for t in dict.fromkeys(tops)]


ALLOWED = {
    3: ([3], [1, 1, 1]),
    4: ([4], [2, 2], [1] * 4),
    5: ([3, 2], [2, 2, 1], [1] * 5),  # 2+2+1: the fifth takes the whole row (checked by the drawn check)
    6: ([3, 3], [2, 2, 2], [1] * 6),
}


@pytest.mark.parametrize("n", ALLOWED)
def test_real_cards_never_strand_one(real_browser, n):
    for grid_min in ("14rem", "16rem", "18rem", "22rem"):
        for width in (1280, 1000, 900, 700, 390):
            got = rows(fa_page(cards(n)), f":root{{}}.grid{{--grid-min:{grid_min}}}", width)
            assert got in ALLOWED[n], (n, grid_min, width, got)
    assert rows(fa_page(cards(n)), "", 390) == [1] * n


@pytest.mark.parametrize("n", ALLOWED)
def test_real_card_grids_pass_the_drawn_check(real_browser, n):
    found = render.check_pages([f("index.html", fa_page(cards(n))), base_css()])
    assert [i.detail for i in found if "alone on the last row" in i.detail] == []


@pytest.mark.parametrize("n", [3, 4])
def test_real_a_stranded_card_is_reported_and_names_the_grid(real_browser, n):
    # A page's own columns, strong enough to beat base.css's balancing.
    mine = f".grid.grid.grid.grid{{grid-template-columns:repeat({n - 1},1fr)!important}}"
    page = fa_page(cards(n)).replace("</head>", f"<style>{mine}</style></head>")
    found = [i for i in render.check_pages([f("index.html", page), base_css()]) if "alone on the last row" in i.detail]
    assert found and found[0].category == render.QUALITY and "div.grid" in found[0].detail


def test_a_site_whose_only_problem_is_an_orphan_card_still_publishes():
    detail = render.orphan_problems({"width": 1280, "orphans": [{"where": "div.grid", "n": 10}]}, "desktop")
    measured = defaultdict(list, width=1280, scroll_width=1280, orphans=[{"where": "div.grid", "n": 10}])
    issues = render._issues([("index.html", "desktop", measured)])
    assert [(i.category, i.detail) for i in issues] == [(render.QUALITY, detail[0])]

    site = (SiteFiles, built("<p>دندانپزشکی</p>"))
    llm = FakeLLM([(MasterPlan, FA_PLAN), site, site, (Review, review())])
    events = list(run_pipeline("سایت دندانپزشکی", llm=llm, agentack=FakeAgenTack().client(), models=MODELS,
                               draw=lambda files, pages: issues))
    assert [e.data["round"] for e in events if e.type == "fixing"] == [1]
    assert "alone on the last row" in llm.calls[2].prompt
    assert events[-1].type == "published"


# ---- real browser: the hero photo ----------------------------------------------------------------

def luminance(rgb) -> float:
    def channel(c: float) -> float:
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(rgb[0]) + 0.7152 * channel(rgb[1]) + 0.0722 * channel(rgb[2])


def photo(colour) -> SiteFile:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (1600, 1000), colour).save(out, "PNG")
    return SiteFile(path="images/hero.png", content=base64.b64encode(out.getvalue()).decode(), encoding="base64")


HERO = fa_page(
    '<section class="hero hero--photo"><img class="hero__bg" src="images/hero.png" alt="">'
    '<div class="overlay"></div><div class="container"><p class="eyebrow">مطب دندانپزشکی</p>'
    '<h1>لبخندی سالم، ویزیتی آرام</h1><p class="lead">خدمات دندانپزشکی برای همهٔ خانواده، با وقت قبلی.</p>'
    '<div class="actions"><a class="button" href="#x">رزرو وقت</a></div></div></section>'
)
# The overlay the live page had, in the three places a page might put one.
OWN = ("linear-gradient(rgba(8,145,178,.55),rgba(12,34,51,.72))")
OWN_CSS = (f".hero--photo::before{{content:'';position:absolute;inset:0;background:{OWN}}}"
           f".hero--photo::after{{background:{OWN}!important}}.overlay{{position:absolute;inset:0;background:{OWN}}}")


@pytest.mark.parametrize("width, height", [(1280, 800), (390, 844)])
def test_real_hero_text_is_readable_and_the_photo_still_shows(real_browser, width, height):
    from PIL import Image
    from playwright.sync_api import sync_playwright

    html = HERO.replace("</head>", f"<style>{base_css().content}{OWN_CSS}</style></head>")
    with sync_playwright() as p:
        browser = p.chromium.launch(args=render.BROWSER_ARGS)
        try:
            page = browser.new_page(viewport={"width": width, "height": height})
            image = base64.b64decode(photo((255, 255, 255)).content)  # the worst photo for white text
            page.route("**/*", lambda r: r.fulfill(body=image, content_type="image/png")
                       if r.request.url.endswith("hero.png") else r.abort())
            page.set_content(html.replace('src="images/hero.png"', 'src="https://x.invalid/hero.png"'), wait_until="load")
            boxes = page.evaluate("['h1', '.lead', '.eyebrow'].map(s => { const r = document.createRange();"
                                  "r.selectNodeContents(document.querySelector(s)); const b = r.getBoundingClientRect();"
                                  "return [b.left, b.top, b.right, b.bottom]; })")
            hero = page.evaluate("document.querySelector('.hero').getBoundingClientRect().toJSON()")
            page.add_style_tag(content=".hero .container{visibility:hidden}")
            shot = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
        finally:
            browser.close()
    for i, box in enumerate(boxes):
        region = shot.crop(tuple(int(v) for v in box))
        brightest = max((c for _, c in region.getcolors(1 << 20)), key=luminance)
        text = (0xD9, 0xCF, 0xC6) if i == 1 else (0xFB, 0xF8, 0xF3)  # --on-dark-muted, --on-dark
        ratio = (luminance(text) + 0.05) / (luminance(brightest) + 0.05)
        assert ratio >= 4.5, (i, brightest, ratio)
    area = shot.crop((0, int(hero["top"]), width, min(height, int(hero["bottom"]))))
    mean = sum(luminance(c) * n for n, c in area.getcolors(1 << 20)) / (area.width * area.height)
    # A white photo under both shades was about 0.02. On a phone the text covers the whole hero, so it is shaded all over.
    assert mean >= (0.11 if width > 640 else 0.085), mean


def test_real_hero_page_passes_the_drawn_check(real_browser):
    found = render.check_pages([f("index.html", HERO), base_css(), photo((200, 220, 230))])
    assert [i.detail for i in found if "photo" in i.detail or "hard to read" in i.detail] == []


# ---- files cut part-way ----------------------------------------------------------------------------

# The published page that was cut: mid-sentence, inside a <p>.
CUT = fa_page("<section><div><p>Hit any ").split("</p>")[0].split("</main>")[0].split("</body>")[0]


@pytest.mark.parametrize("path, content", [
    ("index.html", CUT),
    ("index.html", fa_page("<p>x</p>").replace("</main>", "")),
    ("index.html", fa_page("<section><div><p>x</p></section>")),
    ("index.html", fa_page("<p>x</p>").replace("</html>", "")),
    ("index.html", fa_page("<script>function a() { if (1) {</script>")),
    ("styles.css", ".a { color: red; }\n.b { color:"),
    ("styles.css", "@media (max-width: 640px) { .a { color: red; }"),
    ("styles.css", ".a { color: red; }\n/* note"),
    ("styles.css", ".a { color: red; }\n.b"),
    ("script.js", "document.querySelector('a').addEventListener('click', () => {"),
])
def test_a_cut_file_blocks(path, content):
    found = checks.incomplete([f(path, content)])
    assert [(i.category, i.path) for i in found] == [(quality.BROKEN, path)]


@pytest.mark.parametrize("path, content", [
    ("index.html", fa_page("<p>one<p>two <!-- <div> -->") + "\n<!-- end -->\n"),
    ("styles.css", "@import url('x.css');\n.a::after { content: '{'; } /* } { */\n"),
    ("styles.css", ""),
    ("base.css", base_css().content),
    ("script.js", "const a = () => { return `x${1}`; };\n"),
])
def test_a_whole_file_passes(path, content):
    assert checks.incomplete([f(path, content)]) == []


def test_a_cut_page_gets_its_rounds_and_then_the_best_one_is_published():
    cut = (SiteFiles, {"files": [{"path": "index.html", "content": CUT, "encoding": "utf8"}], "summary": "x"})
    agentack = FakeAgenTack()
    llm = FakeLLM([(MasterPlan, FA_PLAN), cut, cut, (Review, review())])
    events = list(run_pipeline("سایت دندانپزشکی", llm=llm, agentack=agentack.client(), models=MODELS))
    assert events[-1].type == "published"
    assert "does not end with </html>" in llm.calls[2].prompt


def test_a_cut_page_is_fixed_and_then_published():
    llm = FakeLLM([(MasterPlan, FA_PLAN), (SiteFiles, {"files": [{"path": "index.html", "content": CUT,
                   "encoding": "utf8"}], "summary": "x"}), (SiteFiles, built("<p>x</p>")), (Review, review())])
    events = list(run_pipeline("سایت دندانپزشکی", llm=llm, agentack=FakeAgenTack().client(), models=MODELS))
    assert events[-1].type == "published"


def test_an_unescaped_quote_is_invalid_json_unless_the_string_is_closed_there():
    """Why a cut page can be a valid reply: held to the schema, a model that writes a straight quote has
    ended the string and can only go on to the next field."""
    with pytest.raises(ValueError):
        llm_mod._parse('{"files": [{"path": "index.html", "content": "<p>Hit any "Start"</p>"}]}', SiteFiles)
    got = llm_mod._parse('{"files": [{"path": "index.html", "content": "<p>Hit any ", "encoding": "utf8"}]}', SiteFiles)
    assert got["files"][0]["content"] == "<p>Hit any "


# ---- a picture that is mostly text ------------------------------------------------------------------

def png(image) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def title_card() -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1600, 900), (20, 30, 90))
    draw = ImageDraw.Draw(image)
    for y in (120, 340, 560):
        draw.text((100, y), "GRAND OPENING SALE", fill=(255, 255, 255), font=ImageFont.load_default(size=130))
    return png(image)


def scene() -> bytes:
    from PIL import Image

    noise = Image.effect_noise((800, 500), 40)
    gradient = Image.linear_gradient("L").resize((800, 500))
    return png(Image.merge("RGB", (gradient, noise, gradient.rotate(180))))


def test_a_title_card_is_text_heavy_and_a_photo_is_not():
    from PIL import Image

    assert images.text_heavy(title_card())
    assert not images.text_heavy(scene())
    assert not images.text_heavy(png(Image.new("RGB", (800, 500), (200, 220, 230))))
    assert not images.text_heavy(b"not an image")


@pytest.mark.parametrize("path, content", [
    ("index.html", '<section class="hero hero--photo"><img class="hero__bg" src="images/card.webp"></section>'),
    ("index.html", '<section class="hero" style="background-image:url(images/card.webp)"></section>'),
    ("styles.css", ".hero { background: url('images/card.webp') center; }"),
])
def test_a_text_picture_behind_the_hero_is_blocked(path, content):
    found = quality.text_heroes([f(path, content)], {"images/card.webp"})
    assert [i.category for i in found] == [quality.BROKEN]


@pytest.mark.parametrize("inner", [
    '<div class="hero__media"><img src="images/card.webp"></div>',
    '<img src="images/card.webp" alt="">',
    '<picture><source srcset="images/card.webp 1x, images/other.webp 2x"><img src="images/x.webp"></picture>',
])
def test_a_text_picture_anywhere_in_the_hero_is_blocked(inner):
    page = f'<section class="hero hero--split"><div class="container"><h1>Hi</h1>{inner}</div></section>'
    found = quality.text_heroes([f("index.html", page)], {"images/card.webp"})
    assert [i.category for i in found] == [quality.BROKEN] and "never in the hero" in found[0].detail


def test_a_text_picture_in_a_later_section_is_fine():
    page = ('<section class="hero"><div class="container"><h1>Hi</h1></div></section>'
            '<section class="section"><div class="container"><img src="images/card.webp"></div></section>')
    assert quality.text_heroes([f("index.html", page)], {"images/card.webp"}) == []


# ---- products nobody named, and the hero phone line -------------------------------------------------

def test_the_prompts_forbid_invented_products():
    from agent.agents import planner, reviewer

    assert "no product, model or menu item names" in builder.PROMPT
    assert "Never invent products" in planner.PROMPT
    assert "named product, model or menu item" in reviewer.PROMPT


def test_real_a_hero_phone_icon_is_plain(real_browser):
    from playwright.sync_api import sync_playwright

    icon = '<span class="icon"><svg viewBox="0 0 24 24"></svg></span>'
    html = fa_page(f'<section class="hero"><div class="container"><a class="hero-phone" href="tel:+1">{icon}1</a>'
                   f'</div></section><section class="section"><div class="card">{icon}</div></section>')
    with sync_playwright() as p:
        browser = p.chromium.launch(args=render.BROWSER_ARGS)
        try:
            page = browser.new_page()
            page.route("**/*", lambda r: r.abort())
            page.set_content(html.replace("</head>", f"<style>{base_css().content}</style></head>"))
            got = page.evaluate("[...document.querySelectorAll('.icon')].map(e => [getComputedStyle(e).backgroundColor,"
                                " e.getBoundingClientRect().width])")
        finally:
            browser.close()
    assert got[0][0] == "rgba(0, 0, 0, 0)" and got[0][1] < 24
    assert got[1][1] == 48  # a card's icon is still a tile


def test_a_title_card_behind_the_hero_goes_back_to_the_builder():
    card = SiteFile(path="images/card.webp", content=base64.b64encode(title_card()).decode(), encoding="base64")
    note = images.ImageNote(path=card.path, width=1600, height=900, bytes=1000, role="photo")
    hero = '<section class="hero hero--photo"><img class="hero__bg" src="images/card.webp" alt=""></section>'
    llm = FakeLLM([(MasterPlan, FA_PLAN), (SiteFiles, built(hero)), (Review, review())])
    events = list(run_pipeline("سایت دندانپزشکی", llm=llm, agentack=FakeAgenTack().client(), models=MODELS,
                               images=[(card, note)]))
    assert events[-1].type == "published"
    assert "never in the hero" in llm.calls[1].prompt
    # Fixed in code, no second round: the card leaves the hero for a section of its own, whole, and stays in the site.
    index = next(x.content for x in events[-1].files if x.path == "index.html")
    hero, rest = index.split("<main>", 1)[1].split("</section>", 1)
    assert "card.webp" not in hero and 'src="images/card.webp"' in rest
    assert "images/card.webp" in {x.path for x in events[-1].files}
