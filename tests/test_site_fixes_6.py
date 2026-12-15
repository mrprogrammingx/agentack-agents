"""A live product-less shop build (style "shop", after #26), and what was still wrong with it:
1. chat links opened in the same tab; 2. stock photos of branded shelves and foreign signs; 3. a clothes rack on a shop
that sells no clothes; 4. "How to order" drawn as products; 5. plain buttons; 6. a thick accent line under the header;
7. the same contact links four times; 8. no order band. Each rule has its unit tests; the last part runs a
product-less shop page (tests/fixtures/real/shop-no-products/) through autofix and the real browser."""

import base64
import inspect
import io
import re
from pathlib import Path

import httpx
import pytest
from PIL import Image

from agent import action_bar, autofix, render, stock, structure
from agent.checks import ACCOUNT_LIMITS
from agent.design import styles
from agent.pipeline import base_css, run_pipeline
from agent.schemas import MasterPlan, PhotoFit, Review, SiteFile, SiteFiles
from agent.stock import Pexels, off_kind, photo_checker
from tests.fakes import FakeAgenTack, FakeLLM, plan, review
from tests.test_site_fixes_3 import scene, title_card
from tests.test_site_fixes_4 import MODELS, en_page, f

TG, WA, TEL = "https://t.me/+37410000000", "https://wa.me/37410000000", "tel:+37410000000"
NEW_TAB = 'target="_blank" rel="noopener"'


def shop(body: str, nav: str = "") -> list[SiteFile]:
    return [f("index.html", en_page(body, nav)), base_css("shop")]


def fixed(body: str, **kw) -> str:
    out, _ = autofix.autofix(shop(body), site_name="Parcel Corner", logos=set(), uploaded=set(), language="en", **kw)
    return next(x.content for x in out if x.path == "index.html")


def anchors(html: str) -> list[str]:
    return re.findall(r"<a\b[^>]*>", html)


# ---- 1. links to other sites open in a new tab -----------------------------------------------------------------

@pytest.mark.parametrize("href", [TG, WA, "https://api.whatsapp.com/send?phone=37410000000",
                                  "https://example.agentack.test/catalogue", "//example.agentack.test/x"])
def test_a_link_to_another_site_opens_in_a_new_tab(href):
    html = autofix.new_tab_links(f'<p><a class="button" href="{href}">Go</a></p>')
    assert f'<a class="button" href="{href}" {NEW_TAB}>Go</a>' in html


@pytest.mark.parametrize("href", [TEL, "mailto:shop@example.agentack.test", "about.html", "#contact", "/", "index.html#x"])
def test_calls_emails_and_the_sites_own_links_stay_in_the_tab(href):
    html = f'<a href="{href}">Go</a>'
    assert autofix.new_tab_links(html) == html


def test_the_sites_own_address_and_an_existing_rel_are_respected():
    own = '<a href="https://example.agentack.test/about.html">About</a>'
    assert autofix.new_tab_links(own, "https://example.agentack.test/") == own
    assert autofix.new_tab_links(f'<a href="{TG}" rel="nofollow" target="_self">x</a>') == (
        f'<a href="{TG}" rel="nofollow noopener" target="_blank">x</a>')
    done = f'<a href="{TG}" target="_blank" rel="noopener noreferrer">x</a>'
    assert autofix.new_tab_links(done) == done


def test_the_action_bar_and_rewritten_buttons_open_chats_in_a_new_tab():
    bar = action_bar.add_bar(f'<body><a href="{WA}">WhatsApp</a><a href="{TEL}">Call</a></body>')
    assert f'<a href="{WA}" {NEW_TAB}>' in bar and f'<a href="{TEL}"><span' in bar
    html, _ = autofix.fix_messaging_links('<a class="button" href="#order">Order on Telegram</a>', "37410000000")
    assert html == f'<a class="button" href="{TG}" {NEW_TAB}>Order on Telegram</a>'


def test_after_autofix_every_external_link_on_a_built_page_opens_in_a_new_tab():
    html = fixed(f'<section class="section"><h2>Find us</h2><p><a href="{TG}">Telegram</a> · <a href="{TEL}">Call</a> · '
                 '<a href="https://example.agentack.test/map">Map</a></p></section>')
    for tag in anchors(html):
        href = re.search(r'href="([^"]*)"', tag).group(1)
        assert ('target="_blank"' in tag) == href.startswith("https://"), tag


