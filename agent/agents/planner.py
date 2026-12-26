"""Agent 1: user request -> MasterPlan (and, for a new chat, maybe questions); answers -> revised plan.

Code has the last word on languages (`settle_language`, after every Planner call): the person's language
comes from their letters where those are plain (agent/i18n.py), and the site follows it unless the request
asks for another language. An answer about the questions that asks for a language changes both."""

import logging
import re
from pathlib import Path

from agent.agents.builder import today_line
from agent.checks import Limits
from agent.design import fonts, styles
from agent import i18n
from agent.questions import (
    PLATFORM_BRAND, about_the_questions, brand_free, chosen_kind, clean_questions, ensure_name_question,
    from_username, localize, without_brand_options, without_write_own,
)
from agent.schemas import InterfaceTexts, MasterPlan, PlanWithQuestions, SiteFile

PROMPT = (Path(__file__).parent / "prompts" / "planner.md").read_text(encoding="utf-8") + (
    "\n## Fonts by script\n" + fonts.describe() + "\n" + i18n.planner_instructions() + styles.shop_palettes_text()
)
_INDEX_PREVIEW_CHARS = 12_000
log = logging.getLogger(__name__)


def plan(
    llm, model: str, request: str, current_files: list[SiteFile] | None = None, *, style: str | None = None,
    limits: Limits | None = None, by_hand: str = "",
) -> MasterPlan:
    """`by_hand`: what the owner changed on the site outside this chat (agent/owner_edits.note)."""
    content = _request_parts(request, current_files, limits)
    if by_hand:
        content += (f"\n\n## Changed by the owner by hand\n{by_hand}\nCopy into `owner_texts_asked` each text above that the request asks to "
                    "change, replace or bring back, whatever language it is in; leave it empty when it asks for none.")
    if current_files and style is not None:
        content += (f"\n\n## Existing site: design style\n{style or 'classic (from before styles)'}\n"
                    "Return `style` empty unless the person clearly asks for a different look.")
    # A follow-up keeps the site's language (the Planner sees the site); only the person's is settled.
    return _ask(llm, model, content, MasterPlan, request, keep_site=bool(current_files))


def plan_or_ask(llm, model: str, request: str, *, limits: Limits | None = None) -> tuple[MasterPlan, list[dict]]:
    """First message of a new chat: one call that returns the plan and 0 to 3 cleaned questions."""
    content = _request_parts(request, None, limits) + (
        "\n\n## Task\nWrite the complete plan. You may ask questions (see \"Questions\"): only if the "
        "request is vague; a detailed request gets an empty `questions` list."
    )
    result = _ask(llm, model, content, PlanWithQuestions, request)
    questions = []
    if not result.refusal.strip():
        language = result.request_language
        # A question the Planner wrote in another language than the person's is not asked.
        own = [q for q in result.questions if not i18n.written_in_other(q.text, language)]
        if len(own) < len(result.questions):
            log.info("planner.questions_other_language dropped=%d", len(result.questions) - len(own))
        names = [n for n in [result.site_name, *result.name_suggestions]
                 if n.strip() and not i18n.written_in_other(n, language)]
        # No platform in a name the Planner chose ("Telegram Trading"): its other names are offered instead.
        names = brand_free(names, request)
        questions = without_brand_options(clean_questions(own), request)
        questions = ensure_name_question(questions, request, names[0] if names else "", names[1:])
        questions = without_write_own(questions)  # also a "Write your own" among the Planner's names
        questions = localize(questions, language, result.interface_texts)
    if not result.refusal.strip():
        result = without_brand_name(result, request, result.name_suggestions)
    return MasterPlan.model_validate(result.model_dump(exclude={"questions", "name_suggestions"})), questions


