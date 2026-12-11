"""The site name in the header links home: autofix on sites we build, a quality check for what's left."""

from datetime import date

from agent.autofix import autofix, link_brand
from agent.pipeline import base_css
from agent.quality import check_quality
from agent.schemas import SiteFile

TODAY = date(2026, 12, 11)
HEAD = '<!doctype html><html lang="en"><head><title>T</title></head><body>'


def doc(header: str) -> str:
    return f"{HEAD}<header class=\"site-header\"><div class=\"container\">{header}<nav class=\"site-nav\">" \
           '<ul><li><a href="about.html">About</a></li></ul></nav></div></header><main>x</main></body></html>'


def test_a_brand_that_is_not_a_link_becomes_one_to_the_home_page():
    out = link_brand(doc('<div class="brand">Smile Clinic</div>'), "index.html")
    assert '<a class="brand" href="index.html">Smile Clinic</a>' in out and "<div class=\"brand\"" not in out


def test_a_page_in_a_folder_links_one_folder_up():
    out = link_brand(doc('<span class="brand" id="b">Smile</span>'), "services/whitening.html")
    assert '<a class="brand" id="b" href="../index.html">Smile</a>' in out


def test_a_link_without_href_gets_one():
    out = link_brand(doc('<a class="brand">Smile</a>'), "index.html")
    assert '<a class="brand" href="index.html">Smile</a>' in out


def test_the_logo_inside_the_brand_stays_inside_the_link():
    out = link_brand(doc('<div class="brand"><img src="images/logo.png" alt="Smile"> Smile</div>'), "index.html")
    assert '<a class="brand" href="index.html"><img src="images/logo.png" alt="Smile"> Smile</a>' in out


def test_a_correct_link_is_left_alone():
    for header in ('<a class="brand" href="index.html">Smile</a>', '<a class="brand" href="./">Smile</a>',
                   '<a href="index.html"><span class="brand">Smile</span></a>',
                   '<div class="brand"><a href="index.html">Smile</a></div>'):
        page = doc(header)
        assert link_brand(page, "index.html") == page


def test_a_brand_outside_the_header_is_not_touched():
    page = f'{HEAD}<footer><div class="brand">Smile</div></footer></body></html>'
    assert link_brand(page, "index.html") == page


def fix(files, uploaded=frozenset()):
    return autofix(files, site_name="Smile", logos=set(), uploaded=set(uploaded), today=TODAY)


def test_autofix_links_the_brand_on_sites_we_build_and_the_check_passes():
    files = [SiteFile(path="index.html", content=doc('<div class="brand">Smile</div>'), encoding="utf8"),
             SiteFile(path="about/index.html", content=doc('<div class="brand">Smile</div>'), encoding="utf8"),
             base_css()]
    fixed, notes = fix(files)
    assert 'href="index.html">Smile</a>' in fixed[0].content
    assert 'href="../index.html">Smile</a>' in fixed[1].content
    assert "linked the site name to the home page" in notes
    assert not [i for i in check_quality(fixed, today=TODAY) if ".brand" in i.detail]


def test_an_uploaded_site_is_left_unchanged_and_not_reported():
    page = SiteFile(path="index.html", content=doc('<div class="brand">Smile</div>'), encoding="utf8")
    fixed, _ = fix([page], uploaded={"index.html"})
    assert '<div class="brand">Smile</div>' in fixed[0].content and "linked the site name" not in " ".join(_)
    assert not [i for i in check_quality([page], today=TODAY) if ".brand" in i.detail]


def test_the_check_reports_a_brand_that_links_elsewhere():
    page = SiteFile(path="index.html", content=doc('<a class="brand" href="#top">Smile</a>'), encoding="utf8")
    found = [i for i in check_quality([page, base_css()], today=TODAY) if ".brand" in i.detail]
    assert len(found) == 1 and "home page" in found[0].detail
