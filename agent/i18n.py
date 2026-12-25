"""The few sentences the service writes itself (not the models), in the language the person writes in.

Every language works:
1. the service's own texts below, for the common languages (checked by people, always preferred);
2. otherwise the Planner's translation of the same sentences (`MasterPlan.interface_texts`), each
   checked for length; a missing or too-long one falls back to English;
3. otherwise English.
The language is the Planner's `request_language`, corrected by the letters of the message where they
are unambiguous (Armenian letters are Armenian; Persian letters such as پ or ی are Persian unless the
Planner names another language written with them, such as Urdu; Latin letters only, with at least
ENGLISH_HITS different common English words, are English, so Finglish stays Persian). Option values never
change, only what the person reads.
"""

import re
import unicodedata

from agent.design.fonts import script_for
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
    "kinds.again": ("kinds_question", 120),
    "kinds.skip": ("kinds_skip", 60),
    "kinds.skip.d": ("kinds_skip_note", 160),
    "contact": ("contact_question", 120),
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
        "kinds.home": "Home decor & gifts",
        "kinds.clothes": "Clothes & accessories",
        "kinds.beauty": "Beauty & personal care",
        "kinds.again": "Which things do you sell? For example: candles, ceramics, phone accessories, kids' clothes.",
        "kinds.skip": "Skip",
        "kinds.skip.d": "The site shows general shop photos instead.",
        "contact": "How can people reply or find you? Phone, WhatsApp, Telegram, email, address… (shown publicly)",
        "progress.checking": "Checking the site…",
        "progress.fixing": "Fixing a few details…",
        "menu": "Menu",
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
        "kinds.home": "دکوراسیون خانه و هدیه",
        "kinds.clothes": "لباس و اکسسوری",
        "kinds.beauty": "آرایشی و بهداشتی",
        "kinds.again": "چه چیزهایی می‌فروشید؟ مثلاً: شمع، سفال، لوازم جانبی موبایل، لباس بچه.",
        "kinds.skip": "رد شدن",
        "kinds.skip.d": "سایت به‌جای آن عکس‌های کلی فروشگاه را نشان می‌دهد.",
        "contact": "مردم چطور جواب بدهند یا پیدایتان کنند؟ تلفن، واتساپ، تلگرام، ایمیل، نشانی… (برای همه قابل مشاهده است)",
        "progress.checking": "در حال بررسی سایت…",
        "progress.fixing": "در حال درست کردن چند جزئیات…",
        "menu": "منو",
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
        "kinds.home": "ديكور المنزل والهدايا",
        "kinds.clothes": "ملابس وإكسسوارات",
        "kinds.beauty": "التجميل والعناية الشخصية",
        "kinds.again": "ما الأشياء التي تبيعها؟ مثلاً: شموع، خزف، إكسسوارات الهاتف، ملابس أطفال.",
        "kinds.skip": "تخطٍّ",
        "kinds.skip.d": "يعرض الموقع صوراً عامة للمتجر بدلاً من ذلك.",
        "contact": "كيف يردّ عليك الناس أو يصلون إليك؟ هاتف، واتساب، تيليجرام، بريد، عنوان… (يظهر للجميع)",
        "progress.checking": "نراجع الموقع…",
        "progress.fixing": "نصلح بعض التفاصيل…",
        "menu": "القائمة",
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
        "kinds.home": "Декор для дома и подарки",
        "kinds.clothes": "Одежда и аксессуары",
        "kinds.beauty": "Красота и уход",
        "kinds.again": "Что вы продаёте? Например: свечи, керамику, аксессуары для телефонов, детскую одежду.",
        "kinds.skip": "Пропустить",
        "kinds.skip.d": "На сайте будут общие фото магазина.",
        "contact": "Как людям ответить вам или найти вас? Телефон, WhatsApp, Telegram, почта, адрес… (видно всем)",
        "progress.checking": "Проверяем сайт…",
        "progress.fixing": "Исправляем несколько мелочей…",
        "menu": "Меню",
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
        "kinds.home": "Декор для дому й подарунки",
        "kinds.clothes": "Одяг і аксесуари",
        "kinds.beauty": "Краса й догляд",
        "kinds.again": "Що ви продаєте? Наприклад: свічки, кераміку, аксесуари для телефонів, дитячий одяг.",
        "kinds.skip": "Пропустити",
        "kinds.skip.d": "На сайті будуть загальні фото магазину.",
        "contact": "Як людям відповісти вам або знайти вас? Телефон, WhatsApp, Telegram, пошта, адреса… (видно всім)",
        "progress.checking": "Перевіряємо сайт…",
        "progress.fixing": "Виправляємо кілька дрібниць…",
        "menu": "Меню",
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
        "kinds.home": "Տան դեկոր և նվերներ",
        "kinds.clothes": "Հագուստ և աքսեսուարներ",
        "kinds.beauty": "Գեղեցկություն և խնամք",
        "kinds.again": "Ի՞նչ եք վաճառում։ Օրինակ՝ մոմեր, կերամիկա, հեռախոսի աքսեսուարներ, մանկական հագուստ։",
        "kinds.skip": "Բաց թողնել",
        "kinds.skip.d": "Կայքը ցույց կտա խանութի ընդհանուր լուսանկարներ։",
        "contact": "Ինչպե՞ս մարդիկ պատասխանեն կամ գտնեն ձեզ։ Հեռախոս, WhatsApp, Telegram, էլ. փոստ, հասցե… (տեսանելի է բոլորին)",
        "progress.checking": "Ստուգում ենք կայքը…",
        "progress.fixing": "Ուղղում ենք մի քանի մանրուք…",
        "menu": "Ընտրացանկ",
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
        "kinds.home": "Decoración y regalos",
        "kinds.clothes": "Ropa y accesorios",
        "kinds.beauty": "Belleza y cuidado personal",
        "kinds.again": "¿Qué cosas vendes? Por ejemplo: velas, cerámica, accesorios para móvil, ropa infantil.",
        "kinds.skip": "Omitir",
        "kinds.skip.d": "El sitio muestra fotos generales de tienda.",
        "contact": "¿Cómo pueden responderte o encontrarte? Teléfono, WhatsApp, Telegram, correo, dirección… (visible para todos)",
        "progress.checking": "Revisando el sitio…",
        "progress.fixing": "Arreglando algunos detalles…",
        "menu": "Menú",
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
        "kinds.home": "Déco maison et cadeaux",
        "kinds.clothes": "Vêtements et accessoires",
        "kinds.beauty": "Beauté et soins",
        "kinds.again": "Que vendez-vous ? Par exemple : bougies, céramique, accessoires de téléphone, vêtements d'enfant.",
        "kinds.skip": "Passer",
        "kinds.skip.d": "Le site montre des photos générales de boutique.",
        "contact": "Comment vous répondre ou vous trouver ? Téléphone, WhatsApp, Telegram, e-mail, adresse… (visible par tous)",
        "progress.checking": "Vérification du site…",
        "progress.fixing": "Quelques détails à corriger…",
        "menu": "Menu",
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
        "kinds.home": "Wohndeko & Geschenke",
        "kinds.clothes": "Kleidung & Accessoires",
        "kinds.beauty": "Beauty & Körperpflege",
        "kinds.again": "Was verkaufen Sie? Zum Beispiel: Kerzen, Keramik, Handyzubehör, Kinderkleidung.",
        "kinds.skip": "Überspringen",
        "kinds.skip.d": "Die Seite zeigt allgemeine Ladenfotos.",
        "contact": "Wie kann man Ihnen antworten oder Sie finden? Telefon, WhatsApp, Telegram, E-Mail, Adresse… (öffentlich)",
        "progress.checking": "Die Website wird geprüft…",
        "progress.fixing": "Ein paar Details werden verbessert…",
        "menu": "Menü",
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
        "kinds.home": "Decoração e presentes",
        "kinds.clothes": "Roupas e acessórios",
        "kinds.beauty": "Beleza e cuidados pessoais",
        "kinds.again": "O que você vende? Por exemplo: velas, cerâmica, acessórios para celular, roupa infantil.",
        "kinds.skip": "Pular",
        "kinds.skip.d": "O site mostra fotos gerais de loja.",
        "contact": "Como as pessoas respondem ou encontram você? Telefone, WhatsApp, Telegram, e-mail, endereço… (visível a todos)",
        "progress.checking": "Verificando o site…",
        "progress.fixing": "Ajustando alguns detalhes…",
        "menu": "Menu",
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
        "kinds.home": "Arredo casa e regali",
        "kinds.clothes": "Abbigliamento e accessori",
        "kinds.beauty": "Bellezza e cura della persona",
        "kinds.again": "Cosa vendi? Per esempio: candele, ceramiche, accessori per telefono, abbigliamento per bambini.",
        "kinds.skip": "Salta",
        "kinds.skip.d": "Il sito mostra foto generiche del negozio.",
        "contact": "Come possono risponderti o trovarti? Telefono, WhatsApp, Telegram, email, indirizzo… (visibile a tutti)",
        "progress.checking": "Controllo del sito…",
        "progress.fixing": "Sistemiamo qualche dettaglio…",
        "menu": "Menu",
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
        "kinds.home": "Ev dekorasyonu ve hediyelik",
        "kinds.clothes": "Giyim ve aksesuar",
        "kinds.beauty": "Güzellik ve kişisel bakım",
        "kinds.again": "Neler satıyorsunuz? Örneğin: mum, seramik, telefon aksesuarı, çocuk giyimi.",
        "kinds.skip": "Geç",
        "kinds.skip.d": "Site bunun yerine genel mağaza fotoğrafları gösterir.",
        "contact": "İnsanlar size nasıl yanıt versin ya da ulaşsın? Telefon, WhatsApp, Telegram, e-posta, adres… (herkese açık)",
        "progress.checking": "Site kontrol ediliyor…",
        "progress.fixing": "Birkaç ayrıntı düzeltiliyor…",
        "menu": "Menü",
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
# English grammar words that a Persian or Armenian writer of Latin letters doesn't borrow: no "website", "shop",
# "order" or "to" (Finglish "you", "in"), and none that is an everyday word of another Latin-script language
# ("a", "in", "on", "me", "is", "of"). The English names of languages count too ("in Persian"): Finglish says
# "farsi". Finglish ("salam, ye website baraye shop am mikham") has none of them.
ENGLISH_WORDS = frozenset({
    "the", "my", "our", "your", "please", "for", "and", "with", "i", "i'm", "want", "would", "like", "need",
    "should", "can", "could", "people", "be", "able", "have", "has", "this", "that", "they", "we", "you", "from",
    "about", "which", "what", "english", "understand", "don't", "not", "just", "some",
    "persian", "armenian", "russian", "ukrainian", "arabic", "turkish", "spanish", "french", "german", "italian",
    "portuguese",
})
ENGLISH_HITS = 3  # different words of ENGLISH_WORDS that make a Latin-letters message English
_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?")


