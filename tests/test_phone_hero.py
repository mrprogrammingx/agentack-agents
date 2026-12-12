"""The first screen on a phone: hero buttons side by side when they fit, a smaller hero, and a drawn check that the
main button and some of the picture (or the next heading) are above the fold (agent/render.py, base.css). The
WhatsApp button is the site's accent button (base.css, the Builder prompt). Tests named test_real_* use the
real_browser fixture (skipped where Chromium can't take a screenshot): run them in the server image."""

import pathlib
import re

from agent import render
from agent.pipeline import base_css
from agent.quality import BROKEN
from agent.schemas import SiteFile
from tests.test_drawn_checks import PHOTO, photo_file
from tests.test_drawn_page import details, measured, real_site
from tests.test_layout_checks import rtl

PROMPT = (pathlib.Path(render.__file__).parent / "agents" / "prompts" / "builder.md").read_text(encoding="utf-8")
BEFORE = (pathlib.Path(__file__).parent / "fixtures" / "base_before_phone_header.css").read_text(encoding="utf-8")

TEXT = "دندان‌پزشکی با آرامش و دقت، برای تمام اعضای خانواده، در قلب شهر؛ رزرو نوبت در کمتر از یک دقیقه."
ACTIONS = ('<div class="actions"><a class="button" href="#a">رزرو نوبت از طریق واتس‌اپ</a>'
           '<a class="button button--ghost" href="#b">مشاهده خدمات</a></div>')
SPLIT = ('<main><section class="hero hero--split"><div class="container"><div class="hero__content">'
         f'<p class="eyebrow">کلینیک دندان‌پزشکی · تهران</p><h1>لبخندی سالم، ملاقاتی آرام</h1><p class="lead">{TEXT}</p>{ACTIONS}</div>'
         f'<div class="hero__media"><img src="{PHOTO}" width="400" height="500" alt="مطب"></div></div></section>'
         '<section class="section"><div class="container"><h2>خدمات</h2><p>متن</p></div></section></main>')
NO_PICTURE = SPLIT.replace(f'<div class="hero__media"><img src="{PHOTO}" width="400" height="500" alt="مطب"></div>', "")


def drawn(body, css="", base=None):
    files = rtl(real_site(body, css=css)) + [photo_file()]
    if base is not None:
        files = [SiteFile(path=x.path, content=base, encoding="utf8") if x.path == "base.css" else x for x in files]
    return {size: d for _, size, d in render._draw(files, ["index.html"])}


def drawn_files(files):
    return {size: d for _, size, d in render._draw(files, ["index.html"])}


def fold_problems(files_details):
    return [d for d in files_details if "first screen is too tall" in d]


# ---- the check's words (no browser) -------------------------------------------------------------------

def test_a_hero_pushing_the_picture_below_the_fold_is_named_on_phones_only():
    data = measured(width=390, height=844, scroll_width=390, fold=[{"what": "the picture", "where": "img in div.hero__media", "px": 120}])
    found = render.problems(data, "phone")
    assert len(found) == 1 and "the first screen is too tall" in found[0] and "the picture" in found[0] and "120 px too low" in found[0]
    assert render.problems(data, "desktop") == []


def test_the_header_rule_is_still_15_percent():
    assert render.HEADER_SHARE == 0.15


# ---- base.css and the prompt (no browser) -------------------------------------------------------------

def test_phone_hero_css_puts_buttons_in_a_wrapping_row_never_two_full_width_bars():
    css = base_css().content
    phone = css[css.index("@media (max-width: 640px) {\n  .hero {"):]
    phone = phone[:phone.index("\n}\n")]
    assert "flex-direction: row !important; flex-wrap: wrap !important" in phone
    assert ".hero .actions .button { flex: 0 1 auto !important; width: auto !important" in phone
    assert ".button:only-child { flex: 1 1 100% !important; }" in phone
    assert "min-height: 0 !important" in phone


def test_a_whatsapp_button_is_the_accent_button_and_the_green_is_opt_in():
    css = base_css().content
    assert "#25d366" not in css.lower() and "#25d366" not in PROMPT.lower().replace("`#25d366`", "")
    assert re.search(r"\.button--whatsapp-green \{[^}]*var\(--whatsapp\)", css)
    assert "class=\"button\" href=\"https://wa.me/NUMBER\"><span class=\"icon\" data-icon=\"chat\">" in PROMPT
    assert "unless the person's own words ask for that green" in PROMPT and "button--whatsapp-green" in PROMPT
    assert "Never write a green" in PROMPT and "`styles.css`" in PROMPT
    # The default WhatsApp button has no colour of its own: it is a plain .button.
    assert ".button--whatsapp {" not in css