# ---- 2. no branded shelves, signs or foreign text from the stock library ----------------------------------------

def jpeg_of(data: bytes) -> bytes:
    buf = io.BytesIO()
    Image.open(io.BytesIO(data)).convert("RGB").save(buf, "JPEG", quality=92)
    return buf.getvalue()


def library(hits: list[tuple[str, bytes]]) -> Pexels:
    """A stock library whose one search finds `hits` (tags, picture), in order."""
    pictures = {f"https://images.pexels.com/photos/{n}/a.jpeg": data for n, (_, data) in enumerate(hits)}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.pexels.com":
            return httpx.Response(200, json={"photos": [
                {"alt": tags, "src": {"large2x": f"https://images.pexels.com/photos/{n}/a.jpeg"}}
                for n, (tags, _) in enumerate(hits)]})
        return httpx.Response(200, content=pictures[str(request.url)])

    return Pexels("k", transport=httpx.MockTransport(handler))


def test_a_candidate_that_is_mostly_text_is_skipped_before_the_vision_question():
    asked = []
    found = library([("grocery store", jpeg_of(title_card())), ("grocery store", jpeg_of(scene()))]).photos(
        ["grocery store"], ACCOUNT_LIMITS, fits=lambda data, q: asked.append(q) or True)
    assert len(found) == 1 and asked == ["grocery store"]  # one question: for the photo, not for the sign


@pytest.mark.parametrize("tags", ["vintage shop, signage, shelf", "brand, bottles", "neon sign, store", "product labels"])
def test_a_candidate_tagged_as_lettering_or_a_brand_is_skipped(tags):
    asked = []
    found = library([(tags, jpeg_of(scene())), ("grocery shelf", jpeg_of(scene()))]).photos(
        ["grocery shelf"], ACCOUNT_LIMITS, fits=lambda data, q: asked.append(q) or True)
    assert [n.role for _, n in found] == ["stock photo of grocery shelf"] and len(asked) == 1


def test_the_vision_question_turns_down_brands_signs_and_foreign_text():
    llm = FakeLLM([(PhotoFit, {"fits": True})])
    photo_checker(llm, "r", "A grocery shop in Yerevan", language="hy")(jpeg_of(scene()), "grocery store")
    assert "The site's language: hy" in llm.calls[0].prompt[0]["text"]
    source = inspect.getsource(stock.photo_checker)  # the system prompt the model is given
    for words in ("readable brand names", "shop signs", "writing in a language other than the site's", "packaging"):
        assert words in source


# ---- 3. only goods of the kinds the shop sells -------------------------------------------------------------------

KINDS = ["grocery store shelves", "pantry jars", "cleaning supplies shelf", "toiletries", "drinks"]


def test_tags_of_goods_the_shop_does_not_sell_are_off():
    assert off_kind("clothes rack, fashion, boutique", KINDS, "A small grocery shop") == "clothes"
    assert off_kind("wine bottles, cellar", KINDS) == "alcohol"
    assert off_kind("clothes rack, fashion", ["clothes rack", "shoes"], "a clothes shop") is None
    assert off_kind("street, morning, shop window", KINDS) is None  # a mood shot names no goods
    assert off_kind("clothes rack", [], "") is None  # no kinds given (not a shop): the model decides


def test_a_clothes_rack_on_a_grocery_shop_is_skipped_for_the_next_candidate():
    asked = []
    found = library([("clothes rack, hangers, fashion", jpeg_of(scene())), ("pantry jars, rice", jpeg_of(scene()))]).photos(
        ["pantry jars"], ACCOUNT_LIMITS, fits=lambda data, q: asked.append(q) or True, categories=KINDS,
        summary="A small grocery shop")
    assert [n.role for _, n in found] == ["stock photo of pantry jars, rice"] and len(asked) == 1


def test_the_vision_question_names_the_kinds_sold():
    llm = FakeLLM([(PhotoFit, {"fits": False})])
    assert photo_checker(llm, "r", "A small grocery shop", categories=KINDS)(jpeg_of(scene()), "pantry jars") is False
    text = llm.calls[0].prompt[0]["text"]
    assert "The kinds of goods it sells (only these): grocery store shelves, pantry jars, cleaning supplies shelf" in text


