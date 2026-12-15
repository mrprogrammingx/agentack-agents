"""Questions before building: clean what the Planner wrote, and turn answers into plan input.

The Planner's questions are model output. `clean_questions` makes them fit the contract (ids,
lengths, 2 to 4 options, a recommended option that exists) and drops any question about personal
or secret data. Then one fixed question of our own is added last: the business details to show on
the site (WhatsApp, phone, address, hours), which only the person can give. `resolve_answers` checks
a person's answers against the questions.
"""

import logging
import re
import unicodedata

from agent import i18n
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
log = logging.getLogger(__name__)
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
    dropped: list[str] = []
    for q in questions:
        qid = re.sub(r"[^a-z0-9_]+", "_", q.id.strip().lower()).strip("_")[:30]
        text = " ".join(q.text.split())
        if not QUESTION_ID.fullmatch(qid or "") or qid in ids:
            dropped.append("bad_id")
            continue
        if not text or len(text) > 120:
            dropped.append("text_length")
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
            dropped.append("options")
            continue
        words = " ".join([text, *(o["label"] for o in options)])
        if _PERSONAL.search(words):
            dropped.append("personal")
            continue
        recommended = q.recommended.strip()[:60]
        if recommended not in values:
            recommended = options[0]["value"]
        ids.add(qid)
        out.append(no_vague_kinds(
            {
                "id": qid,
                "text": text,
                "options": options,
                "recommended": recommended,
                "allow_custom": bool(q.allow_custom),
            }
        ))
        if len(out) == MAX_PLANNER_QUESTIONS:
            break
    log.info(
        "questions.cleaned wrote=%d kept=%d dropped=%s",
        len(questions), len(out), ",".join(dropped) or "-",
    )
    if out:
        out.append({**DETAILS, "options": [dict(o) for o in DETAILS["options"]]})
    return out


# A question on what a shop sells, and an answer that names nothing ("A mix of things", "Various", "Everything").
_KINDS_QUESTION = re.compile(
    r"\b(?:what|which)\b.{0,30}\b(?:kinds?|types?|sorts?|categor\w*)\b|\bwhat (?:do|will) you (?:sell|carry|offer)\b|"
    r"\b(?:products?|goods|items)\b.{0,20}\bsell\b|"
    r"چه (?:نوع|چیزهایی|محصولاتی|کالاهایی)|چه چیزی می ?‌?فروش|ماذا تبيع|أي نوع|какие товары|что вы продаете|что вы продаёте|"
    r"какого рода|що ви продаєте|ինչ եք վաճառում|ի՞նչ ապրանք|qué (?:tipo|vendes)|quel(?:s|le)? (?:type|genre)|was verkaufen|"
    r"welche (?:art|produkte)|que (?:tipo|vende)|che (?:tipo|cosa vendi)|ne (?:tür|satıyorsunuz)", re.IGNORECASE)
_VAGUE = re.compile(
    r"\b(?:a )?mix(?:ed| of)?\b|\bvarious\b|\bvariety\b|\beverything\b|\ball (?:kinds|sorts|types)\b|\bassorted\b|"
    r"\bgeneral (?:goods|store|items)\b|\bmiscellaneous\b|\ba bit of everything\b|\bdifferent things\b|"
    r"همه ?‌?چیز|انواع|متنوع|مختلف|کمی از همه|مجموعه‌ای از|متنوعة|كل شيء|مختلفة|всё|все подряд|разное|разные|смешанн|"
    r"різне|все підряд|ամեն ինչ|տարբեր|variado|de todo|un peu de tout|divers|gemischt|alles|di tutto|vari|her şey|çeşitli",
    re.IGNORECASE)
WRITE_OWN = "write_own"


def no_vague_kinds(question: dict) -> dict:
    """A question on what kinds of goods a shop sells never recommends a vague option ("A mix of things"): the
    person who keeps the recommendation would get made-up kinds. Then "Write your own" comes first and is the
    recommended option (a 4th option makes room), and the person may write their own."""
    options = question["options"]
    chosen = next((o for o in options if o["value"] == question["recommended"]), None)
    if chosen is None or not _VAGUE.search(f"{chosen['label']} {chosen['value'].replace('_', ' ')}"):
        return question
    if not _KINDS_QUESTION.search(question["text"]) and not _VAGUE.search(chosen["label"]):
        return question
    own = {"value": WRITE_OWN, "label": i18n.text("kinds.own", "en"), "description": i18n.text("kinds.own.d", "en")}
    rest = [o for o in options if o["value"] != WRITE_OWN][:3]
    log.info("questions.vague_recommendation id=%s", question["id"])
    return {**question, "options": [own, *rest], "recommended": WRITE_OWN, "allow_custom": True}


