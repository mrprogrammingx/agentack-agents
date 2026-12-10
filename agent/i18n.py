"""The few sentences the service writes itself (not the models), in the language the person writes in.

Every language works:
1. the service's own texts below, for the common languages (checked by people, always preferred);
2. otherwise the Planner's translation of the same sentences (`MasterPlan.interface_texts`), each
   checked for length; a missing or too-long one falls back to English;
3. otherwise English.
The language is the Planner's `request_language`, corrected by the letters of the message where they
are unambiguous (Armenian letters are Armenian; Persian letters such as پ or ی are Persian unless the
Planner names another language written with them, such as Urdu). Option values never
change, only what the person reads.
"""

import re

from agent.schemas import InterfaceTexts

# Our key -> (InterfaceTexts field, max characters: the API contract's limit for where it is shown).
FIELDS: dict[str, tuple[str, int]] = {
    "name": ("name_question", 120),
    "details": ("details_question", 120),
    "details.none": ("details_none", 60),
    "details.none.d": ("details_none_note", 160),
    "details.later": ("details_later", 60),
    "details.later.d": ("details_later_note", 160),
    "name.no_name": ("no_name", 60),
    "name.no_name.d": ("no_name_note", 160),
    "refused": ("refused", 300),
}

TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "name": "What is the name of your business or project? It appears on the site.",
        "details": "Anything to show on your site? WhatsApp or phone, address, opening hours… (shown publicly)",
        "details.none": "Nothing to add",
        "details.none.d": "The site leaves these details out.",
        "details.later": "I'll add them later",
        "details.later.d": "Send them in this chat any time.",
        "name.no_name": "No name",
        "name.no_name.d": "The site uses a short description instead.",
        "refused": "This site can't be built: it looks like it could be used to trick people, "
        "for example a fake login, payment or official page.",
    },
    "fa": {
        "name": "نام کسب‌وکار یا پروژهٔ شما چیست؟ این نام در سایت نمایش داده می‌شود.",
        "details": "چه اطلاعاتی در سایت نمایش داده شود؟ واتساپ یا تلفن، نشانی، ساعات کاری… (برای همه قابل مشاهده است)",
        "details.none": "چیزی اضافه نمی‌کنم",
        "details.none.d": "این اطلاعات در سایت نمی‌آید.",
        "details.later": "بعداً اضافه می‌کنم",
        "details.later.d": "هر وقت خواستید در همین گفتگو بفرستید.",
        "name.no_name": "بدون نام",
        "name.no_name.d": "سایت به‌جای نام، یک توضیح کوتاه نشان می‌دهد.",
        "refused": "این سایت ساخته نمی‌شود: ممکن است برای فریب دیگران استفاده شود، "
        "مثلاً صفحهٔ ورود، پرداخت یا صفحهٔ رسمیِ جعلی.",
    },
    "ar": {
        "name": "ما اسم نشاطك التجاري أو مشروعك؟ سيظهر على الموقع.",
        "details": "ماذا نعرض على موقعك؟ واتساب أو هاتف، العنوان، ساعات العمل… (يظهر للجميع)",
        "details.none": "لا شيء لإضافته",
        "details.none.d": "لن يعرض الموقع هذه التفاصيل.",
        "details.later": "سأضيفها لاحقًا",
        "details.later.d": "أرسلها في هذه المحادثة في أي وقت.",
        "name.no_name": "بدون اسم",
        "name.no_name.d": "يستخدم الموقع وصفًا قصيرًا بدلًا من الاسم.",
        "refused": "لا يمكن إنشاء هذا الموقع: يبدو أنه قد يُستخدم لخداع الناس، "
        "مثل صفحة تسجيل دخول أو دفع أو صفحة رسمية مزيفة.",
    },
    "ru": {
        "name": "Как называется ваш бизнес или проект? Название будет на сайте.",
        "details": "Что показать на сайте? WhatsApp или телефон, адрес, часы работы… (видно всем)",
        "details.none": "Нечего добавить",
        "details.none.d": "Сайт обойдётся без этих данных.",
        "details.later": "Добавлю позже",
        "details.later.d": "Пришлите их в этот чат в любое время.",
        "name.no_name": "Без названия",
        "name.no_name.d": "Вместо названия на сайте будет короткое описание.",
        "refused": "Этот сайт нельзя создать: его можно использовать для обмана людей, "
        "например как поддельную страницу входа, оплаты или официальную страницу.",
    },
    "uk": {
        "name": "Як називається ваш бізнес або проєкт? Назва буде на сайті.",
        "details": "Що показати на сайті? WhatsApp або телефон, адреса, години роботи… (видно всім)",
        "details.none": "Нічого додати",
        "details.none.d": "Сайт обійдеться без цих даних.",
        "details.later": "Додам пізніше",
        "details.later.d": "Надішліть їх у цей чат будь-коли.",
        "name.no_name": "Без назви",
        "name.no_name.d": "Замість назви на сайті буде короткий опис.",
        "refused": "Цей сайт не можна створити: його можна використати для обману людей, "
        "наприклад як підроблену сторінку входу, оплати чи офіційну сторінку.",
    },
    "hy": {
        "name": "Ինչպե՞ս է կոչվում ձեր բիզնեսը կամ նախագիծը։ Անունը կերևա կայքում։",
        "details": "Ի՞նչ ցույց տալ կայքում։ WhatsApp կամ հեռախոս, հասցե, աշխատանքային ժամեր… (տեսանելի է բոլորին)",
        "details.none": "Ավելացնելու բան չկա",
        "details.none.d": "Կայքում այս տվյալները չեն լինի։",
        "details.later": "Կավելացնեմ ավելի ուշ",
        "details.later.d": "Ուղարկեք դրանք այս զրույցում ցանկացած պահի։",
        "name.no_name": "Առանց անվան",
        "name.no_name.d": "Անվան փոխարեն կայքում կլինի կարճ նկարագրություն։",
        "refused": "Այս կայքը հնարավոր չէ ստեղծել. այն կարող է օգտագործվել մարդկանց խաբելու համար, "
        "օրինակ՝ որպես կեղծ մուտքի, վճարման կամ պաշտոնական էջ։",
    },
    "es": {
        "name": "¿Cómo se llama tu negocio o proyecto? Aparecerá en el sitio.",
        "details": "¿Qué mostramos en tu sitio? WhatsApp o teléfono, dirección, horario… (visible para todos)",
        "details.none": "Nada que añadir",
        "details.none.d": "El sitio no mostrará estos datos.",
        "details.later": "Los añadiré más tarde",
        "details.later.d": "Envíalos en este chat cuando quieras.",
        "name.no_name": "Sin nombre",
        "name.no_name.d": "El sitio usa una breve descripción en su lugar.",
        "refused": "No se puede crear este sitio: parece que podría usarse para engañar a la gente, "
        "por ejemplo una página falsa de inicio de sesión, de pago u oficial.",
    },
    "fr": {
        "name": "Quel est le nom de votre entreprise ou projet ? Il apparaîtra sur le site.",
        "details": "Que montrer sur votre site ? WhatsApp ou téléphone, adresse, horaires… (visible par tous)",
        "details.none": "Rien à ajouter",
        "details.none.d": "Le site n'affichera pas ces informations.",
        "details.later": "Je les ajouterai plus tard",
        "details.later.d": "Envoyez-les dans cette discussion quand vous voulez.",
        "name.no_name": "Sans nom",
        "name.no_name.d": "Le site affiche une courte description à la place.",
        "refused": "Ce site ne peut pas être créé : il pourrait servir à tromper des gens, "
        "par exemple une fausse page de connexion, de paiement ou officielle.",
    },
    "de": {
        "name": "Wie heißt Ihr Unternehmen oder Projekt? Der Name erscheint auf der Website.",
        "details": "Was soll auf der Website stehen? WhatsApp oder Telefon, Adresse, Öffnungszeiten… (öffentlich sichtbar)",
        "details.none": "Nichts hinzuzufügen",
        "details.none.d": "Die Website zeigt diese Angaben nicht.",
        "details.later": "Ich ergänze sie später",
        "details.later.d": "Schicken Sie sie jederzeit in diesem Chat.",
        "name.no_name": "Ohne Namen",
        "name.no_name.d": "Die Website zeigt stattdessen eine kurze Beschreibung.",
        "refused": "Diese Website kann nicht erstellt werden: Sie könnte dazu dienen, Menschen zu täuschen, "
        "zum Beispiel als gefälschte Anmelde-, Zahlungs- oder offizielle Seite.",
    },
    "pt": {
        "name": "Qual é o nome do seu negócio ou projeto? Ele aparecerá no site.",
        "details": "O que mostrar no seu site? WhatsApp ou telefone, endereço, horário… (visível para todos)",
        "details.none": "Nada a acrescentar",
        "details.none.d": "O site não mostrará esses dados.",
        "details.later": "Vou adicionar depois",
        "details.later.d": "Envie-os neste chat quando quiser.",
        "name.no_name": "Sem nome",
        "name.no_name.d": "O site usa uma breve descrição no lugar do nome.",
        "refused": "Não é possível criar este site: parece que poderia ser usado para enganar pessoas, "
        "por exemplo uma página falsa de login, de pagamento ou oficial.",
    },
    "it": {
        "name": "Come si chiama la tua attività o il tuo progetto? Apparirà sul sito.",
        "details": "Cosa mostriamo sul sito? WhatsApp o telefono, indirizzo, orari… (visibile a tutti)",
        "details.none": "Niente da aggiungere",
        "details.none.d": "Il sito non mostrerà questi dati.",
        "details.later": "Li aggiungerò più tardi",
        "details.later.d": "Inviali in questa chat quando vuoi.",
        "name.no_name": "Senza nome",
        "name.no_name.d": "Il sito usa una breve descrizione al posto del nome.",
        "refused": "Questo sito non può essere creato: potrebbe servire a ingannare le persone, "
        "per esempio una falsa pagina di accesso, di pagamento o ufficiale.",
    },
    "tr": {
        "name": "İşletmenizin veya projenizin adı nedir? Sitede görünecek.",
        "details": "Sitede ne gösterelim? WhatsApp veya telefon, adres, çalışma saatleri… (herkese açık)",
        "details.none": "Eklenecek bir şey yok",
        "details.none.d": "Site bu bilgileri göstermez.",
        "details.later": "Sonra eklerim",
        "details.later.d": "İstediğiniz zaman bu sohbete gönderin.",
        "name.no_name": "İsimsiz",
        "name.no_name.d": "Site, isim yerine kısa bir açıklama kullanır.",
        "refused": "Bu site oluşturulamaz: insanları kandırmak için kullanılabilir, "
        "örneğin sahte bir giriş, ödeme veya resmî sayfa olarak.",
    },
}

