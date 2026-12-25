"""One page per design style, written the way its agent/design/styles/<style>.md says, in Persian or English,
with or without photos. Made-up test content; used by the drawn-page tests and the screenshot script."""

from agent.autofix import autofix
from agent.pipeline import base_css
from agent.schemas import SiteFile

PHONE = "+374 98765432"
WA = "https://wa.me/37498765432"

PALETTES = {
    "clinic": "--bg:#f7fafb;--surface:#ffffff;--tint:#e8f2f4;--ink:#15313a;--muted:#48636b;--accent:#0b6b78;--dark:#10333c;",
    "shop": "--bg:#f6f6f4;--surface:#ffffff;--tint:#eceef8;--ink:#17181f;--muted:#565866;--accent:#3040b0;--dark:#171a33;",
    "local": "--bg:#fbf6ec;--surface:#fffdf8;--tint:#f2e6d2;--ink:#33201a;--muted:#6d544a;--accent:#9c3b1e;--dark:#2f1c16;",
    "portfolio": "--bg:#f4f3ef;--surface:#ffffff;--tint:#eae8e1;--ink:#121212;--muted:#55534e;--accent:#b3261e;--dark:#121212;",
    "event": "--bg:#f7f1e6;--surface:#fffaf0;--tint:#ecdfc8;--ink:#1d2a22;--muted:#5d665c;--accent:#a8231f;--dark:#12331f;--on-dark:#fbf3e2;",
}

