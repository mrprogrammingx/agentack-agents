"""Every design style drawn in a real browser (tests/style_pages.py). Skipped where Chromium can't take a
screenshot: run in the server image."""

import base64
import io

import pytest
from PIL import Image

from agent import render
from agent.design import styles
from tests import style_pages

VIEWPORTS = (("desktop", 1280, 800), ("tablet", 768, 1024), ("phone", 390, 844), ("small", 360, 740))


def photos() -> list:
    from agent.schemas import SiteFile

    out = []
    for i, colour in enumerate(("#b9c7cc", "#d8c3a5", "#8a9a86")):
        buf = io.BytesIO()
        Image.new("RGB", (600, 400), colour).save(buf, "PNG")
        out.append(SiteFile(path=f"images/photo{i}.png", content=base64.b64encode(buf.getvalue()).decode(), encoding="base64"))
    return out


@pytest.mark.parametrize("with_photos", [True, False], ids=["photos", "no-photos"])
@pytest.mark.parametrize("lang", ["fa", "en"])
@pytest.mark.parametrize("style", styles.STYLES)
def test_real_every_style_passes_the_drawn_check(real_browser, monkeypatch, style, lang, with_photos):
    monkeypatch.setattr(render, "VIEWPORTS", VIEWPORTS)
    found = render.check_pages(style_pages.files(style, lang, photos() if with_photos else None))
    assert [f"{i.category}: {i.detail}" for i in found] == []


def shop(lang: str, count: int, label: str | None = None, with_photos: bool = False):
    """The shop page with `count` products (and its order buttons saying `label`)."""
    t = style_pages.TEXT[lang]["shop"]
    saved = dict(t)
    t["items"] = (saved["items"] * 3)[:count]
    if label:
        t["cta"] = label
    try:
        return style_pages.files("shop", lang, photos() if with_photos else None)
    finally:
        style_pages.TEXT[lang]["shop"] = saved


GRID = """() => {
  const list = document.querySelector('.products').getBoundingClientRect();
  return { list: [list.left, list.right], scroll: document.documentElement.scrollWidth,
    cards: [...document.querySelectorAll('.product')].map((c) => {
      const r = c.getBoundingClientRect(), b = c.querySelector('.button'), q = b.getBoundingClientRect();
      const range = document.createRange(); range.selectNodeContents(b);
      const lines = new Set([...range.getClientRects()].filter((x) => x.width > 1).map((x) => Math.round(x.top / 8)));
      return { left: r.left, right: r.right, top: Math.round(r.top), width: r.width,
               picture: c.querySelector('img') ? c.querySelector('img').getBoundingClientRect().height : 0,
               inside: q.left >= r.left - 1 && q.right <= r.right + 1 && b.scrollWidth <= b.clientWidth + 1,
               lines: lines.size, height: q.height };
    }) };
}"""


def grid(files, width: int) -> dict:
    from playwright.sync_api import sync_playwright

    served = {f.path: f for f in files}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=render.BROWSER_ARGS)
        try:
            page = browser.new_page(viewport={"width": width, "height": 740})
            page.route("**/*", lambda route: render._serve(route, served))
            page.goto(render._ORIGIN + "index.html", wait_until="load")
            return page.evaluate(GRID)
        finally:
            browser.close()


@pytest.mark.parametrize("label", [None, "سفارش در واتساپ"], ids=["one-word", "three-words"])
@pytest.mark.parametrize("width", [360, 520])
def test_real_persian_products_with_a_whole_button_go_one_to_a_row_below_480px(real_browser, label, width):
    # Two across on a 360 px phone squeezed each card's line to three or four words: below 480 px cards that
    # hold more than a title take a row each (shop.css); from 480 px two sit across.
    data = grid(shop("fa", 2, label), width)
    a, b = data["cards"]
    assert abs(a["width"] - b["width"]) < 1 and a["width"] >= 150
    assert (a["top"] == b["top"]) == (width >= 480)
    assert data["scroll"] <= width
    for card in data["cards"]:
        assert card["inside"] and card["lines"] == 1 and 44 <= card["height"] <= 52, card


@pytest.mark.parametrize("width", [360, 768, 1280])
@pytest.mark.parametrize("count", range(1, 12))
def test_real_no_product_is_left_alone_or_overflows(real_browser, width, count):
    data = grid(shop("fa", count, with_photos=count % 2 == 0), width)
    left, right = data["list"]
    rows: dict[int, list] = {}
    for c in data["cards"]:
        assert c["left"] >= left - 1 and c["right"] <= right + 1 and c["inside"], c
        assert c["picture"] <= 620, (count, width, c)  # a card given a whole row never becomes a huge picture
        rows.setdefault(c["top"], []).append(c)
    assert data["scroll"] <= width
    last = rows[max(rows)]
    if count > 1 and len(last) == 1 and len(rows) > 1:
        assert last[0]["width"] >= (right - left) * 0.95, (count, width)
        assert last[0]["picture"] <= 260, (count, width, last[0])
    if width == 360:
        assert all(len(r) == 1 for r in rows.values()), (count, [len(r) for r in rows.values()])