def revise(llm, model: str, request: str, draft: MasterPlan, answers: list[dict], *, limits: Limits | None = None) -> MasterPlan:
    """The plan after the person answered (or skipped) the questions: one more Planner call."""
    before = draft.request_language or i18n.resolve_language(request, "", draft.language)
    asked = answered_language(answers, before)
    lines = []
    for a in answers:
        if a["own"] and about_the_questions(a["answer"]):
            lines.append(f"- {a['question']} -> (no answer: the person wrote about the questions themselves"
                         + (f" and asked for `{asked}`" if asked else "") + "; this is not a fact for the site)")
        elif chosen_kind(a):
            lines.append(f"- {a['question']} -> {a['answer']} (a kind of goods the person chose: it is named, and a "
                         "photo tile of the shop is captioned with it as written)")
        else:
            lines.append(f"- {a['question']} -> {a['answer']}" + (" (the person's own words)" if a["own"] else ""))
    parts = [
        f"## User request\n{request}",
        today_line(),
        *_rules_part(limits),
        f"## Your draft plan\n{draft.model_dump_json(indent=2, exclude=_KEPT)}",
        "## The person's answers to your questions\n" + "\n".join(lines),
    ]
    if asked:
        parts.append(_language_note(asked, answered=True))
    parts.append(
        "## Task\nUpdate the draft plan so it follows every answer (names, goal, style) and return the "
        "complete plan. Keep the rest of the draft unless an answer changes it. Details the person wrote "
        "(WhatsApp or phone number, address, opening hours, prices) are facts: put them in `content_notes` exactly "
        "as written, so the site shows them and uses them for its buttons. Do not ask anything."
    )
    revised = _ask(llm, model, "\n\n".join(parts), MasterPlan, request, person=asked or before, asked=bool(asked))
    if asked:
        # A new language: our own texts where we have them, else the Planner's translation from this call.
        texts = InterfaceTexts() if asked in i18n.TEXTS else revised.interface_texts
        revised = revised.model_copy(update={"interface_texts": texts})
    else:
        # The person's language and its texts come from the first call when no answer changes them.
        revised = revised.model_copy(update={k: getattr(draft, k) for k in _KEPT})
    notes = revised.content_notes
    for a in answers:
        if a["own"] and about_the_questions(a["answer"]) and a["answer"].strip():
            notes = _without(notes, a["answer"])
    return revised.model_copy(update={"content_notes": notes})


_KEPT = {"request_language", "interface_texts"}


def without_brand_name(plan: MasterPlan, given: str, others: list[str] = ()) -> MasterPlan:
    """The plan with a site name the Planner chose that holds a platform brand (Telegram, Instagram, Google…)
    replaced: by the first of its `others` without one, else by the name with the brand words taken out, else
    none. A name in the person's own words (`given`) is theirs and stays. A name made from the person's Telegram,
    WhatsApp or Instagram username ("Openss" from @openss) is replaced the same way, never cut down."""
    name = plan.site_name
    if brand_free([name], given) or not name.strip():
        return plan
    spare = next((n for n in brand_free([n for n in others if n.strip()], given) if n.strip()), None)
    if spare is None and from_username(name, given):
        log.info("planner.username_name_dropped replaced=False")
        return plan.model_copy(update={"site_name": ""})
    if spare is None:
        rest = " ".join(PLATFORM_BRAND.sub(" ", name).split()).strip(" -–—&+:,.")
        spare = rest if len(rest) >= 3 and not re.fullmatch(r"(?i)(?:the|my|our|shop|store|trading|market)", rest) else ""
    log.info("planner.brand_name_dropped replaced=%s", bool(spare))
    return plan.model_copy(update={"site_name": spare})


# "Mikha & Alikhan", "Anna and Leo": two names, as on an invitation.
_COUPLE = re.compile(r"\b([^\W\d_][\w'’-]+) (?:&|\+|and|և|و|и|y|et|und) ([^\W\d_][\w'’-]+)\b")
_OCCASION = re.compile(
    r"\b(?:(?:christmas|xmas|birthday|wedding|new year(?:['’]?s)?|halloween|easter|garden|summer|winter|spring|autumn|house ?warming|graduation|anniversary|"
    r"retirement|engagement|dinner|baby|farewell|family) )?(?:party|dinner|wedding|reception|shower|celebration|gathering|reunion|picnic|concert|supper)\b", re.I)


def without_invented_people(plan: MasterPlan, said: str) -> MasterPlan:
    """An event's plan without hosts nobody named. A live invitation opened with "Mikha & Alikhan" for a person who had
    given no name; the event is called by its occasion instead, in the person's own words."""
    if plan.style != "event" or not (m := _COUPLE.search(plan.site_name)) or not {m[1], m[2]} <= {w for w in m.groups() if w[0].isupper()}:
        return plan
    if any(w.casefold() in said.casefold() for w in m.groups()):
        return plan
    couple = m[0]
    occasion = _OCCASION.search(said)
    name = occasion[0][0].upper() + occasion[0][1:] if occasion else ""

    def walk(value):
        if isinstance(value, str):
            text = re.sub(rf"\s*[·|–—,-]?\s*(?:names?|hosts?|with|by|for)?\s*['\"“]?{re.escape(couple)}['\"”]?", "", value) if couple in value else value
            return text.strip(" ·|–—,-") if text != value else value
        if isinstance(value, list):
            return [walk(v) for v in value]
        return {k: walk(v) for k, v in value.items()} if isinstance(value, dict) else value

    log.info("planner.invented_people_dropped")
    data = walk(plan.model_dump())
    return type(plan).model_validate({**data, "site_name": name})


