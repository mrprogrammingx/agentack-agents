"""Fixes from a live English shop build ("create a website for my online shop please, people should be able to order
on telegram and message me"): Telegram buttons that called, a platform brand as the shop's name, invented products
and promises, a bare product card alone on its row, and cards two across on a narrow phone.
Tests named test_real_* use Chromium (skipped where it can't take a screenshot)."""

from pathlib import Path

import pytest

from agent import action_bar, autofix, details, quality, render, structure
from agent.agents import planner
from agent.pipeline import Models, base_css, run_pipeline
from agent.questions import has_platform_brand, without_brand_options
from agent.schemas import MasterPlan, PlanWithQuestions, Review, SiteFile, SiteFiles
from tests.fakes import FONTS, FakeAgenTack, FakeLLM, plan, review

MODELS = Models("m-plan", "m-build", "m-review")
REQUEST = "create a website for my online shop please, people should be able to order on telegram and message me"
NUMBER = "+37410000000"
PROMPTS = Path(__file__).parent.parent / "agent" / "agents" / "prompts"


def f(path: str, content: str) -> SiteFile:
    return SiteFile(path=path, content=content, encoding="utf8")


def en_page(body: str, nav: str = "") -> str:
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Parcel Corner</title>'
        f'<link rel="stylesheet" href="{FONTS}"><link rel="stylesheet" href="base.css"></head>'
        f'<body><header class="site-header"><div class="container"><a class="brand" href="index.html">Parcel Corner</a>'
        f'{nav}</div></header><main>{body}</main></body></html>'
    )


def fixed(html: str, style: str = "shop") -> str:
    out, _ = autofix.autofix([f("index.html", html), base_css(style)], site_name="Parcel Corner", logos=set(),
                             uploaded=set(), language="en")
    return next(x.content for x in out if x.path == "index.html")


# ---- 1. a Telegram button opens Telegram -------------------------------------------------------------

ORDER = f'<a class="button" href="tel:{NUMBER}"><span class="icon" data-icon="chat"></span>Order on Telegram</a>'
MESSAGE = f'<a href="tel:{NUMBER}">Message on Telegram</a>'


def test_a_telegram_button_that_calls_is_pointed_at_telegram():
    html, gone = autofix.fix_messaging_links(f"<p>{ORDER}</p><p>{MESSAGE}</p>")
    assert gone == [] and "tel:" not in html
    assert html.count(f'href="https://t.me/{NUMBER}"') == 2
    assert "Order on Telegram" in html and "Message on Telegram" in html


def test_a_number_written_with_spaces_and_whatsapp_get_their_own_links():
    assert 'href="https://t.me/+37410000000"' in autofix.fix_messaging_links(
        '<a href="tel:+374 10 000000">Message on Telegram</a>')[0]
    assert 'href="https://wa.me/37410000000"' in autofix.fix_messaging_links(
        f'<a href="tel:{NUMBER}">Order on WhatsApp</a>')[0]
    # Named in the aria-label only, and a WhatsApp link wrongly labelled Telegram.
    assert 'href="https://t.me/+37410000000"' in autofix.fix_messaging_links(
        '<a href="https://wa.me/37410000000" aria-label="Telegram"><span class="icon"></span></a>')[0]


def test_a_telegram_button_with_no_number_is_removed_with_its_list_item():
    html, gone = autofix.fix_messaging_links('<ul><li><a href="#">Message on Telegram</a></li><li>Pickup</li></ul>')
    assert gone == ["telegram"] and html == "<ul><li>Pickup</li></ul>"
    # A national number is no use to the app: removed too.
    assert autofix.fix_messaging_links('<p>Order: <a href="tel:010000000">Telegram</a></p>')[0] == "<p>Order: </p>"


