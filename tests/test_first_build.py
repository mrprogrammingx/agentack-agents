"""The bakery that failed: "Baked this morning" cut to "Baked", the request's own instructions printed on the page, and
opening hours that were only a dash. Free: no model."""

import re
import pytest

from agent import autofix, bare, facts, mend, orders, quality
from agent.pipeline import Models, run_pipeline
from agent.schemas import Issue, MasterPlan, OwnerFact, Review, SiteFile, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, plan, review, site

BAKERY = ('Make a beautiful one-page website for Crumb & Co., a neighbourhood bakery. Dark chocolate background, warm cream text, one large '
          'bread photo at the top, big elegant headline "Baked this morning", then the menu, opening hours and a "Find us" button. Smooth, slow '
          "animations as you scroll. No reviews and no invented awards.")
MUST = ['Headline "Baked this morning"', "Gentle scroll reveals", "Warm cream text", "One large bread photo at the top", '"Find us" button',
        "No reviews", "No invented awards", "Opening hours", "the menu"]
LEAKS = ("Headline", "scroll", "cream text", "at the top", "button", "reviews", "awards")


class P:
    def __init__(self, *found, must=(), language="en"):
        self.owner_facts, self.must_include, self.request_language = list(found), list(must), language


def page(body, path="index.html"):
    return SiteFile(path=path, content=f'<html lang="en"><head><title>x</title></head><body><main>{body}</main></body></html>')


def section(inner):
    return f'<section class="section"><div class="container">{inner}</div></section>'


def _build(request, body="", planned=None, reviewed=None):
    built = site()
    built["files"][0]["content"] = built["files"][0]["content"].replace("</main>", body + "</main>") if "<h1" not in body else \
        __import__("re").sub(r"<main>.*</main>", lambda m: f"<main>{body}</main>", built["files"][0]["content"], flags=16)
    llm, shop = FakeLLM([(MasterPlan, planned or plan()), (SiteFiles, built), (Review, reviewed or review())]), FakeAgenTack()
    events = list(run_pipeline(request, llm=llm, agentack=shop.client(), models=Models("p", "b", "r")))
    assert events[-1].type == "published", events[-1]
    assert not any(e.type == "fixing" for e in events)
    return next(f.content for f in events[-1].files if f.path == "index.html")


HERO = '<section class="hero"><div class="container"><h1>{}</h1><p class="lead">Rye, wheat and a seat by the window.</p></div></section>'
BREAD = section("<h2>Bread</h2><p>Rye and wheat loaves, and a bench by the window to sit and eat.</p>")


def _h1(html):
    return re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S)[1]


# ---- a) the headline ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("h1", ["Baked this morning", "Baked <em>this morning</em>", "Baked<br>this morning"])
def test_quoted_words_stay_exactly_as_written(h1):
    html = _build(BAKERY, HERO.format(h1) + BREAD)
    assert "Baked this morning" in facts.page_words(html).replace("  ", " ")


def test_a_headline_someone_shortened_is_the_one_asked_for_again():
    assert _h1(_build(BAKERY, HERO.format("Baked") + BREAD)) == "Baked this morning"


@pytest.mark.parametrize("request_,h1", [
    ('A bakery site with the headline “Baked this morning”.', "Baked this morning"),
    ('Сайт пекарни с заголовком «Испечено сегодня утром».', "Испечено сегодня утром"),
    ("Կայք փռի համար՝ «Թարմ հաց այս երեկո» վերնագրով։", "Թարմ հաց այս երեկո"),
    ('Une boulangerie, titre : « Cuit ce matin ».', "Cuit ce matin"),
    ('Eine Bäckerei mit der Überschrift „Heute gebacken“.', "Heute gebacken"),
    ('موقع لمخبز بعنوان كبير «خبز هذا المساء»', "خبز هذا المساء"),
    ('"Baked this morning" as the headline, please', "Baked this morning"),
    ('A bakery with a big headline and a "Find us" button', ""), ('"Find us" button and headline', ""),
    ("العنوان: «شارع الحمرا 12»", ""), ("The baker's shop and its customers' garden, big headline", "")])
