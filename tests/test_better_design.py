"""The causes behind a party site that looked like a template: a photo of the wrong season, a list cramped into two
columns, "ask the host" with no way to, "tonight", dull text and the same section over and over."""

import re

import pytest

from agent import dead_ends, details, finish, render
from agent.agents import builder, planner, reviewer
from agent.contrast_fix import ratio
from agent.pipeline import Models, base_css, run_pipeline, summary_event
from agent.quality import check_quality, relative_dates
from agent.questions import gives_contact, needed
from agent.schemas import MasterPlan, PhotoFit, Review, SiteFile, SiteFiles
from agent.stock import MAX_PER_SEARCH, NOT_FIRST, off_season, photo_checker
from tests.fakes import FakeAgenTack, FakeLLM, plan, review, site
from tests.test_stock import jpeg, pexels

PARTY = "A page for our Christmas party on Friday 18 December at 19:00 at the old mill. Guests should reply by the 10th."


def run(request, *script, **kw):
    llm = FakeLLM(list(script))
    events = list(run_pipeline(request, llm=llm, agentack=FakeAgenTack().client(), models=Models("p", "b", "r"), **kw))
    return events, llm


# ---- 1. photos fit the season and the mood ---------------------------------------------------------------------

def test_a_photo_of_another_season_is_turned_down_by_its_tags():
    christmas = "christmas dinner table a christmas party"
    assert off_season("rose, pink, spring, garden", christmas) and off_season("beach, summer", christmas)
    assert not off_season("candle, table, evening", christmas)  # no season at all: the model decides
    assert not off_season("winter, snow", christmas) and not off_season("tulips", "a flower shop")


@pytest.mark.parametrize("no", ["subject", "season", "mood", "fits"])
def test_a_no_on_any_part_turns_the_photo_down(no):
    yes = {"shows": "pink roses in daylight", "subject": True, "season": True, "mood": True, "fits": True}
    llm = FakeLLM([(PhotoFit, {**yes, no: False}), (PhotoFit, yes)])
    check = photo_checker(llm, "r", "a Christmas party", mood="warm, candlelit")
    assert check(jpeg(), "christmas table") is False and check(jpeg(), "christmas table") is True
    assert "warm, candlelit" in llm.calls[0].prompt[0]["text"]


def test_one_hard_search_leaves_checks_for_the_others():
    asked = []
    hits = lambda q: [{"alt": f"x{n}", "src": {"large2x": f"https://images.pexels.com/photos/{q}-{n}/a.jpeg"}} for n in range(9)]  # noqa: E731
    pexels(results={"party": hits("party"), "wine": hits("wine")}).photos(
        ["party", "wine"], render_limits(), fits=lambda data, q: asked.append(q) or False)
    assert asked == ["party"] * MAX_PER_SEARCH + ["wine"] * MAX_PER_SEARCH


def render_limits():
    from agent.checks import ACCOUNT_LIMITS

    return ACCOUNT_LIMITS


def test_without_a_fitting_first_photo_the_first_screen_is_drawn_and_no_photo_is_asked_for():
    events, llm = run(PARTY, (MasterPlan, plan(style="event", photo_queries=["party", "wine"])),
                      (PhotoFit, {"fits": False}), (PhotoFit, {"fits": True}), (SiteFiles, site()), (Review, review()),
                      stock=pexels())
    assert NOT_FIRST in next(c.prompt for c in llm.calls if c.schema == "SiteFiles")
    assert events[-1].type == "published"  # no fix round to force the wine photo into the first screen
    html = next(f.content for f in events[-1].files if f.path == "index.html")
    if 'class="hero' in html:
        assert "data-motif=" in html


# ---- 3. a way to reply --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, given", [
    ("Call +374 91 123456", True), ("write to host@example.com", True), ("Telegram @host_name", True), ("https://wa.me/37491123456", True),
    ("Friday 18.12.2026 at 19:00", False), ("2026-12-18, 40 guests", False), ("a party at the old mill", False)])
def test_what_counts_as_a_contact(text, given):
    assert gives_contact(text) is given


