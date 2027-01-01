"""Two websites made on the live builder on 2027-01-01, as visitors read them (tests/fixtures/first_sites): a café in the food design and a
guest house in the usual one. Every fault they had, with their own texts. Free: no model."""

import io
import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from agent import bare, beside, checks, cutoff, details, examples, facts, invented, quality, render, repeats, stock, unnamed, wording
from agent.food import looks, photos, write
from agent.food.content import FoodContent, Photo
from agent.food.render import render as draw
from agent.schemas import MasterPlan, SiteFile

CAFE = "A website for Creek Coffee, a small café in Dubai."
HOUSE = "A website for Dilijan House, a guest house in Dilijan, Armenia, with 8 rooms and a small restaurant."
HERE = Path(__file__).parent / "fixtures" / "first_sites"


def live(*names: str) -> list[SiteFile]:
    paths = {"dilijan-house": "index.html", "dilijan-rooms": "rooms.html", "dilijan-restaurant": "restaurant.html"}
    return [SiteFile(path=paths[n], content=(HERE / f"{n}.html").read_text()) for n in names or paths]



def read(files: list[SiteFile]) -> str:
    return " ".join(quality.page_text(f.content) for f in files)


# ---- 1. the circle behind the cut-out ------------------------------------------------------------------------------------

def plate(w: int = 900, h: int = 835) -> bytes:
    """A white plate with a grey rim on white, its soft shadow running out of the picture on the left, as the live photo's did."""
    im = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((0, h // 3, w // 4, h * 2 // 3), fill=(236, 236, 236))
    d.ellipse((60, 60, w - 60, h - 60), fill=(248, 248, 248), outline=(120, 120, 120), width=6)
    d.ellipse((300, 200, 600, 480), fill=(90, 50, 20))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def cafe(w: int = 848, h: int = 787, tone: str = "cobalt") -> dict[str, str]:
    c = FoodContent(name="Creek Coffee", language="en", look="morning", tone=tone, kind="Small café", headline="Coffee in Dubai",
                    hero_photo="images/design-first.webp", photos=[Photo(path="images/design-first.webp", alt="Coffee", width=w, height=h, plain=True, names_headline=True)])
    return {f.path: f.content for f in draw(c)}


@pytest.mark.parametrize("w,h", [(848, 787), (1200, 500), (720, 1300)])
def test_real_the_circles_edge_never_crosses_the_cut_out(real_browser, w, h):
    from playwright.sync_api import sync_playwright

    files = cafe(w, h)
    buf = io.BytesIO()
    Image.new("RGB", (w, h), "#eee").save(buf, "PNG")
    css = "\n".join(files[p] for p in files if p.endswith(".css"))
    html = files["index.html"].replace("</head>", f"<style>{css}</style></head>")
    with sync_playwright() as p:
        browser = p.chromium.launch(args=render.BROWSER_ARGS)
        try:
            for width, height in ((1440, 900), (1024, 768), (1920, 1080), (390, 844), (768, 1024)):
                page = browser.new_page(viewport={"width": width, "height": height})
                page.route("**/*", lambda r: r.fulfill(body=buf.getvalue(), content_type="image/png") if "design-first" in r.request.url else r.abort())
                page.route("http://site.test/", lambda r: r.fulfill(body=html, content_type="text/html"))
                page.goto("http://site.test/")
                m = page.evaluate("""() => { const f = document.querySelector('.hero__media'), i = f.querySelector('img').getBoundingClientRect(), b = f.getBoundingClientRect(),
                    s = getComputedStyle(f, '::before'); return {i: [i.left, i.top, i.right, i.bottom], cx: b.left + b.width / 2, cy: b.top + b.height / 2, r: parseFloat(s.width) / 2,
                    wide: document.documentElement.scrollWidth - innerWidth}; }""")
                corners = [(x, y) for x in (m["i"][0], m["i"][2]) for y in (m["i"][1], m["i"][3])]
                assert m["i"][2] - m["i"][0] > 100
                assert all((x - m["cx"]) ** 2 + (y - m["cy"]) ** 2 <= m["r"] ** 2 for x, y in corners), (width, m)
                assert m["wide"] <= 0, width
                page.close()
        finally:
            browser.close()


def test_the_tint_is_warm_on_the_warm_page():
    for tone in looks.TONES["morning"]:
        r, _, b = looks._rgb(looks.palette("morning", "", tone)["tint"])
        assert r > b, tone


def test_a_shadow_never_ends_in_a_straight_line():
    im = photos.cut_out(plate())
    assert all(min(im.getpixel((0, y))) >= 250 for y in range(im.height))  # pale at the edge: gone
    assert im.getpixel((im.width // 2, round(im.height * .4)))[2] < 60      # the coffee: as it was


# ---- 2. label, headline and intro ------------------------------------------------------------------------------------------

def opening(headline, kind, intro, name, quoted=False):
    d = write.FoodDraft.model_construct(headline=headline, kind=kind, intro=intro, headline_food="", headline_photo="")
    d = write.opening(d, name, quoted)
    return d.headline, d.kind, d.intro


def test_the_live_first_screen_says_each_thing_once():
    assert opening("Coffee in Dubai at Creek Coffee", "Small café", "A small café in Dubai.", "Creek Coffee") == ("Coffee in Dubai", "Small café", "")


@pytest.mark.parametrize("headline,kind,intro,name,expected", [
    ("Warm bread on Mill Lane", "Neighbourhood bakery", "Sourdough, rye and buns, from seven.", "Crumb", ("Warm bread on Mill Lane", "Neighbourhood bakery", "Sourdough, rye and buns, from seven.")),
    ("Breakfast and bread in York", "Café", "", "Nook", ("Breakfast and bread in York", "Café", "")),  # two words, not one twice
    ("Coffee in Dubai at the coffee bar", "Café", "", "Creek", ("Coffee in Dubai", "Café", "")),
    ("Кофе в Дубае в Creek Coffee", "Маленькое кафе", "Маленькое кафе в Дубае.", "Creek Coffee", ("Кофе в Дубае", "Маленькое кафе", "")),
    ("قهوه در دبی", "کافه کوچک", "یک کافه کوچک در دبی.", "کریک", ("قهوه در دبی", "کافه کوچک", "")),
])
def test_no_word_twice_and_no_name(headline, kind, intro, name, expected):
    assert opening(headline, kind, intro, name) == expected


def test_the_name_alone_is_no_headline_and_the_owners_own_words_stay():
    head, kind, intro = opening("Creek Coffee", "Small café", "A small café in Dubai.", "Creek Coffee")
    assert "Creek" not in head and " ".join([head, kind, intro]).lower().count("café") == 1
    assert opening("Coffee, coffee, coffee at Creek Coffee", "Café", "", "Creek Coffee", quoted=True)[0] == "Coffee, coffee, coffee at Creek Coffee"


# ---- 3 and 7. photos -------------------------------------------------------------------------------------------------------

FACE, SANDWICH = "Woman drinking from a white cup, hands visible, warm light", "Open sandwich with ham, cheese and chives on wooden board"


class Says:
    """A model that answers each schema with one thing."""

    def __init__(self, **answers):
        self.answers, self.asked = answers, []

    def chat(self, model, system, messages, schema, on_text=None):
        self.asked.append((schema.__name__, messages[-1]["content"]))
        answer = self.answers[schema.__name__]
        return schema.model_validate(answer(messages) if callable(answer) else answer).model_dump()


def test_no_strangers_face_on_a_food_site():
    assert stock.near_face(FACE) and stock.near_face("woman, eyes, coffee") and stock.near_face("portrait of a barista")
    for fine in ("Hands holding a cup of coffee", "Table set with folded napkins, wine glasses and a candle", "Barista pouring milk into a cup",
                 "Coffee cup on a wooden table by the window", "Women at a long table in a bright dining room"):
        assert not stock.near_face(fine), fine


def test_what_the_look_at_a_photo_refuses():
    seen = {"fits": True, "subject": True}

    def ask(answer, **kw):
        return stock.photo_checker(Says(PhotoFit={**seen, **answer}), "m", "x", **kw)(plate(), "restaurant")

    assert ask({"near_face": True}, no_faces=True) is False and ask({"shows": FACE}, no_faces=True) is False
    assert ask({"one_dish": "ham sandwich"}, owner_said=HOUSE) is False and ask({"one_dish": ""}, owner_said=HOUSE)
    assert ask({"one_dish": "ham sandwich"}, owner_said="A café. Sandwiches from 5 euro.") and ask({"one_dish": "ham sandwich", "near_face": True})


def test_a_dish_the_owner_never_named():
    assert stock.foreign_dish("open faced sandwich, sandwich, bread", HOUSE)
    assert not stock.foreign_dish("table set, restaurant, candle", HOUSE)
    assert not stock.foreign_dish("sandwich, bread", "A café with sandwiches and soup") and not stock.foreign_dish("croissant", "We bake croissants")


def test_the_sandwich_beside_the_restaurant_goes_and_the_rest_stays():
    shows = {"images/stock-open-faced-sandwich-sandwich-bread.webp": SANDWICH, "images/stock-bedroom-bed-canopy-bed.webp": "Bright rustic bedroom with wooden ceiling beams"}

    def judge(messages):
        listed = json.loads(messages[-1]["content"].split(beside.LIST, 1)[1])
        return {"pairs": [{"id": x["id"], "part_is_about": "x", "belongs": "sandwich" not in x["photo"].lower()} for x in listed]}

    llm, pages = Says(PhotoPairs=judge), live()
    c = beside.Checker(llm, "m", HOUSE, shows)
    wrong = c.misfits(pages)
    out, n = beside.without(pages, wrong)
    html = "".join(f.content for f in out)
    assert n == 2 and "sandwich" not in html and html.count("stock-bedroom") >= 2 and "photo-band" in html
    home = out[0].content
    assert "split--tall" not in home and "split--bleed" in home and "About the restaurant" in home  # the words take the full width
    assert c.misfits(pages) == wrong and len(llm.asked) == 1  # asked once per build


def test_an_answer_that_fails_changes_no_photo():
    def broken(messages):
        raise RuntimeError
    shows = {"images/stock-open-faced-sandwich-sandwich-bread.webp": SANDWICH}
    assert beside.Checker(Says(PhotoPairs=broken), "m", HOUSE, shows).misfits(live()) == set()


# ---- 4. no example text -------------------------------------------------------------------------------------------------------

def test_the_live_example_address_goes_and_dilijan_stays():
    before = live("dilijan-house")
    assert "Example: Your street 1, your city" in read(before)
    after = read([f.model_copy(update={"content": bare.settle(f.content)}) for f in examples.strip(before, HOUSE)])
    assert "Example" not in after and "your city" not in after.lower() and "Visit us" not in after and "Dilijan, Armenia" in after


# ---- 5. the claims the check let through --------------------------------------------------------------------------------------------

INVENTED = ["Eight rooms. One table at a time. Dilijan, Armenia.", "The small restaurant at Dilijan House serves guests and visitors alike.",
            "Whether you come for the forests, the surrounding monasteries or simply to slow down, the house is ready for you.",
            "Eight rooms offer a quiet place to rest.", "A guest house in Dilijan — quiet, unhurried, ready for you."]


@pytest.mark.parametrize("line", INVENTED)
def test_what_the_model_let_through_is_caught_by_its_own_notes(line):
    """The live check noted what each line states, with no words of the owner's for it, and still said "ok"."""
    def lax(messages):
        listed = json.loads(messages[-1]["content"].split(invented.LIST, 1)[1])
        return {"texts": [{"id": x["id"], "states": "a claim", "owner": "", "kind": "ok", "adds": "", "instead": ""} for x in listed]}

    page = SiteFile(path="index.html", content=f'<!doctype html><html lang="en"><body><main><section class="section"><p>{line}</p><p>Dilijan, Armenia.</p></section></main></body></html>')
    out, n = invented.Checker(Says(FactCheck=lax), "m", HOUSE, "Dilijan House").clean([page])
    assert n and line not in read(out)


@pytest.mark.parametrize("line", ["A quiet place to rest", "Eight quiet rooms", "the surrounding monasteries", "Serves guests and visitors alike"])
def test_code_knows_these_claims_without_a_model(line):
    page = [SiteFile(path="index.html", content=f'<html lang="en"><body><main><p>{line}</p></main></body></html>')]
    assert quality.unprovided_claims(page, HOUSE), line


@pytest.mark.parametrize("line", ["Come and see us", "Eight rooms in Dilijan", "A small restaurant", "See the rooms"])
def test_words_that_claim_nothing_stay(line):
    page = [SiteFile(path="index.html", content=f'<html lang="en"><body><main><p>{line}</p></main></body></html>')]
    assert not quality.unprovided_claims(page, HOUSE), line


# ---- 6. once per section ---------------------------------------------------------------------------------------------------------

def test_the_live_repeats_are_said_once():
    owner = facts.collect(MasterPlan.model_construct(owner_facts=[]), HOUSE)
    out, n = repeats.once(live(), owner)
    home, rooms, _ = (quality.page_text(f.content) for f in out)
    assert n >= 2
    assert home.count("The small restaurant at Dilijan House serves") == 1
    assert "Dilijan House, in Dilijan, Armenia." not in rooms and "8 rooms at the guest house" in rooms
    assert repeats.once(out, owner)[1] == 0  # a second look finds nothing


# ---- 8. the answer in the chat ------------------------------------------------------------------------------------------------------

def test_who_gets_the_answer():
    assert details.unreachable(CAFE) and details.unreachable(HOUSE)  # a town is no address
    for given in ("Call 020 7946 0123", "at 5 Mill Street", "write to hello@example.com", "WhatsApp +374 91 000000"):
        assert not details.unreachable(f"{CAFE} {given}"), given


@pytest.mark.parametrize("language", sorted(details._MOST_USEFUL))
@pytest.mark.parametrize("given,style", [(CAFE, "local"), (HOUSE, "local"), ("A wedding", "event"), ("A photographer", "portfolio")])
def test_two_or_three_things_and_one_sentence_to_send(language, given, style):
    told, ready = details.most_useful(given, style, language)
    assert "555 0100" in told and len(told) <= 360 and "{" not in told and 1 <= len(ready) <= 2
    tight, _ = details.most_useful(given, style, language, room=200)
    assert "555 0100" in tight and len(tight) <= len(told)
    assert language in details._NEEDED  # the button speaks the same language


# ---- what the first real builds of this change showed -------------------------------------------------------------------------------

CUT = ('<!doctype html><html lang="en"><head><title>x</title></head><body><header class="site-header"><a class="brand" href="index.html">Dilijan House</a></header><main id="main"><section class="hero"><h1>Eight rooms</h1></section>'
       '<section class="section" id="about"><div class="container"><div class="split"><div><h2>A house in Dilijan</h2><p>Eight rooms and a small restaurant.</p><p>Dilijan is sometimes called the ')


def test_a_page_that_stops_part_way_is_closed_after_its_last_whole_part():
    out = cutoff.close_up(CUT, "Dilijan House")
    assert "sometimes called" not in out and out.count("<footer") == 1 and out.rstrip().endswith("</html>") and "Eight rooms and a small restaurant." in out
    assert not checks.incomplete([SiteFile(path="index.html", content=out)])
    assert cutoff.close_up(out, "Dilijan House") == out and cutoff.close_up("<html><body><main><p>half a sen") == "<html><body><main><p>half a sen"


def test_a_builder_that_stops_twice_still_gives_a_whole_page():
    """The live way: the home page stops at a straight quote, and so does the repair."""
    from agent.pipeline import run_pipeline
    from agent.schemas import Review, SiteFiles
    from tests.fakes import FakeAgenTack, FakeLLM, plan, review
    from tests.test_pipeline import MODELS
    css = {"path": "styles.css", "content": ":root { --color-accent: #8c3e28; }"}
    half = {"files": [{"path": "index.html", "content": CUT}, css]}
    llm = FakeLLM([(MasterPlan, plan(site_name="Dilijan House", pages=[{"path": "index.html", "title": "Home", "purpose": "All", "sections": ["Rooms"]}])), (SiteFiles, half), (SiteFiles, half), (Review, review()), (Review, review())])
    events = list(run_pipeline(HOUSE, llm=llm, agentack=FakeAgenTack().client(), models=MODELS))
    home = next(f.content for f in events[-1].files if f.path == "index.html")
    assert events[-1].type == "published" and "sometimes called" not in home and home.rstrip().endswith("</html>") and "site-footer" in home
    assert llm.schemas.count("SiteFiles") == 2  # one repair, never more


@pytest.mark.parametrize("line", ["Eight rooms in the Armenian hills, with dinner downstairs", "Eight rooms and a restaurant under one roof", "Breakfast and dinner every day"])
def test_meals_and_floors_nobody_named(line):
    page = [SiteFile(path="index.html", content=f'<html lang="en"><body><main><h1>{line}</h1></main></body></html>')]
    assert quality.unprovided_claims(page, HOUSE)
    assert not quality.unprovided_claims(page, f"{HOUSE} Breakfast and dinner downstairs, all on two floors under one roof.")


def test_the_answer_says_no_more_of_the_business_than_its_owner():
    from agent.pipeline import _theirs
    assert _theirs("A small neighbourhood café by Dubai's creek, serving coffee and light food to locals and visitors looking for a calm place to pause.", CAFE) == ""
    assert _theirs("A small café in Dubai. A quiet place to pause.", CAFE) == "A small café in Dubai."


def test_two_pictures_of_one_shoot():
    import random
    rnd = random.Random(4)
    wood = Image.new("RGB", (400, 300))
    wood.putdata([(rnd.randint(60, 200), rnd.randint(40, 120), rnd.randint(10, 80)) for _ in range(120_000)])

    def shot(x: int, colour=(240, 240, 240)) -> list[float]:
        im = wood.copy()
        ImageDraw.Draw(im).ellipse((x, 60, x + 160, 220), fill=colour)
        out = io.BytesIO()
        im.save(out, "PNG")
        return stock._colours(out.getvalue())

    assert stock.same_shoot(shot(20), shot(210)) and not stock.same_shoot(shot(20), shot(210, (30, 60, 180)))
    assert stock._colours(plate()) == [] and stock._colours(b"no picture") == []  # mostly white: says nothing of the scene


@pytest.mark.parametrize("headline,kept", [
    ("Eight rooms in the Armenian hills, with dinner downstairs", "Eight rooms in the Armenian hills"), ("Quiet rooms. Eight of them in Dilijan.", "Eight of them in Dilijan."),
    ("Dinner downstairs", ""), ("Eight rooms, one restaurant", "Eight rooms, one restaurant")])
def test_a_headline_keeps_its_true_part(headline, kept):
    assert wording.headline_without_claims(headline, HOUSE) == kept
    page = wording.true_h1([SiteFile(path="index.html", content=f"<html><body><main><h1>{headline}</h1></main></body></html>")], HOUSE, "Dilijan House")
    assert quality.page_text(page[0].content) == (kept or "Dilijan House")


# ---- a dentist and a flower shop, built on 2027-01-01 from one sentence each --------------------------------------------------------

DENTIST, FLOWERS = "A website for Bright Dental, a dentist in Lyon.", "A website for Petal Lane, a small flower shop in Bristol."


def built(name: str) -> SiteFile:
    return SiteFile(path="index.html", content=(HERE / f"{name}.html").read_text())


def test_no_service_or_goods_the_owner_never_named():
    assert unnamed.few_facts(DENTIST, "Bright Dental", []) and unnamed.few_facts(FLOWERS, "Petal Lane", []) and not unnamed.few_facts(HOUSE + " Dinner from 20 euro.", "Dilijan House", [])
    page, n = unnamed.without([built("bright-dental")], DENTIST)
    assert n == 6 and not any(w in read(page) for w in ("Crowns", "Fillings", "Whitening", "Emergency")) and "A practice built around you" in read(page)
    page, n = unnamed.without([built("petal-lane")], FLOWERS)
    assert n >= 3 and "Potted plants" not in read(page) and "succulent" not in page[0].content and "Cut flowers" in read(page)
    assert "Fresh flowers" in read(page) and "arrangements" not in read(page).split("Come and find us")[1].split("Petal Lane")[0]


def test_what_was_named_stays():
    said = "A website for Kiki, a hair salon. Haircuts and colour."
    page = SiteFile(path="index.html", content='<html lang="en"><body><main><section class="section"><h2>What we do</h2><ul class="rows"><li><h3>Cuts</h3></li><li><h3>Colour</h3></li><li><h3>Massage</h3></li></ul></section></main></body></html>')
    out, n = unnamed.without([page], said)
    assert n == 1 and "Cuts" in read(out) and "Colour" in read(out) and "Massage" not in read(out)


def test_a_heading_that_states_something_needs_the_owners_words_too():
    def lax(messages):
        listed = json.loads(messages[-1]["content"].split(invented.LIST, 1)[1])
        return {"texts": [{"id": x["id"], "states": "-" if x["text"] == "What we offer" else "they do this", "owner": "", "kind": "ok", "adds": "", "instead": ""} for x in listed]}

    page = SiteFile(path="index.html", content='<html lang="en"><body><main><section class="section"><h2>What we offer</h2><ul class="rows"><li><h3>Crowns</h3></li></ul></section></main></body></html>')
    out, _ = invented.Checker(Says(FactCheck=lax), "m", DENTIST, "Bright Dental").clean([page])
    assert "Crowns" not in read(out)


def test_one_place_once_in_a_section_and_no_full_stop_left_over():
    page = bare.settle(built("petal-lane").content)
    assert "Bristol. ." not in quality.page_text(page)
    for name, file, title in (("Petal Lane", "petal-lane", "find us in Bristol"), ("Bright Dental", "bright-dental", "Find us in Lyon")):
        out, n = repeats.once([built(file)], [], name)
        assert n and title in read(out)
    assert "Bright Dental is in Lyon." not in read(out).split("Find us in Lyon")[1]


def test_a_street_word_in_the_name_is_no_address():
    assert details.unreachable(FLOWERS, [], "Petal Lane") and not details.unreachable(f"{FLOWERS} 5 Mill Lane.", [], "Petal Lane")


def test_a_reviewer_that_misses_a_phone_nobody_gave_costs_no_round():
    """The live way: 20 cents for a second build because "phone/mailto links prominent in the plan" were not there."""
    from agent.pipeline import run_pipeline
    from agent.schemas import Review, SiteFiles
    from tests.fakes import FakeAgenTack, FakeLLM, plan, review
    from tests.test_pipeline import MODELS
    home = built("bright-dental").content
    css = {"path": "styles.css", "content": ":root { --color-accent: #8c3e28; }"}
    planned = plan(site_name="Bright Dental", style="clinic", pages=[{"path": "index.html", "title": "Home", "purpose": "All", "sections": ["Services"]}], must_include=[])
    wants = review(False, [{"category": "request", "path": "index.html", "detail": "The hero section mentions phone/mailto links as prominent in the plan, but no such links appear in the hero."}])
    llm = FakeLLM([(MasterPlan, planned), (SiteFiles, {"files": [{"path": "index.html", "content": home}, css]}), (Review, wants)])
    events = list(run_pipeline(DENTIST, llm=llm, agentack=FakeAgenTack().client(), models=MODELS))
    assert events[-1].type == "published" and llm.schemas.count("SiteFiles") == 1
    page = next(f.content for f in events[-1].files if f.path == "index.html")
    assert "Crowns" not in page and "#services" not in page and "Dental care in Lyon" in page
    said = next(e.data["text"] for e in events if e.type == "summary")
    assert "a phone number, WhatsApp or email" in said and "For example, send" in said and "555 0100" not in page
