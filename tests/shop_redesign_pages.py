"""The two pages the shop redesign is judged on: the live plain shop (tests/fixtures/real/shop-plain/, scrubbed) and a
generated shop with 4 kinds of goods written the way agent/design/styles/shop.md says. Made-up content; used by
tests/test_shop_redesign.py and by the screenshot script in notes/."""

import base64
import io
import re
from pathlib import Path

from PIL import Image, ImageDraw

from agent import autofix
from agent.design import styles
from agent.pipeline import base_css
from agent.schemas import SiteFile

PLAIN = Path(__file__).parent / "fixtures" / "real" / "shop-plain"
TG, TEL = "https://t.me/example", "tel:+37410000000"
# What the person of the plain shop wrote, scrubbed: a username and no kinds of goods, then a skip.
PLAIN_SAID = ("I want a website for my online shop, people order on Telegram @example or call +374 10 000000\n"
              "Skip")
# The general shop photos a skip now searches (agent/stock.GENERAL_SHOP), besides the hero's.
PLAIN_SPARE = ["images/stock-store-shelves-with-goods.webp", "images/stock-wrapped-gift-packaging.webp",
               "images/stock-shop-counter.webp", "images/stock-small-shop-interior.webp",
               "images/stock-paper-shopping-bags.webp"]

KINDS_SAID = ("A website for my shop Lumen & Clay. We sell candles, ceramics, phone accessories and kids' clothes. "
              "Order on Telegram @example or call +374 10 000000")
KINDS = [("Candles", "Hand-poured soy candles."), ("Ceramics", "Cups, bowls and vases."),
         ("Phone accessories", "Cases, cables and stands."), ("Kids' clothes", "Soft cotton for little ones.")]
KINDS_PHOTOS = ["images/stock-candle-shop-shelves.webp", "images/stock-handmade-candles.webp",
                "images/stock-ceramic-cups-and-bowls.webp", "images/stock-phone-cases-on-table.webp",
                "images/stock-kids-clothes-on-rack.webp"]
COLOURS = [((196, 140, 98), (92, 60, 44)), ((222, 196, 160), (150, 98, 60)), ((170, 186, 196), (70, 92, 110)),
           ((120, 130, 150), (40, 44, 60)), ((214, 176, 186), (120, 80, 96)), ((180, 196, 160), (80, 100, 70))]


def picture(path: str, n: int = 0, size=(1280, 853)) -> SiteFile:
    """A stand-in photo: a soft two-colour gradient with a few round shapes (never one flat colour)."""
    top, bottom = COLOURS[n % len(COLOURS)]
    img = Image.new("RGB", size)
    draw = ImageDraw.Draw(img)
    for y in range(size[1]):
        t = y / size[1]
        draw.line([(0, y), (size[0], y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)))
    for i in range(5):
        x, y, r = (size[0] * (i + 1)) // 6, size[1] // 2 + (i % 2) * 90, 70 + 25 * (i % 3)
        draw.ellipse([x - r, y - r, x + r, y + r], fill=tuple(min(255, c + 40) for c in bottom))
    buf = io.BytesIO()
    img.save(buf, "WEBP", quality=70)
    return SiteFile(path=path, content=base64.b64encode(buf.getvalue()).decode(), encoding="base64")


def plain_files(pictures: dict[str, SiteFile] | None = None) -> list[SiteFile]:
    """The live plain shop as the pipeline now gets it: its page and styles, today's base.css, its hero photo and the
    five general shop photos a skip searches."""
    html = (PLAIN / "index.html").read_text(encoding="utf-8")
    srcs = sorted(set(re.findall(r'src="(images/[^"]+)"', html))) + PLAIN_SPARE
    given = pictures or {}
    photos = [given.get(p) or picture(p, n) for n, p in enumerate(srcs)]
    photos = [p.model_copy(update={"path": path}) for p, path in zip(photos, srcs)]
    return [SiteFile(path="index.html", content=html),
            SiteFile(path="styles.css", content=(PLAIN / "styles.css").read_text(encoding="utf-8")),
            base_css("shop"), *photos]


def plain_site(pictures: dict[str, SiteFile] | None = None) -> list[SiteFile]:
    files = plain_files(pictures)
    return autofix.autofix(files, site_name="", logos=set(), uploaded={f.path for f in files if f.encoding == "base64"},
                           language="en", given=PLAIN_SAID, said=PLAIN_SAID)[0]


