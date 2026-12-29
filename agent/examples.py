"""Sample details on a new site, so it looks complete before the owner has sent the real ones.

A new site whose owner gave no hours, no address or no prices may show a sample of each. Code adds them, after every check
and never a model: "Example: Your street 1, your city". The rules:
- The word "Example" is part of the same plain text, in the site's language, so one edit in AgenTack's Edit tool replaces
  both. A price list gets one line above it instead ("Example prices"), and prices only beside items the person named;
  a list whose items they did not name is an "Example menu", with no prices.
- Never a phone number, email, WhatsApp or map link, review, award, certificate or number of customers.
- Nothing in the Google data (agent/jsonld.py skips a marked line), the page description or the share tags.
- None when the person said not to invent, or not to show that detail.
- What is an example is recognised by its text alone: when the owner types the real one over it, it is one no more.
On a change, a real detail takes the place of the sample (`settle`), and the answer names what is still an example (`line`)."""

import html as html_lib
import re

from agent import details, facts, quality, structure
from agent.checks import extension
from agent.schemas import MadeUp, SiteFile

KINDS = ("hours", "address", "prices", "menu")

# language -> mark, hours, address, "Opening hours", "Address", section title, "Example prices", "Example menu", currency (prefix or suffix)
_T = {
    "en": ("Example: ", "Monday to Friday, 9:00 to 17:00", "Your street 1, your city", "Opening hours", "Address", "Visit us", "Example prices", "Example menu", "${}"),
    "hy": ("Օրինակ՝ ", "երկուշաբթիից ուրբաթ, 9:00-17:00", "Ձեր փողոցը 1, ձեր քաղաքը", "Աշխատանքային ժամեր", "Հասցե", "Այցելեք մեզ", "Գների օրինակներ", "Մենյուի օրինակ", "{}00 դրամ"),
    "ru": ("Пример: ", "понедельник – пятница, 9:00–17:00", "Ваша улица, 1, ваш город", "Часы работы", "Адрес", "Как нас найти", "Примеры цен", "Пример меню", "{}0 ₽"),
    "uk": ("Приклад: ", "понеділок – п’ятниця, 9:00–17:00", "Ваша вулиця, 1, ваше місто", "Години роботи", "Адреса", "Як нас знайти", "Приклади цін", "Приклад меню", "{}0 ₴"),
    "fa": ("نمونه: ", "دوشنبه تا جمعه، 9:00 تا 17:00", "خیابان شما، پلاک ۱، شهر شما", "ساعات کاری", "نشانی", "به ما سر بزنید", "قیمت‌های نمونه", "منوی نمونه", "{}0,000 تومان"),
    "ar": ("مثال: ", "من الاثنين إلى الجمعة، 9:00 إلى 17:00", "شارعك 1، مدينتك", "ساعات العمل", "العنوان", "زورونا", "أسعار للمثال", "قائمة للمثال", "${}"),
    "es": ("Ejemplo: ", "de lunes a viernes, de 9:00 a 17:00", "Tu calle 1, tu ciudad", "Horario", "Dirección", "Visítanos", "Precios de ejemplo", "Carta de ejemplo", "{} €"),
    "fr": ("Exemple : ", "du lundi au vendredi, de 9:00 à 17:00", "1, votre rue, votre ville", "Horaires", "Adresse", "Nous trouver", "Prix donnés en exemple", "Carte donnée en exemple", "{} €"),
    "de": ("Beispiel: ", "Montag bis Freitag, 9:00 bis 17:00 Uhr", "Ihre Straße 1, Ihre Stadt", "Öffnungszeiten", "Adresse", "Besuchen Sie uns", "Beispielpreise", "Beispielkarte", "{} €"),
    "pt": ("Exemplo: ", "de segunda a sexta, das 9:00 às 17:00", "A sua rua 1, a sua cidade", "Horário", "Morada", "Visite-nos", "Preços de exemplo", "Menu de exemplo", "{} €"),
    "it": ("Esempio: ", "da lunedì a venerdì, dalle 9:00 alle 17:00", "La tua via 1, la tua città", "Orari", "Indirizzo", "Vieni a trovarci", "Prezzi di esempio", "Menù di esempio", "{} €"),
    "tr": ("Örnek: ", "Pazartesi - Cuma, 9:00 - 17:00", "Sokağınız 1, şehriniz", "Çalışma saatleri", "Adres", "Bize uğrayın", "Örnek fiyatlar", "Örnek menü", "{}0 ₺"),
}
LANGUAGES = tuple(_T)

