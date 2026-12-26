"""A site without a chat gets one from its live files. Free: no model."""

import base64
import logging
import threading

import pytest

from agent import site_start
from agent.checks import PAID_LIMITS, limits_from
from agent.owner_edits import Edits, of_unknown_site
from agent.schemas import MasterPlan, Review, SiteChanges, SiteFile, SiteFiles
from tests.fakes import OTHER_KEY, TEST_KEY, account_json, guest_site, plan, review, site
from tests.test_credits import make, settled
from tests.test_service import AUTH, OTHER, Env, _wait_for, error_code, parse_sse, types

WORDS = "We cut hair with care in a small shop near the old bridge, and everyone is welcome to walk in and wait."
HOME = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>North Chair</title>'
        '<link rel="stylesheet" href="look.css"></head><body><main><h1>North Chair</h1><p>' + WORDS + '</p><p>Haircut €25</p>'
        '<p><a href="tel:+37410123456">Call us</a></p></main><script src="menu.js"></script></body></html>')
MENU = "document.title = document.title;" + "// menu\n" * 300


def upload(env, site_id="up_1", owner=TEST_KEY, version=4, **files):
    """A site AgenTack has and this service knows nothing about."""
    files = files or {"index__html": HOME, "look__css": "body{color:#222}", "menu__js": MENU}
    env.agentack.sites[site_id] = {
        "files": [{"path": p.replace("__", "."), "content": c, "encoding": "utf8"} for p, c in files.items()],
        "version": version, "slug": site_id, "owner": owner,
    }
    return env.agentack.sites[site_id]


def live(env, site_id="up_1"):
    return {f["path"]: f["content"] for f in env.agentack.sites[site_id]["files"]}


def edits(*pairs, path="look.css", **more):
    return {"edits": [{"path": path, "find": a, "replace": b} for a, b in pairs], "new_files": [], "delete": [], "summary": "Done.", **more}


def start(env, message="make the text blue", site_id="up_1", headers=AUTH):
    resp = env.client.post("/v1/build", json={"message": message, "site_id": site_id}, headers={**headers, "CF-Connecting-IP": "203.0.113.7"})
    return resp, parse_sse(resp.text) if resp.status_code == 200 else None


def blue(env, **planned):
    env.llm.add((MasterPlan, plan(**planned)), (SiteChanges, edits(("#222", "#00c"))), (Review, review()))


def sites(env):
    return sorted({c["site_id"] for c in env.app.state.store.chat_keys() if c["site_id"]})


def forget(env):
    store = env.app.state.store
    store.delete_chats([c["chat_id"] for c in store.chat_keys()])


def look(env, site_id="up_1", headers=AUTH):
    return env.client.get(f"/v1/sites/{site_id}/chat", headers=headers)


# ---- a chat for a site that has none --------------------------------------------------------------------------------------

def test_an_uploaded_site_gets_a_chat_and_is_updated_in_place(tmp_path):
    env, credits = make(tmp_path, agent_ask_questions=True)  # questions are for new sites only
    upload(env)
    assert look(env).json() == {"chat_id": None, "can_start": True, "reason": None, "message": None}
    blue(env)
    _, events = start(env)
    assert types(events)[-1] == "published" and "questions" not in types(events)
    assert events[-1][1]["site_id"] == "up_1" and events[-1][1]["version"] == 5
    assert live(env) == {"index.html": HOME, "look.css": "body{color:#00c}", "menu.js": MENU}
    assert env.agentack.writes == [("PUT", "/v1/sites/up_1")]  # never a new site
    [put] = [b for m, _, b in env.agentack.requests if m == "PUT"]
    assert put["base_version"] == 4
    assert [r["action"] for r in credits.reserves] == ["edit"] and settled(credits)[0]["outcome"] == "charged"

    chat = events[0][1]["chat_id"]
    assert look(env).json() == {"chat_id": chat, "can_start": False, "reason": None, "message": None}
    saved = env.client.get(f"/v1/chats/{chat}", headers=AUTH).json()
    assert saved["site"] == {"id": "up_1", "url": "https://up_1.sites.example.com/", "version": 5}
    assert saved["messages"][0]["text"] == "make the text blue"
    # The next message is a normal change in that chat; a second start for the site lands in the same chat.
    env.llm.add((MasterPlan, plan()), (SiteChanges, edits(("#00c", "#0a0"))), (Review, review()))
    _, again = start(env, "make it green")
    assert again[0][1]["chat_id"] == chat and again[-1][1]["version"] == 6


