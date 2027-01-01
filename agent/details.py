"""The "details you can add" line at the end of a published build: what a page like this would gain from and
does not have yet. The Planner says which kinds suit the site (MasterPlan.useful_details); this code decides
which are missing, from the person's words and the published pages. Never anything on the page itself."""

import re

from agent import quality
from agent.checks import extension
from agent.schemas import SiteFile

KINDS = ("person", "address", "hours", "prices", "reviews", "experience")
# Asked for by code, never by the Planner: the products, when the list was left out because the person named none
# (structure.drop_unnamed_products), and a Telegram or WhatsApp the person wants but gave no number or username
# for (its button was removed, autofix.fix_messaging_links). These come first in the line.
CODE_KINDS = ("products", "telegram", "whatsapp")
ALL_KINDS = CODE_KINDS + KINDS
# For a business with a contact link when the Planner named none.
DEFAULT_KINDS = ("address", "hours", "prices")
MAX_DETAILS = 5

_L = r"(?<![^\W\d_])"  # no letter before: "بعد." is not "د.", "гул." is not "ул."
_PRESENT = {
    "person": r"\bdr\.? |\bdoctor (?-i:[A-Z])|" + _L + r"(?:دکتر |الدکتور|د\. |доктор |բժիշկ )",
    # پلاک alone is dental plaque; خیابانی is "street" as in street food.
    "address": r"\b(?:street|avenue|road|boulevard|square|lane)\b|\b(?:st|ave|rd)\.|\b\d+[a-z]? (?-i:[A-Z])\w+ (?:way|drive|close|court|place|row|hill|quay|crescent)\b|" + _L +
               r"(?:خیابان(?!ی)|کوچه|پلاک ?\d|بلوار|و?ب?(?:ال)?شارع(?!\w)|ул\.|улиц\w|проспект|փողոց(?!ային)|պողոտա)",
    "hours": r"(?<!\d)\d{1,2}[:٫]\d{2}(?!\d)|\b\d{1,2} ?(?:am|pm)\b|" + _L +
             r"(?:opening hours|ساعات? (?:کاری|کار)|ساعت|ساعات العمل|часы работы|աշխատանքային ժամ)\D{0,30}\d",
    "prices": r"[$€£¥₽֏] ?\d|\d ?(?:[$€£¥₽֏]|(?:تومان|تومن|ریال|دلار|درام)(?!\w)|руб(?:л\w+)?(?!\w)|"
              r"драм(?:ов|а)?(?!\w)|դրամ(?:ից|ով)?(?!\w)|(?:usd|eur|gbp|amd)\b)|"
              r"(?:هزار|میلیون) (?:تومان|ریال|درام)",
    # a class of its own: not "quote-form" or "get-quote"
    "reviews": r"<blockquote\b|class=[\"'](?:[^\"']*\s)?(?:quote|review|testimonial)s?(?=[\s\"'])",
}
_MAP_LINK = re.compile(r"""href=["']https?://[^"']*(?:/maps|[/.]maps\.|openstreetmap|waze\.com|2gis\.)""", re.I)
_CONTACT = re.compile(r"""href=["'](?:tel:|https?://(?:wa\.me|t\.me))""", re.I)