# What the person is told: opening, names (hours, address, prices, menu), closing, the note on the price line, button, message.
_TOLD = {
    "en": ("These are examples, marked on the site:", ("opening hours", "address", "prices", "menu items"), "Send me the real ones.",
           "If you change them yourself in the Edit tool, also delete the line “{}”.", "Send the real details", "Here are the real details: "),
    "hy": ("Կայքում որպես օրինակ նշված են՝", ("աշխատանքային ժամերը", "հասցեն", "գները", "մենյուի ուտեստները"), "Ուղարկեք ինձ իրականները։",
           "Եթե դրանք ինքներդ փոխեք Edit գործիքով, ջնջեք նաև «{}» տողը։", "Ուղարկել իրական տվյալները", "Ահա իրական տվյալները՝ "),
    "ru": ("Это примеры, на сайте они помечены:", ("часы работы", "адрес", "цены", "позиции меню"), "Пришлите мне настоящие данные.",
           "Если меняете их сами в инструменте Edit, удалите и строку «{}».", "Отправить настоящие данные", "Вот настоящие данные: "),
    "uk": ("Це приклади, на сайті їх позначено:", ("години роботи", "адреса", "ціни", "позиції меню"), "Надішліть мені справжні дані.",
           "Якщо змінюєте їх самі в інструменті Edit, видаліть і рядок «{}».", "Надіслати справжні дані", "Ось справжні дані: "),
    "fa": ("این‌ها نمونه‌اند و در سایت هم مشخص شده‌اند:", ("ساعات کاری", "نشانی", "قیمت‌ها", "موارد منو"), "اطلاعات واقعی را برایم بفرستید.",
           "اگر خودتان با ابزار Edit عوضشان می‌کنید، خط «{}» را هم پاک کنید.", "فرستادن اطلاعات واقعی", "این هم اطلاعات واقعی: "),
    "ar": ("هذه أمثلة، وهي معلَّمة على الموقع:", ("ساعات العمل", "العنوان", "الأسعار", "أصناف القائمة"), "أرسل لي التفاصيل الحقيقية.",
           "إذا غيّرتها بنفسك بأداة Edit فاحذف أيضًا سطر «{}».", "إرسال التفاصيل الحقيقية", "هذه هي التفاصيل الحقيقية: "),
    "es": ("Esto son ejemplos, marcados en el sitio:", ("horario", "dirección", "precios", "platos de la carta"), "Envíame los datos reales.",
           "Si los cambias tú en la herramienta Edit, borra también la línea «{}».", "Enviar los datos reales", "Estos son los datos reales: "),
    "fr": ("Ce sont des exemples, signalés sur le site :", ("horaires", "adresse", "prix", "plats de la carte"), "Envoyez-moi les vrais.",
           "Si vous les changez vous-même dans l’outil Edit, supprimez aussi la ligne « {} ».", "Envoyer les vraies infos", "Voici les vraies informations : "),
    "de": ("Das sind Beispiele, auf der Seite so markiert:", ("Öffnungszeiten", "Adresse", "Preise", "Einträge der Karte"), "Schicken Sie mir die echten Angaben.",
           "Wenn Sie sie selbst im Edit-Werkzeug ändern, löschen Sie auch die Zeile „{}“.", "Echte Angaben senden", "Hier sind die echten Angaben: "),
    "pt": ("Isto são exemplos, assinalados no site:", ("horário", "morada", "preços", "pratos do menu"), "Envie-me os dados reais.",
           "Se os mudar na ferramenta Edit, apague também a linha “{}”.", "Enviar os dados reais", "Estes são os dados reais: "),
    "it": ("Questi sono esempi, segnalati sul sito:", ("orari", "indirizzo", "prezzi", "voci del menù"), "Mandami quelli veri.",
           "Se li cambi tu nello strumento Edit, elimina anche la riga “{}”.", "Invia i dati veri", "Ecco i dati veri: "),
    "tr": ("Bunlar örnek, sitede de belirtildi:", ("çalışma saatleri", "adres", "fiyatlar", "menüdeki ürünler"), "Gerçek bilgileri bana gönderin.",
           "Bunları Edit aracında kendiniz değiştirirseniz “{}” satırını da silin.", "Gerçek bilgileri gönder", "Gerçek bilgiler: "),
}

