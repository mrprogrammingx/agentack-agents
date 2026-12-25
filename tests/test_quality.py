"""The final quality check, the new file types and the web-font hosts. No network."""

from datetime import date

from agent import checks
from agent.agents.builder import today_line
from agent.images import ImageNote
from agent.quality import check_quality, logo_paths
from agent.schemas import SiteFile
from tests.fakes import FONTS, FREE_LIMITS, TRIAL_LIMITS

TODAY = date(2026, 12, 5)


def html(body: str, head: str = f'<link rel="stylesheet" href="{FONTS}">') -> str:
    return (
        '<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width">'
        f"{head}</head><body>{body}</body></html>"
    )


def run(body: str, *, head=None, extra=(), logos=frozenset(), uploaded=frozenset()):
    page = html(body) if head is None else html(body, head)
    files = [SiteFile(path="index.html", content=page, encoding="utf8"), *extra]
    return [i.detail for i in check_quality(files, logos=logos, uploaded=uploaded, today=TODAY)]


def test_a_finished_page_passes():
    assert run('<h1>Sol</h1><img src="images/shop.webp" alt="Shop"><footer>© 2026 Sol</footer>') == []


def test_empty_picture_slots_are_caught():
    assert any("empty box" in d for d in run('<div class="card-media"></div>'))
    assert any("no picture" in d for d in run('<img src="" alt="">'))
    blob = '<div class="card-image"><svg viewBox="0 0 100 100" width="100"><path d="M0 0"/><circle r="4"/></svg></div>'
    assert any("empty box" in d for d in run(blob))


def test_icons_and_backgrounds_fill_a_slot():
    icon = '<div class="item-icon"><svg width="32" height="32"><path d="M0 0"/></svg></div>'
    assert run(icon) == []
    assert run('<div class="hero-photo" style="background-image:url(images/a.webp)"></div>') == []


def test_only_uploaded_logos():
    made = SiteFile(path="logo.svg", content="<svg></svg>", encoding="utf8")
    found = run('<img src="logo.svg" alt="Sol logo">', extra=[made])
    assert any("did not upload" in d for d in found) and any("as a logo" in d for d in found)
    assert any("inline SVG" in d for d in run('<svg class="logo"><path d="M0 0"/></svg>'))
    assert run('<img src="images/me.webp" alt="Sol logo">', logos={"images/me.webp"}) == []


def test_logo_paths_take_only_the_logo_role():
    notes = [ImageNote("images/a.webp", 10, 10, 1, "logo"), ImageNote("images/b.webp", 10, 10, 1, "photo")]
    assert logo_paths(notes) == {"images/a.webp"}


def test_copyright_year_must_be_this_year():
    assert any("2025" in d for d in run("<footer>© 2025 Sol</footer>"))
    assert any("2024" in d for d in run("<footer>&copy; 2020–2024 Sol</footer>"))
    assert run("<footer>© Sol</footer>") == []


def test_a_real_typeface_is_required():
    assert any("typeface" in d for d in run("<h1>Sol</h1>", head=""))
    font = SiteFile(path="fonts/sol.woff2", content="AAAA", encoding="base64")
    css = SiteFile(
        path="styles.css", content='@font-face{font-family:Sol;src:url(fonts/sol.woff2)}', encoding="utf8"
    )
    assert run("<h1>Sol</h1>", head='<link rel="stylesheet" href="styles.css">', extra=[font, css]) == []


def test_font_hosts_may_load_but_nothing_else():
    ok = html("<p>x</p>")
    assert checks.check_site([SiteFile(path="index.html", content=ok, encoding="utf8")]) == []
    css = SiteFile(path="styles.css", content='@import url("https://fonts.bunny.net/css?family=inter");', encoding="utf8")
    page = SiteFile(path="index.html", content=html('<img src="https://example.com/a.jpg" alt="">'), encoding="utf8")
    found = checks.check_site([page, css])
    assert len(found) == 1 and "example.com" in found[0].detail
    assert checks.check_site([page, css], allowed_urls=frozenset({"https://example.com/a.jpg"})) == []


def test_new_file_types():
    for ext in ("woff2", "woff", "ttf", "otf", "gif", "avif"):
        assert checks.path_problem(f"a.{ext}", TRIAL_LIMITS.extensions) is None
        assert checks.path_problem(f"a.{ext}", checks.ACCOUNT_LIMITS.extensions) is None
    for ext in ("mp4", "webm"):
        assert checks.path_problem(f"a.{ext}", checks.PAID_LIMITS.extensions) is None
        assert checks.path_problem(f"a.{ext}", FREE_LIMITS.extensions) is not None
        assert checks.path_problem(f"a.{ext}", TRIAL_LIMITS.extensions) is not None
    assert "js" not in TRIAL_LIMITS.extensions and TRIAL_LIMITS.trial_rules