def test_the_pipeline_gives_a_shops_kinds_to_the_photo_check():
    from tests.test_stock import pexels

    llm = FakeLLM([(MasterPlan, plan(style="shop", summary="A small grocery shop", photo_queries=KINDS[:2])),
                   (PhotoFit, {"fits": True}), (PhotoFit, {"fits": True}), (SiteFiles, {"files": [
                       {"path": "index.html", "content": en_page("<p>Hi</p>")}], "summary": "A shop."}), (Review, review())])
    list(run_pipeline("a grocery shop", llm=llm, agentack=FakeAgenTack().client(), models=MODELS, stock=pexels()))
    fit = [c for c in llm.calls if c.schema == "PhotoFit"]
    assert fit and all("pantry jars" in c.prompt[0]["text"] and "only these" in c.prompt[0]["text"] for c in fit)


# ---- 4. steps are .steps, never .products --------------------------------------------------------------------------

STEPS = ('<section class="section" id="how"><div class="container"><h2>How to order</h2><ul class="products">'
         '<li class="product"><h3>Write your list</h3><p>Send it on Telegram.</p></li>'
         '<li class="product"><h3>We confirm</h3><p>We reply with the total.</p></li>'
         '<li class="product"><h3>Collect</h3><p>At the shop.</p></li></ul></div></section>')
NUMBERED = ('<section class="section"><h2>Easy</h2><ul class="products">'
            '<li class="product"><span class="badge">1</span><h3>Choose</h3><p>Pick.</p></li>'
            '<li class="product"><span class="step-num">2</span><h3>Message</h3><p>Write.</p></li>'
            '<li class="product"><h3>3. Receive</h3><p>Done.</p></li></ul></section>')
GOODS = ('<section class="section" id="shop"><h2>Our products</h2><ul class="products">'
         f'<li class="product"><h3>Rice</h3><p>1 kg.</p><a class="button" href="{TG}">Order</a></li>'
         f'<li class="product"><h3>Tea</h3><p>Black.</p><a class="button" href="{TG}">Order</a></li></ul></section>')


def test_steps_in_a_how_to_order_section_become_steps():
    html = structure.products_to_steps(STEPS)
    assert '<ol class="steps"><li><h3>Write your list</h3><p>Send it on Telegram.</p></li>' in html
    assert "products" not in html and "product" not in html


def test_numbered_items_become_steps_without_their_numbers():
    html = structure.products_to_steps(NUMBERED)
    assert html.count("<li>") == 3 and '<ol class="steps">' in html
    assert "<h3>Choose</h3>" in html and "<h3>Message</h3>" in html and "<h3>Receive</h3>" in html
    assert ">1<" not in html and ">2<" not in html and "3." not in html


def test_goods_and_an_ordering_section_with_order_buttons_stay_products():
    assert structure.products_to_steps(GOODS) == GOODS
    order_now = GOODS.replace("Our products", "Order online")
    assert structure.products_to_steps(order_now) == order_now  # each card has its own order button


def test_a_shop_grid_of_steps_becomes_steps_not_products():
    grid = ('<section class="section"><h2>How it works</h2><div class="grid">'
            '<div class="card"><h3>Browse</h3><p>Look.</p></div><div class="card"><h3>Message</h3><p>Write.</p></div>'
            '<div class="card"><h3>Receive</h3><p>Done.</p></div></div></section>')
    html = structure.use_style_lists(grid, "shop")
    assert '<ol class="steps">' in html and "products" not in html


def test_the_builders_steps_as_products_is_a_quality_issue_and_autofix_rewrites_them():
    [issue] = structure.steps_as_products(shop(STEPS))
    assert issue.category == "quality" and 'the steps under "How to order" are written as products' in issue.detail
    html = fixed(STEPS)
    assert '<ol class="steps">' in html and structure.steps_as_products([f("index.html", html)]) == []