TEXT = {
    "en": {
        "clinic": {"name": "Arman Dental", "eyebrow": "Dental clinic · Yerevan", "h1": "A healthy smile, a calm visit",
                       "lead": "Careful dentistry for the whole family, explained in plain words.", "cta": "Book on WhatsApp", "more": "Our services",
                       "head": "Services", "items": [("Check-ups", "A look at teeth and gums, and what to do next."),
                                               ("Fillings", "Repair for a tooth with decay."), ("Cleaning", "Removing plaque and tartar.")],
                       "head2": "How a visit works", "head3": "Visit us", "text": "Send a message and we will find a time.", "pages": "Pages", "home": "Home", "contact": "Contact"},
        "shop": {"name": "Nila Ceramics", "h1": "Handmade cups and bowls", "lead": "Order by message.", "cta": "Order", "head": "Products",
                     "items": [("Blue cup", "A cup for tea.", "$12"), ("Deep bowl", "For soup.", "$18"), ("Small plate", "For sweets.", ""),
                            ("Teapot", "For two.", "$40"), ("Jug", "For water.", "")],
                     "head3": "How to order", "text": "Send a message with the name of the item.", "pages": "Pages", "home": "Home", "contact": "Contact", "more": "Products"},
        "local": {"name": "Sari Bakery", "eyebrow": "Bakery · Yerevan", "h1": "Warm bread from our oven", "lead": "Stop by, or order ahead.",
                      "cta": "Order ahead", "more": "See the menu", "head": "Menu", "items": [("Sourdough loaf", "Slow risen.", "1800 AMD"),
                                                                            ("Butter croissant", "Flaky and golden.", "900 AMD"), ("Seasonal cake", "Ask what is baking.", "")],
                      "head3": "Visit", "text": "Send a message before you come.", "pages": "Pages", "home": "Home", "contact": "Contact"},
        "portfolio": {"name": "Kian Studio", "h1": "Identity and web design", "lead": "An independent studio for small teams.",
                          "cta": "Write to us", "more": "Selected work", "head": "Services", "items": [("Identity", "Names, marks and type."),
                                                                                  ("Websites", "Small, fast, clear sites."), ("Print", "Menus, cards and posters.")],
                          "head3": "About", "text": "We work closely with a few clients at a time.", "pages": "Pages", "home": "Home", "contact": "Contact"},
        "event": {"name": "Winter Supper", "h1": "Winter supper by the fire", "lead": "Dinner for friends and neighbours.", "cta": "Reply", "more": "The evening",
                      "facts": [("When", "Friday 18 December, 19:00"), ("Where", "The old mill")], "head": "The evening",
                      "items": [("Mulled wine", "Poured at the door."), ("Dinner", "One long table."), ("Carols", "By the piano, for anyone who sings.")],
                      "bring": ["Warm shoes", "A song", "A small gift", "An empty stomach"],
                      "head3": "Reply", "text": "Tell us how many are coming.", "pages": "Pages", "home": "Home", "contact": "Contact"},
    },
    "fa": {
        "clinic": {"name": "کلینیک آرمان", "eyebrow": "دندان‌پزشکی · ایروان", "h1": "لبخندی سالم، ملاقاتی آرام",
                       "lead": "دندان‌پزشکی با دقت برای همه‌ی خانواده، با توضیح ساده.", "cta": "رزرو در واتساپ", "more": "خدمات ما",
                       "head": "خدمات", "items": [("معاینه", "بررسی دندان و لثه و قدم بعدی."), ("پر کردن", "ترمیم دندان پوسیده."),
                                            ("جرم‌گیری", "برداشتن جرم و پلاک.")],
                       "head2": "مراحل مراجعه", "head3": "به ما سر بزنید", "text": "پیام بفرستید تا وقت پیدا کنیم.", "pages": "صفحه‌ها", "home": "خانه", "contact": "تماس"},
        "shop": {"name": "سفال نیلا", "h1": "فنجان و کاسه‌ی دست‌ساز", "lead": "سفارش با پیام.", "cta": "سفارش", "head": "محصولات",
                     "items": [("فنجان آبی", "برای چای.", "۱۲ دلار"), ("کاسه‌ی گود", "برای سوپ و آش.", "۱۸ دلار"), ("بشقاب کوچک", "برای شیرینی.", ""),
                            ("قوری دونفره", "برای دو نفر.", "۴۰ دلار"), ("پارچ", "برای آب.", "")],
                     "head3": "روش سفارش", "text": "نام کالا را پیام بدهید.", "pages": "صفحه‌ها", "home": "خانه", "contact": "تماس", "more": "محصولات"},
        "local": {"name": "نانوایی ساری", "eyebrow": "نانوایی · ایروان", "h1": "نان گرم از تنور ما", "lead": "سر بزنید یا از قبل سفارش دهید.",
                      "cta": "سفارش", "more": "دیدن منو", "head": "منو", "items": [("نان خمیرترش", "ور آمدن آرام.", "۱۸۰۰ درام"),
                                                                    ("کروسان کره‌ای", "ترد و طلایی.", "۹۰۰ درام"), ("کیک فصل", "بپرسید امروز چه داریم.", "")],
                      "head3": "مراجعه", "text": "پیش از آمدن پیام بدهید.", "pages": "صفحه‌ها", "home": "خانه", "contact": "تماس"},
        "portfolio": {"name": "استودیو کیان", "h1": "طراحی هویت و وب", "lead": "استودیویی مستقل برای گروه‌های کوچک.",
                          "cta": "پیام بدهید", "more": "کارها", "head": "خدمات", "items": [("هویت بصری", "نام، نشان و حروف."),
                                                                       ("وب‌سایت", "سایت‌های کوچک، سریع و روشن."), ("چاپ", "منو، کارت و پوستر.")],
                          "head3": "درباره‌ی ما", "text": "هم‌زمان با چند مشتری از نزدیک کار می‌کنیم.", "pages": "صفحه‌ها", "home": "خانه", "contact": "تماس"},
        "event": {"name": "شام زمستانی", "h1": "شام زمستانی کنار آتش", "lead": "شام برای دوستان و همسایه‌ها.", "cta": "پاسخ", "more": "برنامه",
                      "facts": [("زمان", "جمعه ۱۸ دسامبر، ساعت ۱۹"), ("مکان", "آسیاب قدیمی")], "head": "برنامه",
                      "items": [("نوشیدنی گرم", "جلوی در."), ("شام", "سر یک میز بلند."), ("آواز", "کنار پیانو، برای هر که می‌خواند.")],
                      "bring": ["کفش گرم", "یک آواز", "هدیه‌ای کوچک", "اشتها"],
                      "head3": "پاسخ", "text": "بگویید چند نفر می‌آیید.", "pages": "صفحه‌ها", "home": "خانه", "contact": "تماس"},
    },
}


