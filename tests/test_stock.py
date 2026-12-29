"""Stock photos (Pixabay, Pexels): real API photos only, cleaned and saved in the site; never fatal. No network."""

import base64
import io

import httpx
from PIL import Image

from agent.checks import ACCOUNT_LIMITS, file_bytes
from agent.pipeline import Models, run_pipeline
from agent.schemas import MasterPlan, Review, SiteFiles
from agent.config import Settings
from agent.stock import Pexels, Pixabay, from_settings
from tests.fakes import TRIAL_LIMITS, FakeAgenTack, FakeLLM, plan, review, site


def jpeg(size=(1200, 800), color=(180, 120, 60)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


def color_of(url) -> tuple[int, int, int]:
    """A different picture for every address, so the fakes don't look like duplicates."""
    n = sum(str(url).encode()) % 200
    return (n, 255 - n, 90)


def pexels(photo_url=None, status=200, seen=None, results=None):
    """Each query finds its own photo (or `photo_url` for all); `results` overrides the hits per query."""
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if request.url.host == "api.pexels.com":
            if status != 200:
                return httpx.Response(status)
            q = request.url.params["query"]
            if results is not None:
                return httpx.Response(200, json={"photos": results[q]})
            url = photo_url or f"https://images.pexels.com/photos/{q.replace(' ', '-')}/a.jpeg"
            return httpx.Response(200, json={"photos": [{"alt": f"A {q}", "src": {"large2x": url}}]})
        return httpx.Response(200, content=jpeg(color=color_of(request.url)))

    return Pexels("test-key", transport=httpx.MockTransport(handler))


def test_photos_are_downloaded_cleaned_and_named():
    seen = []
    found = pexels(seen=seen).photos(["sourdough loaves", "bakery logo", "croissants"], ACCOUNT_LIMITS)
    assert [f.path for f, _ in found] == ["images/stock-sourdough-loaves.webp", "images/stock-croissants.webp"]
    f, note = found[0]
    assert base64.b64decode(f.content)[8:12] == b"WEBP" and note.role == "stock photo of A sourdough loaves"
    assert seen[0].headers["Authorization"] == "test-key"
    assert not any("logo" in str(r.url) for r in seen)  # a logo is never searched for


def test_trial_budget_is_kept():
    found = pexels().photos(["a", "b", "c"], TRIAL_LIMITS)
    assert sum(file_bytes(f) for f, _ in found) <= TRIAL_LIMITS.max_images_bytes


def test_only_pexels_photo_host_and_failures_mean_no_photos():
    assert pexels(photo_url="https://evil.example/a.jpeg").photos(["a"], ACCOUNT_LIMITS) == []
    assert pexels(status=429).photos(["a"], ACCOUNT_LIMITS) == []


def test_pipeline_adds_stock_photos_to_a_new_site_without_own_photos():
    agentack = FakeAgenTack().client()
    llm = FakeLLM([(MasterPlan, plan(photo_queries=["bread"])), (PhotoFit, {"fits": True}),
                   (SiteFiles, site()), (Review, review())])
    events = list(run_pipeline("a bakery", llm=llm, agentack=agentack, models=Models("p", "b", "r"), stock=pexels()))
    published = next(e for e in events if e.type == "published")
    assert "images/stock-bread.webp" in {f.path for f in published.files}
    builder_prompt = llm.calls[2].prompt
    assert "stock photo of A bread" in builder_prompt


def test_no_stock_on_follow_ups():
    llm = FakeLLM([(MasterPlan, plan(photo_queries=["bread"])), (SiteFiles, site()), (Review, review())])
    seen = []
    list(
        run_pipeline(
            "make it blue", llm=llm, agentack=FakeAgenTack().client(), models=Models("p", "b", "r"),
            site_id="s1", current_files=[], stock=pexels(seen=seen),
        )
    )
    assert seen == []


def pixabay(seen):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/api/":
            q = request.url.params["q"]
            return httpx.Response(200, json={"hits": [{"tags": q, "largeImageURL": "https://pixabay.com/get/x.jpg"}]})
        return httpx.Response(200, content=jpeg())

    return Pixabay("pb-key", transport=httpx.MockTransport(handler))


def test_pixabay_downloads_and_never_hotlinks():
    seen = []
    [(f, note)] = pixabay(seen).photos(["flower bouquet"], ACCOUNT_LIMITS)
    assert f.path == "images/stock-flower-bouquet.webp" and note.role == "stock photo of flower bouquet"
    assert seen[0].url.params["key"] == "pb-key" and seen[0].url.params["safesearch"] == "true"
    assert seen[1].url.host == "pixabay.com"


def test_provider_from_settings():
    assert from_settings(Settings(_env_file=None)) is None
    assert isinstance(from_settings(Settings(_env_file=None, pexels_api_key="p")), Pexels)
    assert isinstance(from_settings(Settings(_env_file=None, pexels_api_key="p", pixabay_api_key="x")), Pixabay)


def hit(url, alt="x"):
    return {"alt": alt, "src": {"large2x": url}}


def test_two_queries_with_the_same_top_photo_get_different_photos():
    """The dentist site of 2026-12-11 showed one photo twice: both searches found it first."""
    same = "https://images.pexels.com/photos/7/chair.jpeg"
    other = "https://images.pexels.com/photos/8/smile.jpeg"
    found = pexels(results={"dental clinic": [hit(same)], "dentist chair": [hit(same), hit(other)]}).photos(
        ["dental clinic", "dentist chair"], ACCOUNT_LIMITS
    )
    assert len(found) == 2
    assert found[0][0].content != found[1][0].content


def test_a_query_whose_only_photo_is_taken_adds_nothing():
    same = "https://images.pexels.com/photos/7/chair.jpeg"
    found = pexels(results={"a": [hit(same)], "b": [hit(same)]}).photos(["a", "b"], ACCOUNT_LIMITS)
    assert len(found) == 1


def test_the_same_picture_at_two_addresses_is_used_once():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.pexels.com":
            q = request.url.params["query"]
            return httpx.Response(200, json={"photos": [hit(f"https://images.pexels.com/photos/{q}/a.jpeg")]})
        return httpx.Response(200, content=jpeg())  # identical bytes for every address

    found = Pexels("k", transport=httpx.MockTransport(handler)).photos(["a", "b"], ACCOUNT_LIMITS)
    assert len(found) == 1


# ---- does the photo fit the business? ------------------------------------------------------------

from agent.schemas import PhotoFit  # noqa: E402
from agent.stock import NOT_FIRST, photo_checker  # noqa: E402


def two_hits(q):
    return [{"alt": f"{q} {n}", "src": {"large2x": f"https://images.pexels.com/photos/{q}-{n}/a.jpeg"}} for n in (1, 2)]


def test_a_photo_that_does_not_fit_is_skipped_for_the_next_candidate():
    asked = []

    def fits(data, query):
        asked.append(query)
        return len(asked) > 1  # the first candidate (makeup brushes) doesn't fit

    found = pexels(results={"dentist": two_hits("dentist")}).photos(["dentist"], ACCOUNT_LIMITS, fits=fits)
    assert [n.role for _, n in found] == ["stock photo of dentist 2"] and asked == ["dentist", "dentist"]


def test_no_fitting_photo_means_fewer_photos():
    found = pexels(results={"dentist": two_hits("dentist"), "smile": two_hits("smile")}).photos(
        ["dentist", "smile"], ACCOUNT_LIMITS, fits=lambda data, q: q == "smile")
    assert [f.path for f, _ in found] == ["images/stock-smile.webp"]


def test_the_checker_asks_one_question_with_the_photo_and_reads_the_answer():
    llm = FakeLLM([(PhotoFit, {"fits": False}), (PhotoFit, {"fits": True})])
    check = photo_checker(llm, "r-model", "A family dental clinic in Yerevan")
    webp = io.BytesIO()
    Image.new("RGB", (1200, 800), (10, 20, 30)).save(webp, "WEBP")
    assert check(webp.getvalue(), "dentist treating patient") is False
    assert check(webp.getvalue(), "dentist treating patient") is True
    call = llm.calls[0]
    assert call.model == "r-model" and call.schema == "PhotoFit"
    text, image = call.prompt
    assert "A family dental clinic in Yerevan" in text["text"] and "dentist treating patient" in text["text"]
    assert image["image"]["format"] == "jpeg"
    with Image.open(io.BytesIO(image["image"]["source"]["bytes"])) as small:
        assert max(small.size) <= 512


def test_after_an_error_only_photos_whose_tags_name_the_search_are_kept_and_never_first(caplog):
    llm = FakeLLM([(PhotoFit, RuntimeError("boom"))])
    check = photo_checker(llm, "r", "a bakery")
    found = pexels().photos(["bread", "rolls", "cakes"], ACCOUNT_LIMITS, fits=check)
    assert [f.path for f, _ in found] == ["images/stock-rolls.webp", "images/stock-cakes.webp"] and len(llm.calls) == 1
    assert all(n.role.endswith(NOT_FIRST) for _, n in found)  # the first screen is drawn instead
    assert caplog.text.count("stock.fit_error") == 1 and caplog.text.count("stock.fit_off") == 1


def test_a_real_no_still_skips_to_the_next_candidate():
    llm = FakeLLM([(PhotoFit, {"fits": False}), (PhotoFit, {"fits": True})])
    check = photo_checker(llm, "r", "a dentist")
    found = pexels(results={"dentist": two_hits("dentist")}).photos(["dentist"], ACCOUNT_LIMITS, fits=check)
    assert [n.role for _, n in found] == ["stock photo of dentist 2"] and len(llm.calls) == 2


def test_at_most_eighteen_checks_per_build_and_no_photo_nobody_looked_at():
    from agent.stock import MAX_FIT_CHECKS

    assert MAX_FIT_CHECKS == 18  # six searches, each looking past two weak photos
    llm = FakeLLM([(PhotoFit, {"fits": False})] * 18)
    check = photo_checker(llm, "r", "a dentist")
    assert [check(jpeg(), "q") for _ in range(20)] == [False] * 20
    assert len(llm.calls) == 18


def test_pipeline_asks_the_reviewer_model_whether_each_photo_fits():
    agentack = FakeAgenTack().client()
    llm = FakeLLM([(MasterPlan, plan(photo_queries=["bread"])), (PhotoFit, {"fits": True}),
                   (SiteFiles, site()), (Review, review())])
    list(run_pipeline("a bakery", llm=llm, agentack=agentack, models=Models("p", "b", "r"), stock=pexels()))
    assert [c.schema for c in llm.calls] == ["MasterPlan", "PhotoFit", "SiteFiles", "Review"]
    assert llm.calls[1].model == "r"


def test_a_photo_of_other_goods_is_skipped_or_named_after_what_it_shows():
    def handler(request):
        if request.url.path == "/api/":
            tags = {"candle making workshop": ["pottery, clay, wheel, hand"], "dried flowers": ["cheese, dairy", "flower, vase"],
                    "candles": ["christmas, candle", "candle, flame"]}[request.url.params["q"]]
            return httpx.Response(200, json={"hits": [
                {"tags": t, "largeImageURL": f"https://pixabay.com/get/{t.replace(', ', '-')}.jpg"} for t in tags]})
        return httpx.Response(200, content=jpeg(color=color_of(str(request.url))))

    found = Pixabay("k", transport=httpx.MockTransport(handler)).photos(
        ["candle making workshop", "dried flowers", "candles"], ACCOUNT_LIMITS, shop=True)
    assert [(f.path, note.role) for f, note in found] == [
        ("images/stock-pottery-clay-wheel.webp", "stock photo of pottery, clay, wheel, hand"),
        ("images/stock-dried-flowers.webp", "stock photo of flower, vase"),
        ("images/stock-candles.webp", "stock photo of candle, flame")]


# ---- the right trade, and a photo that welcomes ------------------------------------------------------------------------

import pytest  # noqa: E402

from agent.stock import other_trade  # noqa: E402


@pytest.mark.parametrize("tags,business,other", [
    ("barber, man, haircut, shop", "a small hair salon, colour and blow-dry", True), ("beard, scissors, razor", "Friseursalon für alle, hair salon", True),
    ("barber, man, haircut", "a barber shop, haircut and beard", False), ("shave, foam, man", "a men's grooming studio", False),
    ("tattoo, needle, ink", "a beauty studio, nails and brows", True), ("surgeon, operating room", "a family dentist", True),
    ("electrician, wires, panel", "a plumber, leaks and drains", True), ("mechanic, car, garage", "a plumber", True), ("mechanic, car, garage", "a car garage", False),
    ("nightclub, party, crowd", "a garden restaurant with live music", True), ("butcher, meat, knife", "a bakery", True),
    ("hairdresser, woman, salon", "a small hair salon", False), ("bread, bakery, dough", "a bakery", False), ("violin, music", "a violin teacher", False)])
def test_a_photo_tagged_as_another_trade_is_never_used(tags, business, other):
    assert bool(other_trade(tags, business)) is other
    hits = {"q": [{"alt": tags, "src": {"large2x": "https://images.pexels.com/photos/1/a.jpeg"}}]}
    assert (pexels(results=hits).photos(["q"], ACCOUNT_LIMITS, summary=business) == []) is other


@pytest.mark.parametrize("answer", [{"harsh": True}, {"welcoming": False}, {"trade": "a barber shop", "same_trade": False}])
def test_a_harsh_or_unwelcoming_photo_or_one_of_another_trade_is_turned_down_whatever_fits_says(answer):
    llm = FakeLLM([(PhotoFit, {"fits": True, "look": "strong", **answer})])
    assert photo_checker(llm, "r", "a small hair salon")(jpeg(), "hair salon") is False


@pytest.mark.parametrize("business,style", [("a hair salon", "local"), ("a dentist", "clinic"), ("a plumber", "clinic"), ("a photographer", "portfolio")])
def test_with_no_good_photo_the_first_screen_has_none(business, style):
    llm = FakeLLM([(MasterPlan, plan(photo_queries=["one"], style=style, summary=business, first_screen="photo")), (PhotoFit, {"fits": True, "harsh": True}),
                   (SiteFiles, site()), (Review, review())])
    events = list(run_pipeline(business, llm=llm, agentack=FakeAgenTack().client(), models=Models("p", "b", "r"), stock=pexels()))
    assert events[-1].type == "published" and not any(f.path.startswith("images/stock") for f in events[-1].files)
    assert '"first_screen":"words"' in llm.calls[2].prompt.replace(" ", "").replace("\n", "")


def test_after_five_refused_photos_a_search_ends_and_never_takes_the_sixth_unseen():
    """A physiotherapist got a dining room: five photos were refused, and the sixth was taken by its tags alone."""
    hits = {"therapy room": [{"alt": f"room {n}, light", "src": {"large2x": f"https://images.pexels.com/photos/{n}/a.jpeg"}} for n in range(9)]}
    llm = FakeLLM([(PhotoFit, {"fits": False})] * 5)
    assert pexels(results=hits).photos(["therapy room"], ACCOUNT_LIMITS, fits=photo_checker(llm, "r", "a physiotherapist")) == [] and len(llm.calls) == 5


@pytest.mark.parametrize("background,style,kept", [("background #fdf8f3", "local", 1), ("background #1d120c", "local", 2), ("background #fdf8f3", "event", 2)])
def test_a_light_site_shows_no_gloomy_photo_anywhere(background, style, kept):
    """A salon in soft green showed a head of hair on black in its second section."""
    def handler(request):
        if request.url.host == "api.pexels.com":
            q = request.url.params["query"]
            return httpx.Response(200, json={"photos": [{"alt": f"A {q}", "src": {"large2x": f"https://images.pexels.com/photos/{q}/a.jpeg"}}]})
        return httpx.Response(200, content=jpeg(color=(12, 10, 10) if "night" in str(request.url) else (190, 170, 150)))

    llm = FakeLLM([(MasterPlan, plan(photo_queries=["day", "night"], style=style, color_palette=[background, "text #222222"])), (SiteFiles, site()), (Review, review())])
    events = list(run_pipeline("A salon" + (" with a dark background" if "1d" in background else ""), llm=llm, agentack=FakeAgenTack().client(), models=Models("p", "b", "r"), stock=Pexels("k", transport=httpx.MockTransport(handler))))
    assert sum(f.path.startswith("images/stock") for f in events[-1].files) == kept