def test_steps_are_never_removed_with_invented_products():
    page = en_page(GOODS + STEPS)
    files, dropped, _ = structure.drop_unnamed_products_site([f("index.html", structure.products_to_steps(page))],
                                                            "a grocery shop, order on telegram")
    html = files[0].content
    assert dropped and "Our products" not in html and '<ol class="steps">' in html and "Write your list" in html


def test_the_lesson_goes_to_the_next_round_but_never_makes_one():
    body = STEPS + f'<section class="section"><h2>Hi</h2><p><a class="button" href="{TG}">Order on Telegram</a></p></section>'
    one = {"files": [{"path": "index.html", "content": en_page(body)}], "summary": "A shop."}
    llm = FakeLLM([(MasterPlan, plan(style="shop", language="en")), (SiteFiles, one), (Review, review())])
    events = list(run_pipeline("a shop, order on telegram +374 10 000000", llm=llm, agentack=FakeAgenTack().client(),
                               models=MODELS))
    assert events[-1].type == "published" and [c.schema for c in llm.calls] == ["MasterPlan", "SiteFiles", "Review"]
    # With another reason for a round, the Builder hears about the steps too.
    twice = body.replace("<h2>Hi</h2>", f'<h2>Hi</h2><a class="button" href="{TG}">A</a><a class="button" href="{TG}">B</a>')
    llm = FakeLLM([(MasterPlan, plan(style="shop", language="en")),
                   (SiteFiles, {"files": [{"path": "index.html", "content": en_page(twice)}], "summary": "A shop."}),
                   (SiteFiles, one), (Review, review())])
    list(run_pipeline("a shop, order on telegram +374 10 000000", llm=llm, agentack=FakeAgenTack().client(), models=MODELS))
    fix_round = llm.calls[2].prompt
    assert "shows the contact link" in fix_round and 'the steps under "How to order" are written as products' in fix_round


# ---- 5. buttons with a modern finish, readable in light and dark sections -----------------------------------------

def rule(css: str, selector: str) -> str:
    m = re.search(r"(?m)^" + re.escape(selector) + r"\s*\{([^}]*)\}", css)
    assert m, selector
    return m.group(1)


def test_buttons_have_padding_shadow_hover_press_and_a_focus_ring():
    css = styles.css("shop")
    button = rule(css, ".button")
    assert "padding: .8rem 1.6rem" in button and "font-weight: 700" in button and "box-shadow:" in button
    assert "border-radius: var(--button-radius, 999px)" in button and "--button-radius: 10px" in css
    assert "translateY(-2px)" in rule(css, ".button:hover") and "brightness(.93)" in rule(css, ".button:hover")
    assert "translateY(0)" in rule(css, ".button:active") and "brightness(.86)" in rule(css, ".button:active")
    assert "outline: 3px solid var(--accent)" in rule(css, ".button:focus-visible")
    ghost = rule(css, ".button--ghost")
    assert "transparent" not in ghost.split("border-color")[0] and "color-mix(in srgb, var(--accent) 13%, var(--surface))" in ghost
    for style in styles.STYLES:  # every style's radius goes through the variable, so focus never changes it
        assert not re.search(r"^\.button \{ border-radius", styles.css(style), re.M)


def luminance(rgb) -> float:
    def channel(c):
        c /= 255
        return c / 12.92 if c <= .03928 else ((c + .055) / 1.055) ** 2.4
    r, g, b = map(channel, rgb)
    return .2126 * r + .7152 * g + .0722 * b


def contrast(a, b) -> float:
    la, lb = sorted([luminance(a), luminance(b)], reverse=True)
    return (la + .05) / (lb + .05)


def mix(a, b, share_a: float):
    return tuple(share_a * x + (1 - share_a) * y for x, y in zip(a, b))


def hex_rgb(h: str):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def test_the_filled_second_button_is_aa_on_light_and_dark_sections():
    from tests.style_pages import PALETTES

    for palette in PALETTES.values():
        p = dict(re.findall(r"--([\w-]+):(#[0-9a-f]{6})", palette))
        ink, accent, surface, dark = (hex_rgb(p[k]) for k in ("ink", "accent", "surface", "dark"))
        on_dark = hex_rgb(p.get("on-dark", "#fbf8f3"))
        assert contrast(ink, mix(accent, surface, .13)) >= 4.5, palette
        assert contrast(on_dark, mix(on_dark, dark, .14)) >= 4.5, palette


