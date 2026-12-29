"""What the person asks of us is not what their site says to visitors.

"Warm cream text, one large bread photo at the top, a 'Find us' button, no reviews" tells us how to build. A live bakery
had all of it printed on its page, and its headline "Baked this morning" cut to "Baked". So, in code and free:
- is_instruction: words about the design, layout, buttons, photos or animation, or about what not to add, in every
  language of `LANGUAGES`. What a visitor could want to know ("Dogs welcome", "Dark chocolate", "Photo prints on canvas",
  "Gluten-free bread") is not one;
- is_topic: only the name of a part of a site ("Opening hours"), which says nothing by itself;
- quoted, asked_headline, keep_headline: words the person put in quotes stay as they wrote them;
- clean: the last look before publishing: no sentence on a page is an instruction from the request."""

import html as html_lib
import logging
import re

from agent import bare, quality, structure
from agent.checks import extension
from agent.schemas import Issue, SiteFile

log = logging.getLogger(__name__)
LANGUAGES = ("en", "hy", "ar", "fa", "ru", "uk", "es", "fr", "de", "pt", "it", "tr")

# ---- quotes ---------------------------------------------------------------------------------------------------------

_QUOTE = re.compile(r"“([^“”\n]{2,120})”|„([^„“”\"\n]{2,120})[“”\"]|«\s*([^«»\n]{2,120}?)\s*»|\"([^\"\n]{2,120})\"|"
                    r"(?<![\w])['‘]((?:[^'’‘\n]|['’](?=\w)){2,120})['’](?!\w)")
_NOT_THESE = re.compile(r"\b(?:never|not|don['’]t|avoid|no|without|instead of|remove|не|без|нe|sin|no|sans|pas|nicht|kein\w*|ohne|não|sem|non|senza)\b[^.!?;:,]{0,25}$|"
                        r"(?:մի|առանց|لا|بدون|نه)\s[^.!?;:,]{0,25}$", re.I)
_Q = " qqq "  # what stands for a quotation where only the words around it matter


def _found(said: str) -> list[tuple[re.Match, str]]:
    return [(m, " ".join(next(g for g in m.groups() if g is not None).split())) for m in _QUOTE.finditer(said or "")]


def quoted(said: str) -> list[str]:
    """The words the person put in quotes, but for those they told us never to use."""
    return list(dict.fromkeys(q for m, q in _found(said) if re.search(r"\w", q) and not _NOT_THESE.search(said[:m.start()])))


def holds_quoted(text: str, said: str) -> bool:
    words = " ".join((text or "").split()).casefold()
    return any(q.casefold() in words for q in quoted(said))


# ---- instructions -----------------------------------------------------------------------------------------------------

_HEADLINE = (r"(?<!sub)(?<!sub-)headline(?! (?:act|show|set)\b)|\bh1\b|\bmain (?:title|heading)|\b(?:big|large|huge|elegant|bold) (?:\w+ )?(?:title|heading)|\bheading\b|"
             r"заголов\w*|վերնագ\w*|(?<!\w)[وب]?(?:ال)?عنوان\w*|تیتر\w*|\btitular\b|\bt[ií]tulo\b|\btitre\b|\w*überschrift\w*|\btitel\b|\btitolo\b|başlı[kğ]\w*")
_BUTTON = (r"\bbuttons?\b|\bкнопк\w*|կոճակ\w*|(?<!\w)[وب]?(?:ال)?زر(?!\w)|دکمه\w*|\bbot[oó]n\b|\bboutons?\b|\w*schaltfläche\w*|\bbot[aã]o\b|\bpulsant[ei]\b|\bbottone\b|\bbuton\w*|\bdüğme\w*")

_BIG = {
    "photo": r"(?:photo(?:graph)?|picture|image)s?\b(?! ?-?(?:prints?|albums?|books?|canvas\w*|frames?|framing|studios?|shoots?|sessions?|booths?|labs?|exhibitions?|walls?))",
    "cyr": r"(?:фото(?!студ|сесс|сес|зон|печат|друк|альбом|книг|граф)\w*|фотограф(?:ия|ию|ии|ія|ію|ії)\b|картинк\w*|изображени\w*|зображенн\w*|світлин\w*)",
    "hy": r"(?:լուսանկար|նկար)(?!չ|ահան|ազարդ)\w*",
}
_NO_WHAT = (r"(?:reviews?|testimonials?|ratings?|awards?(?! (?:ceremony|night|evening|show))|badges|certificates?|statistics|stats|emojis?|pop-?ups?|(?:stock|ai|generated) (?:photos?|images?|pictures?)|placeholders?|"
            r"lorem|prices on|fake (?:reviews?|details|facts|numbers)|invented \w+|made-?up \w+)\b")