# "Don't invent anything": in every language, a no and an invention close together. A sentence about one kind of thing that
# is never invented anyway ("no invented awards") says nothing about hours or prices.
_INVENT = re.compile(
    r"\b(?:do not|don'?t|dont|never|no|without|not)\b[^.!?\n]{0,25}\b(?:invent\w*|mak\w+ (?:\w+ ){0,2}up|made[- ]up|fabricat\w*|fake|placeholders?|sample|example)\b|"
    r"\bonly (?:use )?(?:the )?(?:real|true|what i|facts i|details i|information i)\b|"
    r"\b(?:не|без|нічого не|ничего не)\s(?:\w+\s){0,3}?(?:выдум|придум|вигад|сочин)\w*|\bбез (?:выдум|вигад|пример|приклад)\w*|"
    r"(?:մի|ոչինչ|առանց)\s(?:\S+\s){0,2}?(?:հորին|հնար|մոգոն)\S*|առանց օրինակ\S*|"
    r"(?:از خودت|از خودتان)[^.\n]{0,25}(?:ننویس|نساز|در ?نیار|نگذار)|(?:چیزی|هیچ)[^.\n]{0,20}(?:اختراع|جعل|سرهم)[^.\n]{0,8}ن|بدون (?:اطلاعات )?(?:ساختگی|نمونه)|"
    r"(?:لا|دون|بدون|بلا)\s(?:\S+\s){0,2}?(?:تخترع|تختلق|تؤلف|اختراع|اختلاق|أمثلة)\S*|"
    r"\b(?:no|sin|nada)\b[^.!?\n]{0,12}\binvent\w*|\bsin ejemplos\b|\bn['’ e]\s?invent\w* (?:rien|pas)|\bsans (?:rien )?inventer|\bsans exemples?\b|"
    r"\b(?:nichts|keine?n?|nicht)\b[^.!?\n]{0,20}\b(?:erfinde\w*|erfunden\w*|ausdenk\w*|beispiele?)\b|"
    r"\b(?:não|nao|sem)\b[^.!?\n]{0,12}\binvent\w*|\b(?:non|senza)\b[^.!?\n]{0,12}\binvent\w*|\buydur\w*", re.I)
_ONLY_THOSE = re.compile(r"review|award|testimonial|certificat|rating|quote|отзыв|наград|відгук|нагород|կարծիք|մրցանակ|نظر|جایزه|جوایز|تقييم|جوائز|آراء|"
                         r"reseña|premio|avis|récompens|prix d|bewertung|auszeichnung|avalia|prémio|recension|yorum|ödül", re.I)
_ALL = re.compile(r"\b(?:anything|nothing|details?|facts?|information|prices?|hours?|address)\b|ничего|нічого|данн|дані|ոչինչ|տվյալ|چیزی|اطلاعات|شيئ|معلومات|\bnada\b|\brien\b|\bnichts\b|\bniente\b|hiçbir|bilgi", re.I)
# "No prices on the site": that one detail is not wanted at all.
_NO = r"(?:\b(?:no|without|don'?t (?:show|add|list|write|mention|put)|leave out|hide|без|не (?:показыв|пиш|указыв)\w*|sin|sans|ohne|keine|sem|senza)\b|առանց|بدون|دون)"
_UNWANTED = {
    "prices": re.compile(_NO + r"[^.!?\n,;]{0,14}(?:prices?|pricing|цен|цін|գների|գին|قیمت|أسعار|precios?|prix|tarifs?|preise|preços?|prezzi)|fiyat\w*[^.\n]{0,12}(?:yok|olmasın|yazma)", re.I),
    "hours": re.compile(_NO + r"[^.!?\n,;]{0,14}(?:opening )?(?:hours|час\w* работ|годин|ժամ|ساعات|horario|horaires|öffnungszeiten|horário|orari)", re.I),
    "address": re.compile(_NO + r"[^.!?\n,;]{0,14}(?:address|адрес|հասցե|نشانی|آدرس|عنوان|direcci|adresse|morada|endereço|indirizzo)", re.I),
}
# Days and times said in passing ("evenings and Saturdays") are the owner's hours: no sample beside them.
_TIMES = re.compile(r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)days?\b|\b(?:evenings?|weekends?|weekdays?|24/7|24 hours|every day|daily|appointment only|by appointment)\b|"
                    r"понедельн|вторник|сред[уа]м|четверг|пятниц|суббот|воскресен|выходн|ежедневно|круглосуточно|понеділ|вівтор|субот|неділ|щодня|"
                    r"երկուշաբթի|երեքշաբթի|չորեքշաբթի|հինգշաբթի|ուրբաթ|շաբաթ|կիրակի|ամեն օր|شنبه|جمعه|هر روز|شبانه|الجمعة|السبت|الأحد|الاثنين|يومي", re.I)

_STAY = re.compile(r"\b(?:guest ?house|hotel|hostel|bed and breakfast|b&b|holiday (?:home|cottage|flat|let)|campsite|lodge|pension|gästehaus|ferienwohnung|gîte|chambres? d['’]hôtes?|"
                   r"casa rural|albergue|pousada|agriturismo|otel|pansiyon)\b|гостиниц|отел[ьяе]|гостев|хостел|готел|հյուրատ|հյուրանոց|هتل|مهمان ?سرا|اقامتگاه|فندق|نزل", re.I)


def _short(language: str) -> str:
    return (language or "").strip().lower().replace("_", "-").split("-")[0]


_MARKS = re.compile(r"^\s*(?:" + "|".join(re.escape(t[0].strip().rstrip(":՝").strip()) for t in _T.values()) + r")\s*[:՝]", re.I)
_LINES = {" ".join(t[i].split()).casefold(): k for t in _T.values() for i, k in ((6, "prices"), (7, "menu"))}


def marked(text: str) -> bool:
    """A sample hour or address ("Example: …"), or the line above a sample list."""
    text = " ".join(html_lib.unescape(text or "").split())
    return bool(_MARKS.match(text)) or text.casefold() in _LINES