def ensure_name_question(questions: list[dict], request: str, site_name: str, suggestions: list[str]) -> list[dict]:
    """Ask for the name whenever the request gives none, whatever the Planner wrote.

    "Gives none" is decided here, not by the model: the plan's site name does not appear in the
    request. The Planner's names become the options (the plan's own name is recommended), the person
    may write their own, and the details question stays last.
    """
    asked = [q for q in questions if q["id"] != DETAILS["id"]]
    if any("name" in q["id"] for q in asked) or _named_in(request, site_name):
        return questions
    names: list[str] = []
    for raw in [site_name, *suggestions]:
        name = clip(" ".join(str(raw).split()), 60)
        if name and name.casefold() not in {n.casefold() for n in names}:
            names.append(name)
    if not names:
        log.info("questions.name_missing no_names")
        return questions
    options = [{"value": f"name_{i + 1}", "label": n, "description": ""} for i, n in enumerate(names[:3])]
    if len(options) < 2:
        options.append(dict(_NO_NAME))
    log.info("questions.name_added options=%d", len(options))
    name_q = {
        "id": "name",
        "text": NAME_TEXT,
        "options": options,
        "recommended": options[0]["value"],
        "allow_custom": True,
    }
    return [name_q, *asked[: MAX_PLANNER_QUESTIONS - 1], {**DETAILS, "options": [dict(o) for o in DETAILS["options"]]}]


# A business is never named after a platform it uses ("Telegram Trading"): such a name the Planner chose is dropped
# in code. A name the person wrote themselves is theirs and stays.
PLATFORM_BRAND = re.compile(
    # Prefixes ("TelegramTrade"), except where the brand is also a word: not "Instant", "Amazonia", "Applewood".
    r"(?<![^\W\d_])(?:telegram|whats\s?app|instagram|insta(?![^\W\d_])|facebook|google|amazon(?![^\W\d_])|etsy"
    r"|tik\s?tok|you\s?tube|apples?(?![^\W\d_])"
    r"|تلگرام|واتس\s?[اآ]?[پب]|اینستاگرام|اینستا|فیسبوک|گوگل|آمازون|یوتیوب|تیک\s?تاک|اپل"
    r"|تيليجرام|واتساب|انستغرام|فيسبوك|جوجل|أمازون|يوتيوب|تيك\s?توك|آبل"
    r"|телеграм|ватсап|инстаграм|фейсбук|гугл|амазон|ютуб|тикток|эппл"
    r"|թելեգրամ|ինստագրամ|ֆեյսբուք|գուգլ|ամազոն|յութուբ)",
    re.I,
)


def has_platform_brand(name: str) -> bool:
    return bool(PLATFORM_BRAND.search(name or ""))


def brand_free(names: list[str], given: str) -> list[str]:
    """`names` without those holding a platform brand, unless the person's own words (`given`) hold that name, and
    without those made from a Telegram, WhatsApp or Instagram username of theirs (from_username)."""
    return [n for n in names if (not has_platform_brand(n) or _named_in(given, n)) and not from_username(n, given)]


# ---- never a username as the shop's name ------------------------------------------------------------------------
# A live build was named "Openss" after the person's Telegram @openss: a username is an address, not a name. A name
# made from one is dropped in code unless the person also wrote it as a name ("my shop Openss, Telegram @openss").

_HANDLE = re.compile(
    r"(?<![\w.@])@([A-Za-z][\w.]{2,31})|(?:t|telegram)\.me/([A-Za-z][\w]{2,31})|"
    r"instagram\.com/([A-Za-z0-9_][\w.]{1,29})|(?:wa\.me|whatsapp\.com)/(?:message/)?([A-Za-z]\w{2,31})", re.I)
_URL = re.compile(r"\bhttps?://\S+|\b(?:www\.)?(?:t|telegram)\.me/\S+|\binstagram\.com/\S+|\bwa\.me/\S+", re.I)
_HANDLE_WORDS = {"shop", "store", "official", "online", "the", "my", "our", "am", "ir", "co", "uz", "ru", "bot", "channel", "group"}


def handles(text: str) -> set[str]:
    """The usernames in `text` (@name, t.me/name, instagram.com/name), folded to their letters and digits; also each
    without its everyday words ("openss_shop" -> "openssshop" and "openss")."""
    out: set[str] = set()
    for m in _HANDLE.finditer(text or ""):
        raw = next(g for g in m.groups() if g).strip("._").casefold()
        out.add(re.sub(r"[^0-9a-z]", "", raw))
        parts = [w for w in re.split(r"[._\d]+", raw) if w]
        core = "".join(w for w in parts if w not in _HANDLE_WORDS)
        if len(core) >= 3:
            out.add(core)
    return {h for h in out if len(h) >= 3}