def test_a_reply_or_a_booking_without_a_contact_is_needed_whatever_the_planner_says():
    assert needed([], PARTY) == ["contact"] and needed(["contact"], PARTY + " Reply to +374 91 123456") == []
    assert needed(["address"], "a cafe") == ["address"] and needed([], "a bookshop with old maps") == []
    assert needed([], "Գեղեցկության սրահ, այցի ամրագրում") == ["contact"] and needed([], "صالون شعر، احجز موعدك") == ["contact"]


def test_a_detailed_request_that_needs_a_reply_is_asked_for_a_contact():
    events, _ = run(PARTY, (MasterPlan, plan(site_name="Christmas party")), ask=True)
    assert events[-1].type == "questions"
    last = events[-1].data["questions"][-1]
    assert last["id"] == "details" and "reply" in last["text"] and last["recommended"] == "later"


def test_a_skipped_contact_is_said_in_the_summary_with_a_ready_message():
    events, llm = run(PARTY, (MasterPlan, plan(site_name="Christmas party")), (SiteFiles, site()), (Review, review()))
    assert "Missing: any contact" in next(c.prompt for c in llm.calls if c.schema == "SiteFiles")
    summary = next(e.data for e in events if e.type == "summary")
    assert "Visitors can't reach you through the site yet" in summary["text"] and len(summary["text"]) <= 400
    assert summary["suggestions"][0] == {"label": "Add a contact", "message": "Please add this contact to the site: "}


def test_the_missing_contact_is_said_in_every_language_within_the_limits():
    for language in details._NEEDED:
        text, ready = details.needed_line(["contact", "address"], language)
        assert text and len(text) <= 260 and [len(r["label"]) <= 40 and len(r["message"]) <= 200 for r in ready] == [True, True]
    assert details.needed_line([], "en") == ("", [])


def salon(body: str, path: str = "index.html") -> SiteFile:
    return SiteFile(path=path, content=f"""<html><head><meta name="description" content="A hair salon. Add your contact details to let clients reach you."></head><body>
<nav><ul><li><a href="index.html">Home</a></li><li><a href="contact.html">Book a Visit</a></li></ul></nav><main>{body}</main></body></html>""")


HOME = """<section class="hero"><div class="container"><h1>Your hair</h1><div class="actions"><a class="button" href="contact.html">Book your appointment</a>
<a class="button" href="services.html">See prices</a></div></div></section>
<section class="section"><div class="container"><p>Open Tuesday to Saturday. To be sure of your slot, book ahead.</p><p>Bridal hair by arrangement.</p>
<div class="actions"><a class="button" href="contact.html">Book your visit</a></div></div></section>
<section class="section"><div class="container"><h2>Ready to book?</h2><p>Get in touch and we will find a time.</p></div></section>"""
CONTACT = '<section class="section"><div class="container"><h1>Ready</h1><p>Add your contact details so clients can reach you to book.</p></div></section>'


def test_without_a_contact_nothing_asks_visitors_to_book():
    out = {f.path: f.content for f in dead_ends.close([salon(HOME), salon(CONTACT, "contact.html")], "a hair salon, clients book a visit")}
    assert set(out) == {"index.html"}
    html = out["index.html"]
    for gone in ("Book", "book", "contact", "Get in touch", "reach you"):
        assert gone not in html, gone
    assert "Open Tuesday to Saturday." in html and "by arrangement" in html and "See prices" in html and html.count('class="actions"') == 1


def test_a_site_with_a_contact_and_a_page_asked_for_by_name_are_kept():
    files = [salon(HOME + '<a href="tel:+37491123456">Call</a>'), salon(CONTACT, "contact.html")]
    assert dead_ends.close(files, "a salon") == files
    kept = dead_ends.close([salon(HOME), salon(CONTACT, "contact.html")], "a salon with a prices page and a contact page")
    assert [f.path for f in kept] == ["index.html", "contact.html"]


@pytest.mark.parametrize("text, asks", [
    ("Գրեք մեզ", True), ("احجز موعدك", True), ("تماس بگیرید", True), ("Запишитесь онлайн", True), ("Picture books", False),
    ("Bridal hair by arrangement", False), ("A book of maps", False), ("Մեր գները", False), ("Ask the host for details", True)])
def test_what_asks_a_visitor(text, asks):
    assert dead_ends.asks(text) is asks