# language -> (opening, one name per kind, separator, closing)
_TEXTS = {
    "en": ("Details you can add:", ["the products you sell (a name each, and prices if you like)", "your Telegram username or number", "your WhatsApp number", "name and title", "address and map link", "opening hours", "prices or a price range",
           "real reviews you received", "years of experience"], ", ", "Send them in your next message and the page will be updated."),
    "fa": ("جزئیاتی که می‌توانید اضافه کنید:", ["محصولاتی که می‌فروشید (نام هرکدام و اگر خواستید قیمت)", "نام کاربری یا شمارهٔ تلگرام", "شمارهٔ واتساپ", "نام و سمت", "نشانی و لینک نقشه", "ساعات کاری",
           "فهرست یا محدودهٔ قیمت‌ها", "نظرهای واقعی که دریافت کرده‌اید", "سال‌های سابقه"], "، ",
           "در پیام بعدی بفرستید تا صفحه به‌روز شود."),
    "ar": ("تفاصيل يمكنك إضافتها:", ["المنتجات التي تبيعها (اسم كل منها، والأسعار إن شئت)", "اسم المستخدم أو الرقم على تيليجرام", "رقم واتساب", "الاسم واللقب", "العنوان ورابط الخريطة", "ساعات العمل", "الأسعار أو نطاقها",
           "آراء حقيقية وصلتك", "سنوات الخبرة"], "، ", "أرسلها في رسالتك التالية وسنحدّث الصفحة."),
    "ru": ("Что ещё можно добавить:", ["товары, которые вы продаёте (название каждого и, если хотите, цены)", "имя пользователя или номер в Telegram", "номер WhatsApp", "имя и должность", "адрес и ссылку на карту", "часы работы", "цены или их диапазон",
           "настоящие отзывы", "стаж работы"], ", ", "Пришлите это следующим сообщением, и страница обновится."),
    "uk": ("Що ще можна додати:", ["товари, які ви продаєте (назва кожного й, за бажанням, ціни)", "ім’я користувача або номер у Telegram", "номер WhatsApp", "ім’я та посаду", "адресу й посилання на карту", "години роботи", "ціни або їх діапазон",
           "справжні відгуки", "досвід роботи"], ", ", "Надішліть це наступним повідомленням, і сторінка оновиться."),
    "hy": ("Ինչ կարող եք ավելացնել՝", ["ձեր վաճառած ապրանքները (յուրաքանչյուրի անունը և, ցանկության դեպքում, գները)", "Telegram-ի օգտանունը կամ համարը", "WhatsApp-ի համարը", "անունն ու կոչումը", "հասցեն և քարտեզի հղումը", "աշխատանքային ժամերը",
           "գները կամ գնային միջակայքը", "իրական կարծիքներ", "փորձի տարիները"], ", ",
           "Ուղարկեք հաջորդ հաղորդագրությամբ, և էջը կթարմացվի։"),
    "es": ("Datos que puedes añadir:", ["los productos que vendes (el nombre de cada uno y, si quieres, precios)", "tu usuario o número de Telegram", "tu número de WhatsApp", "nombre y cargo", "dirección y enlace al mapa", "horario", "precios o un rango",
           "opiniones reales", "años de experiencia"], ", ", "Envíalos en tu próximo mensaje y actualizaremos la página."),
    "fr": ("Informations à ajouter :", ["les produits que vous vendez (un nom pour chacun, et les prix si vous voulez)", "votre nom d’utilisateur ou numéro Telegram", "votre numéro WhatsApp", "nom et fonction", "adresse et lien vers la carte", "horaires", "tarifs ou fourchette",
           "de vrais avis reçus", "années d’expérience"], ", ", "Envoyez-les dans votre prochain message et la page sera mise à jour."),
    "de": ("Das können Sie noch ergänzen:", ["die Produkte, die Sie verkaufen (je ein Name, gern mit Preisen)", "Ihr Telegram-Benutzername oder Ihre Nummer", "Ihre WhatsApp-Nummer", "Name und Position", "Adresse und Kartenlink", "Öffnungszeiten",
           "Preise oder Preisspanne", "echte Bewertungen", "Jahre Erfahrung"], ", ",
           "Schicken Sie die Angaben in der nächsten Nachricht, dann wird die Seite aktualisiert."),
    "pt": ("Detalhes que você pode adicionar:", ["os produtos que você vende (o nome de cada um e, se quiser, preços)", "seu usuário ou número do Telegram", "seu número de WhatsApp", "nome e cargo", "endereço e link do mapa", "horário", "preços ou faixa de preços",
           "avaliações reais", "anos de experiência"], ", ", "Envie na próxima mensagem e a página será atualizada."),
    "it": ("Dettagli che puoi aggiungere:", ["i prodotti che vendi (un nome per ciascuno e, se vuoi, i prezzi)", "il tuo nome utente o numero Telegram", "il tuo numero WhatsApp", "nome e ruolo", "indirizzo e link alla mappa", "orari", "prezzi o fascia di prezzo",
           "recensioni vere", "anni di esperienza"], ", ", "Inviali nel prossimo messaggio e aggiorneremo la pagina."),
    "tr": ("Ekleyebileceğiniz bilgiler:", ["sattığınız ürünler (her birinin adı, isterseniz fiyatları)", "Telegram kullanıcı adınız veya numaranız", "WhatsApp numaranız", "ad ve unvan", "adres ve harita bağlantısı", "çalışma saatleri",
           "fiyatlar veya fiyat aralığı", "gerçek yorumlar", "deneyim yılı"], ", ",
           "Bir sonraki mesajınızda gönderin, sayfa güncellensin."),
}


def missing(wanted: list[str], files: list[SiteFile], given: str, products: bool = False) -> list[str]:
    """The kinds in `wanted` that neither the person's words nor any page has, at most MAX_DETAILS; first the
    code's own: "products" when `products` (the list was left out), and Telegram or WhatsApp when the person's
    words name it and no page links to it."""
    pages = [f.content for f in files if f.encoding == "utf8" and extension(f.path) == "html"]
    text = quality.plain(" ".join([given, *map(quality.page_text, pages)]))
    html = quality.plain(" ".join(pages))
    hrefs = re.findall(r"""\bhref\s*=\s*["']([^"']*)""", " ".join(pages), re.I)
    out = ["products"] if products else []
    for service in ("telegram", "whatsapp"):
        if quality.SERVICE_WORDS[service].search(given or "") and not any(quality.SERVICE_HREF[service].match(h.strip()) for h in hrefs):
            out.append(service)
    kinds = [k for k in KINDS if k in wanted]
    if not kinds and _CONTACT.search(html):
        kinds = list(DEFAULT_KINDS)
    for kind in kinds:
        if kind == "experience":
            found = quality.claim("years of experience", text)
        else:
            pattern = _PRESENT[kind].replace("ي", "ی").replace("ك", "ک")
            found = re.search(pattern, html if kind == "reviews" else text, re.I)
        if kind == "address":
            found = found or _MAP_LINK.search(html)
        if not found:
            out.append(kind)
    return out[:MAX_DETAILS]


def line(kinds: list[str], language: str) -> str:
    """One sentence in the page's language, or "" (nothing missing, or a language we have no words for)."""
    texts = _TEXTS.get((language or "").strip().lower().replace("_", "-").split("-")[0])
    if not kinds or texts is None:
        return ""
    opening, names, separator, closing = texts
    stop = "" if opening.startswith("Ինչ") else "."
    return f"{opening} {separator.join(names[ALL_KINDS.index(k)] for k in kinds)}{stop or '։'} {closing}"