def kinds_page() -> str:
    tiles = "".join(f'<li class="tile"><img class="tile__media" src="{src}" width="1280" height="853" alt="{a}">'
                    f"<h3>{a}</h3><p>{b}</p></li>" for (a, b), src in zip(KINDS, KINDS_PHOTOS[1:]))
    chat = '<span class="icon" data-icon="chat"></span>'
    phone = '<span class="icon" data-icon="phone"></span>'
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, '
        'initial-scale=1"><title>Lumen &amp; Clay</title><meta name="description" content="Candles, ceramics, phone '
        'accessories and kids\' clothes, ordered on Telegram."><link rel="stylesheet" href="base.css">'
        '<link rel="stylesheet" href="styles.css"></head><body>'
        '<header class="site-header"><div class="container"><a class="brand" href="index.html">Lumen &amp; Clay</a>'
        '<nav class="site-nav" aria-label="Main"><ul><li><a href="index.html" aria-current="page">Home</a></li>'
        '<li><a href="#carry">What we carry</a></li><li><a href="#how">How to order</a></li><li><a href="#contact">'
        f'Contact</a></li></ul></nav><a class="button" href="{TG}">{chat}Order</a></div></header><main>'
        '<section class="hero hero--split"><div class="container"><div><p class="eyebrow">Small shop · Yerevan</p>'
        "<h1>Candles, ceramics and little things you'll love</h1><p class=\"lead\">Hand-poured candles, handmade "
        "ceramics, phone accessories and kids' clothes, sent to your door.</p><div class=\"actions\">"
        f'<a class="button" href="{TG}">{chat}Order on Telegram</a><a class="button button--ghost" href="{TEL}">{phone}'
        '<bdi dir="ltr">+374 10 000000</bdi></a></div></div><div class="hero__media">'
        f'<img src="{KINDS_PHOTOS[0]}" width="1280" height="853" alt="Candles and ceramics on shop shelves"></div></div></section>'
        '<section class="section" id="carry"><div class="container"><div class="section__head"><h2>What we carry</h2>'
        f'<p>Four kinds of things, chosen one by one.</p></div><ul class="tiles">{tiles}</ul></div></section>'
        '<section class="section" id="how"><div class="container"><div class="section__head"><h2>How to order</h2>'
        "<p>Three steps, no account needed.</p></div><ol class=\"steps\"><li><h3>Tell us what you like</h3>"
        "<p>Send a message on Telegram with the things you want.</p></li><li><h3>We confirm</h3><p>We reply with the "
        "price and delivery time.</p></li><li><h3>Receive it</h3><p>Pay on delivery and enjoy.</p></li></ol></div></section>"
        '<section class="order-band"><div class="container"><h2>Order on Telegram</h2><p>Write what you need and we '
        f'will put it together.</p><div class="actions"><a class="button" href="{TG}">{chat}Order on Telegram</a>'
        f'<a class="button" href="{TEL}">{phone}Call us</a></div></div></section>'
        '<section class="section" id="contact"><div class="container"><h2>Get in touch</h2><p>Write or call us any '
        f'day.</p><div class="actions"><a class="button" href="{TG}">{chat}Telegram</a><a class="button button--ghost" '
        f'href="{TEL}">{phone}<bdi dir="ltr">+374 10 000000</bdi></a></div></div></section></main>'
        '<footer class="site-footer"><div class="container"><div><a class="brand" href="index.html">Lumen &amp; Clay</a>'
        '<p>Candles, ceramics and little things.</p></div><nav aria-label="Footer"><h3>Pages</h3><ul><li>'
        '<a href="index.html">Home</a></li></ul></nav><div><h3>Contact</h3><ul class="contact-list"><li>'
        f'{chat}<a href="{TG}">@example on Telegram</a></li></ul></div><p class="footer-bottom">© 2026 Lumen &amp; Clay</p>'
        "</div></footer></body></html>")


def kinds_site(pictures: dict[str, SiteFile] | None = None) -> list[SiteFile]:
    given = pictures or {}
    photos = [(given.get(p) or picture(p, n)).model_copy(update={"path": p}) for n, p in enumerate(KINDS_PHOTOS)]
    fonts = ':root { --font-heading: "Manrope", system-ui, sans-serif; --font-body: "Inter", system-ui, sans-serif; }'
    files = [SiteFile(path="index.html", content=kinds_page()),
             SiteFile(path="styles.css", content=styles.palette_css("warm") + "\n" + fonts), base_css("shop"), *photos]
    return autofix.autofix(files, site_name="Lumen & Clay", logos=set(), uploaded={p.path for p in photos},
                           language="en", given=KINDS_SAID, said=KINDS_SAID)[0]