# Each language's own words, all of them tried on every text: people mix languages.
_DESIGN = {
    "en": [
        r"\bsub-?head(?:ing|line)s?\b|\btagline\b|\bslogan\b",
        r"\bbutton\b(?=\s*(?:$|[,.;:!?)]|(?:that|to|for|at|in|on|with|which|leading|linking|saying|labell?ed|under|below|and|qqq)\b))|qqq buttons?\b|"
        r"\b(?:big|large|small|clear|round(?:ed)?|contact|call|order|booking|social|share|whatsapp) buttons\b",
        r"\banimat(?:ed|ions?)\b(?! (?:workshops?|class(?:es)?|courses?|studio|films?|movies?|cartoons?|for (?:kids|children)))",
        r"\bscroll(?:s|ing)?\b(?! (?:saw|down|up|on|for|to)\b)|\b(?:scroll|gentle|slow|soft|smooth|subtle) reveals?\b|\bfade[- ]ins?\b(?! \d)|\bparallax\b|\bhover\b|\b(?:smooth|slow|soft) transitions?\b|"
        r"\b(?:image|photo|picture) (?:slider|carousel)\b|\bslideshow\b|\breduced motion\b",
        r"\blayout\b|\bcolou?r (?:palette|scheme)\b|\bpalette (?:of|with)\b|\bbackgrounds?\b(?! (?:music|checks?|noise|information|info|stories|story))|\btypography\b|\btypeface\b|\bfonts?\b|\b(?:sans[- ])?serif\b|\bwhite ?space\b",
        r"\b(?:cream|white|black|dark|light|gold(?:en)?|grey|gray|brown|beige|warm|large|larger|small|big|huge|bold|readable|short|less|little|minimal) (?:\w+ )?(?:text|type)\b(?! (?:books?|editions?|messages?))",
        r"\b(?:warm|soft|bright|dark|light|pastel|neutral|calm|earthy|muted|bold|brand) (?:\w+ )?colou?rs\b(?! (?:for|and cuts))",
        rf"\b(?:big|large|huge|full[- ](?:width|screen|bleed)|wide|hero|main) (?:[\w-]+ ){{0,3}}{_BIG['photo']}",
        rf"\b{_BIG['photo']} (?:\w+ ){{0,3}}?(?:at|on|in|across) (?:the )?(?:very )?(?:top|start|beginning|first screen|background|header|left|right|side|middle|bottom)\b",
        rf"^(?:please )?(?:use|show|add|include) (?:[\w-]+ ){{0,3}}{_BIG['photo']}",
        rf"\b(?:no|without|never|avoid|don't (?:add|invent|use|show|include|write)|do not (?:add|invent|use|show|include|write)) (?:[\w-]+,? ){{0,3}}?{_NO_WHAT}",
        r"\b(?:don't|do not|never) (?:invent|make (?:\w+ )?up|fabricate)\b|\bnothing (?:invented|made[- ]up|fake)\b",
        r"\b(?:a|an|one|separate|new|short|small|first|last|next|final) (?:\w+ )?section (?:for|about|with|on|that|at)\b|\bnav ?bar\b|\bnavigation (?:menu|bar)\b|\b(?:site|page) (?:header|footer)\b|\bin the (?:header|footer)\b",
        r"\bfirst screen\b|\bhome ?page\b|\blanding page\b|\bcall[- ]to[- ]action\b|\b(?:one|single)[- ]page\b|(?<!our )(?<!my )\bweb ?(?:site|page)\b|\bdark mode\b|\bmobile[- ]friendly\b|\bhero (?:section|video|banner)\b",
        r"\b(?:clean|modern|elegant|minimal\w*|simple|beautiful|luxur\w*|warm|dark|light|calm|bold|playful|professional|responsive|rustic|vintage|cosy|cozy)(?:,? (?:and )?\w+)? "
        r"(?:design|look|style|feel|vibe|page|tone)(?=\s*(?:$|[,.;!]|with\b|and\b|please\b))",
        r"\b(?:in|by) (?:two|three|both|several) languages\b.*\b(?:site|page)\b|\blogo (?:in|at|on) the\b",
    ],
    "ru": [
        r"\bкнопк\w*", r"(?<!детская )(?<!детские )(?<!детской )\bанимаци\w*|\bанимированн\w*|\bпрокру[тч]\w*|\bскролл\w*|\bпараллакс\w*",
        r"\bфон(?:а|е|ом|у)?\b|\bшрифт\w*|\bпалитр\w*|\bв[её]рстк\w*|\bлендинг\w*|\bодностранич\w*|(?<!нашем )(?<!наш )\b(?:веб-?)?сайт(?:а|е|ом|у)?\b|\bперв\w+ экран\w*|\bшапк\w+ (?:сайта|страницы)|\bподвал\w* (?:сайта|страницы)",
        r"\b(?:светл|т[её]мн|кремов|бел|т[её]пл|крупн|больш|ч[её]рн)\w* (?:\w+ )?текст\w*",
        rf"\b(?:больш|крупн|огромн|широк|главн)\w* (?:\w+ ){{0,2}}{_BIG['cyr']}|{_BIG['cyr']} (?:\w+ ){{0,2}}(?:вверху|сверху|наверху|в начале|на весь экран|на фоне|на главной)",
        rf"\b(?:вверху|сверху|наверху) (?:[\w-]+ ){{0,4}}{_BIG['cyr']}",
        r"\b(?:без|никаких|не (?:добавля\w*|придумыва\w*|выдумыва\w*|нужн\w*|пиши\w*)) (?:\w+ ){0,3}?(?:отзыв|наград|рейтинг|сертификат|эмодзи|выдуман|придуман)\w*|\bне (?:придумыва|выдумыва)\w*",
        r"\b(?:современн|элегантн|минималистичн|стильн|простой|красив)\w* (?:\w+ )?(?:дизайн|стиль)\w*|\b(?:раздел|блок|секци\w+) (?:о|об|про|с|со)\b",
    ],
    "uk": [
        r"(?<!дитяча )(?<!дитячі )\bанімаці\w*|\bпрокру[тч]\w*|\bпрокручуван\w*|\bскрол\w*|\bтл[оаі]\b|\bтлом\b|\bпалітр\w*|\bодносторінков\w*|\bперш\w+ екран\w*",
        r"\b(?:світл|темн|кремов|біл|тепл|велик|чорн)\w* (?:\w+ )?(?:текст|шрифт)\w*",
        rf"\b(?:велик|широк|головн|величезн)\w* (?:\w+ ){{0,2}}{_BIG['cyr']}|{_BIG['cyr']} (?:\w+ ){{0,2}}(?:вгорі|зверху|нагорі|на початку|на весь екран)|\b(?:вгорі|зверху|нагорі) (?:[\w-]+ ){{0,4}}{_BIG['cyr']}",
        r"\b(?:без|жодних|ніяких|не (?:додава\w*|вигад\w*|потрібн\w*|пиш\w*)) (?:\w+ ){0,3}?(?:відгук|нагород|рейтинг|сертифікат|вигадан)\w*|\bне вигад\w*",
        r"\b(?:сучасн|елегантн|мінімалістичн|стильн|прост|гарн)\w* (?:\w+ )?(?:дизайн|стиль)\w*|\b(?:розділ|блок|секці\w+) (?:про|з|із)\b",
    ],
    "hy": [
        r"կոճակ(?:ը|ով|ի|ն)?(?!\w)|անիմացի\w*|ոլոր(?:ել|ման|ում|ելիս)\w*|սքրոլ\w*|(?<!\w)ֆոն(?:ը|ով|ի|ին|ում|ն)?(?!\w)|տառատեսակ\w*|գունապնակ\w*|մեկէջանոց|մեկ էջանոց|(?<!մեր )(?<!\w)կայք(?:ը|ի|ում|էջ\w*)?(?!\w)|առաջին էկրան\w*",
        r"(?:տաք|բաց|մուգ|կրեմագույն|սպիտակ|սև|մեծ) (?:\w+ )?տեքստ\w*",
        rf"(?:մեծ|լայն|հսկայական) (?:\w+ ){{0,3}}?{_BIG['hy']}|{_BIG['hy']} (?:\w+ ){{0,2}}(?:վերևում|վերևի|սկզբում)|(?:վերևում|սկզբում) (?:\w+ ){{0,4}}{_BIG['hy']}",
        r"(?:առանց|ոչ մի|մի (?:ավելացրե?ք|ավելացրու|հորին\w+|գրե?ք|գրիր)) (?:\w+ ){0,3}?(?:կարծիք|արձագանք|մրցանակ|վկայական|մեկնաբանությ|գնահատական|հորինված)\w*|(?<!\w)մի հորին\w*|"
        r"(?:կարծիք|մրցանակ|վկայական)\w* (?:\w+ )?(?:պետք չ\w+|մի (?:ավելաց|գր|հորին)\w*)",
        r"(?:ժամանակակից|նրբագեղ|էլեգանտ|պարզ|գեղեցիկ) (?:\w+ )?(?:դիզայն|ոճ)\w*|բաժին (?:\w+ ){0,3}մասին",
    ],
    "ar": [
        r"(?<!\w)[وب]?(?:ال)?زر(?!\w)|(?<!\w)و?(?:ال)?عنوان(?:ا|اً)? (?:\w+ )?(?:كبير|رئيسي|أنيق|بارز|ضخم)\w*|(?<!\w)و?(?:ال)?خلفي[ةه](?! موسيقي)|(?<!\w)و?(?:ال)?(?:حركات|أنيميشن|انيميشن|رسوم متحركة|تأثيرات)(?!\w)|حركة (?:\w+ )?(?:ناعمة|بطيئة|هادئة|سلسة)|التمرير|سكرول",
        r"(?<!\w)و?(?:ال)?نص(?:وص)? (?:\w+ )?(?:كريمي|فاتح|داكن|أبيض|دافئ|كبير|أسود)\w*|(?<!\w)و?(?:ال)?خط(?:وط)? (?:\w+ )?(?:كبير|أنيق|واضح)\w*|لوحة ألوان",
        r"(?<!\w)و?(?:ال)?صور[ةه] (?:\w+ ){0,3}?(?:كبيرة|واسعة|ضخمة)|(?<!\w)و?(?:ال)?صور[ةه] (?:\w+ ){0,4}?(?:في الأعلى|أعلى الصفحة|في البداية|في أعلى)",
        r"(?<!\w)و?(?:بدون|بلا|من دون|دون|لا (?:تضف|تضيفوا|تخترع|تخترعوا|تضع|تكتب|نريد|أريد)) (?:\w+ ){0,3}?(?:ال)?(?:تقييمات|آراء|مراجعات|جوائز|شهادات|مختلق|وهمي)\w*|(?<!\w)و?لا تخترع\w*",
        r"موقع(?:ا|اً)? (?:\w+ )?(?:إلكتروني|ويب|من صفحة|بصفحة)\w*|صفحة واحدة|صفحة هبوط|(?:تصميم|أسلوب) (?:\w+ )?(?:عصري|أنيق|بسيط|حديث|جميل)|قسم (?:عن|حول)(?!\w)",
    ],
    "fa": [
        r"دکمه ?(?:ی|ای)?(?!\w)|دکمه[ٔۀ]|(?<!\w)عنوان (?:\w+ )?(?:بزرگ|اصلی|شیک|زیبا)|پس ?زمینه\w*|بک ?گراند|انیمیشن\w*|اسکرول\w*|(?<!\w)فونت\w*|پالت رنگ\w*|(?<!\w)(?:وب ?)?سایت(?:ی)?(?! ما)(?!\w)|تک ?صفحه ?ای|صفحه اول",
        r"(?<!\w)متن (?:\w+ )?(?:کرم|روشن|تیره|سفید|گرم|درشت|بزرگ)\w*|(?<!چاپ )(?<!\w)عکس (?:\w+ ){0,3}?(?:بزرگ|تمام ?عرض|تمام ?صفحه)|(?<!چاپ )(?<!\w)عکس (?:\w+ ){0,4}?(?:در بالا|بالای صفحه)",
        r"(?<!\w)(?:بدون|هیچ) (?:\w+ ){0,3}?(?:نظر|نظرات|نظرها|جایزه|جوایز|گواهی|گواهینامه|امتیاز|ساختگی|جعلی)(?!\w)|"
        r"(?<!\w)(?:نظر|نظرات|جایزه|جوایز|گواهی)\w* ?(?:ٔ|ی)? ?(?:\w+ ){0,4}?(?:نگذار|ننویس|نساز|اضافه نکن|نباشد|نمی ?خواه|نیاور|اختراع نکن)\w*|(?:از خودت|از خودتان) (?:\w+ ){0,3}ن\w+",
        r"(?:طراحی|سبک|ظاهر) (?:\w+ )?(?:مدرن|ساده|شیک|مینیمال|زیبا)|(?<!\w)یک بخشی? (?:درباره|برای|در مورد)|(?<!\w)بخشی? (?:درباره|در مورد)",
    ],
    "es": [
        r"\bbot[oó]n\b|\bbotones (?:grandes|redond\w+)|\banimaci(?:ón|on|ones)\b(?! (?:infantil|para|de fiestas|turística))|\bdesplaza(?:rse|r|miento|s|ndo)\b|(?<!al )(?<!del )\bfondo\b(?= ?(?:$|[,.;]|(?:\w+ ){0,3}(?:oscur|clar|blanc|negr|crema|color|chocolate|beige|marr|gris)))|\btipografía (?:\w+ )?(?:grande|elegante|clara)|\bpaleta de colores\b",
        r"\btexto (?:\w+ )?(?:crema|claro|oscuro|blanco|negro|cálido|calido|grande)\b|\b(?:página|pagina|sitio) web\b|\buna sola (?:página|pagina)\b|\bprimera pantalla\b|\bpie de (?:página|pagina)\b|\b(?:gran|elegante) (?:titular|título)\b",
        r"\b(?:gran|enorme) (?:foto|imagen)\b(?! ?-?estudio)|\b(?:foto|fotografía|imagen) (?:\w+ ){0,3}?(?:grande|enorme|ancha|arriba|en la parte superior|al principio)\b",
        r"\b(?:sin|ning[uú]n[ao]?|nada de|no (?:inventes?|inventen|inventar|pongas|pongan|añadas|incluyas|agregues)) (?:\w+ ){0,3}?(?:reseñas|resenas|opiniones|testimonios|premios?|valoraciones|certificados|inventad\w+)\b|\bno invent\w+",
        r"\b(?:diseño|estilo|aspecto) (?:\w+ )?(?:moderno|elegante|minimalista|sencillo|limpio)\b|\buna sección (?:sobre|de|con|para)\b",
    ],
    "fr": [
        r"\bboutons?\b(?= ?(?:$|[,.;:!?]|qqq|pour|vers|avec|en|et))|\banimations?\b(?! (?:pour|enfants?|de soir|d'anniv|music|commercial))|\bd[ée]fil(?:ement|er|ant|e|ez)\b(?! de mode)|\bfond (?:\w+ )?(?:sombre|clair|noir|blanc|chocolat|cr[eè]me|fonc[ée]|uni|de couleur|beige|marron)|\barri[eè]re-plan\b|\bpolice d['’][ée]criture\b|\btypographie\b|\bpalette de couleurs\b",
        r"\btexte (?:\w+ ){0,2}?(?:cr[eè]me|clair|fonc[ée]|blanc|noir|chaud|grand|dor[ée])\b|\bsite (?:web|internet|vitrine)\b|\b(?:une seule|seule) page\b|\bpage unique\b|\bpied de page\b|\bpremier [ée]cran\b|\b(?:grand|gros|beau|[ée]l[ée]gant) titre\b|\btitre (?:principal|[ée]l[ée]gant|accrocheur)\b",
        r"\b(?:grande|[ée]norme) (?:photo|image)\b|\b(?:photo|image) (?:\w+ ){0,3}?(?:grande|en grand|pleine largeur|en haut|au d[ée]but|en t[eê]te)\b",
        r"\b(?:pas (?:d['e] ?|de )|sans |aucune? |ni |n['e] ?(?:invent|ajout|mett)\w+ (?:pas |rien |aucune? )?(?:d['e] ?|de )?)(?:\w+ ){0,3}?(?:avis|t[ée]moignages?|r[ée]compenses?|prix invent\w+|certificats?|invent[ée]\w*)\b|\bn['e] ?invent\w+",
        r"\b(?:design|style) (?:tr[eè]s )?(?:moderne|[ée]l[ée]gant|minimaliste|simple|[ée]pur[ée])\b|\bune section (?:sur|avec|pour)\b",
    ],
    "de": [
        r"\w*überschrift\w*|\w*schaltfläche\w*|\bbutton\b(?= ?(?:$|[,.;:!?]|qqq|mit|für|zum|zur|unten|oben))|\b(?:groß|rund|klar)\w* buttons\b|\banimation(?:en)?\b|\banimiert\w*|\bscroll\w*|\w*hintergrund(?!musik|wissen|info)(?:s|es|bild|farbe)?\b|\w*schriftart\w*|\bfarbpalette\b|\bweb-?(?:site|seite)\b|\bhomepage\b|\beinseiter\b|\beine einzige seite\b|\bfußzeile\b|\bkopfzeile\b",
        r"\b(?:hell|dunkl|creme|weiß|groß|warm|schwarz)\w* (?:\w+ )?(?:schrift|text)\b",
        r"\bgroß\w* (?:\w+ ){0,3}?\w*(?:foto|bild|fotos|bilder)\b|\b\w*(?:foto|bild)s? (?:\w+ ){0,3}?(?:ganz oben|oben|am anfang)\b",
        r"\b(?:keine?|ohne|nicht|nichts) (?:\w+ ){0,3}?(?:bewertung|auszeichnung|rezension|kundenstimm|referenz|zertifikate|erfunden)\w*|\b(?:nichts|nicht) erfinden\b|\berfinde\w* (?:nichts|keine?)\b",
        r"\b(?:modern|elegant|schlicht|minimalistisch|schön|klar)\w* (?:\w+ )?(?:design|stil|look)\b|\beine? (?:abschnitt|bereich) (?:über|mit|für|zu)\b",
    ],
    "pt": [
        r"\bbot[aã]o\b|\bbot[oõ]es (?:grandes|arredond\w+)|\banima(?:ção|cao|ções|coes)\b(?! (?:infantil|para|de festas))|\brolagem\b|\brolar\b|(?<!ao )(?<!no )\bfundo\b(?= ?(?:$|[,.;]|(?:\w+ ){0,3}(?:escur|clar|branc|pret|creme|cor|chocolate|bege|marrom|cinz)))|\btipografia (?:\w+ )?(?:grande|elegante)|\bpaleta de cores\b",
        r"\btexto (?:\w+ )?(?:creme|claro|escuro|branco|preto|quente|grande)\b|\bsite\b(?= (?:para|com|simples|bonito|moderno|elegante)\b)|\bpágina (?:web|única)\b|\buma (?:só|única) página\b|\brodapé\b|\bcabeçalho\b|\bprimeira tela\b",
        r"\b(?:grande|enorme) (?:foto|imagem)\b|\b(?:foto|imagem) (?:\w+ ){0,3}?(?:grande|enorme|no topo|em cima|no início)\b",
        r"\b(?:sem|nenhum\w*|nada de|não (?:invent\w+|coloque\w*|adicione\w*|inclua\w*)) (?:\w+ ){0,3}?(?:avaliações|avaliacoes|depoimentos|pr[êeé]mios?|opiniões|certificados|inventad\w+)\b|\bnão invent\w+",
        r"\b(?:design|estilo|visual) (?:\w+ )?(?:moderno|elegante|minimalista|simples|limpo)\b|\buma seção (?:sobre|de|com|para)\b",
    ],
    "it": [
        r"\bpulsant[ei]\b|\bbottone\b|\banimazion[ei]\b(?! (?:per|di feste))|\bscorr(?:imento|endo|ere|i|e)\b|(?<!sullo )\bsfondo\b|\bpalette di colori\b|\bcaratteri (?:\w+ )?(?:grandi|eleganti)",
        r"\btesto (?:\w+ )?(?:crema|chiaro|scuro|bianco|nero|caldo|grande)\b|\bsito web\b|\bsito\b(?= (?:per|semplice|moderno|elegante|di una)\b)|\bpagina (?:web|unica)\b|\buna sola pagina\b|\bpi[eè] di pagina\b|\bprima schermata\b|\b(?:grande|elegante) titolo\b",
        r"\b(?:grande|enorme) (?:foto|immagine)\b|\b(?:foto|immagine) (?:\w+ ){0,3}?(?:grande|enorme|in alto|in cima)\b",
        r"\b(?:senza|nessun\w*|niente|non (?:invent\w+|aggiung\w+|mett\w+|inser\w+)) (?:\w+ ){0,3}?(?:recension\w+|prem[io]\b|testimonianz\w+|certificat\w+|inventat\w+)|\bnon invent\w+",
        r"\b(?:design|stile|aspetto) (?:\w+ )?(?:moderno|elegante|minimalista|semplice|pulito)\b|\buna sezione (?:su|sul|con|per)\b",
    ],
    "tr": [
        r"\bdüğme(?:si|sini|yi)?\b|\bbuton\w*|\banimasyon\w*|\bkaydır(?:ma|ır|ınca|dıkça)\w*|\barka ?plan\w*|\byazı tipi\w*|\brenk paleti\w*|\btek sayfa\w*|\bweb ?(?:sitesi|sayfası)\w*|\bilk ekran\w*",
        r"\b(?:krem|beyaz|koyu|açık|sıcak|büyük|siyah) (?:\w+ )?(?:metin|yazı)\w*|\bbüyük (?:\w+ ){0,3}?(?:fotoğraf(?!çı|hane)|görsel|resim)\w*|\b(?:üstte|en üstte) (?:\w+ ){0,3}?(?:fotoğraf|görsel)\w*|\b(?:fotoğraf|görsel)\w* (?:\w+ )?(?:üstte|en üstte|başta)\b",
        r"\b(?:yorum|ödül|değerlendirme|sertifika|referans)\w* (?:\w+ ){0,3}?(?:olmasın|ekleme\w*|yok|uydurma\w*|koyma\w*|istemi\w*)|\buydurma\w*",
        r"\b(?:modern|sade|şık|minimal|zarif) (?:\w+ )?(?:tasarım|stil|görünüm)\w*",
    ],
}
_COLOURED = [
    r"\b(?:red|blue|green|gold(?:en)?|orange|yellow|pink|purple|black|white|brown|cream|dark|light|bright|clear|simple|big|large) (?:\w+ )?buttons\b|^\W*(?:a |the |my |our )?(?:new |simple |small )?(?:site|web ?site|web ?page|page) (?:for|about)\b",
    r"\bbotones (?!de |y |e )\w+|\bbot[oõ]es (?!de |e )\w+|\bboutons (?!de |en |et |d')\w+|\w+e buttons\b|\w+ կոճակներ(?:ով|ը)?\W*$|(?<!\w)أزرار \w+|دکمه ?های \w+",
]
# "Phone at the top": a part of the site and its place.
_PLACE = (r"(?:at|near|in) the (?:very )?(?:top|bottom|header|footer|corner)|вверху|сверху|наверху|внизу|снизу|вгорі|зверху|нагорі|знизу|վերևում|ներքևում|في الأعلى|في الأسفل|في أعلى الصفحة|"
          r"در بالا|در پایین|بالای صفحه|پایین صفحه|arriba|abajo|en haut|en bas|oben|unten|no topo|em cima|embaixo|in alto|in basso|üstte|altta")