def answered_language(answers: list[dict], current: str) -> str:
    """The language an own-words answer about the questions asks for ("ask in english", "به فارسی"), or the
    one such a complaint is plainly written in ("I don't understand"); "" when no answer changes it. An answer
    that is just written in another language ("Instagram: @shop, we are open from 9 to 5") changes nothing."""
    for a in answers:
        if not a["own"] or not about_the_questions(a["answer"]):
            continue
        named = i18n.named_languages(a["answer"])
        if named:
            return named[0]
        seen = i18n.evident_language(a["answer"])
        if seen and i18n.written_in_other(a["answer"], current):
            return seen
    return ""


def settle_language(
    plan: MasterPlan, request: str, person: str | None = None, *, asked: bool = False, keep_site: bool = False,
) -> MasterPlan:
    """The one place the languages are decided after a Planner call: `request_language` is the person's
    (`person`, else from their letters and the Planner's code), and the site's `language` follows it unless
    the request explicitly asks for a language ("in Persian", "به فارسی"; then the Planner's choice stands). `asked`: the person asked for `person`
    in an answer, so the site uses it too. `keep_site`: a follow-up to an existing site, whose language stays."""
    person = person or i18n.resolve_language(request, plan.request_language, plan.language)
    update = {"request_language": person}
    follow = asked or not (keep_site or i18n.requested_languages(request))
    if i18n.code_of(plan.language) != person and follow:
        log.info("planner.language site=%s person=%s", plan.language, person)
        update["language"] = person
    return plan.model_copy(update=update)


def _ask(llm, model: str, content: str, schema, request: str, person: str | None = None, *, asked: bool = False,
         keep_site: bool = False):
    """One Planner call, asked once more when it names another language than the person's, then settled."""
    result = schema.model_validate(llm.chat(model, PROMPT, [{"role": "user", "content": content}], schema))
    expected = person or i18n.resolve_language(request, result.request_language, result.language)
    said = i18n.code_of(result.request_language)
    if said and said != expected and not result.refusal.strip():
        log.info("planner.language_retry said=%s person=%s", said, expected)
        again = content + "\n\n" + _language_note(expected)
        result = schema.model_validate(llm.chat(model, PROMPT, [{"role": "user", "content": again}], schema))
    return settle_language(result, request, expected, asked=asked, keep_site=keep_site)


def _language_note(code: str, *, answered: bool = False) -> str:
    why = (f"In their answers the person asked for `{code}`" if answered
           else f"The person wrote their request in `{code}`")
    return (
        f"## The person's language\n{why}. Set `request_language` to `{code}` and write everything the person "
        f"reads in it: the questions, `summary`, page titles and `interface_texts`. The site's `language` is `{code}` "
        "too, unless the person asked for the site in another language."
    )


def _without(notes: str, answer: str) -> str:
    """`notes` with the sentences that hold `answer` (or the answer itself) taken out."""
    key = " ".join(answer.split()).casefold()
    kept = [s for s in _sentences(notes) if key not in " ".join(s.split()).casefold()]
    return re.sub(re.escape(answer.strip()), "", " ".join(kept), flags=re.I).strip()


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?؟\n])\s+", text or "") if s.strip()]


def _rules_part(limits: Limits | None) -> list[str]:
    """What this account's sites may hold, so nothing is planned that can't be published."""
    return [f"## Account limits\nPlan only what these allow.\n{limits.describe()}"] if limits is not None else []


def _request_parts(request: str, current_files: list[SiteFile] | None, limits: Limits | None = None) -> str:
    parts = [f"## User request\n{request}", today_line(), *_rules_part(limits)]
    if current_files:
        listing = "\n".join(f"- {f.path}" for f in current_files)
        parts.append(f"## Existing site: current files\n{listing}")
        index = next((f for f in current_files if f.path == "index.html" and f.encoding == "utf8"), None)
        if index:
            parts.append(f"## Existing site: index.html\n{index.content[:_INDEX_PREVIEW_CHARS]}")
    return "\n\n".join(parts)