def test_the_headline_asked_for_is_found_in_every_kind_of_quotes(request_, h1):
    assert orders.asked_headline(request_) == h1


def test_an_event_never_says_tonight_by_itself_and_its_headline_is_never_cut():
    request = "A page for our garden party on 14 August at 19:00."
    html = _build(request, HERO.format("A long table under the trees tonight") + section("<h2>Food</h2><p>Join us tonight at the long table. Bring a chair.</p><p>There is bread.</p>"),
                  planned=plan(headline="A table under the garden trees"))
    text = facts.page_words(html)
    assert "tonight" not in text and _h1(html) == "A table under the garden trees" and "Bring a chair" in text


def test_a_headline_with_no_other_words_for_it_takes_the_sites_name_not_half_a_line():
    out = mend._no_relative_dates("<body><h1>Baked this morning</h1><p>Baked this morning.</p><p>Come in tomorrow for rye bread.</p></body>", name="Rye House")
    assert out == "<body><h1>Rye House</h1><p>Come in for rye bread.</p></body>"


def test_quoted_words_are_no_complaint_and_the_rest_still_is():
    found = quality.relative_dates("Baked this morning. Join us tonight.", 'headline "Baked this morning"')
    assert found == ["tonight"]
    assert quality.relative_dates("Party tonight", "never write \"tonight\"") == ["tonight"]


def test_the_reviewer_cannot_take_out_quoted_words():
    wrong = {"category": "made_up", "path": "index.html", "detail": "wrong tomorrow", "words": "Baked this morning", "instead": "Baked daily"}
    assert "Baked this morning" in _build(BAKERY, HERO.format("Baked this morning") + BREAD, reviewed=review(False, [wrong]))


# ---- b) instructions are not facts ------------------------------------------------------------------------------------

def test_the_bakerys_instructions_never_reach_the_page():
    planned = plan(must_include=MUST, owner_facts=[{"kind": "feature", "said": "Smooth, slow animations as you scroll", "label": "Gentle scroll reveals"},
                                                   {"kind": "hours", "said": "opening hours", "label": "Opening hours", "value": "—"}])
    text = facts.page_words(_build(BAKERY, HERO.format("Baked this morning") + BREAD, planned=planned))
    assert not [w for w in LEAKS if w.casefold() in text.casefold()], text
    assert "—" not in text