_ANY = re.compile(quality._arabic("|".join([*(p for ps in _DESIGN.values() for p in ps), *_COLOURED])), re.I)
_HEAD = re.compile(quality._arabic(_HEADLINE), re.I)
_ONLY_HEAD = re.compile(r"(?<!sub)(?<!sub-)headline(?! (?:act|show|set)\b)|заголов\w*|վերնագ\w*|تیتر\w*|\btitular\b|başlı[kğ]\w*", re.I)
_PRESS = re.compile(quality._arabic(_BUTTON), re.I)
# Sure even on the site of someone who makes sites: what not to add, and the colour of the text or the place of a photo.
_SURE = re.compile(quality._arabic("|".join(
    p for ps in _DESIGN.values() for p in ps
    if re.search(r"invent|выдум|вигад|հորին|تخترع|ساختگی|erfunden|uydurma|cream\||текст|տեքստ|نص|(?:photo|фото|foto|bild|նկար|صور|عکس|fotoğraf)", p) and not re.search(r"web|سایت|slider|slideshow", p))), re.I)
_MAKES_SITES = re.compile(
    r"\bweb[- ]?(?:design\w*|develop\w*)|\b(?:ui|ux|front-?end)\b|\bgraphic design\w*|\blogo design\w*|\bbranding\b|\bbrand identity\b|\bmotion design\w*|\banimator\b|\b(?:make|build|design|create)s? (?:web ?sites|landing pages|apps)\b|"
    r"веб-?(?:дизайн|разраб|розроб)\w*|(?:создан|разработк|розробк)\w+ сайт\w*|վեբ ?(?:դիզայն|ծրագրավոր)\w*|կայքերի|تصميم (?:ال)?مواقع|مصمم(?:ة)? مواقع|طراح(?:ی)? (?:وب ?)?سایت|"
    r"diseñ\w+ web|d[ée]velopp\w+ web|cr[ée]ation de sites|webentwickl\w*|webgestalt\w*|sviluppat\w+ web|programador\w* web|web tasarım\w*", re.I)