def refused(said: str) -> bool:
    """The person asked for nothing to be invented."""
    for sentence in re.split(r"(?<=[.!?։؟\n])\s+|\n", said or ""):
        for m in _INVENT.finditer(sentence):
            if not _ONLY_THOSE.search(sentence) or _ALL.search(sentence[m.start():]):
                return True
    return False


def wanted(plan, said: str, files: list[SiteFile]) -> list[str]:
    """The kinds of sample this new site may show."""
    if _short(plan.language) not in _T or plan.style == "event" or refused(said):
        return []
    given = {f.kind.strip().lower() for f in plan.owner_facts}
    asked = [k for k in ("hours", "address", "prices") if k in plan.useful_details and (k != "address" or plan.style != "portfolio")]
    asked += [k for k in ("address",) if k in plan.needed_details and k not in asked]
    gone = {k for k, pattern in _UNWANTED.items() if pattern.search(said or "")} | {{"price": "prices"}.get(k, k) for k in given}
    if _TIMES.search(said or ""):
        gone.add("hours")
    if facts._PRICED.search(said or ""):  # "38 euro" as well
        gone.add("prices")
    if _STAY.search(" ".join([said or "", plan.summary])):
        gone |= {"hours", "prices"}  # guests stay the night: "Monday to Friday" and "Dogs welcome $22" would be nonsense
    if getattr(plan, "first_screen", "") == "bold":
        gone.add("address")  # a trade that comes to the customer
    asked = [k for k in asked if k not in gone]
    lacking = details.missing(asked, files, said) if asked else []  # with nothing asked, `missing` falls back on its own list
    out = [k for k in ("hours", "address", "prices") if k in lacking and k in asked]
    return out + (["menu"] if plan.style == "local" and "prices" not in gone else [])


# ---- putting them on the page ------------------------------------------------------------------------------------------

_HOURS = re.compile(r"hour|open", re.I)
_PLACE = re.compile(r"visit|find|hour|location|where|address|contact|open", re.I)
_CURRENCY = ((re.compile(r"£|\bgbp\b|\bpounds?\b|\+44|\b(?:london|uk|england|scotland|wales)\b", re.I), "£{}"),
             (re.compile(r"€|\beur\b|\beuros?\b|\b(?:ireland|dublin)\b", re.I), "€{}"), (re.compile(r"\+374|\b(?:yerevan|armenia)\b|երևան", re.I), "{}00 AMD"))
_STEPS = (12, 15, 18, 22, 25, 30, 35, 40)


def _named(html: str, node, said: str) -> bool:
    """The item is one the person named: most of its own words are theirs."""
    own = {w[:5] for w in re.findall(r"[^\W\d_]{3,}", quality.plain(structure.text_of(html, node)).casefold())}
    theirs = {w[:5] for w in re.findall(r"[^\W\d_]{3,}", quality.plain(said).casefold())}
    return bool(own) and 2 * len(own & theirs) >= len(own)


def _lists(html: str, root) -> list:
    return [n for n in root.walk() if n.tag in ("ul", "ol") and "menu" in n.classes]


def _names(lst) -> list:
    return [n for n in lst.walk() if "menu__name" in n.classes]


def _price_list(html: str, t: tuple, kinds: list[str], said: str) -> tuple[str, list[str]]:
    """The menu with sample prices (only when the person named every item of it), or marked as an example menu itself."""
    lists = [lst for lst in _lists(html, structure.tree(html)) if _names(lst)]
    if not lists or any("menu__price" in n.classes for lst in lists for n in lst.walk()):
        return html, []
    names = [n for lst in lists for n in _names(lst)]
    known = [_named(html, n, said) for n in names]
    edits, found, first = [], [], lists[0]
    if "prices" in kinds and all(known):
        form = next((f for pattern, f in _CURRENCY if pattern.search(said)), t[8]) if t is _T["en"] else t[8]
        for i, n in enumerate(names):
            if "menu__line" in (n.parent.classes if n.parent else ()):
                edits.append((n.end, n.end, f'<span class="menu__dots" aria-hidden="true"></span><span class="menu__price">{form.format(_STEPS[i % len(_STEPS)])}</span>'))
        found, words = ["prices"], t[6]
    elif "menu" in kinds and 2 * sum(known) < len(known):
        found, words = ["menu"], t[7]
    if not found or found == ["prices"] and not edits:
        return html, []
    # Above the first list, or above the row of columns it stands in.
    top = first
    beside = any("menu-show" in p.classes for p in structure._ancestors(first))  # a photo beside the list: the line stays with the list
    while not beside and top.parent is not None and top.parent.tag == "div" and not {"container", "split", "visit"} & set(top.parent.classes):
        top = top.parent
        if len([c for c in top.children if c.find("ul", "ol") is not None or c.tag in ("ul", "ol")]) > 1:
            break
    edits.append((top.start, top.start, f'<p class="example-note">{words}</p>\n'))
    return structure.splice(html, sorted(edits)), found


