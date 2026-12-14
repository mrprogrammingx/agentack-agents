"""The small mobile action bar, written in code from the contact links a page already has (agent/autofix.py).

On a phone only (base.css: width up to 640 px and height from 560 px) a bar is fixed to the bottom of the screen with
at most three actions, in this order: write (WhatsApp; else Telegram; else email), call (the first tel: link), map (the
first link to a map service). Each is a link the page already contains, with an icon from our set and a label in the
page's language. The page gets no bar when it has none of them, or a bar of its own (class "action-bar" not ours).
A link to another site (WhatsApp, Telegram, a map) opens in a new tab (target="_blank" rel="noopener"), so the page
stays open behind the app; tel: and mailto: open as they are. Sizes (base.css): 44 to 52 px high and at most 6.5% of the screen, under the drawn check's limits (agent/render.py:
BAR_MAX_PX, BAR_SHARE, and the header and the bar together under HEADER_SHARE); the page gets matching bottom padding
(body:has(> .action-bar)) so the footer and the last lines stay clear. The bar is written again on each run.
"""

import html as htmllib
import re
from html.parser import HTMLParser

from agent.design.icons import svg as icon_svg
from agent.quality import _DEAD_MESSAGING

MARK = 'data-auto="bar"'
_OURS = re.compile(r"""\s*<nav\b[^>]*\bdata-auto\s*=\s*["']?bar["']?[^>]*>.*?</nav>""", re.I | re.S)
_OWN = re.compile(r"""\bclass\s*=\s*["'][^"']*\baction-bar\b""", re.I)
_WHATSAPP = re.compile(r"^https?://(?:wa\.me/|api\.whatsapp\.com/|web\.whatsapp\.com/|(?:www\.)?whatsapp\.com/send)", re.I)
_TELEGRAM = re.compile(r"^https?://(?:t|telegram)\.me/[^/?#\s]+", re.I)
_MAP = re.compile(
    r"^https?://(?:(?:www\.|maps\.)?google\.[a-z.]+/maps|maps\.google\.[a-z.]+|maps\.app\.goo\.gl/|goo\.gl/maps|"
    r"maps\.apple\.com|(?:www\.)?openstreetmap\.org/|(?:www\.)?waze\.com/|(?:www\.)?bing\.com/maps|yandex\.[a-z]+/maps|"
    r"2gis\.[a-z]+/|(?:www\.)?mapy\.cz/)",
    re.I,
)
# kind -> (icon, label key). WhatsApp and Telegram are names: Latin unless LABELS says how a script writes them.
_KINDS = {"whatsapp": ("chat", "WhatsApp"), "telegram": ("chat", "Telegram"), "email": ("mail", "email"),
          "call": ("phone", "call"), "map": ("map-pin", "map")}
LABELS: dict[str, dict[str, str]] = {
    "en": {"call": "Call", "map": "Map", "email": "Email", "bar": "Quick contact"},
    "fa": {"call": "تماس", "map": "نقشه", "email": "ایمیل", "bar": "ارتباط سریع", "WhatsApp": "واتساپ", "Telegram": "تلگرام"},
    "ar": {"call": "اتصال", "map": "الخريطة", "email": "بريد", "bar": "تواصل سريع", "WhatsApp": "واتساب", "Telegram": "تيليجرام"},
    "ru": {"call": "Позвонить", "map": "Карта", "email": "Почта", "bar": "Быстрая связь"},
    "uk": {"call": "Подзвонити", "map": "Мапа", "email": "Пошта", "bar": "Швидкий зв’язок"},
    "hy": {"call": "Զանգել", "map": "Քարտեզ", "email": "Փոստ", "bar": "Արագ կապ"},
    "es": {"call": "Llamar", "map": "Mapa", "email": "Correo", "bar": "Contacto rápido"},
    "fr": {"call": "Appeler", "map": "Plan", "email": "E-mail", "bar": "Contact rapide"},
    "de": {"call": "Anrufen", "map": "Karte", "email": "E-Mail", "bar": "Schnellkontakt"},
    "pt": {"call": "Ligar", "map": "Mapa", "email": "E-mail", "bar": "Contato rápido"},
    "it": {"call": "Chiama", "map": "Mappa", "email": "Email", "bar": "Contatto rapido"},
    "tr": {"call": "Ara", "map": "Harita", "email": "E-posta", "bar": "Hızlı iletişim"},
}


