"""A change never leaves a visitor or a section without styles; the ready photo section keeps its own layout."""

from agent import look, section_styles
from agent.schemas import SiteFile
from tests.fakes import FakeAgenTack
from tests.test_photo_band import heights, site

PAGE = ('<!doctype html><html><head><link rel="stylesheet" href="base.css"><link rel="stylesheet" href="styles.css"></head>'
        '<body><script src="script.js" defer></script></body></html>')
FILES = [SiteFile(path="index.html", content=PAGE), SiteFile(path="base.css", content="a{}"), SiteFile(path="styles.css", content="b{}"),
         SiteFile(path="script.js", content="1")]
# What the builder wrote over the ready class in a chat change, for a live bakery.
OWN = """.photo-words { position: relative; display: flex; align-items: flex-end; min-height: 80vh; }
.photo-words img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
.photo-words::after { content: ""; position: absolute; inset: 0; background: linear-gradient(to top, #000, transparent); }
@media (max-width: 640px) { .photo-words { min-height: 70vh; } }
.other { color: red; }
"""
BAND = ('<section class="photo-words"><img src="images/a.png" width="1280" height="853" alt="Croissants">'
        '<div class="container"><p class="big-words">Good bread takes time.</p></div></section>')


def test_a_new_page_never_meets_an_old_stylesheet():
    """The server lets a browser keep CSS for four hours, the page not at all."""
    fake = FakeAgenTack()
    client = fake.client()
    done = client.create_site(FILES)
    sent = {f["path"]: f["content"] for f in fake.requests[-1][2]["files"]}
    first = sent["index.html"]
    assert 'href="styles.css?v=' in first and 'href="base.css?v=' in first and 'src="script.js?v=' in first
    assert {f.path: f.content for f in client.read_site(done.site_id)[1]}["index.html"] == PAGE  # read back as we made it
    client.replace_site(done.site_id, [f.model_copy(update={"content": "c{}"}) if f.path == "styles.css" else f for f in FILES])
    second = {f["path"]: f["content"] for f in fake.requests[-1][2]["files"]}["index.html"]
    pick = lambda html, name: html.split(f"{name}?v=")[1][:10]  # noqa: E731
    assert pick(second, "styles.css") != pick(first, "styles.css") and pick(second, "base.css") == pick(first, "base.css")
    client.create_site([f for f in FILES if f.path != "base.css"])  # an uploaded site is its owner's
    assert "?v=" not in fake.requests[-1][2]["files"][0]["content"]


def test_the_builders_own_rules_for_the_ready_photo_are_taken_out():
    files, changed = look.ready_photo_sections(site(BAND, OWN))
    css = next(f.content for f in files if f.path == "styles.css")
    assert changed and "photo-words" not in css and ".other { color: red; }" in css
    ours = site(BAND, "/* agentack:contrast */\nhtml body .photo-words p { color: #fff; }\n")
    assert look.ready_photo_sections(ours) == (ours, False)


def test_real_the_photo_fills_its_section_also_while_scrolling():
    files, _ = look.ready_photo_sections(site(BAND, OWN))
    for wide, tall, height in heights(files, ".photo-words"):
        assert wide > .99 and tall > .99 and height < 700  # a band, not the photo's own height


VISIT = ('<main><section class="section" id="visit"><div class="container"><div class="visit-block"><div class="visit-fact"><dt class="visit-name">Monday</dt>'
         '<dd class="visit-time">7:00</dd></div></div></div></section></main>')
CSS = ".visit-block { text-align: center; }\n.visit-fact { border-top: 2px solid; }\n@media (max-width: 640px) { .visit-fact { padding: 0; } }\n.visit-name { color: red; }\n.visit-time { font-size: 3rem; }\n"


def pages(html, css):
    return [SiteFile(path="index.html", content=html), SiteFile(path="base.css", content=".section{}.container{}"), SiteFile(path="styles.css", content=css)]


def test_a_change_that_drops_a_sections_rules_gets_them_back():
    before = {f.path: f.content for f in pages(VISIT, CSS)}
    after = section_styles.keep(pages(VISIT, ":root { --bg: #000; }\n"), before)
    css = after[2].content
    assert ".visit-fact { border-top: 2px solid; }" in css and "@media (max-width: 640px) {" in css and ".visit-time { font-size: 3rem; }" in css
    assert section_styles.keep(after, before) == after
    same = pages(VISIT, CSS)
    assert section_styles.keep(same, before) == same


def test_a_section_written_with_no_styles_at_all_is_a_fault():
    before = {f.path: f.content for f in pages("<main></main>", "")}
    assert [i.path for i in section_styles.unstyled(pages(VISIT, ""), before)] == ["index.html"]
    assert section_styles.unstyled(pages(VISIT, CSS), before) == []
    assert section_styles.unstyled(pages(VISIT, ""), {f.path: f.content for f in pages(VISIT, "")}) == []  # as it was live
    assert section_styles.unstyled(pages(VISIT, ""), {}) == []