def _hero(style: str, t: dict, photo: str | None) -> str:
    actions = (f'<div class="actions"><a class="button" href="{WA}">{t["cta"]}</a>'
               f'<a class="button button--ghost" href="#list">{t["more"]}</a></div>')
    words = f'<p class="eyebrow">{t.get("eyebrow", "")}</p><h1>{t["h1"]}</h1><p class="lead">{t["lead"]}</p>{actions}'
    img = f'<img src="{photo}" width="1200" height="800" alt="">' if photo else ""
    if style == "clinic":
        side = (f'<div class="hero__media">{img}</div>' if photo else
                f'<aside class="hero__panel"><h2>{t["contact"]}</h2><ul class="contact-list"><li><a href="tel:+37498765432"><bdi dir="ltr">{PHONE}</bdi></a></li></ul></aside>')
        return f'<section class="hero hero--split"><div class="container"><div class="hero__content">{words}</div>{side}</div></section>'
    if style == "shop":
        return (f'<section class="hero hero--intro"><div class="container"><h1>{t["h1"]}</h1><p class="lead">{t["lead"]}</p></div></section>')
    if style == "local":
        if photo:
            return f'<section class="hero hero--photo"><img class="hero__bg" src="{photo}" width="1200" height="800" alt=""><div class="container">{words}</div></section>'
        return f'<section class="hero hero--band"><div class="container">{words}</div></section>'
    words = words.replace(f'<p class="eyebrow">{t.get("eyebrow", "")}</p>', "")
    if style == "event":
        facts = "".join(f"<div><dt>{a}</dt><dd>{b}</dd></div>" for a, b in t["facts"])
        words += f'<dl class="fact-row">{facts}</dl>'
        if photo:
            return f'<section class="hero hero--photo"><img class="hero__bg" src="{photo}" width="1200" height="800" alt=""><div class="container">{words}</div></section>'
        return f'<section class="hero hero--poster" data-motif="snow"><div class="container">{words}</div></section>'
    media = f'<div class="hero__media">{img}</div>' if photo else ""
    return f'<section class="hero hero--type"><div class="container">{words}{media}</div></section>'


def _body(style: str, t: dict, photos: list[str]) -> str:
    items = t["items"]
    if style == "clinic":
        rows = "".join(f"<li><h3>{a}</h3><p>{b}</p></li>" for a, b in items)
        steps = "".join(f"<li><h3>{a}</h3><p>{b}</p></li>" for a, b in items)
        main = (f'<ul class="rows">{rows}</ul></div></section><section class="section section--tint"><div class="container">'
                f'<h2>{t["head2"]}</h2><ol class="steps">{steps}</ol>')
    elif style == "shop":
        cards = []
        for n, (a, b, price) in enumerate(items):
            pic = f'<img class="product__media" src="{photos[n % len(photos)]}" width="600" height="600" alt="{a}">' if photos else ""
            cost = f'<p class="product__price">{price}</p>' if price else ""
            cards.append(f'<li class="product">{pic}<h3>{a}</h3><p>{b}</p>{cost}<a class="button" href="{WA}">'
                         f'<span class="icon" data-icon="chat"></span>{t["cta"]}</a></li>')
        main = f'<ul class="products">{"".join(cards)}</ul>'
    elif style == "event":
        rows = "".join(f"<li><h3>{a}</h3><p>{b}</p></li>" for a, b in items)
        times = "".join(f"<li><time>{19 + n}:00</time><div><h3>{a}</h3><p>{b}</p></div></li>" for n, (a, b) in enumerate(items))
        bring = "".join(f"<li>{x}</li>" for x in t["bring"])
        main = (f'<ul class="rows">{rows}</ul></div></section><section class="section section--dark"><div class="container">'
                f'<div class="section__head"><h2>{t["head"]}</h2></div><ol class="run-order">{times}</ol></div></section>'
                f'<section class="section"><div class="container"><p class="big-words">{t["lead"]}</p><ul class="tick-list">{bring}</ul>')
    elif style == "local":
        lines = []
        for a, b, price in items:
            cost = f'<span class="menu__dots" aria-hidden="true"></span><span class="menu__price">{price}</span>' if price else ""
            lines.append(f'<li><div class="menu__line"><span class="menu__name">{a}</span>{cost}</div><p class="menu__note">{b}</p></li>')
        main = f'<ul class="menu">{"".join(lines)}</ul>'
    else:
        lines = []
        for n, (a, b) in enumerate(items):
            pic = f'<img class="work__media" src="{photos[n % len(photos)]}" width="1200" height="750" alt="{a}">' if photos and n == 0 else ""
            lines.append(f"<li><h3>{a}</h3><p>{b}</p>{pic}</li>")
        main = f'<ol class="work">{"".join(lines)}</ol>'
    side = f'<div><img src="{photos[-1]}" width="1200" height="900" alt=""></div>' if photos else ""
    visit = f'<div><h2>{t["head3"]}</h2><p>{t["text"]}</p><p><a href="tel:+37498765432"><bdi dir="ltr">{PHONE}</bdi></a></p></div>'
    if style == "local" and not photos:
        after = f'<div class="visit">{visit}</div>'
    else:
        after = f'<div class="split">{visit}{side}</div>' if side else visit
    return (f'<section class="section" id="list"><div class="container"><div class="section__head"><h2>{t["head"]}</h2></div>{main}</div></section>'
            f'<section class="section section--tint"><div class="container">{after}</div></section>')