# A picture the person attached that is not about their business (agent/stock.picture_checker): its file is kept,
# never deleted, but it is not shown on the site. language -> (one picture, several pictures)
_PICTURE = {
    "en": ("The picture you attached doesn't seem to be about your business, so it isn't shown on the site. "
           "Send a photo of your shop or products to use instead.",
           "The pictures you attached don't seem to be about your business, so they aren't shown on the site. "
           "Send photos of your shop or products to use instead."),
    "fa": ("به نظر نمی‌رسد تصویری که فرستادید دربارهٔ کسب‌وکار شما باشد، برای همین در سایت نمایش داده نمی‌شود. "
           "به‌جایش عکسی از فروشگاه یا محصولات‌تان بفرستید.",
           "به نظر نمی‌رسد تصویرهایی که فرستادید دربارهٔ کسب‌وکار شما باشند، برای همین در سایت نمایش داده نمی‌شوند. "
           "به‌جایشان عکس‌هایی از فروشگاه یا محصولات‌تان بفرستید."),
    "ar": ("لا يبدو أن الصورة التي أرفقتها تتعلق بنشاطك التجاري، لذلك لا تظهر على الموقع. "
           "أرسل صورة لمتجرك أو منتجاتك لنستخدمها بدلًا منها.",
           "لا يبدو أن الصور التي أرفقتها تتعلق بنشاطك التجاري، لذلك لا تظهر على الموقع. "
           "أرسل صورًا لمتجرك أو منتجاتك لنستخدمها بدلًا منها."),
    "ru": ("Похоже, картинка, которую вы прислали, не связана с вашим делом, поэтому её нет на сайте. "
           "Пришлите взамен фото вашего магазина или товаров.",
           "Похоже, картинки, которые вы прислали, не связаны с вашим делом, поэтому их нет на сайте. "
           "Пришлите взамен фото вашего магазина или товаров."),
    "uk": ("Схоже, картинка, яку ви надіслали, не стосується вашої справи, тому її немає на сайті. "
           "Надішліть натомість фото вашого магазину чи товарів.",
           "Схоже, картинки, які ви надіслали, не стосуються вашої справи, тому їх немає на сайті. "
           "Надішліть натомість фото вашого магазину чи товарів."),
    "hy": ("Ձեր կցած նկարը կարծես ձեր բիզնեսի մասին չէ, ուստի այն կայքում չի ցուցադրվում։ "
           "Փոխարենը ուղարկեք ձեր խանութի կամ ապրանքների լուսանկարը։",
           "Ձեր կցած նկարները կարծես ձեր բիզնեսի մասին չեն, ուստի դրանք կայքում չեն ցուցադրվում։ "
           "Փոխարենը ուղարկեք ձեր խանութի կամ ապրանքների լուսանկարներ։"),
    "es": ("Parece que la imagen que adjuntaste no tiene que ver con tu negocio, así que no se muestra en el sitio. "
           "Envía una foto de tu tienda o de tus productos para usarla en su lugar.",
           "Parece que las imágenes que adjuntaste no tienen que ver con tu negocio, así que no se muestran en el sitio. "
           "Envía fotos de tu tienda o de tus productos para usarlas en su lugar."),
    "fr": ("L’image que vous avez jointe ne semble pas concerner votre activité, elle n’est donc pas affichée sur le site. "
           "Envoyez plutôt une photo de votre boutique ou de vos produits.",
           "Les images que vous avez jointes ne semblent pas concerner votre activité, elles ne sont donc pas affichées "
           "sur le site. Envoyez plutôt des photos de votre boutique ou de vos produits."),
    "de": ("Das Bild, das Sie angehängt haben, scheint nichts mit Ihrem Geschäft zu tun zu haben, deshalb wird es auf "
           "der Website nicht gezeigt. Schicken Sie stattdessen ein Foto Ihres Ladens oder Ihrer Produkte.",
           "Die Bilder, die Sie angehängt haben, scheinen nichts mit Ihrem Geschäft zu tun zu haben, deshalb werden sie "
           "auf der Website nicht gezeigt. Schicken Sie stattdessen Fotos Ihres Ladens oder Ihrer Produkte."),
    "pt": ("A imagem que você anexou não parece ser sobre o seu negócio, por isso não aparece no site. "
           "Envie uma foto da sua loja ou dos seus produtos para usar no lugar.",
           "As imagens que você anexou não parecem ser sobre o seu negócio, por isso não aparecem no site. "
           "Envie fotos da sua loja ou dos seus produtos para usar no lugar."),
    "it": ("L’immagine che hai allegato non sembra riguardare la tua attività, quindi non è mostrata sul sito. "
           "Invia una foto del tuo negozio o dei tuoi prodotti da usare al suo posto.",
           "Le immagini che hai allegato non sembrano riguardare la tua attività, quindi non sono mostrate sul sito. "
           "Invia foto del tuo negozio o dei tuoi prodotti da usare al loro posto."),
    "tr": ("Eklediğiniz resim işletmenizle ilgili görünmüyor, bu yüzden sitede gösterilmiyor. "
           "Bunun yerine dükkânınızın ya da ürünlerinizin bir fotoğrafını gönderin.",
           "Eklediğiniz resimler işletmenizle ilgili görünmüyor, bu yüzden sitede gösterilmiyor. "
           "Bunların yerine dükkânınızın ya da ürünlerinizin fotoğraflarını gönderin."),
}