# An order to us. On a page it only counts in the request's own words: "Create your own bouquet" is for visitors.
_ORDER = re.compile(quality._arabic(
    r"^\W*(?:please |пожалуйста,? |por favor,? |bitte |lütfen )?(?:"
    r"(?:make|create|build|design|add|put|write|mention|show|include|i want|we want|i need|we need|i(?:'d| would) like|keep (?:it|the)|don't (?:add|use|show|write)|do not (?:add|use|show|write))\b|"
    r"(?:сделай|создай|добавь|покажи|размести|поставь|укажи|хочу|хотим|нужен|нужна|нужно|зроби|зробіть|створи|створіть|додай|покажіть|розмісти|потрібен|потрібна|потрібно)\w*|"
    r"(?:ստեղծ(?:իր|եք)|պատրաստ(?:իր|եք)|ավելացր(?:ու|եք)|ցույց (?:տուր|տվեք)|ուզում եմ)|"
    r"(?:أنشئ|اصنع|صمم|أضف|اعرض|ضع|أريد|نريد|أحتاج)(?!\w)|"
    r"(?:haz|hazme|crea|añade|agrega|pon|muestra|incluye|quiero|queremos|necesito)\b|(?:faça|crie|adicione|coloque|mostre|inclua|quero|queremos|preciso)\b|"
    r"(?:fai|creami|aggiungi|metti|mostra|inserisci|voglio|vorrei|vogliamo)\b|(?:fais|faites|crée[rz]?|créez|ajoute[rz]?|mets|mettez|affiche[rz]?|je veux|je voudrais|nous voulons)\b|"
    r"(?:erstell\w*|füge?|zeig\w*|ich (?:möchte|will|brauche)|wir (?:möchten|wollen|brauchen))\b)|"
    r"(?:بساز|اضافه کن|بگذار|بذار|نشان بده|می ?خواه)\w*\W*$|\b(?:oluşturun?|ekleyin?|gösterin?|istiyorum|istiyoruz)\W*$"), re.I)

