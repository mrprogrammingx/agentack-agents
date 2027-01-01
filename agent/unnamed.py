"""An owner who told next to nothing named no services or goods, so the site lists none. "A dentist in Lyon" was built with
fillings, crowns, whitening and emergency care, and "a flower shop in Bristol" with potted plants: likely, and nobody had said
so. Here code takes such items out; a visitor who rings for a crown must not learn that there are none. Only for a request of
a few words: with more, agent/invented.py compares each text with what was said. Free: no model."""

import re
from html import escape, unescape

from agent import quality, structure
from agent.checks import extension
from agent.schemas import OwnerFact, SiteFile

FEW = 6  # words that tell something, without the business's name
_ASKING = frozenset((
    "a an the for and of in on at to my our me i we is are it with please make build create want need would like website web site page homepage landing online new one "
    "сайт сайта для и в на мой моя наш мне нужен сделай сделайте создай создайте хочу пожалуйста կայք կայքը համար իմ մեր և ու եմ ուզում ստեղծիր ստեղծել "
    "سایت وب وبسایت برای من ما یک و در از با بساز لطفا می خواهم موقع لـ في من و على أريد une un le la les de du des pour mon site web sitio una el para mi eine ein für meine in").split())
_KEEP_IN = {"steps", "tiles", "actions", "menu", "fact-row", "goods", "goods__grid"}


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[^\W_]{2,}", quality.plain(text or "").casefold()) if w not in _ASKING]


def few_facts(said: str, name: str, facts: list[OwnerFact]) -> bool:
    """The owner told only what the business is and where."""
    told = [w for w in _words(said) if w not in set(_words(name))]
    return 0 < len(told) <= FEW and not any(f.kind.strip().lower() in ("price", "service") and f.value.strip() for f in facts)


def _covered(title: str, said: list[str]) -> bool:
    """A word of the title is one of the owner's, in any form ("Cut flowers" for a flower shop, "Haircuts" for cuts)."""
    return any(a[:max(4, len(a) - 2)] in b or b[:max(4, len(b) - 2)] in a for a in _words(title) if len(a) > 2 for b in said if len(b) > 2)


def _their_part(value: str, said: list[str], script) -> str | None:
    """"Fresh flowers, plants & arrangements" -> "Fresh flowers", for a flower shop; None to leave it as it is."""
    parts = [p.strip() for p in re.split(r"\s*(?:,|،|&|\band\b)\s*", " ".join(unescape(value).split())) if p.strip()]
    kept = [p for p in parts if re.search(r"\d", p) or not script.search(p.casefold()) or _covered(p, said)]
    return ", ".join(kept) if kept and len(kept) < len(parts) else None


def without(files: list[SiteFile], said: str) -> tuple[list[SiteFile], int]:
    """The pages without list lines, cards and side-by-side parts about a thing the owner never named, and how many went."""
    told, out, gone = _words(said), [], 0
    script = re.compile(r"[a-z]" if re.search(r"[a-z]{3}", " ".join(told)) else r"[^\W\d_a-z]")
    for f in files:
        if f.encoding != "utf8" or extension(f.path) != "html":
            out.append(f)
            continue
        html, edits = f.content, []
        for s in structure.top_sections(structure.tree(html)):
            if "hero" in s.classes or s.tag == "footer" or "site-footer" in s.classes or s.find("h1") is not None:
                continue
            for n in s.walk():
                up = list(structure._ancestors(n))
                if n.tag == "dd" and (kept := _their_part(structure.text_of(html, n), told, script)) is not None:
                    edits.append((n.inner, n.close, escape(kept, quote=False)))
                    continue
                if n.tag not in ("li", "h3", "h4") or any(p.tag in ("nav", "details", "figure") or _KEEP_IN & set(p.classes) for p in [n, *up]) or n.find("a", "button") is not None:
                    continue
                if n.tag != "li" and any(p.tag == "li" for p in up):
                    continue
                head = (n.find("h3", "h4", "strong") or n) if n.tag == "li" else n
                title = " ".join(structure.text_of(html, head).split())
                if not script.search(title.casefold()) or _covered(title, told):
                    continue
                box = n
                if n.tag != "li":  # the part this heading stands over: its card, or the whole row with the photo beside it
                    row = next((p for p in up if any(c.startswith("split") for c in p.classes)), None)
                    card = next((p for p in up if {"card"} & set(p.classes) or p.tag == "article"), None)
                    box = card or row
                    if box is None or box.find("h2") is not None:
                        continue
                edits.append((box.start, box.end, ""))
        if edits:
            gone += len(set(edits))
            f = f.model_copy(update={"content": structure.splice(html, sorted(set(edits)))})
        out.append(f)
    return out, gone