def test_a_site_built_here_whose_chat_was_deleted_works_again(tmp_path):
    env, credits = make(tmp_path)
    env.script_build()
    old = env.build()[1][0][1]["chat_id"]
    forget(env)
    assert look(env, "site_1").json()["can_start"]
    env.llm.add((MasterPlan, plan()), (SiteFiles, site("Warm bread")), (Review, review()))
    env.llm.add((SiteChanges, edits(("Fresh bread daily", "Warm bread"), path="index.html")))
    _, events = start(env, "say warm bread instead of fresh bread daily", "site_1")
    assert events[-1][0] == "published" and events[-1][1]["site_id"] == "site_1" and events[0][1]["chat_id"] != old
    assert "Warm bread" in live(env, "site_1")["index.html"] and len(env.agentack.sites) == 1


def test_facts_and_scripts_of_an_uploaded_site_survive_a_careless_change(tmp_path):
    env, _ = make(tmp_path)
    upload(env)
    careless = HOME.replace("€25", "€20").replace("+37410123456", "+000")
    env.llm.add((MasterPlan, plan()), (SiteChanges, {**edits(("#222", "#00c")), "new_files": [
        {"path": "index.html", "content": careless}, {"path": "menu.js", "content": "alert(1)"}]}), (Review, review()))
    _, events = start(env)
    assert events[-1][0] == "published"
    assert "€25" in live(env)["index.html"] and "tel:+37410123456" in live(env)["index.html"] and live(env)["menu.js"] == MENU


def test_a_new_page_on_an_uploaded_site_takes_one_round_and_its_fonts(tmp_path):
    env, _ = make(tmp_path)
    upload(env)
    about = HOME.replace(WORDS, "Two brothers opened the shop in 1998 and still cut hair there on most days.").replace("<h1>North Chair", "<h1>About us")
    env.llm.add((MasterPlan, plan()), (SiteChanges, {**edits(("<p>Haircut", '<p><a href="about.html">About us</a></p><p>Haircut'), path="index.html"),
                                                     "new_files": [{"path": "about.html", "content": about}]}), (Review, review()))
    _, events = start(env, "add a page about us: two brothers opened the shop in 1998")
    assert events[-1][0] == "published" and "fixing" not in types(events)
    assert set(live(env)) == {"index.html", "about.html", "look.css", "menu.js"} and "fonts." not in "".join(live(env).values())


def test_after_a_failed_first_change_the_protection_holds(tmp_path):
    env, credits = make(tmp_path)
    upload(env)
    env.llm.add((MasterPlan, plan(refusal="No.")))
    _, events = start(env, "something bad")
    assert events[-1][0] == "refused" and env.agentack.sites["up_1"]["version"] == 4
    chat = events[0][1]["chat_id"]
    env.llm.add((MasterPlan, plan()), (SiteChanges, {**edits(("#222", "#00c")), "new_files": [
        {"path": "index.html", "content": HOME.replace("€25", "€20")}]}), (Review, review()))
    _, events = env.build("make the text blue", chat_id=chat)
    assert events[-1][0] == "published" and "€25" in live(env)["index.html"]


def test_a_rename_works_as_the_first_message(tmp_path):
    env, credits = make(tmp_path)
    upload(env)
    _, events = start(env, "call it north-chair")
    assert types(events) == ["chat", "renamed"] and env.agentack.sites["up_1"]["slug"] == "north-chair" and not credits.reserves


# ---- the same checks as a normal change -------------------------------------------------------------------------------------

def nothing_happened(env, credits=None):
    assert not env.llm.calls and not env.agentack.writes and not sites(env)
    assert credits is None or not credits.reserves


def test_only_the_owner_can_start_a_chat(tmp_path):
    env, credits = make(tmp_path)
    upload(env, owner=OTHER_KEY)
    for resp in (start(env)[0], look(env), start(env, "call it mine")[0], start(env, site_id="none")[0]):
        assert (resp.status_code, error_code(resp)) == (404, "not_found")
    assert start(env, headers={"Authorization": "Bearer wrong"})[0].status_code == 401
    nothing_happened(env, credits)


