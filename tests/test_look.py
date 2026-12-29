"""The look of new sites (agent/look.py, agent/design/styles/look2.css)."""

import re

import pytest

from agent import look
from agent.design import styles
from agent.images import ImageNote
from agent.pipeline import base_css
from agent.schemas import SiteFile
from tests.fakes import FakeLLM
from tests.test_stock import jpeg


def note(width=1280, height=853, strong=True):
    return ImageNote(path="images/a.webp", width=width, height=height, bytes=1, role="photo", strong=strong)


@pytest.mark.parametrize("planned,style,photos,opens", [
    ("photo", "local", [note()], "photo"), ("photo", "local", [note(strong=None)], "photo"),  # the owner's own photo
    ("photo", "local", [note(strong=False)], "beside"), ("photo", "local", [note(width=900)], "beside"),
    ("photo", "clinic", [note()], "beside"), ("bold", "clinic", [note()], "bold"), ("bold", "clinic", [], "bold"),
    ("beside", "local", [], "words"), ("wide", "local", [note(width=900, height=900)], "beside"),
    ("beside", "portfolio", [note()], "wide"), ("", "local", [note()], "beside"), ("bold", "event", [note()], "words"),
    ("whatever", "shop", [], "whatever")])
def test_the_first_screen_follows_the_business_and_its_photo(planned, style, photos, opens):
    assert look.choose_first_screen(planned, style, photos) == opens


def test_a_headline_is_told_how_wide_its_longest_word_is():
    out = look.fit_headlines('<section class="hero"><h1 style="color:red">Hochzeitsfotografie</h1></section><h2>Խորոված</h2>')
    assert re.search(r'<h1 class="fit fit--short" style="color:red; --long:1\d\.\d">', out) and "<h2 style=\"--long:" in out
    assert look.fit_headlines(out) == out  # every round and every change runs it again
    assert look.word_width("երաժշտությամբ") > look.word_width("photographers")


SPLIT = '<div class="split"><div><h2>{0}</h2><p>Words about {0}.</p></div><img src="images/{0}.webp" alt="{0}"></div>'


def test_each_photo_beside_words_gets_its_own_shape_and_side():
    out = look.vary_splits("<main>" + "".join(SPLIT.format(n) for n in ("one", "two", "three")) + "</main>")
    assert re.findall(r'class="split ([^"]+)"', out) == ["split--bleed", "split--tall", "split--over"]
    assert out.index("Words about one") < out.index("one.webp") and out.index("two.webp") < out.index("Words about two")
    assert all(out.count(f"{n}.webp") == 1 for n in ("one", "two", "three")) and look.vary_splits(out) == out


def test_a_line_that_only_repeats_its_name_goes():
    out = look.no_echoes('<ul class="rows"><li><h3>Dogs welcome</h3><p>Dogs welcome.</p></li><li><h3>Boats</h3><p>For an hour on the lake.</p></li></ul>')
    assert "<p>Dogs" not in out and "For an hour" in out


def test_only_new_sites_get_the_new_look():
    old, new = [base_css("local")], [base_css("local", 2)]
    assert (styles.look_of(old), styles.look_of(new), styles.of_site(new)) == (1, 2, "local")
    assert "hero--bold" not in styles.css("local") and new[0].content.startswith(old[0].content[:30])


def test_a_change_to_an_older_site_keeps_its_headings_as_they_are():
    from agent.autofix import autofix
    page = '<!doctype html><html lang="en"><head><title>x</title></head><body><main><section class="hero"><h1>Bread</h1></section></main></body></html>'
    for n, there in ((1, False), (2, True)):
        out, _ = autofix([SiteFile(path="index.html", content=page), base_css("local", n)], site_name="X", logos=set(), uploaded=set())
        assert ("--long" in next(f.content for f in out if f.path == "index.html")) is there


def test_a_weak_photo_is_left_out_and_a_strong_one_is_known():
    from agent.schemas import PhotoFit
    from agent.stock import photo_checker
    llm = FakeLLM([(PhotoFit, {"fits": True, "look": "weak"}), (PhotoFit, {"fits": True, "look": "strong"})])
    check = photo_checker(llm, "r", "a guesthouse")
    assert check(jpeg(color=(1, 2, 3)), "room") is False and check(jpeg(color=(9, 2, 3)), "room") is True
    assert list(check.strong.values()) == [False, True]


def test_a_first_screen_without_a_button_gets_the_menus_own():
    page = ('<nav class="site-nav"><ul><li><a href="index.html">Home</a></li><li><a href="#menu">Menu</a></li><li><a href="#find">Find us</a></li></ul></nav>'
            '<section class="hero hero--photo"><div class="container"><h1>Bread</h1><p class="lead">Rye.</p></div></section><section id="menu"></section><section id="find"></section>')
    out = look.open_page(page, "photo")
    assert '<p class="lead">Rye.</p><div class="actions"><a class="button" href="#find">Find us</a><a class="button button--ghost" href="#menu">Menu</a></div>' in out
    assert look.open_page(out, "photo") == out


def test_nothing_waits_for_a_script_to_be_seen():
    from agent.autofix import shown_at_once
    css = SiteFile(path="styles.css", content=".reveal { opacity: 0; transition: opacity 1s; } .reveal.in-view { opacity: 1; } .site-nav { opacity: 0; }")
    out = shown_at_once([css])
    assert ".reveal { opacity: 1 !important" in out[0].content and ".site-nav { opacity: 1" not in out[0].content and shown_at_once(out) == out


def test_a_broken_review_is_asked_for_once_more():
    from agent.llm import LLMError
    from agent.pipeline import Models, run_pipeline
    from agent.schemas import MasterPlan, Review, SiteFiles
    from tests.fakes import FakeAgenTack, plan, review, site
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (Review, LLMError("llm_invalid_output")), (Review, review())])
    events = list(run_pipeline("a bakery", llm=llm, agentack=FakeAgenTack().client(), models=Models("p", "b", "r")))
    assert events[-1].type == "published"


def test_no_map_link_without_an_address():
    from agent.bare import no_made_up_map
    link = '<a class="button" href="https://www.google.com/maps/search/Crumb+bakery"><span class="icon"></span>Open in maps</a>'
    page = SiteFile(path="index.html", content=f'<section class="section" id="find-us"><h2>Find us</h2>{link}</section><nav class="action-bar">{link}</nav>')
    out = no_made_up_map([page], "a bakery", False)[0].content
    assert "maps" not in out and '<a class="button" href="#find-us">Find us</a>' in out and "action-bar" not in out
    assert no_made_up_map([page], "a bakery", True) == [page]


def test_an_accent_a_hair_too_pale_is_darkened_for_free():
    from agent.finish import ratio, sure_accent
    css = ":root { --accent: #8b7355; --on-accent: #ffffff; }"
    new = re.search(r"--accent: (#\w+)", sure_accent(css))[1]
    assert new != "#8b7355" and ratio(new, "#ffffff") >= 4.5 and sure_accent(sure_accent(css)) == sure_accent(css)
