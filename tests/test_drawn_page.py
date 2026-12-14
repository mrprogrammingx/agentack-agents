"""A page must never go out drawn broken: base.css is linked in code on sites we build, a page that
relies on styles it doesn't load is caught, and the drawn page is checked in a real browser.
Tests marked real_browser start Chromium and are skipped where it isn't installed."""

import io
from datetime import date

import pytest

from agent import render
from agent.agents.builder import NO_BASE_CSS
from agent.autofix import autofix, link_base_css
from agent.pipeline import base_css
from agent.quality import BROKEN, check_quality
from agent.schemas import Issue, MasterPlan, Review, SiteFile, SiteFiles
from tests.fakes import FONTS, FakeAgenTack, FakeLLM, page as fake_page, plan, review, site
from tests.test_pipeline import run

TODAY = date(2026, 12, 11)
ICON = '<span class="icon" data-icon="phone"></span>'


def html(body: str = "<p>Hi</p>", head: str = '<link rel="stylesheet" href="styles.css">') -> str:
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>T</title>'
        f'<link rel="stylesheet" href="{FONTS}">{head}</head><body>{body}</body></html>'
    )


def f(path: str, content: str) -> SiteFile:
    return SiteFile(path=path, content=content, encoding="utf8")


def stylesheets(content: str) -> list[str]:
    import re

    return re.findall(r'<link rel="stylesheet" href="([^"]+)">', content)


# ---- 1. base.css is linked in code, on sites we build only ---------------------------------------

def test_a_page_without_the_link_gets_it_before_its_own_stylesheet():
    out = link_base_css(html(), "index.html")
    assert stylesheets(out) == [FONTS, "base.css", "styles.css"]


def test_a_page_in_a_folder_gets_the_right_relative_path():
    out = link_base_css(html(head='<link rel="stylesheet" href="../styles.css">'), "blog/post.html")
    assert stylesheets(out)[1:] == ["../base.css", "../styles.css"]


def test_a_page_already_linking_it_correctly_is_left_unchanged():
    page = html(head='<link rel="stylesheet" href="base.css"><link rel="stylesheet" href="styles.css">')
    assert link_base_css(page, "index.html") == page


def test_a_link_after_styles_css_is_moved_before_it_and_duplicates_go():
    page = html(head='<link rel="stylesheet" href="styles.css"><link rel="stylesheet" href="base.css">'
                     '<link rel="stylesheet" href="./base.css">')
    assert stylesheets(link_base_css(page, "index.html")) == [FONTS, "base.css", "styles.css"]


def test_a_page_with_only_a_style_block_gets_it_before_the_block():
    out = link_base_css(html(head="<style>body{color:red}</style>"), "index.html")
    assert out.index('href="base.css"') < out.index("<style>")


def test_a_page_with_no_stylesheet_at_all_gets_it_at_the_end_of_head():
    out = link_base_css(html(head=""), "index.html")
    assert stylesheets(out) == [FONTS, "base.css"]


def test_a_page_with_no_head_is_left_alone_and_the_check_stops_it():
    page = f("index.html", f"<html><body>{ICON}</body></html>")
    fixed, _ = autofix([page, base_css()], site_name="X", logos=set(), uploaded=set(), today=TODAY)
    assert "base.css" not in fixed[0].content
    found = check_quality(fixed, today=TODAY)
    assert any(i.category == BROKEN and "does not load base.css" in i.detail for i in found)


def test_autofix_links_it_on_every_page_of_a_site_we_build():
    files = [f("index.html", html(ICON)), f("about.html", html()), f("styles.css", "body{}"), base_css()]
    fixed, notes = autofix(files, site_name="X", logos=set(), uploaded=set(), today=TODAY)
    for page in fixed[:2]:
        assert stylesheets(page.content)[1:] == ["base.css", "styles.css"]  # after the (swapped) font link
    assert "linked base.css" in notes
    assert not [i for i in check_quality(fixed, today=TODAY) if i.category == BROKEN]


