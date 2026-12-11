"""The drawn-page check serves the bundled web fonts (Vazirmatn) so text is measured at its real size;
every other network request stays blocked."""

from agent import render
from agent.schemas import SiteFile

GOOGLE = "https://fonts.googleapis.com/css2?family=Vazirmatn:wght@400;700&display=swap"
TEXT = "این یک متن فارسی است که باید در چند خط شکسته شود " * 6
PAGE = (
    '<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8">'
    '<link rel="stylesheet" href="{href}"><style>'
    "body{{margin:0}}p{{width:300px;font:400 20px/1.5 {family},serif}}</style></head>"
    "<body><p id=t>{text}</p></body></html>"
)


class FakeRoute:
    def __init__(self, url):
        self.request = type("R", (), {"url": url})()
        self.out = None

    def fulfill(self, **kw):
        self.out = ("fulfill", kw)

    def abort(self):
        self.out = ("abort", {})


def served(url):
    route = FakeRoute(url)
    render._serve(route, {})
    return route.out


def test_stylesheet_gets_font_face_rules_for_the_asked_weights():
    css = render.font_css(GOOGLE)
    assert css.count("@font-face") == 2
    assert "font-weight:400" in css and "font-weight:700" in css and "font-weight:500" not in css
    kind, kw = served(GOOGLE)
    assert kind == "fulfill" and kw["content_type"] == "text/css" and "Vazirmatn" in kw["body"]
    assert served("https://fonts.bunny.net/css?family=vazirmatn:400")[0] == "fulfill"


def test_family_without_weights_gets_every_bundled_weight_and_unknown_family_nothing():
    assert render.font_css("https://fonts.googleapis.com/css2?family=Vazirmatn").count("@font-face") == 4
    assert render.font_css("https://fonts.googleapis.com/css2?family=Vazirmatn:wght@400..600").count("@font-face") == 3
    assert render.font_css("https://fonts.googleapis.com/css2?family=Lalezar").strip() == ""


def test_font_files_come_from_the_bundle_and_everything_else_stays_blocked():
    kind, kw = served(render._FONT_FILE_ORIGIN + "Vazirmatn-Regular.woff2")
    assert kind == "fulfill" and kw["body"][:4] == b"wOF2"
    assert served(render._FONT_FILE_ORIGIN + "OFL-Vazirmatn.txt")[0] == "abort"
    assert served(render._FONT_FILE_ORIGIN + "..%2Frender.py")[0] == "abort"
    for url in ("https://fonts.gstatic.com/s/x.woff2", "https://example.com/a.js", "https://cdn.example.org/x.css"):
        assert served(url)[0] == "abort"


def test_every_bundled_file_exists_with_its_licence():
    for files in render.BUNDLED_FONTS.values():
        for name in files.values():
            assert (render.FONT_DIR / name).read_bytes()[:4] == b"wOF2"
    assert (render.FONT_DIR / "OFL-Vazirmatn.txt").exists()


def test_real_persian_page_is_drawn_in_vazirmatn(real_browser):
    from playwright.sync_api import sync_playwright

    def draw(href, family):
        files = {"index.html": SiteFile(path="index.html", content=PAGE.format(href=href, family=family, text=TEXT),
                                        encoding="utf8")}
        with sync_playwright() as p:
            browser = p.chromium.launch(args=render.BROWSER_ARGS)
            try:
                page = browser.new_page()  # JavaScript on here only, to ask document.fonts
                page.route("**/*", lambda route: render._serve(route, files))
                page.goto(render._ORIGIN + "index.html", wait_until="load")
                return page.evaluate(
                    """async () => { await document.fonts.ready;
                      return {loaded: [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family.replace(/['"]/g, '')),
                              height: document.getElementById('t').getBoundingClientRect().height}; }""")
            finally:
                browser.close()

    real = draw(GOOGLE, "Vazirmatn")
    fallback = draw("https://fonts.googleapis.com/css2?family=Lalezar", "Lalezar")  # not bundled: stays blocked
    assert "Vazirmatn" in real["loaded"]
    assert "Lalezar" not in fallback["loaded"] and "Vazirmatn" not in fallback["loaded"]
    assert real["height"] != fallback["height"]