def code_of(language: str) -> str:
    """"fa-IR" -> "fa"; "" for anything that is not a language code."""
    code = (language or "").strip().lower().replace("_", "-").split("-")[0]
    return code if _CODE.fullmatch(code) else ""


def latin_only(text: str) -> bool:
    """True if `text` has letters and every one of them is Latin."""
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and all(unicodedata.name(c, "").startswith("LATIN") for c in letters)


def is_english(text: str) -> bool:
    """Latin letters only, with at least ENGLISH_HITS different common English words."""
    text = (text or "").replace("’", "'")
    if not latin_only(text):
        return False
    return len({w.casefold() for w in _WORD.findall(text)} & ENGLISH_WORDS) >= ENGLISH_HITS


def evident_language(text: str) -> str:
    """The language the letters alone make plain ("" when they don't): hy, fa (Persian letters), ar, ru
    (Cyrillic) or en (Latin letters with clear English). Never a guess between languages of one script."""
    text = text or ""
    if _ARMENIAN.search(text):
        return "hy"
    if _ARABIC_SCRIPT.search(text):
        return "fa" if _PERSIAN_ONLY.search(text) else "ar"
    if _CYRILLIC.search(text):
        return "ru"
    return "en" if is_english(text) else ""


def written_in_other(text: str, code: str) -> bool:
    """True if the letters of `text` plainly belong to another language than `code`: another script, or clear
    English for a language that is not English. A name or text the letters don't settle is never "other"."""
    seen = evident_language(text)
    if not seen:
        return False
    if seen == "en" or code_of(code) == "en":
        return seen != code_of(code)
    return script_for(seen).name != script_for(code).name