def test_links_that_are_right_or_also_name_a_call_are_left_alone():
    for link in ('<a href="https://t.me/parcelcorner">Order on Telegram</a>',
                 f'<a href="https://t.me/{NUMBER}">Message on Telegram</a>',
                 '<a href="https://wa.me/37410000000">Order on WhatsApp</a>',
                 f'<a href="tel:{NUMBER}">Call or WhatsApp</a>',
                 f'<a href="tel:{NUMBER}">{NUMBER}</a>',
                 '<a href="https://instagram.com/parcelcorner">Instagram</a>'):
        assert autofix.fix_messaging_links(link) == (link, []), link


def test_the_check_names_a_telegram_link_that_calls():
    found = [i.detail for i in quality.check_quality([f("index.html", en_page(f"<p>{ORDER}</p>")), base_css("shop")])]
    assert any(d.startswith('the link "Order on Telegram" names Telegram but leads to "tel:+37410000000"') for d in found)
    assert not any("names Telegram" in i.detail for i in quality.check_quality(
        [f("index.html", en_page(f'<p><a href="https://t.me/{NUMBER}">Order on Telegram</a></p>')), base_css("shop")]))
    # The person's own uploaded site (no base.css) is theirs: not reported.
    assert not any("names Telegram" in i.detail for i in quality.check_quality([f("index.html", en_page(f"<p>{ORDER}</p>"))]))


def test_the_live_page_gets_telegram_links_and_a_telegram_action_bar():
    html = fixed(en_page(f'<section class="hero hero--intro"><h1>Gifts and goods</h1><p>{ORDER}</p></section>'
                         f'<section class="section" id="contact"><h2>Contact</h2><p>{MESSAGE}</p></section>'))
    assert "tel:" not in html
    bar = html[html.index(action_bar.MARK):]
    assert f'href="https://t.me/{NUMBER}"' in bar and ">Telegram</span>" in bar and ">Call</span>" not in bar


def test_a_real_call_link_stays_beside_the_telegram_one_in_the_bar():
    html = fixed(en_page(f'<section class="section"><p>{ORDER}</p><p><a href="tel:{NUMBER}">Call us</a></p></section>'))
    bar = html[html.index(action_bar.MARK):]
    assert bar.index(">Telegram</span>") < bar.index(">Call</span>")


def test_without_a_number_the_details_line_asks_for_telegram_first():
    page = [f("index.html", en_page("<p>Order on Telegram: send us the item and your address.</p>"))]
    kinds = details.missing(["address", "hours"], page, REQUEST)
    assert kinds[0] == "telegram"
    assert details.line(kinds, "en").startswith("Details you can add: your Telegram username or number, ")
    linked = [f("index.html", en_page(f'<p><a href="https://t.me/{NUMBER}">Order on Telegram</a></p>'))]
    assert "telegram" not in details.missing([], linked, REQUEST)
    assert "telegram" not in details.missing([], page, "a website for my bakery")


def test_the_builder_is_told_how_to_link_telegram():
    text = (PROMPTS / "builder.md").read_text(encoding="utf-8")
    assert "`https://t.me/+NUMBER`" in text and "`https://t.me/USERNAME`" in text


# ---- 2. no platform brand in the shop's name ------------------------------------------------------------

def test_platform_brands_are_found_in_names():
    for name in ("Telegram Trading", "WhatsApp Market", "Insta Finds", "Google Goods", "Amazon Corner", "Etsy Picks",
                 "TikTok Treasures", "YouTube Shop", "Apple Basket", "Facebook Deals", "تلگرام شاپ", "Телеграм Маркет"):
        assert has_platform_brand(name), name
    for name in ("Parcel Corner", "Pineapple Studio", "Gamazone", "Little Things", "Instant Prints", "Amazonia Plants",
                 "Applewood Bakery"):
        assert not has_platform_brand(name), name


