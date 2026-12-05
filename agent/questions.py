"""Questions before building: clean what the Planner wrote, and turn answers into plan input.

The Planner's questions are model output. `clean_questions` makes them fit the contract (ids,
lengths, 2 to 4 options, a recommended option that exists) and drops any question about personal
or secret data. Then one fixed question of our own is added last: the business details to show on
the site (WhatsApp, phone, address, hours), which only the person can give. `resolve_answers` checks
a person's answers against the questions.
"""

import re

from agent.events import QUESTION_ID, clip
from agent.schemas import Question

MAX_QUESTIONS = 3  # the contract's maximum, ours included
MAX_PLANNER_QUESTIONS = MAX_QUESTIONS - 1
# Ours, always last: public business details the site may show. Written here, never by the model.
DETAILS = {
    "id": "details",
    "text": "Anything to show on your site? WhatsApp or phone, address, opening hours… (shown publicly)",
    "options": [
        {"value": "none", "label": "Nothing to add", "description": "The site leaves these details out."},
        {"value": "later", "label": "I'll add them later", "description": "Send them in this chat any time."},
    ],
    "recommended": "none",
    "allow_custom": True,
}
MAX_ANSWER_CHARS = 200
# Never ask for these, even if the model does (docs/API.md, "Questions").
_PERSONAL = re.compile(
    r"\b(phone|telephone|mobile number|e-?mail|street|address|post ?code|zip|password|passcode|pin|"
    r"card|bank|iban|account number|social security|passport|id number|identity|birth|birthday|"
    r"salary|income|tax)\b",
    re.I,
)


def clean_questions(questions: list[Question]) -> list[dict]:
    out: list[dict] = []
    ids: set[str] = set()
    for q in questions:
        qid = re.sub(r"[^a-z0-9_]+", "_", q.id.strip().lower()).strip("_")[:30]
        text = " ".join(q.text.split())
        if not QUESTION_ID.fullmatch(qid or "") or qid in ids or not text or len(text) > 120:
            continue
        options, values = [], set()
        for o in q.options[:4]:
            value = " ".join(o.value.split())[:60]
            label = clip(o.label, 60)
            if not value or not label or value in values:
                continue
            values.add(value)
            options.append({"value": value, "label": label, "description": clip(o.description, 160)})
        if len(options) < 2:
            continue
        words = " ".join([text, *(o["label"] for o in options)])
        if _PERSONAL.search(words):
            continue
        recommended = q.recommended.strip()[:60]
        if recommended not in values:
            recommended = options[0]["value"]
        ids.add(qid)
        out.append(
            {
                "id": qid,
                "text": text,
                "options": options,
                "recommended": recommended,
                "allow_custom": bool(q.allow_custom),
            }
        )
        if len(out) == MAX_PLANNER_QUESTIONS:
            break
    if out:
        out.append({**DETAILS, "options": [dict(o) for o in DETAILS["options"]]})
    return out


def resolve_answers(questions: list[dict], answers: dict[str, str] | str) -> list[dict]:
    """One {"question", "answer", "own"} per question. Raises ValueError with a short reason.

    `answers` is "skip" (every recommended option) or {id: option value or own text}; a missing
    id gets the recommended option.
    """
    if answers == "skip":
        answers = {}
    if not isinstance(answers, dict):
        raise ValueError("answers must be an object or \"skip\"")
    by_id = {q["id"]: q for q in questions}
    unknown = sorted(set(answers) - set(by_id))
    if unknown:
        raise ValueError(f"unknown question id: {unknown[0][:30]}")
    resolved = []
    for q in questions:
        given = answers.get(q["id"])
        options = {o["value"]: o for o in q["options"]}
        if given is None:
            option = options[q["recommended"]]
            resolved.append({"id": q["id"], "question": q["text"], "answer": option["label"], "own": False})
            continue
        if not isinstance(given, str) or not given.strip() or len(given) > MAX_ANSWER_CHARS:
            raise ValueError(f"answer to {q['id']} must be 1 to {MAX_ANSWER_CHARS} characters")
        if given in options:
            resolved.append({"id": q["id"], "question": q["text"], "answer": options[given]["label"], "own": False})
        elif q["allow_custom"]:
            resolved.append({"id": q["id"], "question": q["text"], "answer": " ".join(given.split()), "own": True})
        else:
            raise ValueError(f"answer to {q['id']} must be one of its options")
    return resolved


def answers_text(resolved: list[dict], skipped: bool) -> str:
    """The person's answers as their chat message."""
    if skipped:
        return "Skipped the questions (used the recommended choices)."
    return "Answers: " + "; ".join(f"{clip(r['question'], 60)} {r['answer']}" for r in resolved)
