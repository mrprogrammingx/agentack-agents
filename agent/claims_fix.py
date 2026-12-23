"""A claim the person never made, taken out in code where the sentence stays whole without it.

A live build paid for two fix rounds only to lose the word "handmade": the Planner wrote it, the Builder copied it and
quality.unprovided_claims refused it. English "handmade candles" is as good as "candles", so the word goes from the
plan before the Builder reads it and from the pages before they are checked. What can't go without breaking the
sentence ("everything is handmade") stays, for the check to report.
"""

import re

from agent import quality
from agent.schemas import MasterPlan

_KIND = "handmade goods"
_NOT_AFTER = r"(?!(?:and|or|in|by|with|from|for|to|at|on|here|using|but|of|as|the|a|an|our|your|every|each)\b)"
_ADJECTIVE = re.compile(
    rf"(?P<article>\ba\s+)?\b(?P<word>hand[- ]?(?:made|crafted|built|sewn|painted|poured|thrown))\s+{_NOT_AFTER}(?P<next>[a-z])", re.I)
_BY_HAND = re.compile(r"(?<=[a-z]ed)\s+by hand\b(?=\s*[.,;:!?—–]|\s+(?:in|with|and|for|at|every|each)\b|\s*$)", re.I)
WORDS = re.compile(r"(<(script|style|svg)\b.*?</\2\s*>|<!--.*?-->|<(?:[^>\"']|\"[^\"]*\"|'[^']*')*>)", re.I | re.S)
TEXT_ATTR = re.compile(r"""(\s(?:alt|content|title|aria-label)\s*=\s*)(["'])(.*?)\2""", re.I | re.S)


def _adjective(m: re.Match) -> str:
    article, word, letter = m.group("article") or "", m.group("word"), m.group("next")
    if article and letter.lower() in "aeiou":
        article = article[0] + "n" + article[1:]
    return article + (letter.upper() if word[0].isupper() and not article else letter)


def soften(text: str) -> str:
    return _BY_HAND.sub("", _ADJECTIVE.sub(_adjective, text))


def _said(given: str) -> bool:
    return bool(quality.claim(_KIND, quality.plain(given)))


def soften_page(html: str, given: str) -> str:
    """The page's words, alt texts, title and description without the claim, unless the person made it."""
    if _said(given):
        return html
    parts = WORDS.split(html)
    out = []
    for i in range(0, len(parts), 3):  # text, tag (or script), the script's name
        out.append(soften(parts[i]))
        if i + 1 < len(parts):
            tag = parts[i + 1]
            out.append(tag if parts[i + 2] or tag.startswith("<!--")
                       else TEXT_ATTR.sub(lambda m: m[1] + m[2] + soften(m[3]) + m[2], tag))
    return "".join(out)


def soften_plan(plan: MasterPlan, given: str) -> MasterPlan:
    """The plan without the claim. Its photo searches keep the word: "handmade candles" finds better photos."""
    if _said(given):
        return plan

    def walk(value):
        if isinstance(value, str):
            return soften(value)
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, dict):
            return {k: v if k in ("path", "photo_queries", "site_name", "name_suggestions") else walk(v) for k, v in value.items()}
        return value

    return type(plan).model_validate(walk(plan.model_dump()))