def test_another_accounts_chat_for_the_site_is_never_shown(tmp_path):
    env, _ = make(tmp_path)
    upload(env)
    blue(env)
    start(env)
    assert look(env, headers=OTHER).status_code == 404


def test_the_daily_allowance_of_changes_counts(tmp_path):
    env, credits = make(tmp_path, agent_standard_follow_ups_per_day=1)
    upload(env)
    upload(env, "up_2")
    blue(env)
    assert start(env)[1][-1][0] == "published"
    resp, _ = start(env, site_id="up_2")
    assert resp.status_code == 429 and look(env, "up_2").json()["can_start"]


def test_no_credits_starts_nothing_and_gives_the_allowance_back(tmp_path):
    env, credits = make(tmp_path, agent_standard_follow_ups_per_day=1)
    upload(env)
    credits.refuse(402, "no_credits")
    resp, _ = start(env)
    assert (resp.status_code, error_code(resp)) == (402, "no_credits")
    nothing_happened(env)
    blue(env)
    assert start(env)[1][-1][0] == "published"


def test_guests_without_updates_and_full_accounts(tmp_path):
    env, credits = make(tmp_path)
    upload(env)
    env.agentack.account = {"sites": {"used": 9, "limit": 9}}  # a full account may still change its sites
    blue(env)
    assert start(env)[1][-1][0] == "published"
    forget(env)
    env.agentack.account = {"updates": {"used": 9, "limit": 9}}
    assert error_code(start(env)[0]) == "update_limit"


def test_guest_builds_off_holds_here_too(tmp_path):
    env = Env(tmp_path, keys={TEST_KEY: "trial"})
    upload(env)
    assert error_code(start(env)[0]) == "guest_builds_off"
    nothing_happened(env)


def test_an_unreadable_site_costs_nothing(tmp_path):
    env, credits = make(tmp_path)
    upload(env)
    env.agentack.unreadable = True
    assert error_code(start(env)[0]) == error_code(look(env)) == "agentack_unavailable"
    nothing_happened(env, credits)


def test_two_tabs_make_one_chat(tmp_path):
    env, _ = make(tmp_path)
    upload(env)
    go = threading.Event()

    def slow():
        go.wait(10)
        return plan()

    env.llm.add((MasterPlan, slow), (SiteChanges, edits(("#222", "#00c"))), (Review, review()))
    first = threading.Thread(target=start, args=(env,))
    first.start()
    try:
        _wait_for(lambda: env.llm.calls)
        # Its chat is there already: the second message finds it, busy.
        assert error_code(start(env)[0]) == "build_running"
    finally:
        go.set()
        first.join(10)
    assert sites(env) == ["up_1"]
    assert len(env.client.get("/v1/chats", headers=AUTH).json()["chats"]) == 1


def test_the_live_site_changed_meanwhile(tmp_path):
    env, _ = make(tmp_path)
    upload(env)

    def hand_edit():
        env.agentack.sites["up_1"]["version"] += 1
        return review()

    env.llm.add((MasterPlan, plan()), (SiteChanges, edits(("#222", "#00c"))), (Review, hand_edit))
    _, events = start(env)
    assert events[-1][0] == "failed" and events[-1][1]["code"] == "site_changed" and live(env)["look.css"] == "body{color:#222}"


@pytest.mark.parametrize("body", [
    {"message": "x", "site_id": "up_1", "chat_id": "c"}, {"answers": "skip", "site_id": "up_1"}, {"site_id": "up_1"},
    {"message": "x", "site_id": "../v1"}, {"message": "x", "site_id": ""}, {"message": "x", "site_id": "a" * 101},
])
def test_bad_requests(tmp_path, body):
    env = Env(tmp_path)
    resp = env.client.post("/v1/build", json=body, headers=AUTH)
    assert (resp.status_code, error_code(resp)) == (422, "validation_error")