def test_the_green_token_reads_with_white_text():
    from agent import contrast_fix

    token = re.search(r"--whatsapp: (#[0-9a-f]{6})", base_css().content).group(1)
    assert contrast_fix.ratio("#ffffff", token) >= 4.5


def test_the_prompt_asks_for_a_tel_link_next_to_the_whatsapp_one():
    assert 'href="tel:+NUMBER"' in PROMPT and "the contact section and the footer each show a `tel:` link" in PROMPT
    footer = PROMPT[PROMPT.index('<footer class="site-footer">'):]
    assert footer.index("https://wa.me/NUMBER") < footer.index('href="tel:+NUMBER"')


# ---- the real browser ---------------------------------------------------------------------------------

STACKED = ".actions{flex-direction:column}.actions .button{width:100%}"  # how a page stacks its buttons full width


def test_real_a_page_that_stacks_its_buttons_full_width_is_put_back_in_a_row(real_browser):
    files = rtl(real_site(SPLIT, css=STACKED)) + [photo_file()]
    new = drawn_files(files)["phone"]
    old = drawn_files([SiteFile(path=x.path, content=BEFORE, encoding="utf8") if x.path == "base.css" else x for x in files])["phone"]
    assert [b["w"] for b in old["hero_buttons"]] == [350, 350]  # before: two full-width bars, one above the other
    assert len({b["top"] for b in new["hero_buttons"]}) == 1 and all(b["w"] < 350 for b in new["hero_buttons"])
    assert max(b["top"] + b["h"] for b in new["hero_buttons"]) < max(b["top"] + b["h"] for b in old["hero_buttons"]) - 100
    assert new["fold"] == [] and fold_problems(details(files)) == []


def test_real_buttons_sit_side_by_side_and_the_picture_and_button_are_above_the_fold(real_browser):
    phone = drawn(SPLIT)["phone"]
    first, second = sorted(phone["hero_buttons"], key=lambda b: b["left"])
    assert abs(first["top"] - second["top"]) < 4, phone["hero_buttons"]  # one row
    assert all(b["w"] < 350 for b in phone["hero_buttons"])
    assert phone["fold"] == [] and phone["scroll_width"] <= 390


def test_real_buttons_that_do_not_fit_wrap_at_their_own_width_never_full_width(real_browser):
    long = ACTIONS.replace("رزرو نوبت از طریق واتس‌اپ", "رزرو نوبت از طریق واتس‌اپ و پیام مستقیم به منشی کلینیک")
    phone = drawn(SPLIT.replace(ACTIONS, long))["phone"]
    a, b = phone["hero_buttons"]
    assert a["top"] != b["top"]  # wrapped
    assert b["w"] < 350 - 20  # the second is not stretched across the screen


def test_real_a_single_button_may_fill_the_row(real_browser):
    one = ACTIONS.split('<a class="button button--ghost"')[0] + "</div>"
    [b] = drawn(SPLIT.replace(ACTIONS, one))["phone"]["hero_buttons"]
    assert b["w"] >= 300


def test_real_a_hero_taller_than_the_screen_is_broken(real_browser):
    tall = SPLIT.replace('<div class="actions">', '<div style="height:900px"></div><div class="actions">')
    found = fold_problems(details(rtl(real_site(tall)) + [photo_file()]))
    assert any("the main button" in d for d in found) and any("the picture" in d for d in found)
    assert all(i.category == BROKEN for i in render.check_pages(rtl(real_site(tall)) + [photo_file()]) if "too tall" in i.detail)


def test_real_without_a_picture_the_next_heading_must_be_on_the_first_screen(real_browser):
    assert fold_problems(details(rtl(real_site(NO_PICTURE)))) == []
    tall = NO_PICTURE.replace('<div class="actions">', '<div style="height:900px"></div><div class="actions">')
    found = fold_problems(details(rtl(real_site(tall))))
    assert any("the next heading" in d for d in found), found


def test_real_a_photo_hero_is_fine_and_desktop_is_not_checked(real_browser):
    body = ('<main><section class="hero hero--photo"><img class="hero__bg" src="' + PHOTO + '" width="400" height="300" alt="">'
            f'<div class="container"><h1>لبخند</h1><p class="lead">{TEXT}</p>{ACTIONS}</div></section></main>')
    d = drawn(body)
    assert d["phone"]["fold"] == [] and d["desktop"]["fold"] == []
