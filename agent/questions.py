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

from agent import i18n, quality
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
        cleaned = no_write_own({
            "id": qid,
            "text": text,
            "options": options,
            "recommended": recommended,
            "allow_custom": bool(q.allow_custom),
        })
        if cleaned is None:
            dropped.append("write_own")
            continue
        ids.add(qid)
        out.append(no_vague_kinds(cleaned))
        if len(out) == MAX_PLANNER_QUESTIONS:
            break
    log.info(
        "questions.cleaned wrote=%d kept=%d dropped=%s",
        len(questions), len(out), ",".join(dropped) or "-",
    )
    if out:
        out.append({**DETAILS, "options": [dict(o) for o in DETAILS["options"]]})
    return out


# ---- no "Write your own" option ----------------------------------------------------------------------------------
# A live name question showed "Write your own (recommended)" as an option and, below it, the platform's own "Write your
# own" box (`allow_custom`). An option meaning "write your own", "other", "custom" or "something else" is dropped, in
# every language of i18n.TEXTS; its question gets `allow_custom` instead. Matched on the whole label (or value), so
# "Other gifts" and "Custom cakes" stay.

def _fold_label(text: str) -> str:
    """Letters only, casefolded, without accents, hamzas or Persian joiners; Arabic ي/ى/ك as Persian ی/ک."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Mn").casefold()
    text = text.translate(str.maketrans({"ي": "ی", "ى": "ی", "ك": "ک", "‌": " ", "‍": " ", "’": "'"}))
    return text


_RECOMMENDED_WORD = re.compile(_fold_label(
    r"\b(?:recommended|suggested|پیشنهادی|پیشنهاد ما|توصیه ?شده|مقترح|موصى به|موصی به|рекомендуем\w*|рекомендован\w*|"
    r"рекомендуется|рекомендовано|խորհուրդ է տրվում|առաջարկվող|recomendad[oa]|recommandée?|empfohlen|consigliat[oa]|"
    r"önerilen|tavsiye edilen)"), re.I)
# A verb to write is matched only as an imperative or first person ("Escribe", "напишите", "بنویسید", "اكتب"), never
# as an infinitive or noun ("Material para escribir", "Введение в йогу", "نویسندگان"), and with only words around it
# that mean name, answer, own, yourself, your words or the like (_OWN_WORDS): "Penne e scrivere" is a real option.
_OWN_WORDS = {
    "en": r"it|one|a|the|my|your|their|our|own|name|names|answer|words|word|idea|text|option|choice|in|down|here|"
          r"myself|yourself",
    "fa": r"نام|اسم|جواب|پاسخ|خود|خودم|خودت|خودتان|خودتون|را|رو|دلخواه|دلخواهتان|دلخواهت|شما|من|اینجا|یک|نامی|اسمی|"
          r"تان|ات|ام|گزینه|متن|کلمات",
    "ar": r"اسمك|اسمي|اسم|الاسم|إجابتك|إجابة|جوابك|جواب|بنفسك|بنفسي|الخاص|بك|خاصتك|هنا|أنا|اسما|كلماتك|ردك",
    "ru": r"свой|своё|свою|свои|своими|собственный|собственное|словами|вариант|ответ|название|имя|сам|сами|здесь|ваш|"
          r"ваше|я|свій|своє|власний|власну|власне|варіант|відповідь|назву|назва|ім'я|самі|тут|своїми",
    "hy": r"ձերը|ձեր|իմը|իմ|անունը|անուն|տարբերակը|տարբերակ|պատասխանը|պատասխան|ինքներդ|ինքդ|ինքս|սեփական|այստեղ|ես",
    "es": r"tu|su|el|la|lo|il|o|a|tuo|tua|seu|sua|mi|meu|minha|mio|mia|tuyo|tuya|propio|propia|próprio|própria|"
          r"nombre|nome|respuesta|resposta|risposta|opción|opção|opzione|uno|um|una|uma|aquí|aqui|qui|tú|mismo|misma|"
          r"mesmo|mesma|stesso|stessa|yo|eu|io|usted|você|voce|tuas|tus|sus|suas|palabras|palavras|parole",
    "fr": r"votre|le|la|vôtre|mien|tien|nom|réponse|propre|vous|même|moi|ici|un|une|mon|ton|vos|mots|je",
    "de": r"eigenen|eigene|eigener|eigenes|namen|name|antwort|selbst|deinen|ihren|dein|ihr|hier|einen|ich|den|sie|"
          r"worte|worten|vorschlag",
    "tr": r"kendin|kendiniz|kendim|kendi|isim|ismi|ismini|isminizi|ismimi|adı|adını|adınızı|adımı|ad|cevap|cevabı|"
          r"cevabınızı|yanıt|yanıtınızı|bir|siz|ben|burada|kelimelerinizle",
}


def _around(lang: str, verb: str, before: int = 3, after: int = 3, need_before: bool = False) -> str:
    words = _OWN_WORDS[lang]
    return rf"(?:(?:{words}) ){{{1 if need_before else 0},{before}}}(?:{verb})(?: (?:{words})){{0,{after}}}"


_WRITE_OWN = re.compile("|".join(_fold_label(p) for p in (
    # en
    _around("en", r"write|type|enter|add|give|use|choose|pick|suggest|name", before=0),
    _around("en", r"i(?:'ll| will| want to|'d like to) (?:write|type|enter|choose|pick|name)|let me (?:write|type|"
                  r"enter|choose|pick|name)", before=0),
    r"(?:your|my|their) own(?: (?:name|names|answer|words|idea|text|option|choice|kinds?|one|version))?",
    r"own(?: name| answer| words| idea| text| option)?",
    r"(?:an? |some )?others?(?: (?:option|options|answer|name|idea|choice|kind|kinds))?|something (?:else|different)",
    r"custom(?: (?:name|answer|option|choice|input|text|value))?|none of (?:these|the above)",
    # fa
    _around("fa", r"بنویسید|بنویس|بنویسم|بنویسین|می نویسم|می نویسید|وارد کنید|وارد کن|وارد می کنم"),
    r"(?:(?:گزینه|مورد|موارد|چیز|چیزی|نام|اسم|جواب|پاسخ) )?(?:دیگر|دیگری)|سایر(?: موارد| گزینه ها)?|هیچ ?کدام",
    r"(?:(?:نام|اسم|گزینه|جواب) )?(?:دلخواه|سفارشی)(?: من| شما)?|(?:به )?انتخاب (?:خودم|خودتان|خودت)",
    # ar
    _around("ar", r"اكتب|اكتبي|اكتبوا|سأكتب|أكتب"),
    r"(?:(?:شيء|خيار|اسم|إجابة|جواب) )?(?:آخر|أخرى)|غير ذلك|مخصص|من اختياري|بنفسي|بنفسك",
    # ru, uk
    _around("ru", r"напишите|напиши|напишу|впишите|впиши|впишу|введите|введи|введу|напишіть|впишіть|введіть"),
    r"(?:(?:ваш|мой|ваш|я|сам) )?(?:свой|своё|свою|собственный|собственное|свій|своє|власний|власне)(?: (?:вариант|ответ|название|имя|варіант|відповідь|назва|ім'я))?",
    r"другое|другой(?: (?:вариант|ответ))?|другое (?:название|имя)|иное|что то (?:другое|ещё|иное)|"
    r"інше|інший(?: (?:варіант|відповідь))?|інша назва|щось інше",
    # hy
    _around("hy", r"գրեք|գրիր|կգրեմ|գրեմ"),
    r"այլ(?: (?:տարբերակ|բան|անուն))?|ուրիշ(?: (?:բան|տարբերակ))?|ինչ որ այլ բան|"
    r"(?:ձեր|իմ)(?: սեփական)? (?:տարբերակը|տարբերակ|անունը)|սեփական(?: (?:տարբերակ|անուն))?",
    # es, pt, it
    _around("es", r"escribe|escriba|escribid|escriban|escribo|escribiré|escreva|escreve|escrevo|escreverei|digite|"
                  r"digita|scrivi|scriva|scrivo|scriverò|inserisci|inserisca"),
    r"(?:el|la|o|a|il) (?:tuyo|tuya|seu|sua|tuo|tua)|(?:nombre|nome|opción|opção) (?:propio|propia|próprio|própria)",
    r"otr[oa]s?(?: (?:nombre|opción|cosa|respuesta))?|algo (?:más|diferente|distinto)|personalizad[oa]|"
    r"outr[oa]s?(?: (?:nome|opção|coisa|resposta))?|algo (?:diferente|mais)|"
    r"altr[oaie](?: (?:nome|opzione|risposta))?|qualcos'altro|qualcosa (?:d'altro|di diverso)|personalizzat[oa]",
    # fr
    _around("fr", r"écrivez|écris|j'écris|saisissez|saisis|tapez"),
    r"autres?(?: (?:chose|nom|option|réponse))?|quelque chose d'autre|personnalisée?|le (?:vôtre|mien|tien)",
    # de: an imperative, or an infinitive after words of its own ("Eigenen Namen eingeben"), never "Zum Schreiben"
    _around("de", r"schreib|schreibe|schreiben sie|gib|geben sie") + r"(?: ein)?",
    _around("de", r"schreiben|eingeben", need_before=True, after=0),
    r"andere[snr]?(?: (?:name|antwort|option))?|sonstige[s]?|benutzerdefiniert|etwas anderes|"
    r"eigene[nrs]?(?: (?:name|namen|antwort|eingabe|idee|vorschlag))?",
    # tr: the verb comes last ("Kendin yaz"); never "Yaz koleksiyonu"
    _around("tr", r"yazın|yazin|yaz|yazayım|yazacağım|yazarım|girin|gir", need_before=True, after=0),
    r"diğer(?: (?:seçenek|isim|ad|cevap))?|başka(?: bir)?(?: (?:şey|isim|ad|seçenek))?|"
    r"özel(?: (?:isim|ad|seçenek|cevap))?|kendi(?:m|n|niz)?(?: (?:isim|ismim|adım|ad|cevabım|seçeneğim))?",
)))


def write_own(option: dict) -> bool:
    """`option` means "write your own", "other", "custom" or "something else" (label or value, in any of our
    languages)."""
    for raw in (option.get("label") or "", (option.get("value") or "").replace("_", " ")):
        text = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", _fold_label(raw))
        text = _RECOMMENDED_WORD.sub(" ", text)
        text = " ".join(re.sub(r"[^\w']+", " ", text).split()).strip("'")
        if text and _WRITE_OWN.fullmatch(text):
            return True
    return False


def no_write_own(question: dict) -> dict | None:
    """`question` without "Write your own" options (write_own), and with `allow_custom` if it had one: the platform's
    own box is where the person writes. If the dropped option was recommended, the name question recommends "No name"
    (added if missing) and another the first option left. A name question left with fewer than two options gets "No
    name"; a question still left with fewer than two is not asked (None)."""
    options = [o for o in question["options"] if not write_own(o)]
    if len(options) == len(question["options"]):
        return question
    is_name = "name" in question["id"]
    log.info("questions.write_own_dropped id=%s n=%d", question["id"], len(question["options"]) - len(options))
    has_no_name = any(o["value"] == _NO_NAME["value"] for o in options)
    recommended = question["recommended"]
    if all(o["value"] != recommended for o in options):
        if is_name:
            if not has_no_name:
                options.append(dict(_NO_NAME))
                has_no_name = True
            recommended = _NO_NAME["value"]
        elif options:
            recommended = options[0]["value"]
    if len(options) < 2 and is_name and not has_no_name:
        options.append(dict(_NO_NAME))
    if len(options) < 2:
        log.info("questions.write_own_left_too_few id=%s", question["id"])
        return None
    return {**question, "options": options[:4], "recommended": recommended, "allow_custom": True}