def from_username(name: str, given: str) -> bool:
    """True when `name` is one of the person's usernames (handles) set as a name ("Openss" from @openss), and the
    person never wrote it as a name outside the usernames and links."""
    folded = re.sub(r"[^0-9a-z]", "", unicodedata.normalize("NFKC", name or "").casefold())
    if len(folded) < 3 or folded not in handles(given):
        return False
    return not _named_in(_without_handles(given), name)


def _without_handles(text: str) -> str:
    return _HANDLE.sub(" ", _URL.sub(" ", text or ""))


def without_brand_options(questions: list[dict], given: str) -> list[dict]:
    """The name question's options without platform-brand names the Planner made up; a question left with fewer
    than two gets the "No name" option."""
    out = []
    for q in questions:
        if "name" not in q["id"]:
            out.append(q)
            continue
        options = [o for o in q["options"] if o.get("value") == _NO_NAME["value"] or brand_free([o["label"]], given)]
        if len(options) == len(q["options"]):
            out.append(q)
            continue
        log.info("questions.brand_names_dropped n=%d", len(q["options"]) - len(options))
        if not options:
            continue
        if len(options) < 2 and all(o.get("value") != _NO_NAME["value"] for o in options):
            options.append(dict(_NO_NAME))
        recommended = q["recommended"] if any(o["value"] == q["recommended"] for o in options) else options[0]["value"]
        out.append({**q, "options": options, "recommended": recommended})
    return out


NAME_TEXT = "What is the name of your business or project? It appears on the site."
_NO_NAME = {"value": "no_name", "label": "No name", "description": "The site uses a short description instead."}


def _named_in(request: str, site_name: str) -> bool:
    """The person wrote `site_name` as a name: a username or a link holding it (@openss, t.me/openss) is not that."""
    name = _fold(site_name)
    if not name:
        return False
    return name in _fold(_without_handles(request))


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\u200c", "").replace("\u200d", "")
    return " ".join(text.casefold().split())


def localize(questions: list[dict], language: str, translated=None) -> list[dict]:
    """Our own questions (`name`, `details`) in the person's language; the Planner's stay as written."""
    out = []
    for q in questions:
        if any(o["value"] == WRITE_OWN for o in q["options"]):  # ours, in a question of the Planner's
            q = {**q, "options": [{**o, "label": i18n.text("kinds.own", language, translated),
                                   "description": i18n.text("kinds.own.d", language, translated)}
                                  if o["value"] == WRITE_OWN else o for o in q["options"]]}
        if q["id"] not in ("name", "details"):
            out.append(q)
            continue
        key = q["id"]
        if key == "name" and q["text"] != NAME_TEXT:
            out.append(q)  # the Planner's own name question: already in the person's words
            continue
        options = []
        for o in q["options"]:
            if key == "details" or o["value"] == "no_name":
                stem = f"{key}.{o['value']}"
                o = {
                    **o,
                    "label": i18n.text(stem, language, translated),
                    "description": i18n.text(stem + ".d", language, translated),
                }
            options.append(o)
        out.append({**q, "text": i18n.text(key, language, translated), "options": options})
    return out


# Words about the questions themselves rather than an answer: not understanding them, or which language.
_ABOUT_QUESTIONS = re.compile(
    r"\b(?:(?:don'?t|do not|can'?t|cannot) (?:understand|read|speak)|which language|what language|"
    r"(?:ask|write)\b.{0,30}\bquestions?|questions? in\b)|"
    r"نمی ?‌?فهمم|متوجه نمی|نفهمیدم|چه زبانی|کدوم زبان|کدام زبان|سوال(?:ها|‌ها)? را? به|"
    r"لا أفهم|أي لغة|не понимаю|на каком языке|չեմ հասկանում|ո՞ր լեզվով",
    re.IGNORECASE,
)


def about_the_questions(answer: str) -> bool:
    """True if an own-words answer is about the questions, not an answer: a complaint ("I don't understand
    which language it is") or a request for a language ("english please", "به فارسی"). Never a detail."""
    text = " ".join((answer or "").split())
    if _ABOUT_QUESTIONS.search(text.replace("’", "'")):
        return True
    if not i18n.named_languages(text):
        return False
    # Only a language and words asking for it ("english please", "make it in English", "به فارسی"):
    # "We sell Persian rugs" keeps words of its own.
    rest = re.sub(r"[^\w\s]", " ", text.casefold())
    for names in i18n.LANGUAGE_NAMES.values():
        for name in names:
            rest = re.sub(rf"(?<!\w)(?:و|ب|بال|ال)?{re.escape(name.casefold())}(?!\w)", " ", rest)
    return not set(rest.split()) - _ASKING_WORDS