def test_a_brand_name_the_planner_chose_gives_way_to_its_other_names():
    chosen = planner.without_brand_name(MasterPlan(site_name="Telegram Trading"), REQUEST,
                                        ["Instagram Finds", "Parcel Corner"])
    assert chosen.site_name == "Parcel Corner"
    assert planner.without_brand_name(MasterPlan(site_name="Telegram Trading"), REQUEST).site_name == ""
    assert planner.without_brand_name(MasterPlan(site_name="Insta Bloom"), REQUEST).site_name == "Bloom"
    # A name the person wrote is theirs.
    mine = MasterPlan(site_name="Apple Basket")
    assert planner.without_brand_name(mine, "a site for my fruit shop Apple Basket") is mine


def test_the_name_question_offers_only_names_without_a_brand():
    llm = FakeLLM([(PlanWithQuestions, plan(site_name="Telegram Trading", style="shop", language="en",
                                            request_language="en",
                                            name_suggestions=["Parcel Corner", "Instagram Finds", "Little Things"]))])
    result, questions = planner.plan_or_ask(llm, "m", REQUEST)
    assert result.site_name == "Parcel Corner"
    name = next(q for q in questions if q["id"] == "name")
    assert [o["label"] for o in name["options"]] == ["Parcel Corner", "Little Things"]


def test_the_planners_own_name_question_loses_brand_options():
    q = {"id": "name", "text": "Name?", "recommended": "a", "allow_custom": True,
         "options": [{"value": "a", "label": "Telegram Trading"}, {"value": "b", "label": "Parcel Corner"}]}
    out = without_brand_options([q], REQUEST)
    assert [o["label"] for o in out[0]["options"]] == ["Parcel Corner", "No name"] and out[0]["recommended"] == "b"


def test_the_pipeline_never_builds_a_site_named_after_telegram():
    llm = FakeLLM([(MasterPlan, plan(site_name="Telegram Trading", style="shop", language="en")),
                   (SiteFiles, {"files": [{"path": "index.html", "content": en_page("<p>Gifts.</p>")}]}),
                   (Review, review())])
    agentack = FakeAgenTack()
    events = list(run_pipeline(REQUEST, llm=llm, agentack=agentack.client(), models=MODELS))
    assert "Telegram Trading" not in llm.calls[1].prompt
    assert events[-1].type == "published"


def test_the_planner_is_told_no_brand_names():
    text = (PROMPTS / "planner.md").read_text(encoding="utf-8")
    assert 'not "Telegram Trading"' in text and "Etsy, TikTok, YouTube or Apple" in text


# ---- 3. no invented products or promises ----------------------------------------------------------------

ABOUT = ("<h2>About us</h2><p>We read and answer messages quickly.</p><p>Every piece is chosen with care: no mass-produced "
         "goods.</p><p>Telegram messages are encrypted. Your order details and personal information stay private.</p>")


def test_the_live_about_page_promises_are_found():
    found = [i.detail for i in quality.unprovided_claims([f("about.html", en_page(ABOUT))], REQUEST)]
    assert found == [
        'claims speed ("answer messages quickly"), which the person did not say; remove it or reword it without the claim',
        'claims privacy ("stay private"), which the person did not say; remove it or reword it without the claim',
        'claims encryption ("encrypted"), which the person did not say; remove it or reword it without the claim',
        'claims handmade goods ("mass-produced"), which the person did not say; remove it or reword it without the claim',
    ]


def test_promises_the_person_made_and_ordinary_words_pass():
    said = "We answer messages quickly and everything is handmade. Payment is secure."
    page = en_page("<p>We answer messages quickly. Handmade gifts. Secure payment.</p>")
    assert quality.unprovided_claims([f("index.html", page)], said) == []
    plain = en_page("<p>Read our privacy policy. Secure your spot at the market. We sell gifts.</p>")
    assert quality.unprovided_claims([f("index.html", plain)], REQUEST) == []


