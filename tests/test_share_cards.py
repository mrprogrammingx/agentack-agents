"""Share cards (Open Graph, Twitter) and the generated SVG icon, written by autofix on sites we built
(agent/share.py). No browser."""

import re

from agent import checks, quality
from tests.fakes import TRIAL_LIMITS
from agent.autofix import autofix
from agent.share import FAVICON, locale
from tests.site_helpers import TODAY, get, png, run, site

BIG = png("images/hero.png", 1200, 800)
HERO = '<img src="images/hero.png" width="1200" height="800" alt="Bread">'


def metas(html):
    return dict(re.findall(r'<meta (?:property|name)="((?:og|twitter):[a-z_:]+)" content="([^"]*)"', html))


def test_english_page_gets_title_description_type_locale_image_and_the_large_card():
    out, notes = run(site(f"<main>{HERO}</main>", extra=[BIG]))
    m = metas(get(out, "index.html").content)
    assert m == {
        "og:title": "Padaria Sol | Bakery in Lisbon",
        "og:description": "Fresh bread every morning.",
        "og:type": "website",
        "og:locale": "en_US",
        "og:image": "images/hero.png",  # relative: the site's address is not known before publishing
        "twitter:card": "summary_large_image",
    }
    assert "wrote the share-card tags" in notes


def test_persian_page_is_fa_ir_and_keeps_its_letters():
    out, _ = run(
        site(f"<main>{HERO}</main>", extra=[BIG], lang="fa", title="دندان‌پزشکی سپید", desc="مراقبت آرام از دندان‌ها"),
        name="سپید", language="fa",
    )
    m = metas(get(out, "index.html").content)
    assert m["og:locale"] == "fa_IR" and m["og:title"] == "دندان‌پزشکی سپید" and m["og:description"] == "مراقبت آرام از دندان‌ها"


def test_a_region_in_the_pages_lang_is_used_and_an_unknown_bare_code_leaves_the_locale_out():
    assert locale("pt-BR") == "pt_BR" and locale("en") == "en_US" and locale("xx") is None
    assert locale("", "de") == "de_DE"


def test_a_page_without_a_large_picture_has_no_image_and_the_small_card():
    small = png("images/small.png", 300, 200)
    logo = png("images/logo.png", 1200, 800)
    out, _ = run(site('<img src="images/small.png" alt="x"><img src="images/logo.png" alt="logo">', extra=[small, logo]))
    m = metas(get(out, "index.html").content)
    assert "og:image" not in m and m["twitter:card"] == "summary"
    out, _ = run(site("<p>No pictures</p>"))
    assert "og:image" not in metas(get(out, "index.html").content)


def test_the_first_large_picture_is_used_and_in_a_folder_the_path_stays_relative_to_the_page():
    other = png("images/other.png", 1600, 900)
    files = site(f'<img src="images/small.png" alt="">{HERO}<img src="images/other.png" alt="">', extra=[png("images/small.png", 100, 100), BIG, other])
    out, _ = run(files)
    assert metas(get(out, "index.html").content)["og:image"] == "images/hero.png"
    nested = site(extra=[BIG])
    nested.append(type(nested[0])(path="blog/post.html", content=nested[0].content.replace("<body>", '<body><img src="../images/hero.png" alt="">'), encoding="utf8"))
    out, _ = run(nested)
    assert metas(get(out, "blog/post.html").content)["og:image"] == "../images/hero.png"


def test_the_site_url_switch_makes_the_image_absolute():
    out, _ = run(site(HERO, extra=[BIG]), site_url="https://example.test/")
    assert metas(get(out, "index.html").content)["og:image"] == "https://example.test/images/hero.png"


def test_a_page_with_its_own_og_or_twitter_tags_is_left_alone():
    for own in ('<meta property="og:title" content="Mine">', '<meta name="twitter:card" content="summary">'):
        files = site(HERO, extra=[BIG], head=own)
        out, _ = run(files)
        text = get(out, "index.html").content
        assert 'data-auto="share"' not in text and own in text
        assert text.count("og:") + text.count("twitter:") == 1


def test_a_page_with_its_own_icon_link_is_left_alone_and_no_icon_file_is_made():
    for rel in ("icon", "shortcut icon"):
        out, _ = run(site(head=f'<link rel="{rel}" href="my.png">', extra=[png("my.png", 32, 32)]))
        assert get(out, FAVICON) is None and 'data-auto="icon"' not in get(out, "index.html").content