def sample_menu(html: str, said: str) -> list[tuple[int, int]]:
    """Where the lists stand that `add` will mark "Example menu": dishes mostly nobody named, without a price."""
    lists = [lst for lst in _lists(html, structure.tree(html)) if _names(lst)]
    names = [n for lst in lists for n in _names(lst)]
    if not names or any("menu__price" in n.classes for lst in lists for n in lst.walk()) or 2 * sum(_named(html, n, said) for n in names) >= len(names):
        return []
    return [(lst.start, lst.end) for lst in lists]


def _fact_row(t: tuple, kinds: list[str]) -> str:
    rows = [(t[3], t[1]) for k in kinds if k == "hours"] + [(t[4], t[2]) for k in kinds if k == "address"]
    return '<dl class="fact-row">' + "".join(f"<div><dt>{dt}</dt><dd>{t[0]}{dd}</dd></div>" for dt, dd in rows) + "</dl>"


def _where(html: str, t: tuple, kinds: list[str], section_id: str = "") -> str:
    """The hours and the address, in the section that tells where to come, else in one of their own at the end."""
    root = structure.tree(html)
    sections = [s for s in structure.top_sections(root) if "hero" not in s.classes and s.find("h1") is None]
    place = [s for s in sections if _PLACE.search(s.attrs.get("id") or "")]
    timed = [s for s in place if _HOURS.search(s.attrs.get("id") or "")]
    if len(kinds) == 2 and timed and timed[-1] is not place[-1]:  # a section for the hours and another for the way there
        return _where(_where(html, t, ["address"]), t, ["hours"], timed[-1].attrs["id"])
    if section_id:
        place = [s for s in place if s.attrs.get("id") == section_id]
    if place:
        s = place[-1]
        box = next((c for c in s.children if "container" in c.classes), s)
        # In a row of two columns the facts go under the words, not into the photo's side.
        column = next((c for c in box.children if "split" in c.classes), None)
        if column is not None:
            box = next((c for c in column.children if c.tag == "div" and c.find("img", "picture") is None), box)
        actions = next((c for c in box.children if "actions" in c.classes), None)
        at = actions.start if actions is not None else box.close
        return structure.splice(html, [(at, at, _fact_row(t, kinds) + "\n")])
    main = root.find("main")
    if main is None:
        return html
    section = (f'<section class="section section--tint" id="visit"><div class="container"><div class="section__head"><h2>{t[5]}</h2></div>'
               f'{_fact_row(t, kinds)}</div></section>\n')
    edits = [(main.close, main.close, section)]
    nav = next((n for n in root.walk() if "site-nav" in n.classes), None)
    menu = nav.find("ul") if nav is not None else None
    if menu is not None and 1 <= len(menu.children) <= 4 and all((a := li.find("a")) is not None and (a.attrs.get("href") or "").startswith("#") for li in menu.children):
        edits.append((menu.close, menu.close, f'<li><a href="#visit">{t[5]}</a></li>'))
    return structure.splice(html, sorted(edits))


_DAY_OFF = re.compile(r"^(?:on )?(?:(?:mon|tues|wednes|thurs|fri|satur|sun)days?)\b.{0,12}\bclosed\b|^(?:понедельник|вторник|среда|четверг|пятница|суббота|воскресенье)\b.{0,8}(?:выходн|закрыт)|"
                      r"^(?:երկուշաբթի|երեքշաբթի|չորեքշաբթի|հինգշաբթի|ուրբաթ|շաբաթ|կիրակի)\b.{0,8}փակ|^\S*شنبه.{0,8}تعطیل|^(?:يوم )?ال\S+.{0,8}مغلق", re.I)


def _only_ours(html: str, language: str, said: str = "x") -> str:
    """The page without samples the Builder wrote itself ("Mon – Fri: Example 7:00 – 18:00" in the footer): there is one set, ours.
    A box left with only its heading goes too."""
    word = re.escape(_T.get(_short(language), _T["en"])[0].strip().rstrip(":՝").strip())
    mark = re.compile(rf"(?:^|[\s(–—:-]){word}\s*(?:[:՝)]|(?=\d))", re.I)
    root = structure.tree(html)
    edits, held = [], []
    for n in root.walk():
        if n.tag not in ("p", "dd", "dt", "li", "address", "td", "span") or n.end <= n.inner or any(e[0] <= n.start < e[1] for e in edits):
            continue
        text = " ".join(html_lib.unescape(structure.text_of(html, n)).split())
        box = n.parent if n.tag in ("dt", "dd") and n.parent is not None and n.parent.tag == "div" else n
        off = not _TIMES.search(said) and _DAY_OFF.search(" ".join(html_lib.unescape(structure.text_of(html, box)).split()))  # a day off nobody told us
        if len(text) <= 90 and mark.search(text) or text.casefold() in _LINES or off:
            edits.append((box.start, box.end, ""))
            held.append(box)
    if not edits:
        return html
    for box in held:  # the list, and the column around it, when nothing else is in there
        up = box.parent
        while up is not None and up.tag in ("ul", "ol", "dl", "div") and "container" not in up.classes and _bare(html, up, held):
            edits = [e for e in edits if not up.start <= e[0] < up.end] + [(up.start, up.end, "")]
            up = up.parent
    return structure.splice(html, sorted(set(edits)))