def test_fast_delivery_and_secure_checkout_are_claims_in_persian_too():
    page = en_page("<p>Fast delivery and secure checkout.</p><p>ارسال سریع</p>")
    kinds = [i.detail.split(" (")[0] for i in quality.unprovided_claims([f("index.html", page)], REQUEST)]
    assert kinds == ["claims speed", "claims security"]


SHOP = ('<section class="hero hero--intro"><h1>Gifts and goods</h1><p>Order on Telegram.</p></section>'
        '<section class="section" id="shop"><h2>Our products</h2><ul class="products">'
        + "".join(f'<li class="product"><h3>{n}</h3><p>{d}</p><a class="button" href="https://t.me/{NUMBER}">Order</a></li>'
                  for n, d in [("Scented Candles", "Soy wax, lightly scented."), ("Leather Wallets", "Slim and sturdy."),
                               ("Ceramic Mugs", "For your morning coffee."), ("Linen Totes", "Carry everything."),
                               ("Wooden Coasters", "A set of four."), ("Silver Rings", "Simple everyday rings.")])
        + '</ul></section><section class="section" id="order"><h2>How to order</h2><ol><li>Message us on Telegram.</li>'
        '<li>We confirm the price.</li></ol></section>')
NAV = '<nav class="site-nav"><ul><li><a href="#shop">Shop</a></li><li><a href="#order">Order</a></li></ul></nav>'


def test_six_invented_products_are_left_out_with_their_section_and_link():
    html = structure.drop_unnamed_products(en_page(SHOP, NAV), REQUEST, "Parcel Corner")
    assert 'class="products"' not in html and 'id="shop"' not in html and 'href="#shop"' not in html
    assert 'id="order"' in html and "How to order" in html and 'href="#order"' in html and "Gifts and goods" in html


def test_products_the_person_named_stay():
    said = "my shop sells scented candles and ceramic mugs, order on telegram"
    page = en_page(SHOP, NAV)
    assert structure.drop_unnamed_products(page, said, "Parcel Corner") == page


def test_a_product_list_beside_other_content_goes_alone():
    body = ('<section class="section" id="shop"><h2>Shop</h2><ul class="products"><li class="product"><h3>Silver Rings</h3>'
            '</li><li class="product"><h3>Linen Totes</h3></li></ul><ul><li>Delivery across Yerevan</li></ul></section>')
    html = structure.drop_unnamed_products(en_page(body), REQUEST)
    assert 'class="products"' not in html and 'id="shop"' in html and "Delivery across Yerevan" in html


def build(body: str) -> dict:
    return {"files": [{"path": "index.html", "content": en_page(body, NAV)}], "summary": "A shop site."}


def test_the_published_shop_shows_how_to_order_and_asks_for_products():
    shop_plan = plan(site_name="Parcel Corner", style="shop", language="en", request_language="en", useful_details=[])
    # Every section shows something to look at (since the shop redesign): a button in the intro, the steps as steps.
    shown = SHOP.replace("<p>Order on Telegram.</p>", f'<p>Order on Telegram.</p><a class="button" href="https://t.me/{NUMBER}">Order</a>'
                         ).replace("<ol>", '<ol class="steps">')
    site = (SiteFiles, build(shown))
    llm = FakeLLM([(MasterPlan, shop_plan), site, (Review, review())])
    events = list(run_pipeline(f"{REQUEST}. My number is {NUMBER}", llm=llm, agentack=FakeAgenTack().client(),
                               models=MODELS))
    assert events[-1].type == "published"
    index = next(x.content for x in events[-1].files if x.path == "index.html")
    assert 'class="products"' not in index and "How to order" in index
    text = next(e.data["text"] for e in events if e.type == "summary")
    assert "Details you can add: the products you sell (a name each, and prices if you like)" in text