def test_autofix_adds_nothing_to_a_site_the_person_made_themselves():
    files = [f("index.html", html()), f("styles.css", "body{}")]  # no base.css: their own site
    fixed, notes = autofix(files, site_name="X", logos=set(), uploaded=set(), today=TODAY)
    assert "base.css" not in fixed[0].content and "linked base.css" not in notes


# ---- 2. a page relying on styles it doesn't load is stopped --------------------------------------

def broken(files, **kwargs) -> list[str]:
    return [i.detail for i in check_quality(files, today=TODAY, **kwargs) if i.category == BROKEN]


def test_our_site_with_a_page_that_does_not_load_base_css_is_broken():
    found = broken([f("index.html", html(ICON)), f("styles.css", "body{}"), base_css()])
    assert len(found) == 1 and '<link rel="stylesheet" href="base.css"> before styles.css' in found[0]


def test_the_message_gives_the_path_from_a_folder():
    found = broken([f("blog/a.html", html(head='<link rel="stylesheet" href="../styles.css">')),
                    f("styles.css", "body{}"), base_css()])
    assert 'href="../base.css"' in found[0]


def test_our_site_linking_base_css_passes():
    page = html(ICON, head='<link rel="stylesheet" href="base.css"><link rel="stylesheet" href="styles.css">')
    assert broken([f("index.html", page), f("styles.css", "body{}"), base_css()]) == []


def test_unsized_icons_on_a_site_without_base_css_are_broken():
    found = broken([f("index.html", html('<svg viewBox="0 0 24 24"><path d="M0 0"/></svg>')), f("styles.css", "")])
    assert len(found) == 1 and "fill the screen" in found[0]


@pytest.mark.parametrize("ok", [
    '<svg width="24" height="24" viewBox="0 0 24 24"><path d="M0 0"/></svg>',  # sized by attribute
    '<svg viewBox="0 0 24 24"><path d="M0 0"/></svg><style>.x svg { width: 1em; height: 1em }</style>',
])
def test_sized_icons_on_a_site_without_base_css_pass(ok):
    assert broken([f("index.html", html(ok)), f("styles.css", "")]) == []


def test_the_persons_own_unsized_icons_are_not_blamed_on_this_build():
    old = html('<svg viewBox="0 0 24 24"><path d="M0 0"/></svg>')
    new = old.replace("<p>Hi</p>", "<p>Hi again</p>")
    assert broken([f("index.html", new), f("styles.css", "")], before={"index.html": old}) == []


def test_base_css_class_names_added_by_a_build_on_their_own_site_are_broken():
    old = html('<div class="wrap"><p>Hi</p></div>')
    new = html('<div class="wrap"><section class="section"><div class="grid"><div class="card">x</div></div></section></div>')
    found = broken([f("index.html", new), f("styles.css", ".wrap{}")], before={"index.html": old})
    assert len(found) == 1 and ".card, .grid, .section" in found[0] and "no base.css" in found[0]


def test_class_names_the_persons_own_css_styles_or_that_were_there_before_pass():
    old = html('<div class="card">x</div>')
    new = html('<div class="card">x</div><div class="grid">y</div>')
    assert broken([f("index.html", new), f("styles.css", ".grid{display:grid}")], before={"index.html": old}) == []


def test_outside_a_build_plain_unstyled_class_names_are_not_reported():
    assert broken([f("index.html", html('<p class="brand">X</p>')), f("styles.css", "")]) == []


# ---- 3. the drawn page: what counts as broken -----------------------------------------------------

def measured(**overrides) -> dict:
    data = {"width": 1280, "height": 800, "scroll_width": 1280, "icons": [], "covers": [], "fixed": [], "wide": [],
            "black": 0.0}
    data.update(overrides)
    return data


def test_a_clean_drawing_has_no_problems():
    assert render.problems(measured(black=0.2), "desktop") == []