# ---- 6. a hairline under the shop's header ---------------------------------------------------------------------------

def test_the_shop_header_has_a_hairline_not_a_thick_accent_bar():
    header = rule(styles.css("shop").split("/* ---- style: shop")[1], ".site-header")
    assert "3px solid var(--accent)" not in header and "border-bottom: 1px solid var(--line)" in header


# ---- 7. each contact link once per section ------------------------------------------------------------------------

CONTACT = ('<section class="section section--dark" id="contact"><div class="container"><h2>Get in touch</h2><p>Write or call.</p>'
           f'<ul class="contact-list"><li><a href="{TG}">Telegram</a></li><li><a href="{WA}">WhatsApp</a></li>'
           f'<li><a href="{TEL}">+374 10 000000</a></li><li>Main street 1</li></ul>'
           f'<div class="actions"><a class="button" href="{TG}">Message on Telegram</a>'
           f'<a class="button button--ghost" href="{WA}">Message on WhatsApp</a></div></div></section>')
FOOTER = (f'<footer class="site-footer"><ul class="contact-list"><li><a href="{TG}">Telegram</a></li>'
          f'<li><a href="{TEL}">Call</a></li></ul></footer>')


def test_a_list_beside_buttons_with_the_same_links_is_a_problem():
    page = en_page(CONTACT).replace("</main>", "</main>" + FOOTER)
    found = structure.contact_problems([f("index.html", page)])
    assert {re.search(r'link "([^"]+)"', i.detail).group(1) for i in found} == {TG, WA}
    assert all('the section "Get in touch"' in i.detail for i in found)


def test_the_header_button_footer_bar_and_product_cards_do_not_count():
    page = en_page(GOODS + f'<section class="section"><h2>Hi</h2><a class="button" href="{TG}">Order</a></section>',
                   f'<a class="button" href="{TG}">Order</a>').replace("</main>", "</main>" + FOOTER)
    page = action_bar.add_bar(page.replace("</html>", "").replace("</body>", "") + "</body></html>")
    assert structure.contact_problems([f("index.html", page)]) == []


def test_the_buttons_stay_and_the_list_goes():
    html = structure.one_contact_each(CONTACT)
    assert "contact-list" in html and "Main street 1" in html  # an address is not a link: it stays
    assert html.count(TG) == 1 and html.count(WA) == 1 and html.count(TEL) == 1
    assert f'<a class="button button--ghost" href="{TEL}">+374 10 000000</a>' in html  # the call joins the buttons
    assert structure.repeated_contacts(html) == []
    only_links = CONTACT.replace("<li>Main street 1</li>", "")
    assert "contact-list" not in structure.one_contact_each(only_links)


def test_a_list_without_buttons_beside_it_is_kept():
    alone = CONTACT.split('<div class="actions">')[0] + "</div></section>"
    assert structure.one_contact_each(alone) == alone


def test_the_contact_section_is_marked_and_centred_in_the_shop_style():
    html = structure.mark_contact_section(en_page(GOODS + CONTACT))
    assert 'class="section section--dark section--contact" id="contact"' in html
    assert 'id="shop"' in html and html.count("section--contact") == 1
    css = styles.css("shop")
    assert "text-align: center" in rule(css, ".section--contact")
    assert "justify-content: center" in rule(css, ".section--contact :is(.actions, .center .actions)")
    found = structure.contact_section(en_page(GOODS + '<section class="section"><h2>Questions?</h2>'
                                              f'<p><a href="{TEL}">Call</a></p></section>'))
    assert found is not None and found.find("h2") is not None  # named by its heading, never the product list


# ---- 8. a shop without products: one order band before the contact section ----------------------------------------

HERO = (f'<section class="hero hero--split"><div class="container"><h1>Groceries</h1><div class="actions">'
        f'<a class="button" href="{TG}">Order on Telegram</a><a class="button" href="{WA}">Order on WhatsApp</a></div></div></section>')
FILLER = ('<section class="section section--tint"><div class="split"><div><h2>Shopping the way it should feel</h2>'
          '<p>A small shop.</p></div><img src="images/stock-shop.webp" alt=""></div></section>')