# Uploads the screenshot step left out (agent/screenshots.py). language -> (one picture, several pictures)
_LEFT_OUT = {
    "en": ("One picture you attached was left out: no clean photo could be taken from it safely. Send the photo itself.",
           "Some pictures you attached were left out: no clean photo could be taken from them safely. Send the photos themselves."),
    "fa": ("یکی از تصویرهایتان کنار گذاشته شد: نشد با اطمینان عکس تمیزی از آن برداشت. خود عکس را بفرستید.",
           "چند تصویرتان کنار گذاشته شد: نشد با اطمینان عکس تمیزی از آنها برداشت. خود عکس‌ها را بفرستید."),
    "ar": ("استُبعدت إحدى صورك: تعذّر استخراج صورة نظيفة منها بأمان. أرسل الصورة نفسها.",
           "استُبعدت بعض صورك: تعذّر استخراج صور نظيفة منها بأمان. أرسل الصور نفسها."),
    "ru": ("Одна из ваших картинок не использована: из неё нельзя было надёжно взять чистое фото. Пришлите само фото.",
           "Некоторые ваши картинки не использованы: из них нельзя было надёжно взять чистое фото. Пришлите сами фото."),
    "uk": ("Одну з ваших картинок не використано: з неї не вдалося надійно взяти чисте фото. Надішліть саме фото.",
           "Деякі ваші картинки не використано: з них не вдалося надійно взяти чисте фото. Надішліть самі фото."),
    "hy": ("Ձեր նկարներից մեկը չի օգտագործվել․ դրանից հնարավոր չեղավ վստահորեն մաքուր լուսանկար վերցնել։ Ուղարկեք հենց լուսանկարը։",
           "Ձեր որոշ նկարներ չեն օգտագործվել․ դրանցից հնարավոր չեղավ վստահորեն մաքուր լուսանկար վերցնել։ Ուղարկեք հենց լուսանկարները։"),
    "es": ("No usamos una de tus imágenes: no se pudo sacar de ella una foto limpia con seguridad. Envía la foto original.",
           "No usamos algunas de tus imágenes: no se pudo sacar de ellas una foto limpia con seguridad. Envía las fotos originales."),
    "fr": ("Une de vos images a été écartée : impossible d’en tirer une photo propre de façon sûre. Envoyez la photo elle-même.",
           "Certaines de vos images ont été écartées : impossible d’en tirer une photo propre de façon sûre. Envoyez les photos elles-mêmes."),
    "de": ("Eines Ihrer Bilder wurde weggelassen: Daraus ließ sich kein sauberes Foto sicher gewinnen. Schicken Sie das Foto selbst.",
           "Einige Ihrer Bilder wurden weggelassen: Daraus ließ sich kein sauberes Foto sicher gewinnen. Schicken Sie die Fotos selbst."),
    "pt": ("Uma das suas imagens ficou de fora: não foi possível tirar dela uma foto limpa com segurança. Envie a própria foto.",
           "Algumas das suas imagens ficaram de fora: não foi possível tirar delas uma foto limpa com segurança. Envie as próprias fotos."),
    "it": ("Una delle tue immagini è stata esclusa: non è stato possibile ricavarne con certezza una foto pulita. Invia la foto originale.",
           "Alcune delle tue immagini sono state escluse: non è stato possibile ricavarne con certezza una foto pulita. Invia le foto originali."),
    "tr": ("Resimlerinizden biri kullanılmadı: ondan güvenle temiz bir fotoğraf alınamadı. Fotoğrafın kendisini gönderin.",
           "Bazı resimleriniz kullanılmadı: onlardan güvenle temiz bir fotoğraf alınamadı. Fotoğrafların kendisini gönderin."),
}

# Uploads the screenshot step could not check (the model did not answer): (one picture, several pictures)
_UNCHECKED = {
    "en": ("One picture you attached could not be checked and was left out. Please send it again.",
           "Some pictures you attached could not be checked and were left out. Please send them again."),
    "fa": ("یکی از تصویرهایتان بررسی نشد و کنار گذاشته شد. لطفاً دوباره بفرستید.",
           "چند تصویرتان بررسی نشد و کنار گذاشته شد. لطفاً دوباره بفرستید."),
    "ar": ("تعذّر فحص إحدى صورك فاستُبعدت. أرسلها مرة أخرى من فضلك.",
           "تعذّر فحص بعض صورك فاستُبعدت. أرسلها مرة أخرى من فضلك."),
    "ru": ("Одну из ваших картинок не удалось проверить, она не использована. Пришлите её ещё раз.",
           "Некоторые ваши картинки не удалось проверить, они не использованы. Пришлите их ещё раз."),
    "uk": ("Одну з ваших картинок не вдалося перевірити, її не використано. Надішліть її ще раз.",
           "Деякі ваші картинки не вдалося перевірити, їх не використано. Надішліть їх ще раз."),
    "hy": ("Ձեր նկարներից մեկը հնարավոր չեղավ ստուգել, և այն չի օգտագործվել։ Խնդրում ենք նորից ուղարկել։",
           "Ձեր որոշ նկարներ հնարավոր չեղավ ստուգել, և դրանք չեն օգտագործվել։ Խնդրում ենք նորից ուղարկել։"),
    "es": ("No se pudo revisar una de tus imágenes y no la usamos. Envíala otra vez.",
           "No se pudieron revisar algunas de tus imágenes y no las usamos. Envíalas otra vez."),
    "fr": ("Une de vos images n’a pas pu être vérifiée et a été écartée. Renvoyez-la.",
           "Certaines de vos images n’ont pas pu être vérifiées et ont été écartées. Renvoyez-les."),
    "de": ("Eines Ihrer Bilder konnte nicht geprüft werden und wurde weggelassen. Bitte schicken Sie es noch einmal.",
           "Einige Ihrer Bilder konnten nicht geprüft werden und wurden weggelassen. Bitte schicken Sie sie noch einmal."),
    "pt": ("Não foi possível verificar uma das suas imagens e ela ficou de fora. Envie-a novamente.",
           "Não foi possível verificar algumas das suas imagens e elas ficaram de fora. Envie-as novamente."),
    "it": ("Non è stato possibile controllare una delle tue immagini, che è stata esclusa. Inviala di nuovo.",
           "Non è stato possibile controllare alcune delle tue immagini, che sono state escluse. Inviale di nuovo."),
    "tr": ("Resimlerinizden biri kontrol edilemedi ve kullanılmadı. Lütfen yeniden gönderin.",
           "Bazı resimleriniz kontrol edilemedi ve kullanılmadı. Lütfen yeniden gönderin."),
}