def test_logs_hold_no_words_of_the_site(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    env, _ = make(tmp_path)
    upload(env)
    blue(env)
    start(env)
    assert "North Chair" not in caplog.text and TEST_KEY not in caplog.text


# ---- the sites the AI can't work on -----------------------------------------------------------------------------------------

FREE = limits_from(account_json("kept"))


def f(path, content, encoding="utf8"):
    return SiteFile(path=path, content=content, encoding=encoding)


def big(n):
    return base64.b64encode(b"x" * n).decode()


PLAIN = HOME.replace('<script src="menu.js"></script>', "")


@pytest.mark.parametrize("files, limits, reason", [
    ([f("index.html", PLAIN)], FREE, None),
    ([f("index.html", HOME), f("menu.js", MENU)], PAID_LIMITS, None),
    ([f("index.html", PLAIN), f("film.mp4", big(9), "base64")], PAID_LIMITS, None),
    ([f("index.html", HOME), f("menu.js", MENU)], FREE, "scripts_or_forms"),
    ([f("index.html", PLAIN.replace("</main>", "<form></form></main>"))], FREE, "scripts_or_forms"),
    ([f("index.html", PLAIN), f("film.mp4", big(9), "base64")], FREE, "file_type"),
    ([f("index.html", PLAIN), *(f(f"p{i}.txt", "x") for i in range(PAID_LIMITS.max_files))], PAID_LIMITS, "too_many_files"),
    ([f("index.html", PLAIN), f("a.png", big(PAID_LIMITS.max_file_bytes + 1), "base64")], PAID_LIMITS, "too_large"),
    ([f("index.html", PLAIN), *(f(f"{i}.png", big(1_000_000), "base64") for i in range(4))], PAID_LIMITS, "too_large"),
    ([f("index.html", base64.b64encode("سلام".encode("utf-16")).decode(), "base64")], PAID_LIMITS, "encoding"),
    ([f("index.html", PLAIN.replace("</p>", " word" * 45_000 + "</p>", 1))], PAID_LIMITS, "too_much_text"),
    ([f("index.html", PLAIN), f("base.css", "a{}"), f("b.css", "a{}" * 70_000)], PAID_LIMITS, None),  # built here: as before
    ([f("index.html", '<!doctype html><html><head><title>App</title></head><body><div id="root"></div><script src="app.js"></script></body></html>'),
      f("app.js", "x")], PAID_LIMITS, "script_app"),
])
def test_which_sites_the_ai_can_change(files, limits, reason):
    found = site_start.problem(files, limits)
    assert (found and found[0]) == reason
    if found:
        assert "weren't charged" in found[1] and len(found[1]) <= 300


def test_the_owner_hears_why_before_and_after_asking(tmp_path):
    env, credits = make(tmp_path)
    env.agentack.keys[TEST_KEY] = "kept"
    upload(env)
    before = look(env).json()
    assert before["can_start"] is False and before["reason"] == "scripts_or_forms"
    resp, _ = start(env)
    error = resp.json()["error"]
    assert resp.status_code == 422 and error == {"code": "site_not_supported", "message": before["message"], "reason": "scripts_or_forms"}
    nothing_happened(env, credits)


def test_every_reason_is_documented():
    from tests.test_api_doc import DOC, section
    assert all(f"| `{r}` |" in section(DOC, "Sites without a chat") for r in site_start.REASONS)


# ---- what is protected ------------------------------------------------------------------------------------------------------

def test_facts_and_links_are_protected_and_prose_is_free():
    ours = [f("index.html", PLAIN), f("base.css", "a{}")]
    found = of_unknown_site(ours)
    assert {(w.kind, w.text) for w in found.words} == {("text", "Haircut €25"), ("link", "tel:+37410123456")} and not found.files
    theirs = of_unknown_site([f("index.html", PLAIN), f("menu.js", MENU)])
    assert theirs.added == {"index.html", "menu.js"} and Edits.from_dict(theirs.as_dict()) == theirs


def test_a_guest_site_starts_too(tmp_path):
    env = Env(tmp_path, keys={TEST_KEY: "trial"}, agent_guest_builds=True)
    env.agentack.sites["g"] = {"files": guest_site()["files"], "version": 1, "slug": "g"}
    env.llm.add((MasterPlan, plan()), (SiteChanges, edits(("margin:0", "margin:1px"), path="styles.css")), (Review, review()))
    assert start(env, "more space", "g")[1][-1][0] == "published"
