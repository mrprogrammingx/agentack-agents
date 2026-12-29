"""Code fixes before the checks, and the starter design system (base.css). No network."""

from datetime import date

from agent import checks
from agent.autofix import BASE_CSS, autofix, font_link, ltr_numbers
from agent.pipeline import Models, base_css, run_pipeline
from agent.quality import check_quality
from agent.schemas import MasterPlan, Review, SiteFile, SiteFiles
from tests.fakes import TRIAL_LIMITS, FakeAgenTack, FakeLLM, plan, review, site

TODAY = date(2026, 12, 5)
HEAD = '<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width">'


def page(body: str, head: str = "") -> SiteFile:
    return SiteFile(path="index.html", content=f"{HEAD}{head}</head><body>{body}</body></html>", encoding="utf8")


def fix(files, logos=frozenset(), uploaded=frozenset()):
    return autofix(files, site_name="Golden Crust", logos=set(logos), uploaded=set(uploaded), today=TODAY)


def test_year_logo_and_font_are_fixed_and_then_pass_the_check():
    css = SiteFile(path="styles.css", content=":root{--font-heading:'Playfair Display',serif;--font-body:Inter,sans-serif}", encoding="utf8")
    logo = SiteFile(path="logo.svg", content="<svg></svg>", encoding="utf8")
    html = page('<header><a class="brand" href="index.html"><img src="logo.svg" alt="Golden Crust logo"></a></header>'
                "<footer>&copy; 2019&ndash;2025 Golden Crust</footer>")
    files, notes = fix([html, css, logo])
    assert {f.path for f in files} == {"index.html", "styles.css"}
    out = files[0].content
    assert "2019&ndash;2026" in out and '<span class="brand-name">Golden Crust</span>' in out
    assert "family=Playfair+Display" in out and "family=Inter" in out
    assert len(notes) == 4
    assert check_quality(files, today=TODAY) == []


def test_default_fonts_when_the_css_names_none():
    css = SiteFile(path="styles.css", content="body{font-family:system-ui}", encoding="utf8")
    files, _ = fix([page("<h1>x</h1>"), css])
    assert "family=Fraunces" in files[0].content and '"Fraunces"' in files[1].content


def test_uploaded_logo_and_existing_font_link_are_left_alone():
    link = f'<link rel="stylesheet" href="{font_link(["Inter"])}">'
    html = page('<img src="images/logo.webp" alt="Golden Crust logo"><footer>© 2026</footer>', head=link)
    css = SiteFile(path="styles.css", content=":root{--font-body:Inter,sans-serif}", encoding="utf8")
    files, notes = fix([html, css], logos={"images/logo.webp"}, uploaded={"images/logo.webp"})
    assert files[0].content == html.content and files[1].content == css.content and notes == []


def test_base_css_is_added_to_new_sites_and_passes_every_rule():
    assert checks.check_site([base_css()], TRIAL_LIMITS) == [
        checks.Issue(category="check", path="", detail="index.html is required at the root of the site")
    ]
    events = list(run_pipeline(
        "a bakery", llm=FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (Review, review())]),
        agentack=FakeAgenTack().client(), models=Models("p", "b", "r"),
    ))
    published = next(e for e in events if e.type == "published")
    assert BASE_CSS in {f.path for f in published.files}


def test_the_builder_cannot_replace_base_css():
    built = site()
    built["files"].append({"path": BASE_CSS, "content": "body{color:red}", "encoding": "utf8"})
    events = list(run_pipeline(
        "a bakery", llm=FakeLLM([(MasterPlan, plan()), (SiteFiles, built), (Review, review())]),
        agentack=FakeAgenTack().client(), models=Models("p", "b", "r"),
    ))
    published = next(e for e in events if e.type == "published")
    assert [f.content for f in published.files if f.path == BASE_CSS] == [base_css("clinic", 2).content]


# ---- phone numbers stay left-to-right on right-to-left pages -------------------------------------


def test_a_phone_number_in_persian_text_is_kept_left_to_right():
    html = "<p>شماره تماس ما: +374 98765432</p>"
    assert ltr_numbers(html) == '<p>شماره تماس ما: <bdi dir="ltr">+374 98765432</bdi></p>'


def test_years_short_numbers_attributes_scripts_and_titles_are_left_alone():
    html = (
        '<title>+374 98765432</title><a href="tel:+37498765432" data-x="+374 98765432">© 2026 — ۲۴ ساعت</a>'
        '<script>var n = "+374 98765432";</script><style>.a{width:1234567px}</style>'
    )
    assert ltr_numbers(html) == html


def test_a_number_already_marked_left_to_right_is_not_wrapped_again():
    html = '<span dir="ltr">+374 98 765 432</span> <bdi>+374 98765432</bdi>'
    assert ltr_numbers(html) == html
    assert ltr_numbers(ltr_numbers("<p>+374 98765432</p>")) == ltr_numbers("<p>+374 98765432</p>")


def test_autofix_wraps_numbers_only_on_right_to_left_sites():
    page_fa = SiteFile(path="index.html", content="<html><head></head><body><p>تلفن: +374 98765432</p></body></html>")
    out, notes = autofix([page_fa], site_name="x", logos=set(), uploaded=set(), language="fa")
    assert '<bdi dir="ltr">+374 98765432</bdi>' in out[0].content and "kept phone numbers left-to-right" in notes
    page_en = page_fa.model_copy(update={"content": "<html><head></head><body><p>Call +374 98765432</p></body></html>"})
    out, _ = autofix([page_en], site_name="x", logos=set(), uploaded=set(), language="en")
    assert "<bdi" not in out[0].content