# Photos cut from screenshots that did not fit the site's file count or size.
_OVER_LIMIT = {
    "en": "Not every photo in your screenshots fit on the site.",
    "fa": "همهٔ عکس‌های اسکرین‌شات‌ها در سایت جا نشد.",
    "ar": "لم تتسع كل الصور الموجودة في لقطات الشاشة في الموقع.",
    "ru": "Не все фото из ваших скриншотов поместились на сайт.",
    "uk": "Не всі фото з ваших скриншотів помістилися на сайт.",
    "hy": "Ձեր էկրանի նկարների ոչ բոլոր լուսանկարներն են տեղավորվել կայքում։",
    "es": "No todas las fotos de tus capturas cupieron en el sitio.",
    "fr": "Toutes les photos de vos captures d’écran n’ont pas pu tenir sur le site.",
    "de": "Nicht alle Fotos aus Ihren Screenshots passten auf die Website.",
    "pt": "Nem todas as fotos das suas capturas de tela couberam no site.",
    "it": "Non tutte le foto dei tuoi screenshot sono entrate nel sito.",
    "tr": "Ekran görüntülerinizdeki fotoğrafların tümü siteye sığmadı.",
}


# A photographer's site with stock photos shows someone else's work: asked for before anything else.
_OWN_WORK = {
    "en": "First, please send your own photos: the ones on the site now are stock photos, not your work.",
    "fa": "پیش از هر چیز عکس‌های خودتان را بفرستید: عکس‌های فعلی سایت آماده‌اند و کار شما نیستند.",
    "ar": "أولًا، أرسل صورك أنت من فضلك: الصور الموجودة الآن في الموقع صور جاهزة وليست من أعمالك.",
    "ru": "Прежде всего пришлите свои фотографии: сейчас на сайте стоковые снимки, а не ваши работы.",
    "uk": "Насамперед надішліть свої фотографії: зараз на сайті стокові знімки, а не ваші роботи.",
    "hy": "Նախ ուղարկեք ձեր սեփական լուսանկարները․ կայքի ներկայիս նկարները պատրաստի են, ձեր աշխատանքը չեն։",
    "es": "Primero, envía tus propias fotos: las que hay ahora en el sitio son de archivo, no tu trabajo.",
    "fr": "D’abord, envoyez vos propres photos : celles du site viennent d’une banque d’images, ce n’est pas votre travail.",
    "de": "Schicken Sie bitte zuerst Ihre eigenen Fotos: Auf der Website stehen jetzt Archivbilder, nicht Ihre Arbeiten.",
    "pt": "Primeiro, envie suas próprias fotos: as que estão no site agora são de banco de imagens, não o seu trabalho.",
    "it": "Per prima cosa invia le tue foto: quelle ora sul sito sono d’archivio, non il tuo lavoro.",
    "tr": "Önce lütfen kendi fotoğraflarınızı gönderin: şu an sitedekiler stok fotoğraf, sizin işiniz değil.",
}
_PHOTOGRAPHER = re.compile(r"\bphotographers?\b|\bI (?:photograph|shoot|take (?:photos|pictures|portraits))\b|\bphotography (?:studio|business|site|website|portfolio)\b|фотограф(?!и)\w*|"
                           r"լուսանկարիչ|լուսանկարչ(?:ի|ուհի|ու)|عکاس|مصو[ّ]?ر(?:ة)?(?!\w)|fotógraf[oa]|\bphotographes?\b|\bfotograf(?:in|en|a|o|ım|çı\w*)?\b", re.I)


def own_work_line(given: str, language: str) -> str:
    """The request for a photographer's own photos; empty for anybody else."""
    return _OWN_WORK.get(_short(language), _OWN_WORK["en"]) if _PHOTOGRAPHER.search(given) else ""


def left_out_line(count: int, over_limit: int, language: str, unchecked: int = 0) -> str:
    """What the person hears about uploads the screenshot step did not use; "" when it used everything."""
    short = (language or "").strip().lower().replace("_", "-").split("-")[0]
    lines = []
    if count > 0:
        texts = _LEFT_OUT.get(short, _LEFT_OUT["en"])
        lines.append(texts[min(count, 2) - 1])
    if unchecked > 0:
        lines.append(_UNCHECKED.get(short, _UNCHECKED["en"])[min(unchecked, 2) - 1])
    if over_limit > 0:
        lines.append(_OVER_LIMIT.get(short, _OVER_LIMIT["en"]))
    return " ".join(lines)


def picture_line(count: int, language: str) -> str:
    """One plain sentence for `count` attached pictures that don't fit the business, in `language` (English when
    we have no words for it: the person must hear about their picture); "" for none."""
    if count <= 0:
        return ""
    texts = _PICTURE.get((language or "").strip().lower().replace("_", "-").split("-")[0], _PICTURE["en"])
    return texts[min(count, len(texts)) - 1]


