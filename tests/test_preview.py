"""Draft previews (Milestone 5, feature 3): tokens, frames only, headers, deletion. No network."""

from urllib.parse import urlparse

import pytest

from agent import preview
from agent.schemas import MasterPlan, Review, SafetyCheck, SiteFiles
from tests.fakes import page, plan, review, site
from tests.test_service import AUTH, Env, error_code, types

FRAME = {"Sec-Fetch-Dest": "iframe"}
ORIGIN = "https://www.example.com"


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path, agent_allowed_origin=ORIGIN, llm_fix_mode="full")  # the scripted Builder writes whole sites


def path_of(url: str) -> str:
    return urlparse(url).path


def failing_publish(env):
    """A Review that passes, after which AgenTack refuses the upload: the draft stays unpublished."""
    def passed():
        env.agentack.fail_next(422, "site_limit_reached", "no more sites")
        return review()

    return passed


def build_unpublished(env):
    env.llm.add((MasterPlan, plan()), (SiteFiles, site("DRAFT-MARKER")), (Review, failing_publish(env)))
    _, events = env.build()
    assert events[-1] == ("failed", {"code": "site_limit", "status": 422, "reason": "no more sites"})
    chat_id = events[0][1]["chat_id"]
    url = next(d["url"] for t, d in events if t == "preview")
    return chat_id, url


def test_preview_event_and_the_draft_in_a_frame(env):
    chat_id, url = build_unpublished(env)
    assert url.startswith("http://testserver/preview/") and url.endswith("/index.html")

    resp = env.client.get(path_of(url), headers=FRAME)
    assert resp.status_code == 200
    assert "DRAFT-MARKER" in resp.text
    assert resp.headers["content-type"] == "text/html; charset=utf-8"
    assert resp.headers["content-security-policy"] == (
        f"sandbox allow-scripts allow-forms allow-popups; frame-ancestors {ORIGIN}"
    )
    assert resp.headers["x-robots-tag"] == "noindex, nofollow"
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["referrer-policy"] == "no-referrer"

    css = env.client.get(path_of(url).replace("index.html", "styles.css"), headers={"Sec-Fetch-Dest": "style"})
    assert css.status_code == 200 and css.headers["content-type"] == "text/css; charset=utf-8"
    folder = env.client.get(path_of(url).removesuffix("index.html"), headers=FRAME)
    assert folder.status_code == 200 and "DRAFT-MARKER" in folder.text  # "" means index.html

    chat = env.client.get(f"/v1/chats/{chat_id}", headers=AUTH).json()
    assert chat["draft"]["round"] == 0
    assert env.client.get(path_of(chat["draft"]["url"]), headers=FRAME).status_code == 200


@pytest.mark.parametrize("dest", ["document", "embed", "object", "frame", "empty", "worker"])
def test_refused_outside_a_frame(env, dest):
    _, url = build_unpublished(env)
    resp = env.client.get(path_of(url), headers={"Sec-Fetch-Dest": dest})
    assert resp.status_code == 403 and error_code(resp) == "forbidden"


def test_no_sec_fetch_dest_is_not_a_browser_saying_otherwise(env):
    _, url = build_unpublished(env)
    assert env.client.get(path_of(url)).status_code == 200


def test_expired_token(env):
    _, url = build_unpublished(env)
    env.clock.now += preview.TOKEN_SECONDS - 1
    assert env.client.get(path_of(url), headers=FRAME).status_code == 200
    env.clock.now += 2
    resp = env.client.get(path_of(url), headers=FRAME)
    assert resp.status_code == 404 and error_code(resp) == "not_found"


def test_wrong_round_and_tampered_tokens(env):
    chat_id, url = build_unpublished(env)
    now = env.clock()
    other_round = preview.make_token("test-hash-secret", chat_id, 1, now)
    assert env.client.get(f"/preview/{other_round}/index.html", headers=FRAME).status_code == 404
    other_secret = preview.make_token("another-secret", chat_id, 0, now)
    assert env.client.get(f"/preview/{other_secret}/index.html", headers=FRAME).status_code == 404
    token = path_of(url).split("/")[2]
    chat, round_, expires, sig = token.split(".")
    longer = f"{chat}.{round_}.{int(expires) + 3600}.{sig}"  # a later expiry breaks the signature
    assert env.client.get(f"/preview/{longer}/index.html", headers=FRAME).status_code == 404
    assert env.client.get("/preview/garbage/index.html", headers=FRAME).status_code == 404


