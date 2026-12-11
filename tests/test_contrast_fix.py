"""Colours fixed in code: text the drawn-page check finds hard to read is recoloured in a generated block at
the end of styles.css (agent/contrast_fix.py), so a colour never costs a whole build. Only sites with
base.css. Tests named test_real_* use the real_browser fixture (skipped where Chromium can't take a
screenshot): run them in the server image."""

from agent import contrast_fix, render
from agent.pipeline import base_css
from agent.quality import BROKEN
from agent.schemas import Issue, MasterPlan, Review, SiteFile, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, plan, review, site
from tests.test_drawn_page import f, html, measured, real_site
from tests.test_pipeline import run

INK, ON_DARK = "#2b2420", "#fbf8f3"


def fail(selector, fg, bg, ratio, need=4.5, page_vars=True):
    return {"where": "p", "text": "x", "fg": fg, "bg": bg, "ratio": ratio, "need": need, "selector": selector,
            "large": need == 3}


def colours(**kw):
    return measured(colours={"ink": INK, "on_dark": ON_DARK}, **kw)


# ---- choosing a colour (no browser) --------------------------------------------------------------

def test_dark_text_on_a_dark_section_takes_the_pages_light_colour():
    rules = contrast_fix.plan_rules([("index.html", "desktop", colours(contrast=[fail("body > a", "#082f49", "#0c3e5f", 1.23)]))])
    assert rules == {"index.html": {"body > a": ON_DARK}}


def test_light_text_on_a_light_card_takes_the_pages_ink():
    rules = contrast_fix.plan_rules([("index.html", "desktop", colours(contrast=[fail("body > p", "#f1f1f1", "#ffffff", 1.1)]))])
    assert rules == {"index.html": {"body > p": INK}}


def test_large_text_needs_only_3_to_1():
    # #767676 on white is 4.54:1; a mid-grey ink at 3.5:1 is enough for a big headline, not for body text.
    grey = measured(colours={"ink": "#8a8a8a", "on_dark": "#ffffff"})
    big = dict(grey, contrast=[fail("body > h1", "#dddddd", "#ffffff", 1.3, need=3)])
    small = dict(grey, contrast=[fail("body > p", "#dddddd", "#ffffff", 1.3, need=4.5)])
    assert contrast_fix.plan_rules([("index.html", "desktop", big)]) == {"index.html": {"body > h1": "#8a8a8a"}}
    assert contrast_fix.plan_rules([("index.html", "desktop", small)]) == {"index.html": {"body > p": "#111111"}}


def test_white_or_near_black_when_neither_page_colour_passes():
    mid = measured(colours={"ink": "#777777", "on_dark": "#555555"}, contrast=[fail("body > p", "#666", "#1a1a1a", 2.0)])
    assert contrast_fix.plan_rules([("index.html", "desktop", mid)]) == {"index.html": {"body > p": "#ffffff"}}


def test_one_colour_must_read_on_every_screen_size_or_nothing_changes():
    # White behind it on a computer, dark blue on a phone: no one colour is better than #999 on both.
    data = [("index.html", "desktop", colours(contrast=[fail("body > p", "#999", "#ffffff", 2.8)])),
            ("index.html", "phone", colours(contrast=[fail("body > p", "#999", "#0c3e5f", 2.0)]))]
    assert contrast_fix.plan_rules(data) == {}
    # Dark grey on a computer, dark blue on a phone: the light colour reads on both.
    data[0][2]["contrast"][0]["bg"] = "#333333"
    assert contrast_fix.plan_rules(data) == {"index.html": {"body > p": ON_DARK}}


def test_text_on_an_unshaded_photo_is_not_recoloured():
    data = colours(photo_text=[{"where": "h1 in section.hero", "text": "Welcome"}])
    assert contrast_fix.plan_rules([("index.html", "desktop", data)]) == {}


# ---- writing the block (no browser) ---------------------------------------------------------------

def site_files():
    return [f("index.html", html()), f("about.html", html()), f("styles.css", "p{color:red}"), base_css()]


def styles(files):
    return next(x.content for x in files if x.path == "styles.css")


def test_the_block_is_replaced_not_stacked():
    files = contrast_fix.apply(site_files(), {"index.html": {"body > p": "#ffffff"}})
    files = contrast_fix.apply(files, {"index.html": {"body > h2": "#111111"}})
    css = styles(files)
    assert css.count(contrast_fix.START) == 1 and css.count(contrast_fix.END) == 1
    assert "ac-page--index > h2" in css and "ac-page--index > p" not in css
    assert css.startswith("p{color:red}")