_NAMES = (
    r"menu|opening (?:hours|times)|hours|address|contact(?: details| info| us)?|phone(?: number)?|prices|price ?list|services|gallery|about(?: us)?|map|location|team|faq|directions|footer|"
    r"меню|(?:часы|время|режим|график) работы|адрес|контакты|телефон|цены|прайс(?:-лист)?|услуги|галерея|о нас|карта|(?:години|графік|режим) роботи|адреса|контакти|ціни|послуги|про нас|"
    r"մենյու(?:ն)?|ճաշացանկ(?:ը)?|(?:աշխատանքային |բացման )?ժամեր(?:ը)?|հասցե(?:ն)?|կոնտակտներ(?:ը)?|կապ|հեռախոս(?:ը)?|գներ(?:ը)?|գնացուցակ(?:ը)?|ծառայություններ(?:ը)?|մեր մասին|քարտեզ(?:ը)?|"
    r"(?:ال)?قائمة(?: الطعام)?|ساعات (?:العمل|الدوام|الافتتاح)|أوقات العمل|العنوان|اتصل بنا|رقم الهاتف|(?:ال)?أسعار|(?:ال)?خدمات|معرض الصور|من نحن|الخريطة|"
    r"منو|ساعت ?(?:های|ات)? ?کار(?:ی)?|ساعات کار(?:ی)?|آدرس|نشانی|تماس(?: با ما)?|تلفن|شماره تماس|قیمت ?ها|گالری|درباره ما|نقشه|"
    r"men[uúùü]|carta|horarios?(?: de (?:apertura|atención))?|direcci[oó]n|contacto|tel[eé]fono|precios|servicios|galer[ií]a|sobre nosotros|mapa|"
    r"card[aá]pio|ementa|hor[aá]rios?(?: de (?:funcionamento|abertura|atendimento))?|endere[cç]o|morada|contat?ctos?|contatos?|telefone|preços|serviços|sobre nós|"
    r"orari(?:o)?(?: di apertura)?|indirizzo|contatti|telefono|prezzi|servizi|galleria|chi siamo|mappa|"
    r"carte|horaires?(?: d['’]ouverture)?|adresse|t[ée]l[ée]phone|prix|tarifs|galerie|[àa] propos|plan|"
    r"(?:speise)?karte|öffnungszeiten|kontakt|telefon(?:nummer)?|preise|preisliste|leistungen|über uns|anfahrt|"
    r"menü(?:sü)?|(?:çalışma|açılış) saatleri|adres|iletişim|fiyatlar|hizmetler|galeri|hakkımızda|harita")