INSTRUCTIONS = {
    "en": ['Headline "Fresh bread"', "Warm cream text", "Dark chocolate background", "One large bread photo at the top", '"Find us" button',
           "Smooth, slow animations as you scroll", "No reviews", "No invented awards", "Don't invent anything", "then the menu", "Opening hours",
           "A section about our team", "Elegant, modern design", "Clear blue buttons", "Phone at the top", "A site for Silver Comb"],
    "hy": ["Մեծ վերնագիր «Թարմ հաց»", "Տաք կրեմագույն տեքստ", "Մուգ շոկոլադե ֆոն", "Վերևում հացի մեծ լուսանկար", "«Գտեք մեզ» կոճակ",
           "Դանդաղ անիմացիաներ ոլորելիս", "Առանց կարծիքների", "Մի հորինեք մրցանակներ", "Աշխատանքային ժամեր", "Հեռախոսը վերևում", "Կապույտ կոճակներ"],
    "ru": ["Крупный заголовок «Свежий хлеб»", "Тёплый кремовый текст", "Тёмно-шоколадный фон", "Одно большое фото хлеба вверху", "Кнопка «Как нас найти»",
           "Плавная анимация при прокрутке", "Без отзывов", "Не выдумывайте награды", "затем меню", "Часы работы", "Синие кнопки", "Телефон вверху"],
    "uk": ["Великий заголовок «Свіжий хліб»", "Теплий кремовий текст", "Темно-шоколадне тло", "Одне велике фото хліба вгорі", "Кнопка «Як нас знайти»",
           "Плавна анімація під час прокручування", "Без відгуків", "Не вигадуйте нагород", "Години роботи", "Сині кнопки", "Телефон вгорі"],
    "ar": ["عنوان كبير «خبز طازج»", "نص كريمي دافئ", "خلفية بلون الشوكولاتة الداكنة", "صورة خبز كبيرة في الأعلى", "زر «موقعنا»",
           "حركات بطيئة عند التمرير", "بدون تقييمات", "لا تخترع جوائز", "ساعات العمل", "أزرار زرقاء", "رقم الهاتف في الأعلى"],
    "fa": ["تیتر بزرگ «نان تازه»", "متن کرم گرم", "پس‌زمینهٔ شکلاتی تیره", "یک عکس بزرگ نان در بالا", "دکمهٔ «ما را پیدا کنید»",
           "انیمیشن آرام هنگام اسکرول", "بدون نظرات", "جایزهٔ ساختگی ننویسید", "ساعات کاری", "دکمه‌های آبی", "تلفن در بالا"],
    "es": ["Título grande «Pan recién hecho»", "Texto crema cálido", "Fondo de chocolate oscuro", "Una foto grande de pan arriba", "Botón «Encuéntranos»",
           "Animaciones suaves al desplazarse", "Sin reseñas", "No inventes premios", "Horario de apertura", "Botones azules", "Teléfono arriba"],
    "fr": ["Grand titre « Pain frais »", "Texte crème chaud", "Fond chocolat noir", "Une grande photo de pain en haut", "Bouton « Nous trouver »",
           "Animations lentes au défilement", "Pas d'avis", "N'inventez pas de récompenses", "Horaires d'ouverture", "Boutons bleus", "Téléphone en haut"],
    "de": ["Große Überschrift „Frisches Brot“", "Warmer cremefarbener Text", "Dunkler Schokoladenhintergrund", "Ein großes Brotfoto oben", "Button „So finden Sie uns“",
           "Sanfte Animationen beim Scrollen", "Keine Bewertungen", "Keine erfundenen Auszeichnungen", "Öffnungszeiten", "Blaue Buttons", "Telefon oben"],
    "pt": ["Título grande «Pão fresco»", "Texto creme quente", "Fundo de chocolate escuro", "Uma foto grande de pão no topo", "Botão «Encontre-nos»",
           "Animações suaves ao rolar", "Sem avaliações", "Não invente prêmios", "Horário de funcionamento", "Botões azuis", "Telefone no topo"],
    "it": ["Titolo grande «Pane fresco»", "Testo crema caldo", "Sfondo cioccolato scuro", "Una grande foto del pane in alto", "Pulsante «Trovaci»",
           "Animazioni lente durante lo scorrimento", "Nessuna recensione", "Non inventare premi", "Orari di apertura", "Pulsanti blu", "Telefono in alto"],
    "tr": ["Büyük başlık «Taze ekmek»", "Sıcak krem metin", "Koyu çikolata arka plan", "Üstte büyük bir ekmek fotoğrafı", "«Bizi bulun» düğmesi",
           "Kaydırırken yavaş animasyonlar", "Yorum olmasın", "Uydurma ödül eklemeyin", "Çalışma saatleri", "Mavi butonlar", "Telefon üstte"],
}
FACTS = {
    "en": ["Dogs welcome", "Garden tables in summer", "Dark chocolate", "Photo prints on canvas", "Gluten-free bread", "No stairs", "Live background music",
           "Large photo studio", "Zips, buttons and ribbons", "Call or text", "Hair colour", "Skin fades", "Free parking behind the shop", "No photos during the ceremony",
           "Emergency repairs and boiler service", "Rooms at the top of the house", "Table by the window"],
    "hy": ["Շների մուտքը թույլատրված է", "Ամռանը սեղաններ այգում", "Մուգ շոկոլադ", "Անվճար կայանատեղի", "Հարսանեկան լուսանկարահանում"],
    "ru": ["Можно с собаками", "Летом столики в саду", "Тёмный шоколад", "Бесплатная парковка", "Большая фотостудия", "Детская анимация", "Без глютена", "Печать фото на холсте"],
    "uk": ["Можна з собаками", "Влітку столики в саду", "Темний шоколад", "Безкоштовна парковка", "Без глютену", "Велика фотостудія"],
    "ar": ["الكلاب مرحب بها", "طاولات في الحديقة صيفا", "شوكولاتة داكنة", "موقف سيارات مجاني", "خبز بدون غلوتين", "تصوير حفلات الزفاف"],
    "fa": ["ورود سگ آزاد است", "میز در باغ در تابستان", "شکلات تلخ", "پارکینگ رایگان", "نان بدون گلوتن", "عکاسی عروسی", "درمان عفونت دندان", "محیطی آرامش‌بخش برای همه"],
    "es": ["Se admiten perros", "Mesas en el jardín en verano", "Chocolate negro", "Patio al fondo", "Pan sin gluten", "Animación infantil", "Fotos de boda"],
    "fr": ["Chiens bienvenus", "Tables au jardin en été", "Chocolat noir", "Parking gratuit", "Pain sans gluten", "Salle au fond", "Photos de mariage", "Sans rendez-vous"],
    "de": ["Hunde willkommen", "Tische im Garten im Sommer", "Dunkle Schokolade", "Kostenlose Parkplätze", "Brot ohne Gluten", "Ruhige Hintergrundmusik", "Hochzeitsfotos im Garten"],
    "pt": ["Cães são bem-vindos", "Mesas no jardim no verão", "Chocolate amargo", "Estacionamento gratuito", "Pão sem glúten", "Pátio ao fundo", "Animação infantil"],
    "it": ["Cani benvenuti", "Tavoli in giardino d'estate", "Cioccolato fondente", "Parcheggio gratuito", "Pane senza glutine", "Foto di matrimonio", "Tipografia artigianale"],
    "tr": ["Köpekler girebilir", "Yazın bahçede masalar", "Bitter çikolata", "Ücretsiz otopark", "Glutensiz ekmek", "Düğün fotoğrafçılığı"],
}