def test_something_cut_off_at_the_edge_counts_even_without_sideways_scrolling():
    # base.css clips the page sideways, so a too-wide box doesn't scroll: it is cut off instead.
    found = render.problems(measured(wide=[{"where": "div.table", "px": 300}]), "phone")
    assert len(found) == 1 and "div.table" in found[0]


def test_each_kind_of_broken_drawing_is_named():
    found = render.problems(measured(
        icons=[{"where": "svg in span.icon", "w": 1264, "h": 1264}],
        covers=[{"where": "svg in div.hero", "share": 70}],
        scroll_width=1304, wide=[{"where": "a.button"}],
        fixed=[{"where": "div.popup", "share": 60}],
        black=0.52,
    ), "desktop")
    assert len(found) == 5
    assert "an icon (svg in span.icon) is drawn 1264×1264 px at desktop size" in found[0]
    assert "covers 70% of the screen" in found[1]
    assert "sticks out past the side of the screen at desktop size" in found[2] and "a.button" in found[2]
    assert "div.popup stays fixed on screen" in found[3]
    assert "52% of one screen is solid black" in found[4]


def png(width: int, height: int, black_rows: int) -> bytes:
    from PIL import Image

    img = Image.new("RGB", (width, height), (255, 255, 255))
    img.paste((0, 0, 0), (0, 0, width, black_rows))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def test_black_share_is_the_worst_single_screen():
    # A 3-screen page whose first screen is half black: 0.5, not 0.5 / 3.
    assert render.black_share(png(100, 300, 50), 100) == pytest.approx(0.5)
    assert render.black_share(png(100, 300, 0), 100) == 0.0


def test_a_dark_colour_is_not_solid_black():
    from PIL import Image

    img = Image.new("RGB", (10, 10), (15, 23, 42))  # the dark sections' #0f172a
    out = io.BytesIO()
    img.save(out, "PNG")
    assert render.black_share(out.getvalue(), 10) == 0.0


def test_check_pages_reports_issues_per_page_and_draws_index_first(monkeypatch):
    seen = []

    def fake_draw(files, pages):
        seen.append(pages)
        return [(p, "desktop", measured(black=0.6 if p == "about.html" else 0.0)) for p in pages]

    monkeypatch.setattr(render, "_draw", fake_draw)
    files = [f("about.html", html()), f("index.html", html()), f("styles.css", "")]
    found = render.check_pages(files)
    assert seen == [["index.html", "about.html"]]
    assert [(i.category, i.path) for i in found] == [(BROKEN, "about.html")]


def test_a_browser_failure_is_a_render_error(monkeypatch):
    def fail(files, pages):
        raise TimeoutError("took too long")

    monkeypatch.setattr(render, "_draw", fail)
    with pytest.raises(render.RenderError):
        render.check_pages([f("index.html", html())])


# ---- the pipeline: drawn before publishing, never published broken ------------------------------

class Draw:
    """A stand-in for render.check_pages: one answer per call (the last one repeats)."""

    def __init__(self, *answers):
        self.answers = list(answers) or [[]]
        self.calls: list[list[str]] = []

    def __call__(self, files, pages):
        self.calls.append(list(pages))
        return self.answers[min(len(self.calls), len(self.answers)) - 1]


HUGE = [Issue(category=BROKEN, path="index.html", detail="an icon is drawn 1264×1264 px at desktop size")]


def test_a_new_site_is_drawn_before_publishing():
    draw = Draw([])
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (Review, review())])
    events = run(llm, FakeAgenTack(), draw=draw)
    assert events[-1].type == "published"
    assert draw.calls == [["index.html", "about.html"]]


def test_a_site_drawn_broken_goes_back_to_the_builder_and_is_fixed():
    draw = Draw(HUGE, [])
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (SiteFiles, site("fixed")), (Review, review())])
    agentack = FakeAgenTack()
    events = run(llm, agentack, draw=draw)
    assert events[-1].type == "published"
    assert "1264×1264" in llm.calls[2].prompt  # the Builder was told what was broken
    # The person reads a plain line; the note itself went to the Builder (above) and the log.
    assert [e.data["problems"] for e in events if e.type == "checks"][0] == ["Fixing a few details…"]