_LITTLE = (r"(?:then|and|also|a|an|the|our|your|my|with|show|add|include|full|short|simple|next|затем|потом|и|наше|наши|потім|і|та|далі|հետո|և|նաև|ثم|و|بعد|سپس|"
           r"luego|después|y|el|la|los|las|un|una|depois|e|o|os|a|as|um|uma|poi|il|lo|gli|le|i|l['’]|puis|ensuite|et|les|la|un|une|dann|und|die|der|das|sonra|ve)")
_TOPIC = re.compile(quality._arabic(rf"\W*(?:{_LITTLE}\s+)*(?:{_NAMES})(?:\s*(?:,|&|/|\b{_LITTLE}\b)\s*(?:{_LITTLE}\s+)*(?:{_NAMES}))*\W*"), re.I)

_PLACED = re.compile(quality._arabic(rf"(?<!\w)(?:{_NAMES}|logo|логотип|لوگو|شعار|լոգո)(?:\w{{0,3}})? (?:number |clearly |big )?(?:{_PLACE})(?!\w)|(?<!\w)(?:{_PLACE}) (?:the )?(?:{_NAMES})(?!\w)"), re.I)


def _plain(text: str) -> str:
    return quality.plain(html_lib.unescape(text or "").replace("’", "'").replace("ı̇", "i").replace("İ", "i"))