# What the site needs so people can reply or come, when the person left it out (questions.needed). language -> (no
# contact, its button, the message the button sends once completed, no address, its button, its message)
_NEEDED = {
    "en": ('Visitors have no way to contact you on the site yet. Send a phone number, WhatsApp, Telegram or email and it goes on.',
           'Add a contact', 'Please add this contact to the site: ',
           "The site doesn't say where to come yet.", 'Add the address', 'Please add this address to the site: '),
    "fa": ('هنوز در سایت راهی برای پاسخ دادن به شما نیست. شمارهٔ تلفن، واتساپ، تلگرام یا ایمیل بفرستید تا اضافه شود.',
           'افزودن راه تماس', 'لطفاً این راه تماس را به سایت اضافه کن: ',
           'نشانی هنوز در سایت نیست.', 'افزودن نشانی', 'لطفاً این نشانی را به سایت اضافه کن: '),
    "ar": ('لا توجد بعد طريقة للرد عليك في الموقع. أرسل رقم هاتف أو واتساب أو تيليجرام أو بريدًا وسنضيفه.',
           'أضف وسيلة للرد', 'أضف وسيلة التواصل هذه إلى الموقع من فضلك: ',
           'لا يذكر الموقع العنوان بعد.', 'أضف العنوان', 'أضف هذا العنوان إلى الموقع من فضلك: '),
    "ru": ('На сайте пока нельзя вам ответить. Пришлите телефон, WhatsApp, Telegram или почту, и мы их добавим.',
           'Добавить контакт', 'Добавьте, пожалуйста, на сайт этот контакт: ',
           'На сайте пока нет адреса.', 'Добавить адрес', 'Добавьте, пожалуйста, на сайт этот адрес: '),
    "uk": ('На сайті поки немає способу вам відповісти. Надішліть телефон, WhatsApp, Telegram або пошту, і ми додамо.',
           'Додати контакт', 'Додайте, будь ласка, на сайт цей контакт: ',
           'На сайті поки немає адреси.', 'Додати адресу', 'Додайте, будь ласка, на сайт цю адресу: '),
    "hy": ('Կայքում դեռ ձեզ պատասխանելու միջոց չկա։ Ուղարկեք հեռախոս, WhatsApp, Telegram կամ էլ. փոստ, և այն կավելացվի։',
           'Ավելացնել կապի միջոց', 'Խնդրում եմ կայքում ավելացնել այս կապի միջոցը՝ ',
           'Կայքում հասցեն դեռ նշված չէ։', 'Ավելացնել հասցեն', 'Խնդրում եմ կայքում ավելացնել այս հասցեն՝ '),
    "es": ('En el sitio aún no hay forma de responderte. Envía un teléfono, WhatsApp, Telegram o correo y lo añadimos.',
           'Añadir un contacto', 'Añade este contacto al sitio, por favor: ',
           'El sitio aún no dice la dirección.', 'Añadir la dirección', 'Añade esta dirección al sitio, por favor: '),
    "fr": ('Le site ne permet pas encore de vous répondre. Envoyez un téléphone, WhatsApp, Telegram ou e-mail et il sera ajouté.',
           'Ajouter un contact', 'Merci d’ajouter ce contact au site : ',
           'L’adresse n’est pas encore sur le site.', 'Ajouter l’adresse', 'Merci d’ajouter cette adresse au site : '),
    "de": ('Auf der Website kann man Ihnen noch nicht antworten. Schicken Sie Telefon, WhatsApp, Telegram oder E-Mail, dann kommt es dazu.',
           'Kontakt hinzufügen', 'Bitte diesen Kontakt auf die Website setzen: ',
           'Die Adresse steht noch nicht auf der Website.', 'Adresse hinzufügen', 'Bitte diese Adresse auf die Website setzen: '),
    "pt": ('O site ainda não tem como responder a você. Envie telefone, WhatsApp, Telegram ou e-mail e nós adicionamos.',
           'Adicionar um contato', 'Adicione este contato ao site, por favor: ',
           'O site ainda não mostra o endereço.', 'Adicionar o endereço', 'Adicione este endereço ao site, por favor: '),
    "it": ('Sul sito non c’è ancora un modo per risponderti. Invia telefono, WhatsApp, Telegram o email e lo aggiungiamo.',
           'Aggiungi un contatto', 'Aggiungi questo contatto al sito, per favore: ',
           'Il sito non indica ancora l’indirizzo.', 'Aggiungi l’indirizzo', 'Aggiungi questo indirizzo al sito, per favore: '),
    "tr": ('Sitede size yanıt vermenin bir yolu henüz yok. Telefon, WhatsApp, Telegram veya e-posta gönderin, ekleyelim.',
           'İletişim ekle', 'Lütfen siteye şu iletişim bilgisini ekleyin: ',
           'Sitede adres henüz yok.', 'Adresi ekle', 'Lütfen siteye şu adresi ekleyin: '),
}
_REACHABLE = re.compile(
    r"""href=["'](?:tel:|mailto:|sms:|https?://(?:www\.)?(?:wa\.me|t\.me|telegram\.me|api\.whatsapp\.com|m\.me|instagram\.com|facebook\.com|vk\.com))""", re.I)


def still_needed(needed: list[str], files: list[SiteFile]) -> list[str]:
    """The `needed` kinds ("contact", "address") no published page has."""
    html = quality.plain(" ".join(f.content for f in files if f.encoding == "utf8" and extension(f.path) == "html"))
    found = {"contact": _REACHABLE.search(html), "address": re.search(_PRESENT["address"], html, re.I) or _MAP_LINK.search(html)}
    return [k for k in needed if not found.get(k)]


def needed_line(needed: list[str], language: str) -> tuple[str, list[dict]]:
    """What the person is told about them, and one ready message for each to complete and send."""
    short = (language or "").strip().lower().replace("_", "-").split("-")[0]
    t = _NEEDED.get(short, _NEEDED["en"])
    at = {"contact": 0, "address": 3}
    kinds = [k for k in needed if k in at]
    return " ".join(t[at[k]] for k in kinds), [{"label": t[at[k] + 1], "message": t[at[k] + 2]} for k in kinds]