def test_every_language_we_support_is_here():
    assert set(INSTRUCTIONS) == set(FACTS) == set(facts.APPOINTMENT) == set(orders.LANGUAGES)


@pytest.mark.parametrize("language,text", [(k, t) for k, v in INSTRUCTIONS.items() for t in v])
def test_an_instruction_is_never_a_fact(language, text):
    said = f"{text}."
    fact = OwnerFact(kind="feature", said=text, label=text)
    assert facts.collect(P(fact, must=[text], language=language), said) == []
    assert facts.for_visitors(fact, language, language) is None


@pytest.mark.parametrize("language,text", [(k, t) for k, v in FACTS.items() for t in v])
def test_a_real_fact_is_still_put_back(language, text):
    for p in (P(OwnerFact(kind="feature", said=text, label=text), language=language), P(must=[text], language=language)):
        own = facts.collect(p, f"{text}.")
        out, _ = facts.restore([page(section("<h2>A</h2><p>B</p>"))], own, language, language)
        assert text in out[0].content


def test_prices_hours_and_contacts_inside_an_instruction_are_still_facts():
    said = 'Big headline "Rye", large photo at the top. Rye bread 3 euro. Open Monday to Friday 9 to 18. Dogs welcome.'
    kinds = {(f.kind, f.label) for f in facts.collect(P(must=["Dogs welcome", "large photo at the top"]), said)}
    assert kinds == {("price", "Rye bread"), ("hours", "Monday to Friday"), ("feature", "Dogs welcome")}


def test_in_a_language_code_cannot_read_only_the_planners_facts_are_put_back():
    text = "Μεγάλος τίτλος και κουμπί"
    assert facts.collect(P(must=[text], language="el"), text) == []
    dogs = OwnerFact(kind="feature", said="Σκύλοι ευπρόσδεκτοι", label="Σκύλοι ευπρόσδεκτοι")
    assert facts.collect(P(dogs, language="el"), dogs.said) == [dogs]


# ---- c) no empty values -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("empty", ["—", "-", "–", "…", "N/A", "TBD", "To be confirmed", "?", "уточняется", "նշված չէ", "غير محدد", "نامشخص", "<span>—</span>", "&mdash;", "&nbsp;"])
def test_an_empty_value_goes_with_its_label(empty):
    out = bare.empty_values(f"<dl><div><dt>Opening hours</dt><dd>{empty}</dd></div><div><dt>Address</dt><dd>Mill Lane 4</dd></div></dl>")
    assert "Opening hours" not in out and "<dd>Mill Lane 4</dd>" in out