def label(key: str, language: str) -> str:
    """The word for `key` ("call", "map", "email", "bar", "WhatsApp", "Telegram") in `language`;
    English (or the name itself) when we have none."""
    code = (language or "en").strip().lower().replace("_", "-").split("-")[0]
    return LABELS.get(code, LABELS["en"]).get(key) or LABELS["en"].get(key, key)


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lang = ""
        self.found: dict[str, str] = {}
        self.has_own = False
        self.wording = ""  # the page's own short words on a WhatsApp link
        self._wa_text: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "").strip() for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang", "")
        if _OWN.search(f'class="{a.get("class", "")}"'):
            self.has_own = True
        href = a.get("href", "")
        if tag != "a" or not href:
            return
        low = href.lower()
        kind = None
        if low.startswith("tel:") and re.search(r"\d", href[4:]):
            kind = "call"
        elif low.startswith("mailto:") and href[7:].split("?")[0].strip():
            kind = "email"
        elif _DEAD_MESSAGING.match(href):
            kind = None
        elif _WHATSAPP.match(href):
            kind = "whatsapp"
        elif _TELEGRAM.match(href):
            kind = "telegram"
        elif _MAP.match(href):
            kind = "map"
        if kind == "whatsapp":
            self._wa_text = []
        if kind and kind not in self.found:
            self.found[kind] = href

    def handle_data(self, data):
        if self._wa_text is not None:
            self._wa_text.append(data)

    def handle_endtag(self, tag):
        if tag != "a" or self._wa_text is None:
            return
        words = " ".join("".join(self._wa_text).split())
        self._wa_text = None
        # Only a short label will do: not a phone number, not a sentence.
        if not self.wording and 0 < len(words) <= 16 and any(c.isalpha() for c in words) and not any(c.isdigit() for c in words):
            self.wording = words


def actions(found: dict[str, str]) -> list[tuple[str, str]]:
    """(kind, href) in bar order: the message (WhatsApp, else Telegram, else email), the call, the map."""
    first = next((k for k in ("whatsapp", "telegram", "email") if k in found), None)
    return [(k, found[k]) for k in (first, "call", "map") if k and k in found]


def add_bar(html: str, language: str = "en") -> str:
    """The page with its action bar before </body>, or unchanged (and without a bar of ours) if it has nothing to link."""
    html = _OURS.sub("", html)
    if not re.search(r"</body>", html, re.I):
        return html
    scan = _Links()
    try:
        scan.feed(html)
        scan.close()
    except Exception:  # noqa: BLE001 - a page HTMLParser can't read is left alone
        return html
    items = actions(scan.found)
    if scan.has_own or not items:
        return html
    lang = scan.lang or language
    parts = []
    for kind, href in items:
        icon, key = _KINDS[kind]
        text = (kind == "whatsapp" and scan.wording) or label(key, lang)
        new_tab = ' target="_blank" rel="noopener"' if re.match(r"^(?:https?:)?//", href, re.I) else ""
        parts.append(
            f'<a href="{htmllib.escape(href, quote=True)}"{new_tab}><span class="icon" data-icon="{icon}">{icon_svg(icon)}</span>'
            f"<span>{htmllib.escape(text)}</span></a>"
        )
    bar = f'\n<nav class="action-bar" aria-label="{htmllib.escape(label("bar", lang), quote=True)}" {MARK}>{"".join(parts)}</nav>'
    return re.sub(r"</body>", lambda m: bar + m.group(0), html, count=1, flags=re.I)