def files(style: str, lang: str, images: list[SiteFile] | None = None) -> list[SiteFile]:
    """The site's files after autofix, as the pipeline would publish them; `images` (up to 3) are its photos."""
    t = TEXT[lang][style]
    photos = [f.path for f in images or []]
    big = f'<p class="footer-big"><a href="{WA}"><bdi dir="ltr">{PHONE}</bdi></a></p>' if style == "portfolio" else ""
    contact = "" if big else (f'<div><h3>{t["contact"]}</h3><ul class="contact-list"><li><span class="icon" data-icon="chat"></span>'
                              f'<a href="{WA}"><bdi dir="ltr">{PHONE}</bdi></a></li></ul></div>')
    footer = (f'<footer class="site-footer"><div class="container">{big}<div><a class="brand" href="index.html">{t["name"]}</a>'
              f'<p>{t["lead"]}</p></div><nav aria-label="{t["pages"]}"><h3>{t["pages"]}</h3><ul><li><a href="index.html">{t["home"]}</a></li></ul></nav>'
              f'{contact}<p class="footer-bottom">© 2026 {t["name"]}</p></div></footer>')
    header = (f'<header class="site-header"><div class="container"><a class="brand" href="index.html">{t["name"]}</a>'
              f'<nav class="site-nav"><ul><li><a href="index.html" aria-current="page">{t["home"]}</a></li><li><a href="#list">{t["head"]}</a></li></ul></nav>'
              f'<a class="button" href="{WA}">{t["cta"]}</a></div></header>')
    html = (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{t["name"]}</title><meta name="description" content="{t["lead"]}"><link rel="stylesheet" href="base.css">'
            f'<link rel="stylesheet" href="styles.css"></head><body>{header}<main>{_hero(style, t, photos[0] if photos else None)}'
            f'{_body(style, t, photos)}</main>{footer}</body></html>')
    fa = '--font-heading:"Vazirmatn";--font-body:"Vazirmatn";'
    en = {"clinic": ("Source Serif 4", "Inter"), "shop": ("Manrope", "Manrope"),
          "local": ("Fraunces", "Karla"), "event": ("Fraunces", "Karla"), "portfolio": ("Space Grotesk", "Inter")}[style]
    fonts = fa if lang == "fa" else f'--font-heading:"{en[0]}", Georgia, serif;--font-body:"{en[1]}", system-ui, sans-serif;'
    built = [SiteFile(path="index.html", content=html), SiteFile(path="styles.css", content=f":root{{{PALETTES[style]}{fonts}}}"),
             base_css(style), *(images or [])]
    return autofix(built, site_name=t["name"], logos=set(), uploaded={f.path for f in images or []}, language=lang)[0]