def test_the_plan_loses_the_booking_page_and_its_promise():
    p = MasterPlan(pages=[{"path": "index.html", "title": "Home", "purpose": "", "sections": ["Prices", "Book your visit button"]},
                          {"path": "booking.html", "title": "Book", "purpose": "", "sections": ["Hours"]}], must_include=["Cuts 30 euro", "Book now button"])
    out = dead_ends.without_contact_pages(p, "a salon")
    assert [x.path for x in out.pages] == ["index.html"] and out.pages[0].sections == ["Prices"] and out.must_include == ["Cuts 30 euro"]
    assert len(dead_ends.without_contact_pages(p, "a salon with a booking page").pages) == 2


def test_the_summary_says_what_the_site_is_not_what_was_fixed():
    p = MasterPlan(site_name="Sol", summary="An invitation to a Christmas party.")
    built = SiteFiles(files=[], summary='Two fixes applied: the sentence about dietary needs was removed from the "Good to know" list.')
    assert summary_event(built, p, [])["text"] == "An invitation to a Christmas party."
    long = SiteFiles(files=[], summary="One page with the menu. " + "It also has " + "many things, " * 40)
    assert summary_event(long, p, [])["text"] == "One page with the menu."
    told, ready = details.needed_line(["contact"], "en")
    booking = SiteFiles(files=[], summary="Home and Book a Visit pages.", suggestions=[{"label": "Add contact details", "message": "x"}])
    out = summary_event(booking, p, [], add=told, ready=ready)
    assert out["text"] == "An invitation to a Christmas party. " + told and [s["label"] for s in out["suggestions"]] == ["Add a contact"]


# ---- 4, 5. one set of facts, real dates --------------------------------------------------------------------------

def test_words_that_are_wrong_the_next_day_are_reported():
    assert relative_dates("Join us tonight. Doors open this evening.") == ["this evening", "tonight"]
    assert relative_dates("Visit us today for a better tomorrow") == []
    assert relative_dates("Սպասում ենք այս երեկո") and relative_dates("ننتظركم هذا المساء") and not relative_dates("سعر الليلة")
    page = SiteFile(path="index.html", content="<html><body><h1>Party</h1><p>See you tonight</p></body></html>")
    assert any('says "tonight"' in i.detail for i in check_quality([page], request="a party"))
    assert not any("tonight" in i.detail for i in check_quality([page]))  # a follow-up: the person's own words stay


def test_the_reviewer_compares_sections_and_the_prompts_agree():
    assert "facts and logic" in reviewer.PROMPT and "`consistency`" in reviewer.PROMPT
    assert "today's bakes" not in builder.PROMPT and "Mention reserving by WhatsApp" not in planner.PROMPT
    assert "`event`" in planner.PROMPT and "`needed_details`" in planner.PROMPT


# ---- 6. sections differ ------------------------------------------------------------------------------------------

def section(head: str, block: str, cls: str = "section") -> str:
    return f'<section class="{cls}"><div class="container"><div class="section__head">{head}</div>{block}</div></section>'


MENU = '<ul class="menu"><li><div class="menu__line"><span class="menu__name">Tea</span></div></li></ul>'


def test_labels_above_section_headings_go_unless_they_hold_a_fact():
    html = ('<main><section class="hero"><p class="eyebrow">Cafe</p><h1>A</h1></section>'
            + section('<p class="eyebrow">Our menu</p><h2>Menu</h2>', MENU) + section('<p class="eyebrow">18 December</p><h2>B</h2>', MENU) + "</main>")
    out = finish.fewer_labels(html)
    assert "Our menu" not in out and "18 December" in out and ">Cafe<" in out


def test_every_second_plain_section_puts_its_heading_beside_the_list():
    html = "<main>" + "".join(section(f"<h2>{n}</h2>", MENU, "section section--tint" if n % 2 else "section") for n in range(4)) + "</main>"
    out = finish.vary_heads(html)
    assert out.count("section--aside") == 2 and 'class="section section--tint section--aside"' in out
    assert finish.vary_heads(out).count("section--aside") == 2  # the same again
    photos = "<main>" + section("<h2>a</h2>", MENU) + section("<h2>b</h2>", '<div class="gallery"><img src="a.webp"></div>') + "</main>"
    assert finish.vary_heads(photos) == photos


def test_a_first_screen_of_words_is_drawn():
    assert 'data-motif="tiles"' in finish.draw_hero('<section class="hero hero--band"><h1>A</h1></section>', "local")
    for kept in ('<section class="hero hero--photo"><img src="a.webp"></section>', '<section class="hero" data-motif="snow"></section>'):
        assert finish.draw_hero(kept, "event") == kept