@pytest.mark.parametrize("html", [
    "<div><h3>Opening hours</h3><p>—</p></div>", "<ul><li>Opening hours: —</li></ul>", "<p>Opening hours: TBD</p>", "<table><tr><th>Opening hours</th><td>—</td></tr></table>",
    "<ul><li><span>Opening hours</span><span>—</span></li></ul>", "<dl><dt>Opening hours</dt><dd>—</dd></dl>", '<div><h3><span class="icon" data-icon="clock"></span> Opening hours</h3><p>—</p></div>'])
def test_an_empty_value_goes_however_it_is_written(html):
    out = bare.empty_values(f"<main><p>Bread</p>{html}</main>")
    assert "Opening hours" not in out and "—" not in out and "<p>Bread</p>" in out


@pytest.mark.parametrize("html", [
    "<dl><dt>Hours</dt><dd>9:00 <span>–</span> 18:00</dd></dl>", "<p>Bread — and butter</p>", '<dl><dt>Parking</dt><dd><span class="icon" data-icon="check"></span></dd></dl>',
    '<li><span class="menu__name">Rye</span><span class="menu__dots" aria-hidden="true"></span><span class="menu__price">3 euro</span></li>',
    "<dl><dt>Monday</dt><dt>Tuesday</dt><dd>9 to 18</dd></dl>", "<p>Hours: 9 to 18</p>"])
def test_what_has_a_value_stays(html):
    assert bare.empty_values(html) == html


def test_a_built_site_has_no_empty_value():
    html = _build("A bakery website", section("<h2>Bread</h2><p>Rye loaves and a bench by the window.</p><dl class=\"fact-row\"><div><dt>Opening hours</dt><dd>—</dd></div></dl>"))
    assert "Opening hours" not in html.split("<body", 1)[1] and "Rye loaves" in html


# ---- d) the last check ---------------------------------------------------------------------------------------------------

LEAKED = section('<p class="lead">Headline "Baked this morning". Gentle scroll reveals. Warm cream text. One large bread photo at the top. "Find us" button. '
                 "Dogs welcome. No reviews. No invented awards.</p>")


def test_no_instruction_is_published_even_when_the_builder_wrote_it():
    text = facts.page_words(_build(BAKERY + " Dogs welcome.", HERO.format("Baked this morning") + BREAD + LEAKED, planned=plan(must_include=MUST)))
    assert not [w for w in LEAKS if w.casefold() in text.casefold()], text
    assert "Dogs welcome" in text and "Baked this morning" in text


def test_the_planners_own_wording_of_an_instruction_is_known_too():
    planned = plan(owner_facts=[{"kind": "feature", "said": "Smooth, slow animations as you scroll", "label": "Gentle scroll reveals"}])
    assert "Gentle" not in _build(BAKERY, HERO.format("Baked this morning") + BREAD + section("<h2>Us</h2><p>Gentle scroll reveals. A bench by the door.</p>"), planned=planned)


def _change(live, new):
    built = site()
    built["files"][0]["content"] = built["files"][0]["content"].replace("</main>", new + "</main>")
    old = [SiteFile(path=f["path"], content=f["content"].replace("</main>", live + "</main>") if f["path"] == "index.html" else f["content"]) for f in site()["files"]]
    shop = FakeAgenTack()
    first = shop.client().create_site(old)
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, built), (Review, review())])
    events = list(run_pipeline("Add a line about rye bread. No reviews.", llm=llm, agentack=shop.client(), models=Models("p", "b", "r"), site_id=first.site_id, current_files=old))
    assert events[-1].type == "published", events[-1]
    return next(f.content for f in events[-1].files if f.path == "index.html")


def test_a_change_to_a_live_site_adds_no_instruction_and_no_empty_value():
    html = _change("", "<p>Rye bread by the loaf.</p><p>No reviews.</p><dl><dt>Opening hours</dt><dd>—</dd></dl>")
    assert "Rye bread by the loaf" in html and "No reviews" not in html and "Opening hours" not in html