def test_a_product_less_shop_home_without_a_band_is_a_problem_and_a_filler_section_is_not_one():
    page = en_page(HERO + FILLER + CONTACT)
    [issue] = structure.order_band_problems([f("index.html", page)], "shop")
    assert "has 0 order bands" in issue.detail and 'class="order-band"' in issue.detail
    assert structure.order_band_problems([f("index.html", page)], "clinic") == []
    assert structure.order_band_problems([f("about.html", page)], "shop") == []
    assert structure.order_band_problems([f("index.html", en_page(HERO + GOODS + CONTACT))], "shop") == []


def test_the_band_is_written_before_the_contact_section_with_the_order_buttons():
    html = autofix.add_order_band(en_page(HERO + FILLER + CONTACT), "index.html", "en", "shop")
    band = html[html.index('<section class="order-band">'):html.index('id="contact"')]
    assert "<h2>Order on Telegram or WhatsApp</h2>" in band
    assert f'<a class="button" href="{TG}">Order on Telegram</a><a class="button" href="{WA}">Order on WhatsApp</a>' in band
    assert html.index("Shopping the way") < html.index("order-band") < html.index("Get in touch")
    assert structure.order_band_problems([f("index.html", html)], "shop") == []
    assert autofix.add_order_band(html, "index.html", "en", "shop") == html


def test_a_band_after_contact_or_without_buttons_is_put_right_and_a_second_one_goes():
    late = en_page(HERO + CONTACT + '<section class="order-band"><div class="container"><h2>Order</h2></div></section>'
                   + '<section class="order-band"><div class="container"><h2>Again</h2></div></section>')
    problems = structure.order_band_problems([f("index.html", late)], "shop")
    assert [p.detail.split(";")[0] for p in problems] == ["the page has 2 order bands"]
    html = autofix.add_order_band(late, "index.html", "en", "shop")
    assert html.count("order-band") == 1 and html.index("order-band") < html.index('id="contact"')
    assert "Again" not in html and structure.order_band_problems([f("index.html", html)], "shop") == []


def test_with_only_a_phone_the_band_says_call_in_the_pages_language():
    body = '<section class="hero"><h1>سلام</h1><p><a class="button" href="tel:+37410000000">تماس</a></p></section>'
    html = autofix.add_order_band(en_page(body), "index.html", "fa", "shop")
    assert "<h2>سفارش تلفنی</h2>" in html and '<a class="button" href="tel:+37410000000">تماس</a>' in html


def test_the_published_shop_gets_its_band_once_the_invented_products_are_left_out():
    body = HERO + GOODS.replace("Rice", "Silver Rings").replace("Tea", "Linen Totes") + CONTACT
    llm = FakeLLM([(MasterPlan, plan(site_name="Parcel Corner", style="shop", language="en", useful_details=[])),
                   (SiteFiles, {"files": [{"path": "index.html", "content": en_page(body)}], "summary": "A shop."}),
                   (Review, review())])
    events = list(run_pipeline("my grocery shop, order on telegram or whatsapp +374 10 000000", llm=llm,
                               agentack=FakeAgenTack().client(), models=MODELS))
    assert events[-1].type == "published", [e.data for e in events if e.type in ("checks", "failed")]
    index = next(x.content for x in events[-1].files if x.path == "index.html")
    assert "Silver Rings" not in index and index.count('<section class="order-band">') == 1
    assert index.index("order-band") < index.index('id="contact"') and f'href="{TG}" {NEW_TAB}' in index


# ---- contact cards are not products --------------------------------------------------------------------------------

def cards(*items: str, head: str = "Get in touch", ident: str = "contact") -> str:
    return (f'<section class="section" id="{ident}"><div class="container"><h2>{head}</h2><ul class="products">'
            + "".join(f'<li class="product">{i}</li>' for i in items) + "</ul></div></section>")


TG_CARD = f'<h3>Telegram</h3><p>Message us any time.</p><a class="button" href="{TG}">Open Telegram</a>'
TEL_CARD = f'<h3>Phone</h3><p>Prefer to call?</p><a class="button button--ghost" href="{TEL}">+374 10 000000</a>'


def first_list(html: str):
    return next(n for n in structure.tree(html).walk() if "products" in n.classes)