def test_facts_already_told_are_not_told_again():
    top = ('<section class="hero"><p class="chip">Friday 24 December</p><h1>Party</h1><p>Bring friends</p><dl class="fact-row"><div><dt>When</dt>'
           '<dd>Friday 24 December, 19:00</dd></div></dl></section><section class="section"><div class="container"><p>Bring one small gift and warm socks.</p></div></section>')
    again = section("<h2>Good to know</h2>", '<ul class="tick-list"><li>Arrive from 19:00</li><li>Bring a small gift</li></ul>')
    fresh = section("<h2>Good to know</h2>", '<ul class="tick-list"><li>Arrive from 19:00</li><li>Parking behind the mill</li></ul>')
    out = finish.told_once(f"<body><main>{top}{again}</main></body>")
    assert "Good to know" not in out and "chip" not in out and "Bring friends" in out and out.count("24 December") == 1
    assert "Good to know" in finish.told_once(f"<body><main>{top}{fresh}</main></body>")


def test_two_dark_bands_of_the_page_colour_share_one_gap():
    assert "padding-block-start: 0" in finish.join_dark(":root { --bg: #0f1a14; --dark: #0f1a14; }")
    assert "padding-block-start" not in finish.join_dark(":root { --bg: #ffffff; --dark: #0f1a14; }")


# ---- 7. text that reads easily -----------------------------------------------------------------------------------

def test_grey_text_on_dark_green_is_made_clear():
    css = ":root { --bg: #12331f; --surface: #183d27; --tint: #16382380; --ink: #fbf3e2; --muted: #8a8f8a; --dark: #0b2214; --on-dark: #fbf3e2; --on-dark-muted: #7d827d; }"
    assert "--muted: #8a8f8a" in finish.clear_text(css)  # a see-through tint can't be judged: left alone
    out = finish.clear_text(css.replace("#16382380", "#163823"))
    got = dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6})", out))
    assert min(ratio(got["muted"], got[b]) for b in ("bg", "surface", "tint")) >= finish.CLEAR
    assert ratio(got["on-dark-muted"], got["dark"]) >= finish.CLEAR and got["ink"] == "#fbf3e2"
    assert finish.clear_text(out) == out


# ---- 2. lists, drawn ---------------------------------------------------------------------------------------------

def page(body: str, css: str = "", style: str = "local", lang: str = "en") -> list[SiteFile]:
    html = (f'<!doctype html><html lang="{lang}"{" dir=\'rtl\'" if lang == "ar" else ""}><head><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<link rel="stylesheet" href="base.css"><link rel="stylesheet" href="styles.css"></head><body><main>{body}</main></body></html>')
    return [SiteFile(path="index.html", content=html), SiteFile(path="styles.css", content=":root{--ink:#222222;}" + css), base_css(style)]


ROWS = """(sel) => { const g = document.querySelector(sel), w = g.getBoundingClientRect().width, rows = {};
  for (const k of g.children) { const r = k.getBoundingClientRect(); (rows[Math.round(r.top)] ||= []).push(r.width); }
  const last = rows[Math.max(...Object.keys(rows).map(Number))];
  return { rows: Object.keys(rows).length, first: Object.values(rows)[0].length, last: last.length, share: last[0] / w, narrow: Math.min(...[].concat(...Object.values(rows))) }; }"""


def measure(files, selector: str, widths=(390, 768, 1024, 1440)) -> list[dict]:
    from playwright.sync_api import sync_playwright

    served = {f.path: f for f in files}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=render.BROWSER_ARGS)
        try:
            out = []
            for width in widths:
                tab = browser.new_page(viewport={"width": width, "height": 900})
                tab.route("**/*", lambda route: render._serve(route, served))
                tab.goto(render._ORIGIN + "index.html", wait_until="load")
                out.append(tab.evaluate(ROWS, selector))
                tab.close()
            return out
        finally:
            browser.close()


ITEMS = {
    "menu": lambda n: f'<li><div class="menu__line"><span class="menu__name">Item {n}</span></div><p class="menu__note">A few words about it.</p></li>',
    "tick-list": lambda n: f"<li>Something short, number {n}</li>",
    "feature-list": lambda n: f"<li><div><h3>Item {n}</h3><p>A few words about it.</p></div></li>",
}