def add(files: list[SiteFile], plan, said: str) -> tuple[list[SiteFile], list[str]]:
    """A new site's files with the samples it may show, and their kinds. All on one page: the price list where it stands, the
    hours and the address on the page that has a place for them, else on the home page."""
    files = [f.model_copy(update={"content": _only_ours(f.content, plan.language, said)}) if f.encoding == "utf8" and extension(f.path) == "html" else f for f in files]
    kinds = wanted(plan, said, files)
    if not kinds:
        return files, []
    t, out, found = _T[_short(plan.language)], {}, []
    pages = [f for f in files if f.encoding == "utf8" and extension(f.path) == "html"]
    for f in pages:
        html, new = _price_list(f.content, t, kinds, said)
        if new and (not found or found == new):
            out[f.path], found = html, new
    places = [k for k in ("hours", "address") if k in kinds]
    if places:
        home = sorted(pages, key=lambda f: (not re.search(r"contact|visit|find|location", f.path), f.path != "index.html"))
        for f in home[:1]:
            html = out.get(f.path, f.content)
            new = _where(html, t, places)
            if new != html:
                out[f.path], found = new, places + found
    return [f.model_copy(update={"content": out[f.path]}) if f.path in out else f for f in files], found


# ---- on a page that has them ---------------------------------------------------------------------------------------------

def _samples(html: str) -> list[tuple[str, object]]:
    """(kind, the element that holds it) for each sample on a page."""
    out = []
    for n in structure.tree(html).walk():
        if n.tag not in ("p", "dd", "li", "address", "td", "span", "div") or n.end <= n.inner or any(c.tag not in ("br", "strong", "em", "b", "i", "bdi", "span") for c in n.walk() if c is not n):
            continue
        text = " ".join(html_lib.unescape(structure.text_of(html, n)).split())
        if any(n.start >= p.start and n.end <= p.end for _, p in out) or not marked(text):
            continue
        kind = _LINES.get(text.casefold())
        if kind is None:
            kind = "hours" if re.search(r"\d{1,2}[:٫]\d{2}", quality.plain(text)) else "address"
        out.append((kind, n))
    return out


def on_site(files: list[SiteFile]) -> list[str]:
    """The kinds of sample the pages still show."""
    found = {k for f in files if f.encoding == "utf8" and extension(f.path) == "html" for k, _ in _samples(f.content)}
    return [k for k in KINDS if k in found]


def _prices(html: str) -> dict[str, str]:
    """item -> price, of every list on the page."""
    out = {}
    for lst in _lists(html, structure.tree(html)):
        for li in lst.children:
            name, price = (next((n for n in li.walk() if c in n.classes), None) for c in ("menu__name", "menu__price"))
            if name is not None:
                out[structure.text_of(html, name).casefold()] = structure.text_of(html, price) if price is not None else ""
    return out


def settle(files: list[SiteFile], before: dict[str, str], request: str) -> list[SiteFile]:
    """After a change: a real detail takes the place of its sample, wherever the Builder wrote it. When real prices came in,
    the line "Example prices" goes, and so does every sample price nobody replaced: unmarked it would pass for a real one."""
    pages = {f.path: f.content for f in files if f.encoding == "utf8" and extension(f.path) == "html"}
    if not any(marked_in(h) for h in (*pages.values(), *before.values())):
        return files
    bare = " ".join(quality.page_text(_without(h)) for h in pages.values())
    real = {k for k in ("hours", "address") if k not in details.missing([k], [], bare + " " + (request or ""))}
    out = []
    for f in files:
        if f.path not in pages:
            out.append(f)
            continue
        html, old = f.content, _prices(before.get(f.path, ""))
        was = {k for k, _ in _samples(before.get(f.path, ""))}
        now = _prices(html)
        priced = "prices" in was and bool(re.search(details._PRESENT["prices"], quality.plain(request or ""), re.I) or any(p and p != old.get(n, p) for n, p in now.items()))
        items = "menu" in was and set(now) != set(old)
        edits = []
        for kind, n in _samples(html):
            if kind in real:
                box = _row(n)
                row = box.parent
                if row is not None and row.tag == "dl" and len(row.children) == 1:
                    box = row
                edits.append((box.start, box.end, ""))
            elif kind == "prices" and priced or kind == "menu" and (items or priced):
                edits.append((n.start, n.end, ""))
        if priced:
            said = quality.plain(request or "").casefold()
            for lst in _lists(html, structure.tree(html)):
                for li in lst.children:
                    name, price = (next((n for n in li.walk() if c in n.classes), None) for c in ("menu__name", "menu__price"))
                    if name is None or price is None:
                        continue
                    key, amount = structure.text_of(html, name).casefold(), structure.text_of(html, price)
                    if amount == old.get(key) and quality.plain(re.sub(r"[^\d٠-٩۰-۹.,٬]", "", amount)) not in said:
                        edits += [(c.start, c.end, "") for c in price.parent.children if c is price or "menu__dots" in c.classes]
        if edits:
            ours = [s for s in structure.top_sections(structure.tree(html)) if _only(html, s)]
            left = {n.start for k, n in _samples(html)} - {n.start for k, n in _samples(html) for a, b, _ in edits if a <= n.start < b}
            for s in ours:  # a heading alone is no section
                if not any(s.start <= at < s.end for at in left):
                    edits = [e for e in edits if not s.start <= e[0] < s.end] + [(s.start, s.end, "")]
            html = structure.splice(html, sorted(edits))
        out.append(f if html == f.content else f.model_copy(update={"content": html}))
    return out