_ASKING_WORDS = frozenset({
    "please", "pls", "plz", "in", "into", "to", "the", "a", "only", "just", "use", "speak", "write", "ask", "make",
    "it", "everything", "all", "site", "website", "language", "questions", "question", "me", "us", "thanks", "thank",
    "you", "لطفا", "لطفاً", "به", "با", "زبان", "فقط", "بنویس", "بپرس", "بپرسید", "سوال", "سوالها", "سوال\u200cها",
    "همه", "را", "ممکنه", "بنویسید", "пожалуйста", "на", "языке", "язык", "по",
})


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


# ---- a shop is never built without knowing what it sells ---------------------------------------------------------
# A live build was asked what it sells, kept "A mix of things", and showed one laptop photo and three lines of filler.
# When the person's answer on the kinds of goods is vague, or they were never asked and their words name none, a shop
# asks once more before building, in their language, with examples: "Write your own" or "Skip". A skip builds the
# grid from general shop photos, with no kinds named (agent/pipeline.py).

KINDS_ID = "kinds_more"
_KINDS_ID = re.compile(r"kind|categor|sell|goods|product|carry|items", re.I)
# What is left of a vague answer once its vague words are gone: nothing that names goods.
_FILLER = frozenset({
    "a", "an", "the", "of", "and", "or", "all", "some", "lots", "lot", "many", "much", "other", "others", "etc", "stuff",
    "things", "thing", "items", "item", "goods", "products", "product", "kinds", "kind", "sorts", "sort", "types", "type",
    "we", "i", "sell", "have", "it", "depends", "basically", "just", "really", "different", "misc", "general", "store",
    "shop", "online", "more", "less", "everyday", "random", "small", "little", "bit", "write", "your", "own", "skip",
    "چیز", "چیزها", "جنس", "اجناس", "کالا", "کالاها", "و", "از", "همه", "чего", "товары", "вещи", "и", "всего", "شيء",
    "أشياء", "منتجات", "و", "ապրանքներ", "իրեր", "և", "подряд", "cosas", "de", "y", "choses", "et", "dinge", "und",
})


def vague_kinds(answer: str | None) -> bool:
    """True when an answer on what a shop sells names no goods: empty, a vague one ("A mix of things", "Various",
    "Everything"), or one of our own option labels ("Write your own", "Skip") chosen without words."""
    text = " ".join((answer or "").split())
    if not text:
        return True
    folded = text.casefold()
    if any(folded == i18n.text(k, code).casefold() for code in i18n.TEXTS for k in ("kinds.own", "kinds.skip")):
        return True
    if not _VAGUE.search(text):
        return False
    rest = _VAGUE.sub(" ", text)
    words = [w.casefold() for w in re.findall(r"[^\W\d_]{2,}", rest)]
    return not [w for w in words if w not in _FILLER]


def kinds_answer(answers: list[dict]) -> str | None:
    """The person's answer on the kinds of goods they sell (the last, if asked twice); None when never asked."""
    found = None
    for a in answers or []:
        if a.get("id") == KINDS_ID or _KINDS_QUESTION.search(a.get("question", "")) or _KINDS_ID.search(a.get("id", "")):
            found = a.get("answer", "") if a.get("own") or a.get("id") != KINDS_ID else ""
    return found


def asked_kinds_again(answers: list[dict]) -> bool:
    return any(a.get("id") == KINDS_ID for a in answers or [])


def kinds_skipped(answers: list[dict]) -> bool:
    """The person was asked once more and gave no kinds (Skip, or no words of their own)."""
    return asked_kinds_again(answers) and vague_kinds(kinds_answer(answers))


def needs_kinds_question(style: str, request: str, answers: list[dict] | None, kinds_named: bool) -> bool:
    """Ask once more what a shop sells: a shop (`style`), not asked again before, and either its answer on the kinds
    of goods is vague, or it was never asked and the person's words name none (`kinds_named`, decided by the
    caller from their words and the plan)."""
    if style != "shop" or asked_kinds_again(answers or []):
        return False
    answer = kinds_answer(answers or [])
    if answer is not None:
        return vague_kinds(answer)
    return not kinds_named


def kinds_question(language: str, translated=None) -> dict:
    """Our question on the kinds of goods, in the person's language: "Write your own" (recommended) or "Skip"."""
    return {
        "id": KINDS_ID,
        "text": i18n.text("kinds.again", language, translated),
        "options": [
            {"value": WRITE_OWN, "label": i18n.text("kinds.own", language, translated),
             "description": i18n.text("kinds.own.d", language, translated)},
            {"value": "skip", "label": i18n.text("kinds.skip", language, translated),
             "description": i18n.text("kinds.skip.d", language, translated)},
        ],
        "recommended": WRITE_OWN,
        "allow_custom": True,
    }