def _bare(text: str) -> str:
    return " ".join(re.findall(r"\w+", _plain(text).casefold()))


def is_topic(text: str) -> bool:
    """Only the name of a part of a site: "Opening hours", "then the menu"."""
    return bool(_TOPIC.fullmatch(_plain(text)))


def _tells_a_fact(words: str) -> bool:
    from agent import facts, wording

    return bool(facts._PRICED.search(words) or wording._hours(words) or quality._EMAIL.search(words) or facts._DATE.search(words)
                or any(len(re.sub(r"\D", "", m[0])) >= 7 for m in quality._PHONE.finditer(words)))


_OURS = re.compile(r"\b(?:our|my|unsere[rn]?|meine[rn]?|notre|nuestr[ao]|nosso|nostro) (?:own )?(?:web ?site|web ?page|site(?: web| internet)?|sitio web|sito(?: web)?|página web)\b", re.I)


def is_instruction(text: str, sure: bool = False) -> bool:
    """About how the site should look, or what not to put on it. `sure`: only what can be nothing else, for the site of
    someone who makes sites themselves."""
    words = _plain(text)
    around = " ".join(_OURS.sub(" ", _plain(_QUOTE.sub(_Q, words))).split())
    if not around or _tells_a_fact(around):
        return False
    label = "qqq" in around and bool(_HEAD.search(around) or _PRESS.search(around))
    if sure:
        return label or bool(_SURE.search(around))
    return label or bool(_ANY.search(around) or _ONLY_HEAD.search(around) or _PLACED.search(around))


def makes_sites(said: str) -> bool:
    """The person designs or builds sites themselves: "clear buttons" may be what they sell."""
    return bool(_MAKES_SITES.search(_plain(said)))


def is_order(text: str) -> bool:
    return bool(_ORDER.search(_plain(text)))


def reads(language: str) -> bool:
    """Whether code can tell an instruction from a fact in this language."""
    return (language or "en").strip().lower().replace("_", "-").split("-")[0] in LANGUAGES


# ---- the headline -------------------------------------------------------------------------------------------------------

def asked_headline(said: str) -> str:
    """The words the person quoted as the headline of their site; "" when they gave none."""
    found = _found(said)
    for i, (m, words) in enumerate(found):
        if re.search(r"\d", words) and "عنوان" in said or len(words) > 90 or words not in quoted(said):
            continue
        after = re.split(r"[,.;:!?\n]", said[m.end():m.end() + 30])[0]
        if _PRESS.match(_plain(after)):
            continue  # "Find us" button
        start = max(found[i - 1][0].end() if i else 0, m.start() - 50)
        before = re.split(r"[,.;!?\n]", said[start:m.start()])[-1]
        heads = list(_HEAD.finditer(_plain(before)))
        if heads and not _PRESS.search(_plain(before)[heads[-1].end():]):
            return words
        if (h := _HEAD.search(_plain(after))) and not _PRESS.search(_plain(after)[:h.start()]):
            return words
    return ""