def test_what_a_live_site_had_already_stays():
    row = "<dl><dt>Opening hours</dt><dd>—</dd></dl>"
    assert row in _change(row, row + "<p>Rye bread by the loaf.</p>")


def test_a_section_with_nothing_else_goes_whole():
    html = _build(BAKERY, HERO.format("Baked this morning") + BREAD + section("<h2>The menu</h2><p>Smooth, slow animations as you scroll.</p>"))
    assert "animations" not in html.split("<body", 1)[1] and "The menu" not in html


def test_what_the_page_says_to_visitors_stays():
    said = BAKERY + " Large photo prints on canvas 50 euro."
    body = "<h1>Baked this morning</h1><p>Dark chocolate and cream cakes.</p><p>Large photo prints on canvas, 50 euro.</p><p>Create your own box of buns.</p>" \
           '<a class="button" href="#visit">Find us</a><h2>Opening hours</h2><p>Scroll down for the bread.</p>'
    files = [page(body)]
    assert orders.clean(files, said, []) == files


@pytest.mark.parametrize("text", [
    "We take one large photo of the whole family.", "Book on our website.", "Our style is simple.", "Large type books.", "Children's section with a reading corner.",
    "No awards ceremony this year.", "Fondo de armario.", "Un site classé.", "Kein Zertifikat nötig.", "Site plan and permits.", "Family photos on the beach at sunset."])
def test_a_sentence_with_a_word_like_it_stays(text):
    files = [page(f"<p>{text}</p>")]
    assert orders.clean(files, BAKERY + " One large family photo on the page.", MUST) == files


def test_a_web_designers_services_stay():
    said = "A site for me, a web designer. I make landing pages with smooth animations and clear buttons. No reviews."
    files = [page("<p>Landing pages with smooth animations and clear buttons.</p><p>No reviews.</p>")]
    out = orders.clean(files, said, [])[0].content
    assert "Landing pages with smooth" in out and "No reviews" not in out


def test_a_designers_own_services_are_facts():
    said = "A site for my studio: brand identity, logo and colour palette. Warm cream text."
    own = facts.collect(P(must=["logo and colour palette", "Warm cream text"]), said)
    assert [f.label for f in own] == ["Logo and colour palette"] == [facts.for_visitors(f, sites=True).label for f in own]


def test_on_a_change_only_new_words_are_looked_at():
    files = [page("<p>One large photo at the top.</p><p>Make the button green.</p>")]
    out = orders.clean(files, "One large photo at the top. Make the button green.", [], {"index.html": page("<p>One large photo at the top.</p>").content})[0].content
    assert "One large photo" in out and "green" not in out


def test_the_page_description_is_looked_at_too():
    f = page("<h1>Rye House</h1>")
    f = f.model_copy(update={"content": f.content.replace("<title>", '<meta name="description" content="Bread by the river. No reviews."><title>')})
    assert 'content="Bread by the river."' in orders.clean([f], BAKERY, [])[0].content


@pytest.mark.parametrize("language,text", [(k, t) for k, v in INSTRUCTIONS.items() for t in v])
def test_the_last_check_works_in_every_language(language, text):
    if orders.is_topic(text):
        return  # "Opening hours" is a heading like any other
    out = orders.clean([page(f"<p>{FACTS[language][0]}.</p><p>{text}.</p>")], f"{text}. {FACTS[language][0]}.", [])[0].content
    assert text not in out and FACTS[language][0] in out


# ---- what the first real bakery build still got wrong ----------------------------------------------------------------

FADE = (".hero-fade { opacity: 0; transform: translateY(2rem); animation: rise-in 1.4s ease .3s forwards; }\n"
        "@keyframes rise-in { to { opacity: 1; transform: none; } }")


def css(text):
    return SiteFile(path="styles.css", content=text)


@pytest.mark.parametrize("rules", [
    FADE,
    ".hero-fade { opacity:0 } .hero-fade { animation: rise-in 1s forwards }",
    "@media (min-width: 40em) { .hero-fade { opacity: 0.0; animation: rise-in 1s both } }",
])
def test_what_fades_in_is_seen_by_people_who_turned_animation_off(rules):
    """The real page's headline and button never appeared for them."""
    out = autofix.seen_without_motion([css(rules)])[0].content
    assert "@media (prefers-reduced-motion: reduce) { .hero-fade { opacity: 1 !important; transform: none !important; } }" in out
    assert autofix.seen_without_motion([css(out)])[0].content == out  # once