def test_the_shop_style_and_prompts_forbid_an_invented_product_list():
    shop = (Path(__file__).parent.parent / "agent" / "design" / "styles" / "shop.md").read_text(encoding="utf-8")
    assert "A product list the person named nothing of is removed in code" in shop
    assert "never a product list, never made-up items" in shop and "never `.products`" in shop
    assert "list the kinds of things they said they sell" not in shop
    assert "no product list or product cards at all" in (PROMPTS / "builder.md").read_text(encoding="utf-8")
    assert "encryption" in (PROMPTS / "reviewer.md").read_text(encoding="utf-8")


# ---- 4. a bare product card alone under pictured ones ----------------------------------------------------

def products(n: int, pictured: int, text: str = "A short line about it.") -> str:
    items = "".join(
        f'<li class="product">{f"<img class=product__media src=images/p{i}.webp alt=x width=400 height=400>" if i < pictured else ""}'
        f"<h3>Piece {i + 1}</h3><p>{text}</p></li>" for i in range(n))
    return f'<section class="section"><div class="container"><h2>Pieces</h2><ul class="products">{items}</ul></div></section>'


def test_a_stock_photo_on_a_product_card_is_taken_off():
    page = en_page('<ul class="products"><li class="product"><div><img class="product__media" '
                   'src="images/stock-gift-box.webp" alt="Gift box"></div><h3>Gift box</h3></li>'
                   '<li class="product"><img class="product__media" src="images/mug.webp" alt="Mug"><h3>Mug</h3></li></ul>')
    out = structure.unstock_products(page)
    assert "stock-gift-box" not in out and "<div></div>" not in out and "images/mug.webp" in out


def test_a_bare_card_under_pictured_ones_is_named():
    found = render.orphan_problems({"width": 600, "orphans": [{"where": "ul.products", "n": 3, "mixed": True}]}, "phone")
    assert found == ["the last card of ul.products (3 cards) has no picture and sits alone on its row under cards that "
                     "have one, at phone size (600 px wide); give every card a picture or none (in a shop only the "
                     "person's own photo of that product, never a stock photo)"]


def pictures() -> list[SiteFile]:
    import base64
    import io

    from PIL import Image

    out = []
    for i in range(3):
        buf = io.BytesIO()
        Image.new("RGB", (400, 400), (200, 120 + 20 * i, 90)).save(buf, "WEBP")
        out.append(SiteFile(path=f"images/p{i}.webp", content=base64.b64encode(buf.getvalue()).decode(), encoding="base64"))
    return out


def test_real_the_live_bare_third_card_is_reported(real_browser, monkeypatch):
    monkeypatch.setattr(render, "VIEWPORTS", (("phone", 600, 844),))
    found = render.check_pages([f("index.html", en_page(products(3, 2))), base_css("shop"), *pictures()])
    assert [i.category for i in found if "has no picture and sits alone" in i.detail] == [render.QUALITY]


def test_real_cards_all_pictured_or_all_bare_are_not_reported(real_browser, monkeypatch):
    monkeypatch.setattr(render, "VIEWPORTS", (("phone", 600, 844), ("desktop", 1280, 800)))
    for pictured in (0, 3):
        found = render.check_pages([f("index.html", en_page(products(3, pictured))), base_css("shop"), *pictures()])
        assert not [i for i in found if "sits alone" in i.detail], pictured


def test_real_the_orphan_check_now_sees_the_style_lists(real_browser):
    # A page's own two columns on .products at desktop: the third card is left alone, narrower than the list.
    css = ".products.products.products{grid-template-columns:repeat(2,minmax(0,1fr))!important}"
    page = en_page(products(3, 0)).replace("</head>", f"<style>{css}</style></head>")
    found = [i for i in render.check_pages([f("index.html", page), base_css("shop")]) if "sits alone" in i.detail]
    assert found and "ul.products" in found[0].detail


# ---- 5. one column on a narrow phone, and a check for squeezed lines --------------------------------------

LONG = "Message us the item you want and the address it goes to, and we reply with the total."