@pytest.mark.parametrize("items, head, ident", [
    ((TG_CARD, TEL_CARD), "Get in touch", "contact"),
    ((TG_CARD, TEL_CARD), "Reach the shop", "talk"),  # only contact links, and each card names its channel
    (('<h3>Instagram</h3><a href="https://instagram.com/example">@example</a>',
      '<h3>Email</h3><a href="mailto:shop@example.agentack.test">shop@example.agentack.test</a>'), "Follow", "s"),
    ((f'<h3>Our shop</h3><p>Main street 1.</p><a class="button" href="{TG}">Ask on Telegram</a>',
      "<h3>Hours</h3><p>Every day.</p>"), "Contact us", "x"),  # in the contact section
])
def test_contact_cards_are_not_products(items, head, ident):
    html = en_page(cards(*items, head=head, ident=ident))
    assert structure.is_contact_cards(html, first_list(html))
    assert not structure.has_products(html)
    assert structure.drop_unnamed_products(html, "my shop, order on telegram") == html  # never dropped as invented


@pytest.mark.parametrize("items", [
    (f'<h3>Rice</h3><p>1 kg.</p><a class="button" href="{TG}">Order on Telegram</a>',
     f'<h3>Tea</h3><p>Black.</p><a class="button" href="{TG}">Order</a>'),  # goods with an order button
    (f'<h3>Telegram box</h3><p>$12</p><a href="{TG}">Order</a>', f'<h3>Phone case</h3><p>$9</p><a href="{TEL}">Call</a>'),
    (f'<img src="images/a.webp" alt=""><h3>Telegram</h3><a href="{TG}">Order</a>', TEL_CARD),  # pictured
])
def test_goods_with_order_buttons_stay_products(items):
    html = en_page(cards(*items, head="Our products", ident="shop"))
    assert not structure.is_contact_cards(html, first_list(html)) and structure.has_products(html)


def test_contact_cards_become_the_sections_buttons():
    html = structure.contact_cards_to_buttons(en_page(cards(TG_CARD, TEL_CARD, "<h3>Visit</h3><p>Main street 1</p>")))
    assert 'class="products"' not in html and "<h3>" not in html.split("<h2>")[1]
    assert (f'<p>Visit Main street 1</p><div class="actions"><a class="button" href="{TG}">Open Telegram</a>'
            f'<a class="button button--ghost" href="{TEL}">+374 10 000000</a></div>') in html


def test_a_card_whose_link_the_section_already_shows_adds_no_second_button():
    body = cards(TG_CARD, TEL_CARD).replace("</ul>", f'</ul><div class="actions"><a class="button" href="{TG}">Chat</a></div>')
    html = structure.contact_cards_to_buttons(en_page(body))
    assert html.count(TG) == 1 and html.count(TEL) == 1 and structure.repeated_contacts(html) == []


def test_instagram_is_a_contact():
    assert structure.contact_key("https://www.instagram.com/Example/") == "instagram:example"
    assert structure.contact_key("https://example.agentack.test/instagram") is None


def test_autofix_writes_contact_cards_as_buttons_and_gives_the_band():
    page = en_page(HERO + cards(TG_CARD, TEL_CARD))
    files = autofix.autofix([f("index.html", page), base_css("shop")], site_name="Parcel Corner", logos=set(),
                            uploaded=set(), language="en", given=GIVEN)[0]
    html = files[0].content
    assert 'class="products"' not in html and html.count('<section class="order-band">') == 1
    assert html.index("order-band") < html.index('id="contact"') and "section--contact" in html
    assert structure.order_band_problems(files, "shop") == [] and structure.contact_problems(files) == []


# ---- the product-less shop page, start to finish -------------------------------------------------------------------
# The live page, scrubbed: its address, numbers and Telegram name replaced. Its steps are .products, and so is its
# contact section ("Get in touch": a Telegram card and a Phone card), which kept it from getting an order band.

REAL = Path(__file__).parent / "fixtures" / "real" / "shop-no-products"
GIVEN = ("My shop Handpicked Goods: home and kitchen, fragrance, beauty, gifts. Order on Telegram @example "
         "or call +374 10 000000")
