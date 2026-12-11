"""Fonts by language: the right letters, right to left for Persian. No network."""

from datetime import date

from agent.agents.builder import language_part
from agent.agents.planner import PROMPT as PLANNER_PROMPT
from agent.autofix import autofix
from agent.design.fonts import covers, script_for
from agent.schemas import SiteFile

TODAY = date(2026, 12, 5)


def site(css: str, head: str = "") -> list[SiteFile]:
    html = f'<!doctype html><html lang="x"><head>{head}</head><body><h1>x</h1></body></html>'
    return [SiteFile(path="index.html", content=html, encoding="utf8"),
            SiteFile(path="styles.css", content=css, encoding="utf8")]


def fix(files, language):
    return autofix(files, site_name="X", logos=set(), uploaded=set(), today=TODAY, language=language)


def test_languages_map_to_scripts():
    assert script_for("fa").name == "arabic" and script_for("Persian").rtl
    assert script_for("hy").name == "armenian" and script_for("ru-RU").name == "cyrillic"
    assert script_for("pt").name == "latin" and script_for("").name == "latin"
    assert not covers(script_for("fa"), "Fraunces") and covers(script_for("ru"), "'Playfair Display'")


def test_a_persian_site_with_latin_fonts_gets_vazirmatn_and_rtl():
    link = '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Fraunces&display=swap">'
    files, notes = fix(site(":root{--font-heading:Fraunces,serif;--font-body:Inter,sans-serif}", link), "fa")
    html, css = files[0].content, files[1].content
    assert "family=Vazirmatn" in html and "Fraunces" not in html and html.count("fonts.googleapis") == 1
    assert '<html dir="rtl"' in html and '"Vazirmatn"' in css
    assert "set right-to-left" in notes and any("arabic letters" in n for n in notes)


def test_armenian_and_russian_defaults_and_good_fonts_kept():
    files, _ = fix(site("body{font-family:system-ui}"), "hy")
    assert "family=Noto+Serif+Armenian" in files[0].content and "dir=" not in files[0].content
    css = ":root{--font-heading:'PT Serif',serif;--font-body:Manrope,sans-serif}"
    files, notes = fix(site(css), "ru")
    assert "family=PT+Serif" in files[0].content and "family=Manrope" in files[0].content
    assert files[1].content == css and not any("swapped" in n for n in notes)


def test_the_builder_and_planner_are_told_the_fonts():
    assert "Vazirmatn" in language_part("fa") and 'dir="rtl"' in language_part("fa")
    assert language_part("en") is None and "Noto Sans Armenian" in language_part("hy")
    assert "Fonts by script" in PLANNER_PROMPT and "Lalezar" in PLANNER_PROMPT


def test_the_persian_fonts_we_pick_support_the_zero_width_non_joiner():
    from agent.design.fonts import ZWNJ_FONTS

    persian = script_for("fa")
    assert persian.heading in ZWNJ_FONTS and persian.body in ZWNJ_FONTS
    assert ZWNJ_FONTS <= set(persian.fonts)