def per_row(html: str, selector: str, width: int, style: str = "shop") -> list[int]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(args=render.BROWSER_ARGS)
        try:
            page = browser.new_page(viewport={"width": width, "height": 800})
            page.route("**/*", lambda r: r.abort())
            page.set_content(html.replace("</head>", f"<style>{base_css(style).content}</style></head>"))
            tops = page.evaluate(f"[...document.querySelector('{selector}').children].map(c => Math.round(c.offsetTop))")
        finally:
            browser.close()
    return [tops.count(t) for t in dict.fromkeys(tops)]


STEPS = ('<section class="section"><div class="container"><h2>How to order</h2><div class="grid" style="--grid-min:9rem">'
         + "".join(f'<div class="card"><h3>Step {i}</h3><p>{LONG}</p></div>' for i in range(1, 5)) + "</div></div></section>")


def test_real_shop_cards_with_text_go_one_to_a_row_below_480(real_browser):
    assert per_row(en_page(products(4, 0, LONG)), ".products", 375) == [1, 1, 1, 1]
    assert per_row(en_page(STEPS), ".grid", 375) == [1, 1, 1, 1]
    # Wider phones keep two across, and a list of titles alone stays two across on a narrow one.
    assert per_row(en_page(products(4, 0, LONG)), ".products", 600) == [2, 2]
    titles = en_page(products(4, 0).replace("<p>A short line about it.</p>", ""))
    assert per_row(titles, ".products", 375) == [2, 2]


def test_real_squeezed_card_text_is_reported_where_the_style_allows_it(real_browser, monkeypatch):
    monkeypatch.setattr(render, "VIEWPORTS", (("phone", 375, 812),))
    found = [i for i in render.check_pages([f("index.html", en_page(STEPS)), base_css("clinic")])
             if "squeezed into lines" in i.detail]
    assert found and found[0].category == render.QUALITY and "div.grid" in found[0].detail
    assert not [i for i in render.check_pages([f("index.html", en_page(STEPS)), base_css("shop")])
                if "squeezed into lines" in i.detail]


def test_squeezed_lines_are_named():
    found = render.orphan_problems({"width": 375, "short_lines": [
        {"where": "div.grid", "text": "Message us the item you want and the", "chars": 14, "lines": 6}]}, "phone")
    assert found == ['text in the cards of div.grid is squeezed into lines of about 14 characters ("Message us the item '
                     'you want and the", 6 lines) at phone size (375 px wide); put fewer cards side by side there (one '
                     "column on a phone: no columns of your own on base.css's .grid, .products or .steps) or shorten the text"]


@pytest.mark.parametrize("style", ["shop"])
def test_the_narrow_phone_rule_is_in_the_shop_layer(style):
    assert "@media (max-width: 479px)" in base_css(style).content


# ---- the live site's own pages (index, shop, about, contact as published; address and number made up) ------
# Every Telegram button there linked to contact.html; the only number on the site was tel:+37410000000.

LIVE = Path(__file__).parent / "fixtures" / "real" / "telegram-shop"


def live_pages() -> list[SiteFile]:
    return [f(p.name, p.read_text(encoding="utf-8")) for p in sorted(LIVE.glob("*.html"))]


def live_fixed(given: str = REQUEST) -> dict[str, str]:
    out, _ = autofix.autofix([*live_pages(), base_css("shop")], site_name="Telegram Trading", logos=set(),
                             uploaded=set(), language="en", given=given)
    return {x.path: x.content for x in out if x.path.endswith(".html")}


def telegram_links(html: str) -> list[tuple[str, str]]:
    """The Telegram buttons and links: every link whose words name Telegram, except the site's name (the logo)."""
    return [(n.attrs.get("href"), structure.text_of(html, n)) for n in structure.tree(html).walk()
            if n.tag == "a" and "telegram" in structure.text_of(html, n).lower() and "brand" not in n.attrs.get("class", "")]


def brand_links(html: str) -> list[str]:
    return [n.attrs.get("href") for n in structure.tree(html).walk() if n.tag == "a" and "brand" in n.attrs.get("class", "")]