_ARMENIAN = re.compile(r"[Ա-֏]")
# Letters Persian uses and Arabic does not (Arabic writes ي and ك, Persian ی and ک).
_PERSIAN_ONLY = re.compile(r"[پچژگیک]")
# Other languages written in Arabic letters, which use some of those letters too: trust their code.
_OTHER_ARABIC_SCRIPT = {"ur", "ps", "ku", "ckb", "sd", "ug", "bal"}
_ARABIC_SCRIPT = re.compile(r"[؀-ۿﭐ-﷿ﹰ-﻿]")
_CYRILLIC = re.compile(r"[Ѐ-ӿ]")
_CODE = re.compile(r"[a-z]{2,3}")


def resolve_language(request: str, request_language: str = "", plan_language: str = "") -> str:
    """The language the person writes in: the Planner's code, corrected by unambiguous letters."""
    code = (request_language or "").strip().lower().replace("_", "-").split("-")[0]
    code = code if _CODE.fullmatch(code) else ""
    text = request or ""
    if _ARMENIAN.search(text):
        return "hy"
    if _ARABIC_SCRIPT.search(text):
        if code in _OTHER_ARABIC_SCRIPT:
            return code
        if _PERSIAN_ONLY.search(text):
            return "fa"
        return code if code not in ("", "en") else "ar"
    if _CYRILLIC.search(text):
        return code if code not in ("", "en") else "ru"
    if code:
        return code
    fallback = (plan_language or "").strip().lower()[:2]
    return fallback if _CODE.fullmatch(fallback) else "en"


def text(key: str, language: str, translated: InterfaceTexts | None = None) -> str:
    """Our own text in `language`, else the Planner's translation if usable, else English."""
    own = TEXTS.get(language, {}).get(key)
    if own:
        return own
    if translated is not None and language != "en":
        field, limit = FIELDS[key]
        value = " ".join(str(getattr(translated, field, "") or "").split())
        if value and len(value) <= limit and "<" not in value:
            return value
    return TEXTS["en"][key]


def planner_instructions() -> str:
    """The Planner's part: name the person's language and translate our sentences into it."""
    lines = "\n".join(f"- `{field}`: {TEXTS['en'][key]}" for key, (field, _limit) in FIELDS.items())
    return (
        "\n## The person's language\n"
        "Set `request_language` to the ISO 639-1 code of the language the person wrote their request in "
        "(this can differ from the site's `language`). Then fill `interface_texts` with these sentences "
        "translated naturally into that language, keeping their meaning and staying short (questions at "
        "most 120 characters, button labels at most 60, notes at most 160). For English, copy them as they are.\n"
        + lines + "\n"
    )