def test_today_goes_into_the_prompt():
    assert today_line(TODAY) == "## Today\n2026-12-05, a Saturday (the current year is 2026). The site is read on " \
        "other days too: count from this date and write a real one, never \"tonight\" or \"tomorrow\"."


def facts(body: str, request: str):
    files = [SiteFile(path="index.html", content=html(body), encoding="utf8")]
    return [i.detail for i in check_quality(files, today=TODAY, request=request)]


def test_made_up_phone_email_and_price_are_caught_on_new_sites():
    body = '<p>Call <a href="tel:+15551234567">(555) 123-4567</a>, hello@sol.example, croissant $4.50</p>'
    found = facts(body, "a bakery called Sol")
    assert any("phone number" in d for d in found)
    assert any("email address" in d for d in found)
    assert any("price" in d for d in found)
    given = "Sol bakery, phone 555 123 4567, email hello@sol.example, croissants cost $4.50"
    assert facts(body, given) == []
    assert facts("<footer>© 2026 Sol · open 2019-2026</footer>", "Sol") == []
    assert run(body) == []  # follow-ups (no request) are not checked


def test_google_fonts_snippet_with_preconnect_passes():
    head = (
        '<link rel="preconnect" href="https://fonts.googleapis.com">'
        '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
        f'<link rel="stylesheet" href="{FONTS}">'
    )
    assert checks.check_site([SiteFile(path="index.html", content=html("<p>x</p>", head), encoding="utf8")]) == []


def test_notes_to_the_owner_are_placeholders():
    found = checks.check_site([SiteFile(path="index.html", content=html("<p>Note for store owner: Add your exact street address.</p>"), encoding="utf8")])
    assert any("placeholder" in i.detail for i in found)


def test_contact_links_without_an_address_are_dead_buttons():
    found = run('<a class="button" href="mailto:">Email us</a> <a href="tel:">Call us</a>')
    assert any('"mailto:"' in d for d in found) and any('"tel:"' in d for d in found)
    assert run('<a href="mailto:hi@sol.example">Email</a>') == []


def test_a_given_number_followed_by_a_full_stop_and_hours_is_not_made_up():
    request = "Flower shop in Yerevan. WhatsApp +374 77114223, open 9:00-20:00"
    for body in ("<p>WhatsApp +374 77114223. 09:00–20:00</p>", "<p>Call +374 77114223.</p>",
                 '<a href="https://wa.me/37477114223">+374 77 114 223</a>', "<p>(+374) 77-114-223</p>"):
        assert facts(body, request) == [], body
    assert any("phone number" in d for d in facts("<p>Call +374 77 999 000.</p>", request))


# ---- pictures: never twice, and a photo on the first screen when there is one --------------------

def _page(body: str) -> SiteFile:
    head = '<head><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter"></head>'
    return SiteFile(path="index.html", content=f"<!doctype html><html>{head}<body>{body}</body></html>")


PHOTO = SiteFile(path="images/stock-chair.webp", content="AAAA", encoding="base64")


def test_the_same_picture_twice_on_a_page_is_an_issue():
    html = '<section class="hero"><img src="images/stock-chair.webp" alt="x"></section>' \
        '<section class="gallery"><img src="images/stock-chair.webp" alt="x"></section>'
    issues = check_quality([_page(html), PHOTO], uploaded={PHOTO.path})
    assert any("more than once" in i.detail for i in issues)


def test_a_hero_without_a_picture_is_an_issue_when_the_site_has_photos():
    html = '<section class="hero center"><div><h1>Smile clinic</h1></div><p>x</p></section>' \
        '<section class="section"><img src="images/stock-chair.webp" alt="x"></section>'
    issues = check_quality([_page(html), PHOTO], uploaded={PHOTO.path})
    assert any("first screen" in i.detail and "stock-chair" in i.detail for i in issues)


def test_a_hero_with_a_nested_picture_or_without_photos_is_fine():
    nested = '<section class="hero hero--split"><div class="container"><div><h1>x</h1></div>' \
        '<div class="hero__media"><img src="images/stock-chair.webp" alt="x"></div></div></section>'
    assert not any("first screen" in i.detail for i in check_quality([_page(nested), PHOTO], uploaded={PHOTO.path}))
    plain = '<section class="hero"><h1>x</h1></section>'
    assert not any("first screen" in i.detail for i in check_quality([_page(plain)], uploaded=set()))


def test_base_css_and_logos_do_not_count_as_photos():
    logo = SiteFile(path="images/logo.webp", content="AAAA", encoding="base64")
    css = SiteFile(path="base.css", content="")
    plain = '<section class="hero"><h1>x</h1></section>'
    issues = check_quality([_page(plain), logo, css], logos={logo.path}, uploaded={logo.path, css.path})
    assert not any("first screen" in i.detail for i in issues)