def test_rules_are_scoped_to_their_page():
    files = contrast_fix.apply(site_files(), {"index.html": {"body > p": "#ffffff"}})
    css = styles(files)
    index = next(x.content for x in files if x.path == "index.html")
    about = next(x.content for x in files if x.path == "about.html")
    assert "body.ac-page--index > p { color: #ffffff !important; }" in css
    assert 'class="ac-page--index"' in index and "ac-page--" not in about


def test_rules_for_pages_not_drawn_this_time_are_kept():
    files = contrast_fix.apply(site_files(), {"about.html": {"body > p": "#ffffff"}})
    files = contrast_fix.apply(files, {"index.html": {"body > p": "#111111"}}, drawn={"index.html"})
    css = styles(files)
    assert "body.ac-page--about > p" in css and "body.ac-page--index > p" in css


def test_a_site_without_base_css_is_never_recoloured():
    files = [x for x in site_files() if x.path != "base.css"]
    assert contrast_fix.apply(files, {"index.html": {"body > p": "#ffffff"}}) == files


def test_an_uploaded_site_is_never_recoloured_by_the_drawn_check(monkeypatch):
    seen = []
    monkeypatch.setattr(render, "_draw", lambda files, pages: seen.append(pages) or [
        (p, "desktop", colours(contrast=[fail("body > p", "#eee", "#fff", 1.1)])) for p in pages])
    files = [x for x in site_files() if x.path != "base.css"]
    drawn = render.check_and_fix_pages(files)
    assert drawn.files == files and drawn.fixed == 0


# ---- the pipeline ----------------------------------------------------------------------------------

class FixingDraw:
    """A stand-in for render.check_and_fix_pages: colours fixed by code, `left` issues remain."""

    def __init__(self, left):
        self.left = left
        self.calls = 0

    def __call__(self, files, pages):
        self.calls += 1
        fixed = [x.model_copy(update={"content": x.content + "\n/* fixed */"}) if x.path == "styles.css" else x
                 for x in files]
        return render.Drawn(files=fixed, issues=list(self.left), fixed=2)


def test_a_build_whose_only_blocking_issue_was_colour_is_published_with_the_fixed_files(caplog):
    caplog.set_level("INFO")
    agentack = FakeAgenTack()
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (Review, review())])
    events = run(llm, agentack, draw=FixingDraw([]))
    assert events[-1].type == "published"
    assert "/* fixed */" in next(x.content for x in events[-1].files if x.path == "styles.css")
    assert "fixed the colour of 2 texts" in caplog.text


def test_a_non_colour_problem_at_the_cap_still_fails_with_its_details():
    left = [Issue(category=BROKEN, path="index.html", detail="something sticks out past the side of the screen")]
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (SiteFiles, site()), (SiteFiles, site())])
    events = run(llm, FakeAgenTack(), draw=FixingDraw(left))
    assert events[-1].type == "failed" and events[-1].data["code"] == "broken_layout"
    assert events[-1].data["problems"] == ["index.html: something sticks out past the side of the screen"]


def test_only_quality_issues_left_at_the_cap_is_published():
    left = [Issue(category="quality", path="index.html", detail="text is hard to read: 3.9:1")]
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (SiteFiles, site()), (SiteFiles, site()),
                   (Review, review())])
    events = run(llm, FakeAgenTack(), draw=FixingDraw(left))
    assert events[-1].type == "published"


# ---- in a real browser ----------------------------------------------------------------------------

def drawn(body, css="", extra=()):
    files = real_site(body, css=css) + list(extra)
    return render.check_and_fix_pages(files)


def ratios(files, page="index.html"):
    return [t for _, _, d in render._draw(files, [page]) for t in d["contrast"]]


# Today's failure: a Persian dentist's dark contact section with a phone link whose <bdi> was dark blue.
REPRO_BODY = (
    '<main><section class="section section--dark contact" id="contact"><div class="container">'
    '<h2>تماس با ما</h2><p><a class="contact-link-phone" href="tel:+37444567876">'
    '<bdi dir="ltr">+374 44 567 876</bdi></a></p></div></section></main>'
)
REPRO_CSS = (".contact{background:#0c3e5f}.contact-link-phone{color:#082f49}"
             ".contact .contact-link-phone bdi{color:#082f49}")