def test_a_site_still_broken_after_the_last_round_is_not_published():
    draw = Draw(HUGE)
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (SiteFiles, site()), (SiteFiles, site())])
    agentack = FakeAgenTack()
    events = run(llm, agentack, draw=draw)
    assert events[-1].type == "failed" and events[-1].data == {
        "code": "broken_layout", "problems": ["index.html: an icon is drawn 1264×1264 px at desktop size"]}
    assert agentack.writes == []
    assert llm.schemas == ["MasterPlan", "SiteFiles", "SiteFiles", "SiteFiles"]  # never reviewed or published


def test_at_the_cap_an_undrawn_attempt_is_drawn_and_published_if_it_is_fine():
    # Round 0 has a code-check problem (never drawn); rounds 1 and 2 are drawn broken. At the cap the
    # round-0 site is drawn, found fine, reviewed and published: a broken drawing never is.
    lorem = site()
    lorem["files"][0]["content"] = fake_page("Padaria Sol", "<p>Lorem ipsum dolor sit amet</p>")
    draw = Draw(HUGE, HUGE, [])
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, lorem), (SiteFiles, site("a")), (SiteFiles, site("b")),
                   (Review, review())])
    agentack = FakeAgenTack()
    events = run(llm, agentack, draw=draw)
    assert events[-1].type == "published"
    published = next(x["content"] for x in agentack.sites["site_1"]["files"] if x["path"] == "index.html")
    assert "Lorem ipsum" in published
    assert len(draw.calls) == 3


def test_a_browser_that_cannot_draw_fails_the_build_and_publishes_nothing():
    def broken_browser(files, pages):
        raise render.RenderError("no chromium")

    agentack = FakeAgenTack()
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site())])
    events = run(llm, agentack, draw=broken_browser)
    assert events[-1].data == {"code": "render_unavailable"}
    assert agentack.writes == []


def test_the_published_pages_of_a_new_site_link_base_css():
    agentack = FakeAgenTack()
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (Review, review())])
    run(llm, agentack, draw=Draw([]))
    for x in agentack.sites["site_1"]["files"]:
        if x["path"].endswith(".html"):
            assert stylesheets(x["content"]).index("base.css") < stylesheets(x["content"]).index("styles.css")


def test_a_follow_up_on_our_site_draws_only_the_pages_it_changed():
    agentack = FakeAgenTack()
    agentack.sites["site_1"] = {"files": site("old")["files"], "version": 1, "slug": "padaria-sol"}
    # Our site as it was published: base.css is there and every page links it.
    current, _ = autofix([SiteFile(**x) for x in site("old")["files"]] + [base_css()],
                         site_name="Padaria Sol", logos=set(), uploaded={"base.css"})
    changed = [x.model_dump() for x in current if x.path != "base.css"]
    index = next(x for x in changed if x["path"] == "index.html")
    index["content"] = index["content"].replace("old", "now blue")
    draw = Draw([])
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, {"files": changed}), (Review, review())])
    events = run(llm, agentack, request="make it blue", site_id="site_1", current_files=current, draw=draw)
    assert events[-1].type == "published"
    assert draw.calls == [["index.html"]]
    assert NO_BASE_CSS not in llm.calls[1].prompt


def test_a_follow_up_on_the_persons_own_site_is_not_drawn_and_gets_no_base_css():
    agentack = FakeAgenTack()
    agentack.sites["site_1"] = {"files": site("old")["files"], "version": 1, "slug": "padaria-sol"}
    current = [SiteFile(**x) for x in site("old")["files"]]  # uploaded by the person: no base.css
    draw = Draw(HUGE)
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site("now blue")), (Review, review())])
    events = run(llm, agentack, request="make it blue", site_id="site_1", current_files=current, draw=draw)
    assert events[-1].type == "published"
    assert draw.calls == []
    assert NO_BASE_CSS in llm.calls[1].prompt  # the Builder is told not to rely on base.css
    published = agentack.sites["site_1"]["files"]
    assert "base.css" not in {x["path"] for x in published}
    assert all("base.css" not in x["content"] for x in published if x["path"].endswith(".html"))