@pytest.mark.parametrize("where", ["half", "beside", "full"])
@pytest.mark.parametrize("name", list(ITEMS))
def test_real_no_list_leaves_an_item_alone_or_cramped(real_browser, name, where):
    for count in range(3, 9):
        items = f'<ul class="{name}">{"".join(ITEMS[name](n) for n in range(count))}</ul>'
        body = {"half": f'<section class="section"><div class="container"><div class="split"><div><h2>A</h2>{items}</div><div><p>B</p></div></div></div></section>',
                "beside": section("<h2>A</h2>", items, "section section--aside"), "full": section("<h2>A</h2>", items)}[where]
        for m in measure(page(body), f".{name}"):
            assert m["first"] == 1 or m["last"] > 1 or m["share"] > 0.9, (count, m)
            assert m["first"] == 1 or m["narrow"] >= 200, (count, m)


def test_real_a_pages_own_two_column_list_with_one_left_over_becomes_one_column(real_browser):
    own = '<ul class="extras">' + "".join(f"<li>Something worth saying, {n}</li>" for n in range(3)) + "</ul>"
    files = page(section("<h2>A</h2>", own), ".extras{display:grid;grid-template-columns:1fr 1fr}")
    assert any("sits alone" in i.detail for i in render.check_pages(files))
    fixed = render.check_and_fix_pages(files)
    assert not any("sits alone" in i.detail for i in fixed.issues)
    assert "minmax(0, 1fr) !important" in next(f.content for f in fixed.files if f.path == "styles.css")


# ---- a panel beside the headline is never left empty -----------------------------------------------------------

def _panel(buttons, entries):
    from agent import structure

    return structure.one_contact_each(
        '<main><section class="hero hero--split"><div class="container"><div class="hero__content"><h1>A</h1><div class="actions">'
        + buttons + '</div></div><aside class="hero__panel"><h2>Contact</h2><ul class="contact-list">' + entries
        + "</ul></aside></div></section></main>")


WA_BUTTON = '<a class="button" href="https://wa.me/37498765432">Book</a>'
TEL_ENTRY = '<li><a href="tel:+37498765431">+374 98765431</a></li>'


def test_the_hero_panel_keeps_a_contact_no_button_has():
    html = _panel(WA_BUTTON, TEL_ENTRY)
    assert "hero__panel" in html and TEL_ENTRY in html and html.count('class="button') == 1


def test_a_hero_panel_with_nothing_left_goes_with_its_heading():
    html = _panel(WA_BUTTON, '<li><a href="https://wa.me/37498765432">WhatsApp</a></li>')
    assert "hero__panel" not in html and "Contact" not in html and WA_BUTTON in html


def test_a_hero_panel_with_an_address_stays_when_its_links_go():
    html = _panel(WA_BUTTON, '<li><a href="https://wa.me/37498765432">WhatsApp</a></li><li>1 Test Street</li>')
    assert "1 Test Street" in html and "hero__panel" in html and html.count("wa.me") == 1


def test_real_a_long_header_button_shows_all_its_words_on_a_phone(real_browser):
    from playwright.sync_api import sync_playwright

    from agent import render
    from tests import style_pages

    page_files = {f.path: f for f in style_pages.files("clinic", "en")}
    label = "Ամրագրել WhatsApp-ով հիմա"
    index = page_files["index.html"]
    head, rest = index.content.split("</header>", 1)
    page_files["index.html"] = index.model_copy(update={"content": head.replace("Book on WhatsApp", label) + "</header>" + rest})
    assert label in head.replace("Book on WhatsApp", label)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.route("**/*", lambda r: render._serve(r, page_files))
        page.goto(render._ORIGIN + "index.html", wait_until="load")
        box = page.evaluate("""() => { const b = document.querySelector('.site-header .button'), r = document.createRange();
            r.selectNodeContents(b); const t = r.getBoundingClientRect(), o = b.getBoundingClientRect();
            return [t.left - o.left, o.right - t.right, o.height, document.documentElement.scrollWidth]; }""")
        browser.close()
    assert box[0] >= 8 and box[1] >= 8 and box[2] <= 56 and box[3] <= 390