def test_the_icon_is_an_svg_from_the_accent_and_the_first_letter_and_is_linked():
    out, notes = run(site())
    svg = get(out, FAVICON).content
    assert 'fill="#0b5d6b"' in svg and ">P</text>" in svg and svg.startswith("<svg")
    assert '<link rel="icon" type="image/svg+xml" href="favicon.svg" data-auto="icon">' in get(out, "index.html").content
    assert "drew the site icon" in notes


def test_the_icon_letter_can_be_persian_and_an_accent_that_is_pale_gets_dark_ink():
    out, _ = run(site(styles=":root{--accent:#f5e6a8}"), name="سپید", language="fa")
    svg = get(out, FAVICON).content
    assert ">س</text>" in svg and 'fill="#111111"' in svg


def test_the_icon_file_passes_the_upload_checks_and_pages_pass_the_code_checks():
    out, _ = run(site(f"<main>{HERO}</main>", extra=[BIG]))
    assert checks.check_site(out, checks.ACCOUNT_LIMITS) == []
    assert quality.check_quality(out, today=TODAY) == []
    assert checks.path_problem(FAVICON, checks.ACCOUNT_LIMITS.extensions) is None


def test_guest_sites_get_no_svg_and_still_pass_their_stricter_checks():
    out, _ = run(site(f"<main>{HERO}</main>", extra=[BIG]), allow_svg=False, allow_scripts=False)
    assert get(out, FAVICON) is None and 'data-auto="icon"' not in get(out, "index.html").content
    assert 'property="og:title"' in get(out, "index.html").content  # meta tags need no svg and no script
    assert checks.check_site(out, TRIAL_LIMITS) == []


def test_a_second_run_changes_nothing_and_a_follow_up_rewrites_from_the_new_page():
    first, _ = run(site(f"<main>{HERO}</main>", extra=[BIG]))
    second, notes = run(first)
    assert [f.model_dump() for f in second] == [f.model_dump() for f in first]
    assert "wrote the share-card tags" not in notes and "drew the site icon" not in notes
    changed = [f.model_copy(update={"content": f.content.replace("Bakery in Lisbon", "Café in Porto")}) if f.path == "index.html" else f for f in first]
    third, _ = run(changed)
    html = get(third, "index.html").content
    assert metas(html)["og:title"] == "Padaria Sol | Café in Porto" and html.count('property="og:title"') == 1


def test_text_with_quotes_and_angle_brackets_is_escaped_in_the_tags():
    out, _ = run(site(desc="Pão &amp; &quot;vinho&quot; &lt;b&gt;", title="A &amp; B"))
    html = get(out, "index.html").content
    assert 'content="Pão &amp; &quot;vinho&quot; &lt;b&gt;"' in html and 'content="A &amp; B"' in html
    assert "<b>" not in html


def test_a_page_without_title_or_description_gets_only_what_it_has():
    out, _ = run(site(title=None, desc=None))
    m = metas(get(out, "index.html").content)
    assert "og:title" not in m and "og:description" not in m and m["og:type"] == "website"


def test_a_site_without_base_css_is_not_touched():
    files = [f for f in site(extra=[BIG]) if f.path != "base.css"]
    out, _ = autofix(files, site_name="X", logos=set(), uploaded=set(), today=TODAY)
    assert 'data-auto' not in get(out, "index.html").content and get(out, FAVICON) is None


# ---- the pipeline passes the account's rules to autofix ------------------------------------------------------

def test_the_pipeline_draws_the_icon_wherever_svg_may_be_uploaded():
    from agent.checks import limits_from
    from agent.pipeline import Models, run_pipeline
    from agent.schemas import MasterPlan, Review, SiteFiles
    from tests.fakes import FakeAgenTack, FakeLLM, account_json, guest_site, plan, review, site as fake_site

    models = Models(planner="p", builder="b", reviewer="r")

    def published(limits, built):
        llm, agentack = FakeLLM([(MasterPlan, plan()), (SiteFiles, built), (Review, review())]), FakeAgenTack()
        events = list(run_pipeline("a website for a bakery", llm=llm, agentack=agentack.client(), models=models, limits=limits))
        assert events[-1].type == "published", [e.data for e in events if e.type == "failed"]
        return {f["path"]: f["content"] for f in agentack.sites["site_1"]["files"]}

    account = published(checks.ACCOUNT_LIMITS, fake_site())
    assert FAVICON in account and 'property="og:title"' in account["index.html"] and 'rel="icon"' in account["index.html"]
    guest = published(TRIAL_LIMITS, guest_site())
    assert FAVICON in guest and 'property="og:title"' in guest["index.html"] and "ld+json" not in guest["index.html"]
    no_svg = published(limits_from(account_json("trial", svg=False)), guest_site())  # AgenTack can turn SVG off again
    assert FAVICON not in no_svg and 'rel="icon"' not in no_svg["index.html"]