def test_live_telegram_buttons_to_contact_html_get_the_sites_number():
    snippet = (f'<p><a class="button" href="contact.html">Order on Telegram</a></p>'
               f'<p><a href="tel:{NUMBER}"><bdi dir="ltr">+374 10 000000</bdi></a></p>')
    number = autofix.contact_number("", [f("index.html", snippet)])
    assert number == "37410000000"
    html, gone = autofix.fix_messaging_links(snippet, number)
    assert gone == [] and f'<a class="button" href="https://t.me/{NUMBER}" target="_blank" rel="noopener">Order on Telegram</a>' in html
    assert f'href="tel:{NUMBER}"' in html  # the call link stays a call link


def test_the_persons_own_number_comes_first():
    files = [f("index.html", '<a href="tel:+37455123456">Call</a>')]
    assert autofix.contact_number("Telegram: +374 10 000000, call +374 55 123456", files) == "37410000000"
    assert autofix.contact_number("my shop, order on telegram", files) == "37455123456"
    assert autofix.contact_number("call 010000000", [f("index.html", '<a href="tel:010000000">x</a>')]) is None


@pytest.mark.parametrize("given", [REQUEST, f"{REQUEST}\nTelegram number: +374 10 000000"])
def test_every_live_telegram_link_opens_telegram_and_the_bar_shows_it_first(given):
    pages = live_fixed(given)
    for path, html in pages.items():
        found = telegram_links(html)
        assert found, path
        for href, words in found:
            assert href == f"https://t.me/{NUMBER}", (path, words, href)
        assert f'href="tel:{NUMBER}"' in html, path
        assert brand_links(html) == ["index.html", "index.html"], path  # the logo in the header and the footer
        bar = html[html.index(action_bar.MARK):]
        assert bar.index(">Telegram</span>") < bar.index(">Call</span>"), path
    words = {w for html in pages.values() for _, w in telegram_links(html)}
    assert {"Order on Telegram", "Message on Telegram", "Open Telegram chat", "Telegram"} <= words


def test_live_buttons_are_removed_only_with_no_number_anywhere():
    page = live_pages()[3].content.replace(f"tel:{NUMBER}", "tel:")  # shop.html without its number
    assert live_pages()[3].path == "shop.html"
    html, gone = autofix.fix_messaging_links(page, autofix.contact_number(REQUEST, [f("shop.html", page)]))
    assert set(gone) == {"telegram"} and not telegram_links(html)


def live_site_without_products():
    return structure.drop_unnamed_products_site(live_pages(), REQUEST, "Telegram Trading")


def test_live_shop_page_left_with_only_contact_and_faq_is_removed_with_every_link_to_it():
    files, dropped, gone = live_site_without_products()
    assert dropped and gone == ["shop.html"]
    pages = {x.path: x.content for x in files}
    assert sorted(pages) == ["about.html", "contact.html", "index.html"]
    for path, html in pages.items():
        assert "shop.html" not in html, path
        assert ">Shop</a>" not in html, path  # the nav entry, header and footer
        for button in ("Browse products", "See all products", "Browse the shop</a>"):
            assert button not in html, (path, button)
    # The home page keeps its heading, its other buttons and the steps that share the products class.
    index = pages["index.html"]
    assert "<h1>Handmade &amp; Craft" in index and "Order on Telegram" in index and "How to order" in index
    assert "Featured products" not in index and "Craft Textiles" not in index
    # About keeps its other button; contact keeps the words around the removed one.
    assert "Get in touch" in pages["about.html"] and '<div class="actions">' in pages["about.html"]
    assert "Browse the shop, pick what you love" in pages["contact.html"]