def without_write_own(questions: list[dict]) -> list[dict]:
    return [q for q in map(no_write_own, questions) if q is not None]


# A question on what a shop sells, and an answer that names nothing ("A mix of things", "Various", "Everything").
_KINDS_QUESTION = re.compile(
    r"\b(?:what|which)\b.{0,30}\b(?:kinds?|types?|sorts?|categor\w*)\b|\b(?:what|which) things\b|\bwhat (?:do|will) you (?:sell|carry|offer)\b|"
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


def no_vague_kinds(question: dict) -> dict:
    """A question on what kinds of goods a shop sells never recommends a vague option ("A mix of things"): the
    person who keeps the recommendation would get made-up kinds. Such a question becomes ours (kinds_question:
    concrete kinds, "Skip" recommended, their own words), under the Planner's id; `localize` puts it in the person's
    language."""
    options = question["options"]
    chosen = next((o for o in options if o["value"] == question["recommended"]), None)
    if chosen is None or not _VAGUE.search(f"{chosen['label']} {chosen['value'].replace('_', ' ')}"):
        return question
    if not _KINDS_QUESTION.search(question["text"]) and not _VAGUE.search(chosen["label"]):
        return question
    log.info("questions.vague_recommendation id=%s", question["id"])
    return {**kinds_question("en"), "id": question["id"]}


# ---- a way to reply, book or come ---------------------------------------------------------------------------------
# A live party site told guests to "ask the host" and gave no way to: the request was detailed, so nothing was asked. When
# the site needs a contact or an address the request doesn't give, the details question is always asked, in words that
# say what it is for; if it is skipped, the closing message says so (agent/details.contact_line).

_ASKS_VISITORS = re.compile(
    r"\brsvp\b|\brepl(?:y|ies)\b|\breserv\w+|\bbook(?:ings?|ed)?\b(?! ?(?:s|shop|store|club))|\bappointments?\b|\bpre-?order\w*|\bto order\b|"
    r"\b(?:get in touch|contact (?:me|us)|let (?:me|us) know|hire me)\b|"
    r"ամրագր|գրանցվ|պատասխանե|احجز|حجز|تأكيد الحضور|للطلب|رزرو|نوبت|خبر (?:بدهند|بدن)|запис(?:ь|аться)|заброниров|бронь|ответить",
    re.I)
_REACH = re.compile(r"(?:t|telegram)\.me/\w|wa\.me/\d|instagram\.com/\w|(?:facebook|fb)\.com/\w|(?<![\w.@])@[A-Za-z][\w.]{2,}", re.I)


def gives_contact(text: str) -> bool:
    """`text` holds a phone number, an email, a username or a messaging link."""
    text = text or ""
    # Seven digits or more are a phone number; fewer, or a date, are not.
    phone = any(len(re.sub(r"\D", "", m.group(0))) >= 7 and not re.fullmatch(r"(?:\d{4}[-./]\d\d?[-./]\d\d?|\d\d?[-./]\d\d?[-./]\d{4})", m.group(0))
                for m in quality._PHONE.finditer(text))
    return phone or bool(quality._EMAIL.search(text) or _REACH.search(text))


def needed(planned: list[str], said: str) -> list[str]:
    """What the site can't do without and the person's words (`said`) don't give: the Planner's reading, which code
    corrects both ways for a contact. "contact", "address", in that order."""
    planned = {p.strip().lower() for p in planned}
    out = []
    if ("contact" in planned or _ASKS_VISITORS.search(said or "")) and not gives_contact(said):
        out.append("contact")
    return out + (["address"] if "address" in planned else [])


def with_contact_question(questions: list[dict], language: str, translated=None) -> list[dict]:
    """The questions with the details one asking how people reply or find the place; it is added when nothing else is
    asked. Keeping its recommendation is "I'll add them later": the site needs it."""
    [ours] = localize([{**DETAILS, "options": [dict(o) for o in DETAILS["options"]]}], language, translated)
    ours = {**ours, "text": i18n.text("contact", language, translated), "recommended": "later"}
    log.info("questions.contact_asked others=%d", len(questions))
    return [*(q for q in questions if q["id"] != DETAILS["id"]), ours]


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


# Everyday words a name made from a username adds or drops ("Openss Store", "Open Shop" from @openss).
_NAME_WORDS = {"shop", "store", "official", "online", "the", "my"}


def from_username(name: str, given: str) -> bool:
    """True when `name` is made from one of the person's usernames (handles), and the person never wrote it as a name
    outside the usernames and links. Without its everyday words (_NAME_WORDS), the name is a handle ("Openss Store"
    from @openss), or one starts with the other and the shorter has at least 4 letters ("Open Shop" from @openss)."""
    words = re.findall(r"[0-9a-z]+", unicodedata.normalize("NFKC", name or "").casefold())
    core = "".join(w for w in words if w not in _NAME_WORDS)
    if len(core) < 3 or not any(_same_or_prefix(core, h) for h in handles(given)):
        return False
    return not _named_in(_without_handles(given), name)


def _same_or_prefix(a: str, b: str) -> bool:
    short, long_ = sorted((a, b), key=len)
    return a == b or (len(short) >= 4 and long_.startswith(short))


# A name option the Planner explains by a username ("matches your Telegram handle") is made from one.
_ABOUT_USERNAME = re.compile(
    r"user\s?names?|\bhandles?\b|\bnick\s?names?|telegram|whats\s?app|instagram|\binsta\b|"
    r"نام کاربری|یوزرنیم|آیدی|تلگرام|واتس\s?[اآ]?[پب]|اینستا|اسم المستخدم|تيليجرام|واتساب|انستغرام|"
    r"юзернейм|\bник(?:нейм)?\b|имя пользователя|телеграм|ватсап|инстаграм", re.I)


def about_username(option: dict) -> bool:
    return bool(_ABOUT_USERNAME.search(option.get("description") or ""))


def _without_handles(text: str) -> str:
    return _HANDLE.sub(" ", _URL.sub(" ", text or ""))


def without_brand_options(questions: list[dict], given: str) -> list[dict]:
    """The name question's options without platform-brand names the Planner made up, names made from a username of
    the person's, and names the Planner explains by a username ("matches your Telegram handle"); a question left with
    fewer than two gets the "No name" option."""
    out = []
    for q in questions:
        if "name" not in q["id"]:
            out.append(q)
            continue
        options = [o for o in q["options"] if o.get("value") == _NO_NAME["value"]
                   or (brand_free([o["label"]], given) and (not about_username(o) or _named_in(given, o["label"])))]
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
    """Our own questions (`name`, `details`, the kinds of goods) in the person's language; the Planner's stay as
    written."""
    out = []
    for q in questions:
        if is_ours_on_kinds(q):  # ours, maybe in place of a question of the Planner's
            q = {**kinds_question(language, translated), "id": q["id"]}
        if q["id"] not in ("name", "details"):
            out.append(q)
            continue
        key = q["id"]
        if key == "name" and q["text"] != NAME_TEXT:
            # The Planner's own name question: already in the person's words, but a "No name" we added.
            out.append({**q, "options": [
                {**o, "label": i18n.text("name.no_name", language, translated),
                 "description": i18n.text("name.no_name.d", language, translated)}
                if o["value"] == _NO_NAME["value"] and o["label"] == _NO_NAME["label"] else o
                for o in q["options"]]})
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
    """One {"id", "question", "answer", "own"} per question, and the chosen option's "value" when not "own". Raises
    ValueError with a short reason.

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
            resolved.append({"id": q["id"], "question": q["text"], "answer": option["label"], "own": False,
                             "value": option["value"]})
            continue
        if not isinstance(given, str) or not given.strip() or len(given) > MAX_ANSWER_CHARS:
            raise ValueError(f"answer to {q['id']} must be 1 to {MAX_ANSWER_CHARS} characters")
        if given in options:
            resolved.append({"id": q["id"], "question": q["text"], "answer": options[given]["label"], "own": False,
                             "value": given})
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


# ---- a shop asks what it sells, in the first questions -----------------------------------------------------------
# A live build was asked what it sells, kept "A mix of things", and showed one laptop photo and three lines of filler.
# When a shop's request names no goods, the first questions always hold one on the kinds of goods (the Planner's, or
# ours: with_kinds_question), in the person's language, with concrete kinds, "Skip" or their own words. There is never
# a second round of questions: the platform can't answer one. A vague answer or a skip builds at once, the grid from
# general shop photos, with no kinds named (agent/pipeline.py).

KINDS_ID = "kinds"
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
    "Everything"), or "Skip" (an option of ours) chosen without words."""
    text = " ".join((answer or "").split())
    if not text:
        return True
    folded = text.casefold()
    if any(folded == i18n.text("kinds.skip", code).casefold() for code in i18n.TEXTS) or folded == "write your own":
        return True
    if not _VAGUE.search(text):
        return False
    rest = _VAGUE.sub(" ", text)
    words = [w.casefold() for w in re.findall(r"[^\W\d_]{2,}", rest)]
    return not [w for w in words if w not in _FILLER]


def kinds_answer(answers: list[dict]) -> str | None:
    """The person's answer on the kinds of goods they sell (the last, if asked twice); None when never asked. On our
    question, a chosen kind is its label ("Home decor & gifts") and "Skip" is no answer ("")."""
    found = None
    for a in answers or []:
        if a.get("id") == KINDS_ID or _KINDS_QUESTION.search(a.get("question", "")) or _KINDS_ID.search(a.get("id", "")):
            found = "" if not a.get("own") and a.get("value") == SKIP else a.get("answer", "")
    return found


def chosen_kind(answer: dict) -> bool:
    """`answer` is one of the concrete kinds on our question ("Home decor & gifts"): a named kind, and a tile caption."""
    return not answer.get("own") and answer.get("value") in KIND_OPTIONS


def kinds_skipped(answers: list[dict]) -> bool:
    """The person was asked what they sell and named nothing (Skip, a vague option, or vague words of their own)."""
    answer = kinds_answer(answers)
    return answer is not None and vague_kinds(answer)


def asks_kinds(question: dict) -> bool:
    """`question` asks what kinds of goods are sold (ours or the Planner's)."""
    return (question["id"] == KINDS_ID or is_ours_on_kinds(question) or bool(_KINDS_QUESTION.search(question["text"]))
            or bool(_KINDS_ID.search(question["id"])))


def is_ours_on_kinds(question: dict) -> bool:
    return [o["value"] for o in question["options"]] == [*KIND_OPTIONS, SKIP]


def with_kinds_question(questions: list[dict], language: str, translated=None) -> list[dict]:
    """The first questions of a shop whose request names no goods, holding one on the kinds of goods: the Planner's
    if it asked one, else ours, after the name question and before the details question (the last). A Planner
    question of its own gives way when the set is full; with no questions at all, ours and the details question."""
    if any(asks_kinds(q) for q in questions):
        return questions
    names = [q for q in questions if "name" in q["id"]]
    others = [q for q in questions if q["id"] != DETAILS["id"] and "name" not in q["id"]]
    asked = [*names, kinds_question(language, translated), *others][: MAX_QUESTIONS - 1]
    details = localize([{**DETAILS, "options": [dict(o) for o in DETAILS["options"]]}], language, translated)
    log.info("questions.kinds_added dropped=%d", len(names) + 1 + len(others) - len(asked))
    return [*asked, *details]


# The concrete kinds offered on our question (option value -> i18n key), each in every language of i18n.TEXTS: three,
# with "Skip", fill the contract's 4 options. There is no "Write your own" option: `allow_custom` already gives the
# person a box for their own words, and an option of that name, recommended and with no box, showed "Write your own"
# twice in a live chat.
KIND_OPTIONS = {"home_gifts": "kinds.home", "clothes": "kinds.clothes", "beauty": "kinds.beauty"}
SKIP = "skip"


def kinds_question(language: str, translated=None) -> dict:
    """Our question on the kinds of goods, in the person's language: three concrete kinds, "Skip" (recommended: the
    person who keeps it gets general shop photos) and their own words (`allow_custom`)."""
    kinds = [{"value": value, "label": i18n.text(key, language), "description": ""} for value, key in KIND_OPTIONS.items()]
    return {
        "id": KINDS_ID,
        "text": i18n.text("kinds.again", language, translated),
        "options": [
            *kinds,
            {"value": SKIP, "label": i18n.text("kinds.skip", language, translated),
             "description": i18n.text("kinds.skip.d", language, translated)},
        ],
        "recommended": SKIP,
        "allow_custom": True,
    }