# The words around a detail that ask for nothing else, in the languages of the examples. A word that isn't here ("blue",
# "remove") leaves the change to the Builder: a wish is never passed over.
_AROUND = set("""a an the our my your we is are at it its here these this now on to from in of for and with real actual correct true right new opening open hours hour
time times address location street details detail info information example examples sample samples please replace update change put use set add instead them both thanks thank you
hi hello find us visit until till day days week shop salon
наш наша наши наше мой моя мои часы время работы работаем открыто открыты мы адрес вот это настоящий настоящие настоящее реальные реальный данные пример примеры примера вместо
замените поставьте укажите обновите пожалуйста спасибо и по с до на в от находимся здравствуйте
наші мій години роботи працюємо адреса ось справжні справжня дані приклад приклади замість замініть вкажіть оновіть будь ласка дякую з та й
մեր իմ հասցեն հասցե հասցեն է են ժամերը ժամեր աշխատանքային բաց ենք իրական տվյալները տվյալներ օրինակ օրինակները օրինակի փոխարեն փոխարինեք փոխարինել խնդրում եմ շնորհակալություն և ու ահա այս մինչև
ساعات العمل عنواننا العنوان عنوان نحن مفتوح مفتوحون من إلى الى في هذه هذا هي هو الحقيقية الحقيقي التفاصيل بدل المثال الأمثلة استبدل استبدلوا يرجى فضلك شكرا و لدينا مواعيد مواعيدنا
ساعت کاری ساعات نشانی آدرس ما من است هستیم باز از تا در این واقعی مشخصات جزئیات نمونه نمونه‌ها جای به لطفا لطفاً ممنون مرسی و
unsere unser meine mein adresse öffnungszeiten ist sind von bis die der das echte echten richtigen beispiel beispiele bitte ersetzen danke und hier geöffnet
notre nos mon adresse horaires est sont de du à les le la vrai vrais vraies exemple exemples remplacez merci voici et ouvert ouverts
nuestra nuestro nuestros mi dirección horario horarios es son del al los las el reales verdaderos ejemplo ejemplos reemplaza cambia por favor gracias aquí y abierto abrimos""".split())


def only_details(files: list[SiteFile], before: dict[str, str], request: str) -> list[SiteFile] | None:
    """The live site with nothing but its examples replaced, when that is all the message is about; else None. The Builder
    writes whole pages: asked for the hours and the address, it also swapped a footer's price list for them."""
    new = {f.path: f.content for f in files if f.encoding == "utf8" and extension(f.path) == "html"}
    pages, values = {}, []
    for path, html in before.items():
        if extension(path) != "html" or not marked_in(html):
            continue
        now = {structure.text_of(new[path], d.children[0]).casefold(): d.children[1] for d in structure.tree(new[path]).walk()
               if len(d.children) == 2 and [c.tag for c in d.children] == ["dt", "dd"]} if path in new else {}
        edits = []
        for kind, n in _samples(html):
            row = _row(n)
            dd = now.get(structure.text_of(html, row.children[0]).casefold()) if row is not n and row.children else None
            text = " ".join(html_lib.unescape(structure.text_of(new[path], dd)).split()) if dd is not None else ""
            if kind in ("hours", "address") and text and not marked(text):
                edits.append((n.inner, n.close, html_lib.escape(text, quote=False)))
                values.append(text)
        if edits:
            pages[path] = structure.splice(html, sorted(edits))

    def words(text: str) -> list[str]:
        return re.findall(r"[^\W_]+(?:\u200c[^\W_]+)*", _short_marks(text).casefold())

    theirs = {w for v in values for w in words(v)}
    if not values or any(w not in theirs and w not in _AROUND for w in words(request)):
        return None
    out = []
    for f in files:
        if f.path not in before or f.encoding != "utf8":
            if f.encoding != "utf8":
                out.append(f)  # pictures ride along; a page or file nobody asked for does not
            continue
        content = pages.get(f.path, f.content if f.path == "base.css" else before[f.path])
        if f.path in pages and (data := _GOOGLE.search(new[f.path])):  # which now knows the hours and the address
            content = _GOOGLE.sub("", content).replace("</head>", data[0] + "</head>", 1)
        out.append(f.model_copy(update={"content": content}))
    return out