# A new site whose owner gave no phone, WhatsApp, email or address: the two or three things that help most, and a sentence
# they can send as it is once their own details stand in it. Said in the chat only, never on the site.
# language -> (the line, the example's opening and its quotation marks, how things are joined, last "and", things, example parts)
_USEFUL = ("contact", "address", "hours", "prices", "when")
_MOST_USEFUL = {
    "en": ("Visitors can't reach you through the site yet. Most useful to add: {}.", "For example, send: “{}.”", ", ", " and ",
           ("a phone number, WhatsApp or email", "your street address", "opening hours", "prices", "the date and time"),
           ("Our phone is 555 0100", "our address is 5 Mill Street", "we are open Monday to Friday, 9:00 to 18:00", "prices start at 40 euro", "it is on 5 June at 18:00")),
    "hy": ("Այցելուները դեռ չեն կարող կապվել ձեզ հետ կայքից։ Ամենաօգտակարը ավելացնելն է՝ {}։", "Օրինակ՝ գրեք. «{}»։", ", ", " և ",
           ("հեռախոս, WhatsApp կամ էլ. փոստ", "ձեր հասցեն", "աշխատանքային ժամերը", "գները", "օրն ու ժամը"),
           ("Մեր հեռախոսն է 555 0100", "հասցեն՝ Ջրաղացի փողոց 5", "բաց ենք երկուշաբթիից ուրբաթ, 9:00-18:00", "գները սկսվում են 15000 դրամից", "հունիսի 5-ին, ժամը 18:00-ին")),
    "ru": ("Через сайт с вами пока нельзя связаться. Полезнее всего добавить: {}.", "Например, напишите: «{}».", ", ", " и ",
           ("телефон, WhatsApp или почту", "адрес", "часы работы", "цены", "дату и время"),
           ("Наш телефон 555 0100", "адрес: Мельничная улица, 5", "работаем с понедельника по пятницу, 9:00–18:00", "цены от 1500 рублей", "это 5 июня в 18:00")),
    "uk": ("Через сайт з вами поки не можна зв’язатися. Найкорисніше додати: {}.", "Наприклад, напишіть: «{}».", ", ", " і ",
           ("телефон, WhatsApp або пошту", "адресу", "години роботи", "ціни", "дату й час"),
           ("Наш телефон 555 0100", "адреса: вулиця Млинова, 5", "працюємо з понеділка по п’ятницю, 9:00–18:00", "ціни від 500 гривень", "це 5 червня о 18:00")),
    "fa": ("بازدیدکننده‌ها هنوز از سایت نمی‌توانند با شما تماس بگیرند. مفیدترین چیزها برای افزودن: {}.", "مثلاً بنویسید: «{}».", "، ", " و ",
           ("شمارهٔ تلفن، واتساپ یا ایمیل", "نشانی", "ساعات کاری", "قیمت‌ها", "تاریخ و ساعت"),
           ("تلفن ما 555 0100 است", "نشانی ما خیابان آسیاب، پلاک ۵ است", "شنبه تا چهارشنبه از ۹ تا ۱۸ باز هستیم", "قیمت‌ها از ۵۰۰ هزار تومان شروع می‌شود", "۱۵ خرداد ساعت ۱۸ است")),
    "ar": ("لا يستطيع الزوار التواصل معك من الموقع بعد. أكثر ما يفيد إضافته: {}.", "مثلًا أرسل: «{}».", "، ", " و",
           ("رقم هاتف أو واتساب أو بريد", "العنوان", "ساعات العمل", "الأسعار", "التاريخ والوقت"),
           ("هاتفنا 555 0100", "عنواننا شارع الطاحونة 5", "نفتح من الاثنين إلى الجمعة، 9:00 إلى 18:00", "تبدأ الأسعار من 40 دولارًا", "الموعد 5 يونيو الساعة 18:00")),
    "es": ("Los visitantes aún no pueden contactarte desde el sitio. Lo más útil que puedes añadir: {}.", "Por ejemplo, envía: «{}».", ", ", " y ",
           ("un teléfono, WhatsApp o correo", "tu dirección", "el horario", "los precios", "la fecha y la hora"),
           ("Nuestro teléfono es 555 0100", "la dirección es calle del Molino 5", "abrimos de lunes a viernes, de 9:00 a 18:00", "los precios empiezan en 40 euros", "es el 5 de junio a las 18:00")),
    "fr": ("Les visiteurs ne peuvent pas encore vous joindre depuis le site. Le plus utile à ajouter : {}.", "Par exemple, envoyez : « {}. »", ", ", " et ",
           ("un téléphone, WhatsApp ou e-mail", "votre adresse", "les horaires", "les prix", "la date et l’heure"),
           ("Notre téléphone est le 555 0100", "l’adresse est 5, rue du Moulin", "nous ouvrons du lundi au vendredi, de 9:00 à 18:00", "les prix commencent à 40 euros", "c’est le 5 juin à 18:00")),
    "de": ("Besucher können Sie über die Website noch nicht erreichen. Am nützlichsten wären jetzt: {}.", "Schicken Sie zum Beispiel: „{}.“", ", ", " und ",
           ("Telefon, WhatsApp oder E-Mail", "Ihre Adresse", "die Öffnungszeiten", "die Preise", "Datum und Uhrzeit"),
           ("Unser Telefon ist 555 0100", "die Adresse ist Mühlenstraße 5", "wir öffnen Montag bis Freitag, 9:00 bis 18:00 Uhr", "die Preise beginnen bei 40 Euro", "es ist am 5. Juni um 18:00 Uhr")),
    "pt": ("Os visitantes ainda não conseguem falar consigo pelo site. O mais útil a acrescentar: {}.", "Por exemplo, envie: “{}.”", ", ", " e ",
           ("um telefone, WhatsApp ou e-mail", "a morada", "o horário", "os preços", "a data e a hora"),
           ("O nosso telefone é 555 0100", "a morada é Rua do Moinho 5", "abrimos de segunda a sexta, das 9:00 às 18:00", "os preços começam em 40 euros", "é a 5 de junho às 18:00")),
    "it": ("I visitatori non possono ancora contattarti dal sito. Le cose più utili da aggiungere: {}.", "Per esempio, invia: “{}.”", ", ", " e ",
           ("un telefono, WhatsApp o e-mail", "il tuo indirizzo", "gli orari", "i prezzi", "la data e l’ora"),
           ("Il nostro telefono è 555 0100", "l’indirizzo è via del Mulino 5", "siamo aperti da lunedì a venerdì, 9:00-18:00", "i prezzi partono da 40 euro", "è il 5 giugno alle 18:00")),
    "tr": ("Ziyaretçiler size siteden henüz ulaşamıyor. Eklemesi en yararlı olanlar: {}.", "Örneğin şunu gönderin: “{}.”", ", ", " ve ",
           ("telefon, WhatsApp veya e-posta", "adresiniz", "çalışma saatleri", "fiyatlar", "tarih ve saat"),
           ("Telefonumuz 555 0100", "adresimiz Değirmen Sokak 5", "pazartesiden cumaya 9:00-18:00 açığız", "fiyatlar 500 liradan başlıyor", "5 Haziran saat 18:00'de")),
}
_STAYS = re.compile(r"\b(?:guest ?house|hotel|hostel|b&b|bed and breakfast|holiday (?:home|cottage|flat)|lodge|pension|campsite|gästehaus|gîte)\b|гостиниц|отел[ьяе]|гостев|хостел|готел|հյուրատ|հյուրանոց|هتل|مهمان ?(?:سرا|خانه)|اقامتگاه|فندق|نزل|بيت ضيافة", re.I)
_COMES_TO_YOU = re.compile(r"\b(?:plumb|electrician|locksmith|handyman|mov(?:ers|ing company)|mobile (?:hair|mechanic)|photograph|freelanc|tutor)\w*|сантехник|электрик|фотограф|լուսանկարիչ|سباك|لوله ?کش|عکاس", re.I)