def test_the_live_shop_page_keeps_its_h1_when_only_its_list_goes():
    shop = next(x.content for x in live_pages() if x.path == "shop.html")
    html = structure.drop_unnamed_products(shop, REQUEST, "Telegram Trading")
    assert "<h1>All products</h1>" in html and 'class="products"' not in html
    assert structure.emptied(html)
    assert not structure.emptied(next(x.content for x in live_pages() if x.path == "about.html"))


def test_a_page_with_more_than_contact_stays():
    body = ('<section class="section"><h1>Shop</h1><ul class="products"><li class="product"><h3>Silver Rings</h3>'
            '<a class="button" href="contact.html">Order</a></li></ul></section><section class="section"><h2>Our story'
            '</h2><p>We started at a weekend market.</p></section>')
    files, dropped, gone = structure.drop_unnamed_products_site([f("shop.html", en_page(body))], REQUEST)
    assert dropped and gone == [] and "Our story" in files[0].content and "<h1>Shop</h1>" in files[0].content


def test_unlinking_keeps_the_words_of_a_link_in_running_text():
    html = ('<nav><ul><li><a href="index.html">Home</a></li><li><a href="shop.html">Shop</a></li></ul></nav>'
            '<p>See <a href="shop.html#new">the shop</a> or write.</p><div class="center"><a class="button" '
            'href="./shop.html">All</a></div><a href="https://shop.html.example/">x</a>')
    out = structure.unlink_page(html, "index.html", "shop.html")
    assert out == ('<nav><ul><li><a href="index.html">Home</a></li></ul></nav><p>See the shop or write.</p>'
                   '<a href="https://shop.html.example/">x</a>')


def live_header() -> str:
    index = next(x.content for x in live_pages() if x.path == "index.html")
    return index[index.index("<header"):index.index("</header>") + len("</header>")]


def test_the_live_logo_named_telegram_stays_a_link_home():
    page = live_header() + '<a class="button" href="contact.html">Order on Telegram</a>'
    assert '<a class="brand" href="index.html">Telegram Trading</a>' in page
    html, gone = autofix.fix_messaging_links(page, "37410000000", "Telegram Trading")
    assert gone == [] and '<a class="brand" href="index.html">Telegram Trading</a>' in html
    assert f'<a class="button" href="https://t.me/{NUMBER}" target="_blank" rel="noopener">Order on Telegram</a>' in html
    assert 'href="index.html" aria-current="page">Home</a>' in html  # the nav is untouched
    # The check does not report the logo either.
    assert [m[2] for m in quality.messaging_mismatches(page, "Telegram Trading")] == ["Order on Telegram"]


def test_a_name_the_person_gave_with_telegram_in_it_is_never_rewritten():
    name = "Telegram Gifts Yerevan"
    links = [f'<a class="brand" href="index.html">{name}</a>',  # the logo
             f'<a href="index.html">{name}</a>',  # home, without the class
             f'<a href="about.html">{name}</a>',  # the site's name, wherever it leads
             '<a href="./">Telegram Gifts</a>', '<a href="/">Telegram</a>', '<a href="../index.html#top">Telegram</a>']
    for link in links:
        assert autofix.fix_messaging_links(link, "37410000000", name) == (link, []), link
    order = '<a class="button" href="#order">Order on Telegram</a>'
    assert autofix.fix_messaging_links(order, "37410000000", name)[0] == (
        f'<a class="button" href="https://t.me/{NUMBER}" target="_blank" rel="noopener">Order on Telegram</a>')
    page = en_page(f'<section class="section"><p>{links[2]}</p><p>{order}</p></section>').replace(
        "Parcel Corner", name)
    out, _ = autofix.autofix([f("index.html", page), base_css("shop")], site_name=name, logos=set(), uploaded=set(),
                             language="en", given=f"My shop {name}, order on Telegram: +374 10 000000")
    html = next(x.content for x in out if x.path == "index.html")
    assert brand_links(html) == ["index.html"] and links[2] in html and f'href="https://t.me/{NUMBER}" target="_blank" rel="noopener">Order on' in html