TILES_WA = "https://wa.me/37410000000"  # the placeholder number (+374 10 000000)
# A shop whose person named no products (agent/design/styles/shop.md): a split hero with the store photo, the kinds of
# things sold as photo tiles (never .products), and a bold band to order.
TILES = {
    "en": {"h1": "Groceries and household goods", "lead": "Everyday shopping, ordered by message.", "head": "What we sell",
           "kinds": [("Pantry", "Rice, pasta, jars and tins."), ("Cleaning", "For the kitchen and the floor."),
                     ("Toiletries", "Soap, shampoo and the like."), ("Drinks", "Water, juice and tea."), ("Snacks", "")],
           "band": "Order on WhatsApp", "band_text": "Write what you need and we will put it together.", "cta": "Order on WhatsApp"},
    "fa": {"h1": "خواربار و لوازم خانه", "lead": "خرید روزانه، با یک پیام.", "head": "چه می‌فروشیم",
           "kinds": [("خواربار", "برنج، ماکارونی، کنسرو و شیشه."), ("شوینده", "برای آشپزخانه و کف خانه."),
                     ("بهداشتی", "صابون، شامپو و مانند آن."), ("نوشیدنی", "آب، آبمیوه و چای."), ("تنقلات", "")],
           "band": "سفارش در واتساپ", "band_text": "بنویسید چه می‌خواهید تا آماده کنیم.", "cta": "سفارش در واتساپ"},
}


def shop_without_products(lang: str, images: list[SiteFile], kinds: int = 4) -> list[SiteFile]:
    """The product-less shop page with `kinds` category tiles; images[0] is the store photo, the rest the tiles."""
    t, s = TILES[lang], TEXT[lang]["shop"]
    photos = [f.path for f in images]
    tiles = "".join(
        f'<li class="tile"><img class="tile__media" src="{photos[1 + n]}" width="600" height="400" alt="">'
        f'<h3>{a}</h3>{f"<p>{b}</p>" if b else ""}</li>' for n, (a, b) in enumerate(t["kinds"][:kinds]))
    body = (f'<section class="hero hero--split"><div class="container"><div class="hero__content"><h1>{t["h1"]}</h1>'
            f'<p class="lead">{t["lead"]}</p><div class="actions"><a class="button" href="{TILES_WA}">{t["cta"]}</a></div></div>'
            f'<div class="hero__media"><img src="{photos[0]}" width="1200" height="800" alt=""></div></div></section>'
            f'<section class="section" id="list"><div class="container"><div class="section__head"><h2>{t["head"]}</h2></div>'
            f'<ul class="tiles">{tiles}</ul></div></section>'
            f'<section class="order-band"><div class="container"><h2>{t["band"]}</h2><p>{t["band_text"]}</p>'
            f'<div class="actions"><a class="button" href="{TILES_WA}">{t["cta"]}</a></div></div></section>')
    footer = (f'<footer class="site-footer"><div class="container"><div><a class="brand" href="index.html">{s["name"]}</a></div>'
              f'<p class="footer-bottom">© 2026 {s["name"]}</p></div></footer>')
    header = (f'<header class="site-header"><div class="container"><a class="brand" href="index.html">{s["name"]}</a>'
              f'<nav class="site-nav"><ul><li><a href="index.html" aria-current="page">{s["home"]}</a></li>'
              f'<li><a href="#list">{t["head"]}</a></li></ul></nav></div></header>')
    html = (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{s["name"]}</title><meta name="description" content="{t["lead"]}"><link rel="stylesheet" href="base.css">'
            f'<link rel="stylesheet" href="styles.css"></head><body>{header}<main>{body}</main>{footer}</body></html>')
    fonts = '--font-heading:"Vazirmatn";--font-body:"Vazirmatn";' if lang == "fa" else \
        '--font-heading:"Manrope", system-ui, sans-serif;--font-body:"Manrope", system-ui, sans-serif;'
    built = [SiteFile(path="index.html", content=html), SiteFile(path="styles.css", content=f":root{{{PALETTES['shop']}{fonts}}}"),
             base_css("shop"), *images]
    return autofix(built, site_name=s["name"], logos=set(), uploaded={f.path for f in images}, language=lang)[0]