# ---- the service: on by default, off by the setting ----------------------------------------------

def test_the_service_draws_every_new_site_unless_turned_off(tmp_path, monkeypatch):
    from tests.test_service import Env

    calls = []
    monkeypatch.setattr(render, "check_and_fix_pages",
                        lambda files, pages=None: calls.append(pages) or render.Drawn(files, []))
    on = Env(tmp_path / "on")
    on.script_build()
    _, events = on.build()
    assert events[-1][0] == "published" and calls == [["index.html", "about.html"]]

    off = Env(tmp_path / "off", agent_draw_check=False)
    off.script_build()
    _, events = off.build()
    assert events[-1][0] == "published" and calls == [["index.html", "about.html"]]  # not called again


# ---- a real browser (skipped where Chromium isn't installed) -------------------------------------

def real_site(body: str, *, with_base: bool = True, css: str = "") -> list[SiteFile]:
    head = ('<link rel="stylesheet" href="base.css">' if with_base else "") + '<link rel="stylesheet" href="styles.css">'
    files = [f("index.html", html(body, head=head)), f("styles.css", css)]
    if with_base:
        files.append(base_css())
    fixed, _ = autofix(files, site_name="X", logos=set(), uploaded=set(), today=TODAY)
    return [x for x in fixed if with_base or x.path != "base.css"]


def details(files) -> list[str]:
    return [i.detail for i in render.check_pages(files)]


ROWS = "".join(f'<li>{ICON} Call us</li>' for _ in range(3))


def test_real_icons_without_base_css_are_caught(real_browser):
    found = details(real_site(f"<ul>{ROWS}</ul>", with_base=False))
    assert any("an icon" in d and "covering the page" in d for d in found)
    assert any("solid black" in d for d in found)


def test_real_icons_with_base_css_pass(real_browser):
    assert details(real_site(f'<header class="site-header"><div class="container"><a class="brand">X</a>'
                             f'<nav class="site-nav"><ul><li><a href="#a">A</a></li></ul></nav></div></header>'
                             f'<section class="section"><div class="container"><ul>{ROWS}</ul></div></section>')) == []


def test_real_a_page_wider_than_a_phone_is_caught(real_browser):
    found = details(real_site('<div class="too-wide">x</div>', css=".too-wide{width:900px;height:20px}"))
    assert any("sticks out past the side" in d and "at phone size" in d and "div.too-wide" in d for d in found)


def test_real_a_fixed_box_covering_the_screen_is_caught(real_browser):
    found = details(real_site('<div class="popup">Sign up</div>',
                              css=".popup{position:fixed;inset:0;background:#fff}"))
    assert any("div.popup stays fixed on screen" in d for d in found)


def test_real_a_carousel_that_scrolls_on_purpose_passes(real_browser):
    files = real_site('<div class="strip"><div class="slide">a</div><div class="slide">b</div></div>',
                      css=".strip{display:flex;overflow-x:auto}.slide{flex:0 0 900px;height:40px}")
    assert details(files) == []


def test_real_a_skip_link_hidden_off_screen_passes(real_browser):
    files = real_site('<a class="skip" href="#main">Skip</a><main id="main">x</main>',
                      css=".skip{position:absolute;left:-9999px}")
    assert details(files) == []


def test_real_a_small_fixed_whatsapp_button_passes(real_browser):
    files = real_site('<a class="wa" href="https://wa.me/37498765432">Chat</a>',
                      css=".wa{position:fixed;bottom:1rem;left:1rem;width:56px;height:56px}")
    assert details(files) == []
