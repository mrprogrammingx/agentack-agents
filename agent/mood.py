"""A cafe or a party at home opens on a light, warm page. The Planner once gave a home Christmas party a near-black page
and the Builder followed it: so the plan's page colours are put right before the Builder reads them, unless the person
asked for dark, or the place itself is (a bar, a cinema, a night club)."""

import re

from agent.contrast_fix import _hex, _rgb, ratio
from agent.schemas import MasterPlan

_DARK_ASKED = re.compile(
    r"\b(?:dark(?!\s+(?:chocolate|roast|rum|beer))|black (?:background|page|site|theme|and)|moody|noir|neon|gothic|(?:night)?club|cocktails?|bar|"
    r"cinema|film night|halloween|concert|dj|techno|midnight|stargazing)\b|մութ|սև|(?<![\w\u200c])بار(?![\w\u200c])|داكن|أسود|تیره|تاریک|مشکی|темн\w+|тёмн\w+|чёрн\w+|черн\w+", re.I)
_HEX = re.compile(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b")
_BAND = re.compile(r"\b(?:dark|footer|hero|band|accent|button|on[- ]|text|ink|muted|border|line)", re.I)
_PAGE = re.compile(r"\b(?:background|page|base|bg)\b", re.I)
_CARD = re.compile(r"\b(?:surface|cards?|panel|tint\w*|alternate|section)\b", re.I)
_TEXT = re.compile(r"\b(?:text|ink|body|headings?|muted)\b", re.I)
NOTE = ("The page is light and warm: a pale warm background with dark text. At most one dark section besides the footer.")


def _dark(colour: str) -> bool:
    return ratio(colour, "#ffffff") > 6


def warm_plan(plan: MasterPlan, said: str) -> MasterPlan:
    if plan.style not in ("local", "event") or _DARK_ASKED.search(said or ""):
        return plan
    page = next((c for c in plan.color_palette if _PAGE.search(c) and not _BAND.search(_HEX.sub("", c)) and (m := _HEX.search(c)) and _dark(m[0])), None)
    if page is None:
        return plan.model_copy(update={"content_notes": f"{plan.content_notes}\n{NOTE}".strip()})
    was, out = _HEX.search(page)[0], []
    accent = next((m[0] for c in plan.color_palette if re.search(r"accent", c, re.I) and (m := _HEX.search(c))), "#a8431f")

    def pale(share: float) -> str:
        return _hex(tuple(a + (b - a) * share for a, b in zip(_rgb("#fdf8f0"), _rgb(accent))))

    for c in plan.color_palette:
        m, words = _HEX.search(c), _HEX.sub("", c)
        new = m and m[0]
        if m is None:
            pass
        elif c is page:
            new = pale(0.02)
        elif _TEXT.search(words) and not _dark(m[0]) and not re.search(r"on[- ]|button|accent", words, re.I):
            new = "#5a4a40" if re.search(r"muted|secondary", words, re.I) else "#2a1c16"
        elif _CARD.search(words) and _dark(m[0]) and not re.search(r"\bdark\b|footer", words, re.I):
            new = "#ffffff" if re.search(r"surface|card", words, re.I) else "#f6ead9"
        out.append(c.replace(m[0], new) if m else c)
    out.append(f"dark section and footer {was}, with light text")
    return plan.model_copy(update={"color_palette": out, "content_notes": f"{plan.content_notes}\n{NOTE}".strip()})