def persian(files):
    from tests.test_layout_checks import rtl

    return rtl(files)


def test_real_todays_phone_number_is_light_with_base_css_alone(real_browser):
    files = persian(real_site(REPRO_BODY, css=REPRO_CSS))
    assert not [t for t in ratios(files) if "567" in t["text"]]


def test_real_todays_phone_number_is_recoloured_in_code_when_the_page_insists(real_browser):
    # The Builder's colour wins over base.css (!important, more specific): the code fix recolours it.
    files = persian(real_site(REPRO_BODY, css=REPRO_CSS.replace("#082f49}", "#082f49 !important}")))
    assert [t for t in ratios(files) if "567" in t["text"]]  # today's failure, reproduced
    result = render.check_and_fix_pages(files)
    assert [i for i in result.issues if i.category == BROKEN] == []
    assert result.fixed >= 1
    assert not [t for t in ratios(result.files) if "567" in t["text"]]  # 4.5:1 or more at every size


def test_real_light_text_on_a_light_card_in_a_dark_section_turns_dark(real_browser):
    body = ('<main><section class="section section--dark"><div class="container"><article class="card" '
            'style="background:#ffffff"><p class="note">Book a visit today</p></article></div></section></main>')
    result = drawn(body, ".section--dark .card p.note{color:#f5f5f5}")
    css = next(x.content for x in result.files if x.path == "styles.css")
    rule = [line for line in css.splitlines() if "!important" in line and "p.note" in line]
    assert rule and ("#2b2420" in rule[0] or "#111111" in rule[0])
    assert not [t for t in ratios(result.files) if "Book" in t["text"]]


def test_real_large_text_is_held_to_3_to_1(real_browser):
    # A light grey headline: fixed to something that passes 3:1, so no issue of any kind remains for it.
    result = drawn('<main><section class="section"><h2 class="big" style="font-size:40px">Our work</h2></section></main>',
                   ".big{color:#d0d0d0}")
    assert not [i for i in result.issues if "Our work" in i.detail]


def test_real_text_on_an_unshaded_photo_is_left_for_the_builder(real_browser):
    from tests.test_layout_checks import PHOTO, photo_file

    body = (f'<main><section class="shot" style="position:relative"><img src="{PHOTO}" width="800" height="400" '
            'style="position:absolute;inset:0;width:100%;height:100%" alt=""><h2 style="position:relative;color:#fff">'
            'On the photo</h2></section></main>')
    result = drawn(body, "", [photo_file()])
    assert any(i.category == BROKEN and "photo" in i.detail for i in result.issues)
    assert contrast_fix.START not in next(x.content for x in result.files if x.path == "styles.css")


def test_real_the_same_selector_on_another_page_keeps_its_colour(real_browser):
    files = real_site('<main><section class="section"><p class="x">Pale</p></section></main>', css=".x{color:#eeeeee}")
    other = html('<main><section class="section"><p class="x" style="color:#333">Fine</p></section></main>',
                 head='<link rel="stylesheet" href="base.css"><link rel="stylesheet" href="styles.css">')
    files = [*files, SiteFile(path="about.html", content=other, encoding="utf8")]
    result = render.check_and_fix_pages(files, ["index.html"])
    about = [d for p, _, d in render._draw(result.files, ["about.html"])]
    assert all(not d["contrast"] for d in about)
    assert 'class="ac-page--about"' not in next(x.content for x in result.files if x.path == "about.html")


def test_real_a_classed_element_is_named_without_positions_and_survives_an_inserted_element(real_browser):
    # The check draws with JavaScript off; a site's script.js may add elements later. Simulated: an extra <p>
    # before the target in the page drawn the second time.
    body = ('<main><section class="section"><div class="container"><p>Intro</p>'
            '<p class="pale-note">Call us today</p><p>Outro</p></div></section></main>')
    result = drawn(body, ".pale-note{color:#eeeeee}")
    css = next(x.content for x in result.files if x.path == "styles.css")
    rules = [line for line in css.splitlines() if "!important" in line]
    assert len(rules) == 1 and "p.pale-note" in rules[0] and "nth-of-type" not in rules[0]
    shifted = [x.model_copy(update={"content": x.content.replace("<p>Intro</p>", "<p>Added by a script</p><p>Intro</p>")})
               if x.path == "index.html" else x for x in result.files]
    assert not [t for t in ratios(shifted) if "Call us" in t["text"]]  # the right element, still readable