# Language names in English and in their own script (and "English" in the languages people write in), for
# "make the site in Persian", "به فارسی", "english please".
LANGUAGE_NAMES: dict[str, tuple[str, ...]] = {
    "en": ("english", "inglés", "ingles", "inglês", "anglais", "englisch", "inglese", "ingilizce", "engelisi",
           "englisi", "انگلیسی", "الإنجليزية", "الانجليزية", "إنجليزي", "انجليزي", "английский", "английском",
           "англійська", "англійською", "անգլերեն"),
    "fa": ("persian", "farsi", "فارسی", "پارسی", "الفارسية", "персидский", "фарси", "պարսկերեն"),
    "hy": ("armenian", "հայերեն", "ارمنی", "الأرمنية", "армянский", "армянском"),
    "ru": ("russian", "русский", "русском", "روسی", "الروسية", "ռուսերեն"),
    "uk": ("ukrainian", "українська", "українською", "украинский"),
    "ar": ("arabic", "العربية", "عربی", "عربي", "арабский", "արաբերեն"),
    "tr": ("turkish", "türkçe", "turkce", "ترکی", "турецкий"),
    "es": ("spanish", "español", "espanol", "اسپانیایی"),
    "fr": ("french", "français", "francais", "فرانسوی"),
    "de": ("german", "deutsch", "آلمانی"),
    "pt": ("portuguese", "português", "portugues"),
    "it": ("italian", "italiano"),
}
# A name as a whole word; in Arabic script it may carry و، ب or ال in front ("بالعربية", "وفارسی").
_NAME_RES = {
    code: re.compile(r"(?<![^\W\d_])(?:و|ب|بال|ال)?(?:" + "|".join(map(re.escape, names)) + r")(?!\w)", re.IGNORECASE)
    for code, names in LANGUAGE_NAMES.items()
}


