"""Stock photos (Pixabay, Pexels): real API photos only, cleaned and saved in the site; never fatal. No network."""

import base64
import io

import httpx
from PIL import Image

from agent.checks import ACCOUNT_LIMITS, TRIAL_LIMITS, file_bytes
from agent.pipeline import Models, run_pipeline
from agent.schemas import MasterPlan, Review, SiteFiles
from agent.config import Settings
from agent.stock import Pexels, Pixabay, from_settings
from tests.fakes import FakeAgenTack, FakeLLM, plan, review, site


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
    llm = FakeLLM([(MasterPlan, plan(photo_queries=["bread"])), (SiteFiles, site()), (Review, review())])
    events = list(run_pipeline("a bakery", llm=llm, agentack=agentack, models=Models("p", "b", "r"), stock=pexels()))
    published = next(e for e in events if e.type == "published")
    assert "images/stock-bread.webp" in {f.path for f in published.files}
    builder_prompt = llm.calls[1].prompt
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