def test_token_too_far_in_the_future_is_refused():
    token = preview.make_token("s", "chat", 0, 1_000_000 + 3600)
    assert preview.read_token("s", token, 1_000_000) is None
    assert preview.read_token("s", preview.make_token("s", "chat", 0, 1_000_000), 1_000_000) == ("chat", 0)


@pytest.mark.parametrize("path", ["../index.html", "nope.html", ".hidden.html", "index.php", "a//b.html"])
def test_only_draft_files_with_allowed_extensions(env, path):
    _, url = build_unpublished(env)
    base = path_of(url).removesuffix("index.html")
    assert env.client.get(base + path, headers=FRAME).status_code == 404


def test_an_older_round_stops_working_when_a_newer_one_exists(env):
    broken = site("v1")
    broken["files"][0]["content"] = page("Padaria Sol", "<p>Lorem ipsum dolor</p>")
    env.llm.add((MasterPlan, plan()), (SiteFiles, broken), (SiteFiles, site("v2")), (Review, failing_publish(env)))
    _, events = env.build()
    first, second = [d["url"] for t, d in events if t == "preview"]
    assert env.client.get(path_of(first), headers=FRAME).status_code == 404
    resp = env.client.get(path_of(second), headers=FRAME)
    assert resp.status_code == 200 and "v2" in resp.text


def test_reviewer_refusal_deletes_the_draft_at_once(env):
    unsafe = review(False, [{"category": "safety", "detail": "It copies a real bank's login page."}])
    env.llm.add((MasterPlan, plan()), (SiteFiles, site()), (Review, unsafe), (SafetyCheck, {"unsafe": True, "reason": "fake bank page"}))
    _, events = env.build()
    assert types(events)[-1] == "refused"
    url = next(d["url"] for t, d in events if t == "preview")
    assert env.client.get(path_of(url), headers=FRAME).status_code == 404
    chat = env.client.get(f"/v1/chats/{events[0][1]['chat_id']}", headers=AUTH).json()
    assert chat["draft"] is None


def test_planner_refusal_deletes_an_earlier_draft(env):
    chat_id, url = build_unpublished(env)
    env.llm.add((MasterPlan, plan(refusal="Can't make a fake bank page.")))
    _, events = env.build("now make it look like my bank's login", chat_id=chat_id)
    assert types(events)[-1] == "refused"
    assert env.client.get(path_of(url), headers=FRAME).status_code == 404


def test_after_publishing_the_preview_is_the_live_site(env):
    env.script_build()
    _, events = env.build()
    previews = [d for t, d in events if t == "preview"]
    assert previews[-1] == {"url": "https://padaria-sol.sites.example.com/", "round": 0}
    assert types(events)[-2:] == ["preview", "published"]
    assert env.client.get(path_of(previews[0]["url"]), headers=FRAME).status_code == 404  # draft deleted
    assert env.client.get(f"/v1/chats/{events[0][1]['chat_id']}", headers=AUTH).json()["draft"] is None


def test_public_url_setting_makes_the_links(tmp_path):
    env = Env(tmp_path, agent_public_url="https://build.example.com")
    env.script_build()
    _, events = env.build()
    assert next(d["url"] for t, d in events if t == "preview").startswith("https://build.example.com/preview/")


def test_frame_ancestors_none_without_an_allowed_origin(tmp_path):
    env = Env(tmp_path)
    _, url = build_unpublished(env)
    csp = env.client.get(path_of(url), headers=FRAME).headers["content-security-policy"]
    assert csp.endswith("frame-ancestors 'none'")


def test_draft_images_are_served_as_images(env):
    from tests.test_images import png_bytes, image_payload

    env.llm.add((MasterPlan, plan()), (SiteFiles, site()), (Review, failing_publish(env)))
    resp = env.client.post(
        "/v1/build",
        json={"message": "Padaria Sol, a bakery", "images": [image_payload("Shop Front.png", "photo", png_bytes())]},
        headers=AUTH,
    )
    url = next(line for line in resp.text.splitlines() if '"url"' in line and "/preview/" in line)
    import json

    preview_url = json.loads(url.split("data: ", 1)[1])["url"]
    img = env.client.get(path_of(preview_url).replace("index.html", "images/shop-front.webp"), headers={"Sec-Fetch-Dest": "image"})
    assert img.status_code == 200 and img.headers["content-type"] == "image/webp"
    assert img.content[:4] == b"RIFF"