@pytest.mark.parametrize("rules", [
    ".tip { opacity: 0 } .tip:hover { opacity: 1 }", ".a { opacity: .5; animation: x 1s }", "@keyframes x { from { opacity: 0; animation: none } }",
    ".box { opacity: 0; animation: none }",
])
def test_what_is_hidden_on_purpose_stays_hidden(rules):
    assert autofix.seen_without_motion([css(rules)])[0].content == rules


FIND = ('<header class="site-header"><nav class="site-nav"><ul><li><a href="#menu">Menu</a></li><li><a href="#hours">Hours</a></li>'
        '<li><a href="#find-us">Find us</a></li></ul></nav></header>')
SELF = ('<section class="hero"><div class="container"><h1>Baked this morning</h1><div class="actions"><a class="button" href="#menu">See the menu</a></div></div></section>'
        '<section class="section" id="menu"><div class="container"><h2>Menu</h2><p>Rye <a href="#hours">and when</a>.</p></div></section>'
        '<section class="section" id="find-us"><div class="container"><h2>Find us</h2><p>On the corner.</p><div class="center">\n'
        '<a class="button" href="#find-us"><span class="icon" data-icon="map-pin"></span>Find us</a></div></div></section>')


def test_no_link_to_a_section_that_is_gone_and_no_button_to_where_it_stands():
    html = bare.working_links([page(FIND + SELF)])[0].content
    assert "#hours" not in html and "Hours" not in html and "Rye and when." in html
    hero, rest = html.split('id="menu"')
    assert hero.count('href="#find-us"') == 2 and 'button--ghost' in hero  # the menu, and the button they asked for
    assert 'href="#find-us"' not in rest and "On the corner." in rest and '<div class="center">' not in rest


def test_links_that_work_stay_and_a_live_pages_own_are_left_alone():
    good = page('<a class="skip-link" href="#main">Skip</a><div id="main"></div><a href="#">Top</a><a href="#top">Top</a><a href="menu.html#bread">Bread</a>')
    menu = page('<h2 id="bread">Bread</h2><a href="index.html#nowhere">Home</a>', "menu.html")
    out = bare.working_links([good, menu])
    assert out[0].content == good.content and "Home" in out[1].content and "#nowhere" not in out[1].content
    assert bare.working_links([menu, good], {"menu.html": menu.content})[0].content == menu.content


def test_a_button_beside_a_pin_is_no_address():
    from agent import jsonld
    html = page(SELF + "<p>Crumb</p>")
    assert jsonld.facts([html], "Crumb") is None
    where = page("<p>Crumb</p><p><span data-icon='map-pin'></span><a href='https://maps.example/x'>4 Mill Lane, York</a></p>")
    assert jsonld.facts([where], "Crumb")["address"]["streetAddress"] == "4 Mill Lane, York"


@pytest.mark.parametrize("told,shown", [
    ('A page for the bakery. It has a big photo, headline ', "A page for the bakery. Send a phone number."),
    ('One-page site with a photo hero, headline', "A bakery that bakes. Send a phone number."),
    ("A page for the bakery with a menu.", "A page for the bakery with a menu. Send a phone number."),
])
def test_the_answer_never_stops_in_the_middle_of_a_sentence(told, shown):
    from agent.pipeline import summary_event
    planned = MasterPlan(**{**plan(), "summary": "A bakery that bakes."})
    built = SiteFiles(**{**site(), "summary": told})
    assert summary_event(built, planned, [], add="Send a phone number.")["text"] == shown


def test_the_real_bakery_page_comes_out_whole():
    html = _build(BAKERY, FIND + SELF.replace("On the corner.", "On the corner, with a bench by the window to sit and eat."))
    ids = set(__import__("re").findall(r'id="([^"]+)"', html))
    assert all(h in ids for h in __import__("re").findall(r'href="#([^"]+)"', html))