def unreachable(given: str, facts: list = (), name: str = "") -> bool:
    """The owner gave no phone, WhatsApp, email or address at all. A town alone is no address, nor is a street's word in the
    business's own `name` ("Petal Lane")."""
    from agent import autofix
    given = re.sub(re.escape(name.strip()), " ", given, flags=re.I) if name.strip() else given
    return not autofix.reachable(given) and not re.search(_PRESENT["address"], quality.plain(given), re.I) and not any(
        f.kind.strip().lower() == "contact" or f.kind.strip().lower() == "address" and re.search(r"\d", f"{f.value} {f.said}") for f in facts)


def most_useful(given: str, style: str, language: str, room: int = 360) -> tuple[str, list[dict]]:
    """What to send next, two or three things and one example sentence with them, in the owner's language; and the ready messages.
    `room`: characters left beside other lines; the example gets shorter first, then the third thing goes."""
    lead, example, comma, last, names, parts = _MOST_USEFUL.get(_short(language), _MOST_USEFUL["en"])
    plain = quality.plain(given)
    if style == "event":
        third = ["when"] if not re.search(r"\d", plain) else []
    else:
        third = [k for k in (("prices", "hours") if _STAYS.search(given) or style == "portfolio" else ("hours", "prices")) if not re.search(_PRESENT[k], plain, re.I)][:1]
    kinds = ["contact", *([] if style == "portfolio" or _COMES_TO_YOU.search(given) else ["address"]), *third]
    def text(named: list[str], shown: list[str]) -> str:
        told = [names[_USEFUL.index(k)] for k in named]
        listed = told[0] if len(told) == 1 else comma.join(told[:-1]) + (comma.rstrip() if len(told) > 2 and _short(language) == "en" else "") + last + told[-1]
        return f"{lead.format(listed)} {example.format(comma.join(parts[_USEFUL.index(k)] for k in shown))}"

    tries = [text(kinds, kinds), text(kinds, kinds[:2]), text(kinds, kinds[:1]), text(kinds[:2], kinds[:1])]
    ready = needed_line([k for k in kinds if k in ("contact", "address")], language)[1]
    return next((t for t in tries if len(t) <= room), tries[-1]), ready


# A fact of the owner's that could not be put on the site: named in full, with a message that adds it in one click; and a
# form left out where the account may have none. language -> (the line, the button, the message, the form line)
_NOT_SHOWN = {
    "en": ("Not on the site yet: {}.", "Add what's missing", "Please add this to the site: ", "Forms are not allowed on this account, so the form was left out."),
    "hy": ("Կայքում դեռ չկա՝ {}։", "Ավելացնել պակասողը", "Խնդրում եմ կայքում ավելացնել՝ ", "Այս հաշվում ձևեր չեն թույլատրվում, ուստի ձևը բաց է թողնվել։"),
    "ar": ("لم يظهر بعد على الموقع: {}.", "أضف ما ينقص", "أضف هذا إلى الموقع من فضلك: ", "النماذج غير مسموحة في هذا الحساب، لذلك لم يُضَف النموذج."),
    "fa": ("هنوز در سایت نیست: {}.", "افزودن موارد جاافتاده", "لطفاً این را به سایت اضافه کن: ", "فرم در این حساب مجاز نیست، برای همین فرم گذاشته نشد."),
    "ru": ("Пока нет на сайте: {}.", "Добавить недостающее", "Добавьте, пожалуйста, на сайт: ", "Формы для этого аккаунта недоступны, поэтому форма не добавлена."),
}


def _short(language: str) -> str:
    return (language or "").strip().lower().replace("_", "-").split("-")[0]


def not_shown(said: list[str], language: str) -> tuple[str, list[dict]]:
    """The line that names every missing fact in the owner's own words, and the ready messages that add them."""
    said = list(dict.fromkeys(" ".join(s.split()).strip(" .") for s in said))
    if not said:
        return "", []
    line, label, ask, _ = _NOT_SHOWN.get(_short(language), _NOT_SHOWN["en"])
    messages = [ask]
    for fact in said:
        fact = fact[:200 - len(ask)]
        joined = messages[-1] + ("" if messages[-1] == ask else "; ") + fact
        messages = [*messages[:-1], joined] if len(joined) <= 200 else [*messages, ask + fact]
    return line.format("; ".join(said)), [{"label": label if len(messages) == 1 else f"{label} ({i})", "message": m}
                                          for i, m in enumerate(messages[:3], 1)]


def no_form_line(language: str) -> str:
    return _NOT_SHOWN.get(_short(language), _NOT_SHOWN["en"])[3]