def keep_headline(files: list[SiteFile], headline: str) -> list[SiteFile]:
    """The home page opens with the headline the person asked for, word for word."""
    if not headline:
        return files
    out = []
    for f in files:
        if f.path == "index.html" and f.encoding == "utf8":
            h1 = structure.tree(f.content).find("h1")
            if h1 is not None and h1.find("img") is None and headline not in " ".join(html_lib.unescape(structure.text_of(f.content, h1)).split()):
                f = f.model_copy(update={"content": f.content[:h1.inner] + html_lib.escape(headline, quote=False) + f.content[h1.close:]})
        out.append(f)
    return out


def spoils(issue: Issue, said: str) -> bool:
    """The Reviewer's correction would change words the person put in quotes."""
    old, new = (" ".join(t.split()).casefold() for t in (issue.words, issue.instead))
    return bool(old) and any(q in old and q not in new or len(old.split()) > 1 and old in q for q in map(str.casefold, quoted(said)))


# ---- the last look before publishing --------------------------------------------------------------------------------------

_SENTENCE = re.compile(r".+?(?:[.!?։؟…]+[\"”»“'’]?(?=\s|$)|$)\s*", re.S)
_TEXTS = ("p", "li", "dd", "dt", "figcaption", "h1", "h2", "h3", "h4", "blockquote", "small", "span", "div", "summary", "td", "strong", "em")
_WITHIN = {"br", "span", "strong", "em", "b", "i", "small", "bdi", "q", "mark"}
_META = re.compile(r"""(<meta\b[^>]*\b(?:name|property)=["'](?:description|og:description|twitter:description)["'][^>]*\bcontent=")([^"]*)(")""", re.I)


class _Judge:
    def __init__(self, said: str, planned: list[str], sites: bool):
        from agent import facts

        self.stems, self.said, self.sites = facts._stems, _bare(said), sites
        told = [t for line in (said, *planned) for t in [*re.split(r"(?<=[.!?։؟])\s+|\n", line), line] if is_instruction(t, sure=sites)]
        self.told = [facts._stems(_plain(t)) for t in dict.fromkeys(told) if len(t) < 600]

    def bad(self, sentence: str) -> bool:
        words = _bare(sentence)
        if not words or is_topic(sentence):
            return False
        if is_instruction(sentence, sure=self.sites):
            stems = self.stems(_plain(sentence))
            # One of the person's instructions, or the plan's wording of it; not any sentence with a word like it.
            return words in self.said or any(sum(any(s.startswith(t) or t.startswith(s) for t in told) for s in stems) * 4 >= len(stems) * 3 for told in self.told)
        return len(words.split()) > 2 and words in self.said and is_order(sentence) and not _tells_a_fact(_plain(sentence))

    def left(self, text: str) -> str:
        """`text` without its instructions; a real fact in the same sentence stays."""
        out = []
        for s in _SENTENCE.findall(" ".join(text.split())):
            if not self.bad(s):
                out.append(s.strip())
                continue
            parts = [p.strip(" .") for p in re.split(r"[,;]\s+", s)]
            kept = [p for p in parts if len(_bare(p).split()) > 1 and _bare(p) in self.said and not self.bad(p)
                    and not is_instruction(p) and not is_topic(p) and not is_order(p)] if len(parts) > 1 else []
            if kept:
                out.append(structure._first_upper(", ".join(kept)) + ".")
        return " ".join(out).strip()


def clean(files: list[SiteFile], said: str, planned: list[str], before: dict[str, str] | None = None, name: str = "") -> list[SiteFile]:
    """The files with no instruction of the person's in their words. `planned`: the plan's own wording of the request.
    `before`: a live site's pages; what they say already is left alone. `name`: for a first headline that was one."""
    judge = _Judge(said, planned, makes_sites(said))
    out, count = [], 0
    for f in files:
        if f.encoding != "utf8" or extension(f.path) != "html" or (before or {}).get(f.path) == f.content:
            out.append(f)
            continue
        html, edits = f.content, []
        old = _bare(re.sub(r"<[^>]+>", " ", (before or {}).get(f.path, "")))
        done = -1
        for n in structure.tree(html).walk():
            if n.tag not in _TEXTS or n.start < done or any(c.tag not in _WITHIN for c in n.walk() if c is not n) \
                    or any(p.tag in ("a", "button", "nav", "head", "svg") for p in structure._ancestors(n)):
                continue
            text = html_lib.unescape(structure.text_of(html, n))
            if not text or old and _bare(text) in old:
                continue
            left = judge.left(text)
            if left == " ".join(text.split()):
                continue
            done = n.end
            if n.tag == "h1" and not left:
                left = next(iter(q for q in quoted(text) if q in quoted(said)), "") or name
                if not left:
                    continue
            if left:
                edits.append((n.inner, n.close, html_lib.escape(left, quote=False)))
            else:
                n = bare.whole(html, n)
                done = n.end
                edits.append((n.start, n.end, ""))
        new = structure.splice(html, _apart(edits)) if edits else html

        def meta(m: re.Match) -> str:
            text = html_lib.unescape(m[2])
            left = text if old and _bare(text) in old else judge.left(text)
            return m[0] if left == " ".join(text.split()) else m[1] + html_lib.escape(left) + m[3]

        new = _META.sub(meta, new)
        if edits:
            new = bare.labels(new)
        count += len(edits)
        out.append(f if new == html else f.model_copy(update={"content": new}))
    if count:
        log.info("orders.taken_out texts=%d", count)
    return out


def _apart(edits: list[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
    """Without the edits that lie inside a bigger one."""
    out: list[tuple[int, int, str]] = []
    for e in sorted(edits, key=lambda e: (e[0], -e[1])):
        if not out or e[0] >= out[-1][1]:
            out.append(e)
    return out