LIVE_TG, LIVE_TEL = "https://t.me/example", "tel:+37410000000"
VIEWPORTS = (("desktop", 1280, 800), ("tablet", 768, 1024), ("phone", 390, 844), ("small", 360, 740))


def photo(path: str) -> SiteFile:
    buf = io.BytesIO()
    Image.new("RGB", (640, 420), "#9aa6a0").save(buf, "WEBP")
    return SiteFile(path=path, content=base64.b64encode(buf.getvalue()).decode(), encoding="base64")


def real_site() -> list[SiteFile]:
    """The page as a new site's is after its last round (invented products dropped: none here), then autofixed."""
    html = (REAL / "index.html").read_text(encoding="utf-8")
    pictures = [photo(p) for p in sorted(set(re.findall(r'src="(images/[^"]+)"', html)))]
    files = [f("index.html", html), f("styles.css", (REAL / "styles.css").read_text(encoding="utf-8")), base_css("shop"),
             *pictures]
    files, dropped, _ = structure.drop_unnamed_products_site(files, GIVEN, "Handpicked Goods")
    assert not dropped  # neither the steps nor the contact cards in .products are a product list
    return autofix.autofix(files, site_name="Handpicked Goods", logos=set(), uploaded={p.path for p in pictures},
                           language="en", given=GIVEN)[0]


def test_the_real_page_is_scrubbed():
    html = (REAL / "index.html").read_text(encoding="utf-8")
    assert "agentack.site" not in html and "openss" not in html
    assert set(re.findall(r"tel:[^\"]+", html)) == {LIVE_TEL} and set(re.findall(r"https://t\.me/[^\"]+", html)) == {LIVE_TG}


def test_the_real_page_before_autofix_has_every_problem():
    html = (REAL / "index.html").read_text(encoding="utf-8")
    page = [f("index.html", html)]
    assert 'target="_blank"' not in html and html.count('<ul class="products">') == 2 and "order-band" not in html
    assert structure.steps_as_products(page)
    root = structure.tree(html)
    contact = structure.contact_section(html, root)
    cards = next(n for n in root.walk() if "products" in n.classes and structure._inside(n, contact))
    assert structure.is_contact_cards(html, cards)  # Telegram and Phone are not goods,
    assert not structure.has_products(html) and structure.needs_order_band(html, "index.html", "shop")  # so a band is due
    assert [p.detail.split(";")[0] for p in structure.order_band_problems(page, "shop")] == ["the page has 0 order bands"]


def test_the_real_page_after_autofix():
    files = real_site()
    html = next(x.content for x in files if x.path == "index.html")
    for tag in anchors(html):  # new-tab messaging links; calls and the page's own links stay
        href = re.search(r'href="([^"]*)"', tag).group(1)
        assert ('target="_blank" rel="noopener"' in tag) == href.startswith("https://"), tag
    assert html.count('<ol class="steps">') == 1 and 'class="products"' not in html and 'class="product"' not in html
    assert "<h3>Browse above</h3>" in html.split('<ol class="steps">')[1].split("</ol>")[0]
    assert html.count('<section class="order-band">') == 1  # one order band, before contact, with the order button
    band = html[html.index('<section class="order-band">'):html.index('id="contact"')]
    assert f'href="{LIVE_TG}"' in band and "<h2>Order on Telegram</h2>" in band
    contact = html[html.index('id="contact"'):html.index("</main>")]
    # right after the band, the contact card (a list), not the band's button again; never product-like cards
    assert "section--contact" in html and '<ul class="contact-list">' in contact and "<h3>" not in contact
    assert 'class="button' not in contact
    assert contact.count(LIVE_TG) == 1 and contact.count(LIVE_TEL) == 1
    assert structure.contact_problems(files) == [] and structure.order_band_problems(files, "shop") == []
    assert structure.steps_as_products(files) == [] and not structure.has_products(html)
    assert "Shopping the way it should feel" in html  # the filler stays, it just doesn't count as the band


def test_real_the_product_less_shop_passes_the_drawn_check(real_browser, monkeypatch):
    monkeypatch.setattr(render, "VIEWPORTS", VIEWPORTS)
    found = render.check_pages(real_site())
    assert [f"{i.category}: {i.detail}" for i in found] == []