def named_languages(text: str) -> list[str]:
    """The codes of the languages `text` names, in the order it names them."""
    found = [(m.start(), code) for code, pattern in _NAME_RES.items() if (m := pattern.search(text or ""))]
    return [code for _start, code in sorted(found)]


# An explicit request for a language, not just its name ("Persian rugs", "Armenian restaurant"): a word asking
# for it in front ("in Persian", "به فارسی", "на русском", "en español", "auf Deutsch") or a word after it
# ("Persian site", "فارسی باشد", "русский сайт", "Türkçe olsun"). Arabic joins ب and Armenian -ով to the name.
# Never "<language> language": "Persian language classes", "Armenian language school" name a subject.
_ASK_BEFORE = (r"(?:in|into|en|em|auf|на|به(?:\s+زبان)?|باللغة|بلغة)\s+")
_ASK_AFTER = (r"\s+(?:site|website|version|باشد|باشه|باشن|سایت|نسخه|сайт|версия|версию|сайті|olsun|"
              r"sitesi|sitio|página|versión|seite|sito|versione|կայք|տարբերակ)(?!\w)")


def _requested(names: tuple[str, ...]) -> re.Pattern:
    name = "(?:" + "|".join(map(re.escape, names)) + ")"
    return re.compile(
        rf"(?<!\w)(?:{_ASK_BEFORE}{name}(?!\w)|ب{name}(?!\w)|{name}(?:ով(?!\w)|{_ASK_AFTER}))",
        re.IGNORECASE,
    )


_REQUESTED_RES = {code: _requested(names) for code, names in LANGUAGE_NAMES.items()}


def requested_languages(text: str) -> list[str]:
    """The codes of the languages `text` explicitly asks for, in the order it asks: "in Persian", "به فارسی",
    "Persian website". Naming one ("We sell Persian rugs") is not asking for it."""
    found = [(m.start(), code) for code, pattern in _REQUESTED_RES.items() if (m := pattern.search(text or ""))]
    return [code for _start, code in sorted(found)]


def resolve_language(request: str, request_language: str = "", plan_language: str = "") -> str:
    """The language the person writes in: the Planner's code, corrected by unambiguous letters."""
    code = code_of(request_language)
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
    if is_english(text):
        return "en"
    if code:
        return code
    fallback = (plan_language or "").strip().lower()[:2]
    return fallback if _CODE.fullmatch(fallback) else "en"


def text(key: str, language: str, translated: InterfaceTexts | None = None) -> str:
    """Our own text in `language`, else the Planner's translation if usable, else English."""
    own = TEXTS.get(language, {}).get(key)
    if own:
        return own
    if translated is not None and language != "en" and key in FIELDS:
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