def now_told(files: list[SiteFile], before: dict[str, str]) -> str:
    """What only_details changed, in the site's own words: "Opening hours: ... Address: ...". The Builder's summary may tell
    of changes that were undone."""
    said = []
    for f in files:
        if extension(f.path) != "html" or not marked_in(html := before.get(f.path, "")):
            continue
        labels = {" ".join(html_lib.unescape(structure.text_of(html, _row(n).children[0])).split()) for k, n in _samples(html) if _row(n) is not n}
        for d in structure.tree(f.content).walk():
            if [c.tag for c in d.children] == ["dt", "dd"]:
                label, value = (" ".join(html_lib.unescape(structure.text_of(f.content, c)).split()) for c in d.children)
                if label in labels and not marked(value) and (line := f"{label}: {value.rstrip('.։')}") not in said:
                    said.append(line)
    return " ".join(f"{x}{'։' if re.search('[Ա-և]', x) else '.'}" for x in said)


_GOOGLE = re.compile(r"""<script\b[^>]*\bid=["']agentack-ld["'][^>]*>.*?</script>""", re.I | re.S)


def _short_marks(text: str) -> str:
    return re.sub(r"[\u064b-\u0652\u0670՛՜՞]", "", text or "")


def marked_in(html: str) -> bool:
    return bool(_samples(html))


def _without(html: str) -> str:
    """The page without its samples: what it really tells."""
    boxes = [_row(n) for _, n in _samples(html)]
    return structure.splice(html, sorted((b.start, b.end, "") for b in boxes))


def _only(html: str, section) -> bool:
    """A section that tells nothing but samples: the one we added ("Visit us"), which may go once the real details stand elsewhere."""
    rows = [_row(n) for _, n in _samples(html) if section.start <= n.start and n.end <= section.end]
    return bool(rows) and _bare(html, section, rows)


def _bare(html: str, section, rows=()) -> bool:
    """Nothing to read in it but its heading and `rows`, no picture and no button."""
    if section.find("img", "a", "form", "iframe") is not None:
        return False
    boxes = [*rows, *(n for n in section.walk() if n.tag in ("h1", "h2", "h3") and not any(r.start <= n.start < r.end for r in rows))]
    return not re.search(r"\w", re.sub(r"<[^>]*>", " ", structure.splice(html[:section.end], sorted((b.start, b.end, "") for b in boxes))[section.inner:]))


def sample_sections(html: str) -> set[int]:
    """Where the sections start that hold only samples: losing one is no loss (agent/keep.py)."""
    return {s.start for s in structure.top_sections(structure.tree(html)) if _only(html, s)} if marked_in(html) else set()


def _row(n):
    """A sample with its label: the <div> around <dt> and <dd>."""
    return n.parent if n.tag == "dd" and n.parent is not None and n.parent.tag == "div" else n


def real_words(files: list[SiteFile]) -> list[SiteFile]:
    return [f.model_copy(update={"content": _without(f.content)}) if f.encoding == "utf8" and extension(f.path) == "html" and marked_in(f.content) else f
            for f in files]


# ---- what the person is told ---------------------------------------------------------------------------------------------

def line(kinds: list[str], talk: str, language: str) -> tuple[str, list[dict]]:
    """The sentence that lists every example and asks for the real ones, and one ready message to complete and send."""
    if not kinds:
        return "", []
    opening, names, closing, note, label, message = _TOLD.get(_short(talk), _TOLD["en"])
    stop = "։" if _short(talk) == "hy" else "."
    text = f"{opening} {(', ' if _short(talk) not in ('fa', 'ar') else '، ').join(names[KINDS.index(k)] for k in kinds)}{stop} {closing}"
    site = _T.get(_short(language), _T["en"])
    above = [site[6] if k == "prices" else site[7] for k in kinds if k in ("prices", "menu")]
    return " ".join([text, *(note.format(w) for w in above)]), [{"label": label, "message": message}]


def told(kinds: list[str], talk: str, language: str) -> list[MadeUp]:
    """The same for the made-up list: what each sample is, as it stands on the site."""
    names, t = _TOLD.get(_short(talk), _TOLD["en"])[1], _T.get(_short(language), _T["en"])
    value = {"hours": t[0] + t[1], "address": t[0] + t[2], "prices": t[6], "menu": t[7]}
    return [MadeUp(what=names[KINDS.index(k)], value=value[k]) for k in kinds]
