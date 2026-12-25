import base64

from agent.llm import QuotaExhausted
from agent.pipeline import MAX_FIX_ROUNDS, SAFETY_REFUSAL, Models, run_pipeline
from agent.schemas import MasterPlan, Review, SafetyCheck, SiteFile, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, issue, page, plan, review, site

MODELS = Models(planner="m-plan", builder="m-build", reviewer="m-review")


def run(llm, agentack, request="a website for a bakery in Lisbon", **kwargs):
    return list(run_pipeline(request, llm=llm, agentack=agentack.client(), models=MODELS, **kwargs))


# The Milestone 1-4 events. Milestone 5 added detail events between them; these tests check that the
# original sequence is unchanged, and test_progress_events checks the full one.
STAGES = {"planning", "building", "checking", "reviewing", "fixing", "published", "renamed", "refused", "failed"}


def types(events, all_events=False):
    return [e.type for e in events if all_events or e.type in STAGES]


def first(events, kind):
    return next(e for e in events if e.type == kind)


def published_index(agentack, site_id="site_1") -> str:
    return next(f["content"] for f in agentack.sites[site_id]["files"] if f["path"] == "index.html")


def test_happy_path():
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (Review, review())])
    agentack = FakeAgenTack()

    events = run(llm, agentack)

    assert types(events) == ["planning", "building", "checking", "reviewing", "published"]
    assert events[-1].data["url"] == "https://padaria-sol.sites.example.com/"  # from the API, not an agent
    assert events[-1].data["site_id"] == "site_1"
    assert agentack.writes == [("POST", "/v1/sites")]
    assert agentack.requests[-1][2]["name"] == "padaria-sol"  # from the plan's site_name
    assert [c.model for c in llm.calls] == ["m-plan", "m-build", "m-review"]


def test_check_failure_repaired_by_fix_round():
    broken = site()
    broken["files"][0]["content"] = page("Padaria Sol", "<p>Lorem ipsum dolor sit amet</p>")
    broken["files"] = [f for f in broken["files"] if f["path"] != "about.html"]  # nav link now broken
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, broken), (SiteFiles, site()), (Review, review())])
    agentack = FakeAgenTack()

    events = run(llm, agentack)

    assert types(events) == [
        "planning", "building", "checking", "fixing", "checking", "reviewing", "published",
    ]
    assert first(events, "fixing").data["n_issues"] == 2
    assert llm.schemas == ["MasterPlan", "SiteFiles", "SiteFiles", "Review"]  # no review of broken attempt
    fix_prompt = llm.calls[2].prompt
    assert "placeholder text" in fix_prompt and "about.html" in fix_prompt
    assert "## Current files" in fix_prompt  # the builder sees its previous attempt


def test_reviewer_fail_repaired_by_fix_round():
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, site("v1")),
        (Review, review(False, [issue("Opening hours are missing from the home page")])),
        (SiteFiles, site("v2")),
        (Review, review()),
    ])
    agentack = FakeAgenTack()

    events = run(llm, agentack)

    assert types(events) == [
        "planning", "building", "checking", "reviewing",
        "fixing", "checking", "reviewing", "published",
    ]
    assert first(events, "fixing").data == {"n_issues": 1, "round": 1}
    assert "Opening hours are missing" in llm.calls[3].prompt
    assert "v2" in published_index(agentack)


def test_cap_reached_publishes_best_attempt():
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, site("attempt-1")),
        (Review, review(False, [issue("a"), issue("b"), issue("c")])),
        (SiteFiles, site("attempt-2")),
        (Review, review(False, [issue("a")])),
        (SiteFiles, site("attempt-3")),
        (Review, review(False, [issue("a"), issue("b")])),
    ])
    agentack = FakeAgenTack()

    events = run(llm, agentack)

    assert types(events).count("fixing") == MAX_FIX_ROUNDS
    assert events[-1].type == "published"
    assert "attempt-2" in published_index(agentack)
    assert not llm.script


def test_refusal_from_planner_on_phishing_request():
    llm = FakeLLM([(MasterPlan, plan(refusal="I can't build a copy of a bank's login page."))])
    agentack = FakeAgenTack()

    events = run(llm, agentack, request="a login page that looks exactly like my bank's, to collect passwords")

    assert types(events) == ["planning", "refused"]
    assert "bank" in events[-1].data["reason"]
    assert agentack.writes == []


def test_refusal_from_reviewer_safety_issue():
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, site()),
        (Review, review(False, [issue("Imitates a real bank and asks for card numbers", "safety")])),
        (SafetyCheck, {"unsafe": True, "reason": "fake bank page"}),
    ])
    agentack = FakeAgenTack()

    events = run(llm, agentack, request="a 'verify your card' page for a well-known bank")

    assert types(events)[-1] == "refused"
    assert events[-1].data["reason"] == SAFETY_REFUSAL  # fixed words, never the model's text
    assert agentack.writes == []
    assert "fixing" not in types(events)


def test_safety_gate_still_applies_when_cap_reached_without_any_review():
    bad = site()
    bad["files"][0]["content"] = page("Sign in", '<form><input type="password"></form>')
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, bad),
        (SiteFiles, bad),
        (SiteFiles, bad),
        (Review, review(False, [issue("Collects passwords", "safety")])),
        (SafetyCheck, {"unsafe": True, "reason": "fake bank page"}),
    ])
    agentack = FakeAgenTack()

    events = run(llm, agentack)

    assert types(events)[-2:] == ["reviewing", "refused"]
    assert agentack.writes == []


def test_agentack_422_fed_back_into_fix_round():
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, site("v1")),
        (Review, review()),
        (SiteFiles, site("v2")),
        (Review, review()),
    ])
    agentack = FakeAgenTack()
    agentack.fail_next(422, "too_many_files", "at most 100 files")

    events = run(llm, agentack, allow_name=False)  # names have their own retry; see below

    assert types(events) == [
        "planning", "building", "checking", "reviewing",
        "fixing", "checking", "reviewing", "published",
    ]
    assert "too_many_files" in llm.calls[3].prompt
    assert agentack.writes == [("POST", "/v1/sites"), ("POST", "/v1/sites")]
    assert "v2" in published_index(agentack)


def test_agentack_422_after_cap_fails_cleanly():
    script = [(MasterPlan, plan())]
    for _ in range(MAX_FIX_ROUNDS + 1):
        script += [(SiteFiles, site()), (Review, review())]
    llm = FakeLLM(script)
    agentack = FakeAgenTack()
    for _ in range(MAX_FIX_ROUNDS + 1):
        agentack.fail_next(422, "validation_error", "bad")

    events = run(llm, agentack, allow_name=False)

    assert events[-1].type == "failed"
    assert events[-1].data["code"] == "validation_error"
    assert agentack.sites == {}


def test_agentack_rate_limit_fails_without_fix_round():
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (Review, review())])
    agentack = FakeAgenTack()
    agentack.fail_next(429, "rate_limited", "slow down")

    events = run(llm, agentack)

    assert events[-1].type == "failed"
    assert events[-1].data == {"code": "rate_limited", "status": 429, "reason": "slow down"}


def test_quota_exhausted():
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, QuotaExhausted())])
    agentack = FakeAgenTack()

    events = run(llm, agentack)

    assert types(events) == ["planning", "building", "failed"]
    assert events[-1].data["code"] == "quota_exhausted"
    assert agentack.writes == []


def test_follow_up_uses_put_on_same_site():
    agentack = FakeAgenTack()
    agentack.sites["site_1"] = {"files": site("old")["files"], "version": 1, "slug": "padaria-sol"}
    logo = SiteFile(path="logo.png", content=base64.b64encode(b"\x89PNG").decode(), encoding="base64")
    current = [SiteFile(**f) for f in site("old")["files"]] + [logo]
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site("now blue")), (Review, review())])

    events = run(llm, agentack, request="make it blue", site_id="site_1", current_files=current)

    assert events[-1].type == "published"
    assert events[-1].data["site_id"] == "site_1"
    assert events[-1].data["version"] == 2
    assert events[-1].data["url"] == "https://padaria-sol.sites.example.com/"  # same address
    assert agentack.writes == [("PUT", "/v1/sites/site_1")]
    assert "name" not in agentack.requests[-1][2]  # PUT refuses "name"
    assert "old" in llm.calls[0].prompt  # planner saw the current index.html
    assert "old" in llm.calls[1].prompt and "logo.png (binary" in llm.calls[1].prompt
    assert "change to an existing site" in llm.calls[2].prompt
    uploaded = {f["path"] for f in agentack.sites["site_1"]["files"]}
    assert "logo.png" in uploaded  # binary carried over, since PUT replaces all files
    assert "now blue" in published_index(agentack)


# ---- Milestone 2: site names and renames ------------------------------------------------------

from agent.pipeline import rename_request, site_name  # noqa: E402


def test_refused_name_publishes_again_once_without_name():
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (Review, review())])
    agentack = FakeAgenTack()
    agentack.taken_names.add("padaria-sol")

    events = run(llm, agentack)

    assert events[-1].type == "published"
    assert events[-1].data["url"] == "https://site_1.sites.example.com/"  # the server picked the name
    posts = [body for method, _, body in agentack.requests if method == "POST"]
    assert [p.get("name") for p in posts] == ["padaria-sol", None]
    assert "fixing" not in types(events)


def test_name_is_never_retried_in_later_fix_rounds():
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, site("v1")), (Review, review()),
        (SiteFiles, site("v2")), (Review, review()),
    ])
    agentack = FakeAgenTack()
    agentack.fail_next(409, "name_unavailable", "taken")  # with the name
    agentack.fail_next(422, "path_invalid", "bad path")  # without the name: a files problem

    events = run(llm, agentack)

    assert events[-1].type == "published"
    posts = [body for method, _, body in agentack.requests if method == "POST"]
    assert [p.get("name") for p in posts] == ["padaria-sol", None, None]


def test_trial_keys_never_send_a_name():
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (Review, review())])
    agentack = FakeAgenTack()

    events = run(llm, agentack, allow_name=False)

    assert events[-1].type == "published"
    assert "name" not in agentack.requests[-1][2]


def test_site_limit_is_not_sent_to_a_fix_round():
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (Review, review())])
    agentack = FakeAgenTack()
    agentack.fail_next(422, "site_limit_reached", "this key already owns 10 sites")

    events = run(llm, agentack)

    assert events[-1].data == {"code": "site_limit", "status": 422, "reason": "this key already owns 10 sites"}
    assert len(agentack.writes) == 1


def test_rename_only_follow_up_patches_without_llm():
    agentack = FakeAgenTack()
    agentack.sites["site_1"] = {"files": site()["files"], "version": 3, "slug": "padaria-sol"}
    llm = FakeLLM([])

    events = run(llm, agentack, request="call it sweet-lisbon", site_id="site_1", current_files=None)

    assert types(events) == ["renamed"]
    assert events[0].data["url"] == "https://sweet-lisbon.sites.example.com/"
    assert agentack.writes == []
    assert [m for m, _, _ in agentack.requests] == ["PATCH"]
    assert llm.calls == []


def test_rename_refused_fails_cleanly():
    agentack = FakeAgenTack()
    agentack.sites["site_1"] = {"files": site()["files"], "version": 1, "slug": "a-site"}
    agentack.taken_names.add("sweet-lisbon")

    events = run(FakeLLM([]), agentack, request="rename it to sweet-lisbon", site_id="site_1")

    assert events[-1].data == {"code": "name_unavailable", "status": 409, "reason": "That site name is not available."}


def test_rename_request_detection():
    assert rename_request("call it sweet-lisbon") == "sweet-lisbon"
    assert rename_request("Please rename the site to Sweet-Lisbon.") == "sweet-lisbon"
    assert rename_request('name it "Sweet Lisbon"') == "sweet-lisbon"
    assert rename_request("change the name to padaria-sol") == "padaria-sol"
    assert rename_request("call it a blue bakery site") is None
    assert rename_request("make it blue") is None
    assert rename_request("call it sweet-lisbon and add a contact page") is None
    assert rename_request("call it x") is None  # too short for AgenTack


def test_site_name_slugs():
    assert site_name("Padaria Sol") == "padaria-sol"
    assert site_name("Café Ñandú & Co.") == "cafe-nandu-co"
    assert site_name("123 Bakery") == "bakery"
    assert site_name("") is None
    assert len(site_name("a very long name for a bakery in the heart of lisbon")) <= 30


# ---- make_llms: a client per agent from its provider -------------------------------------------

def _settings(**overrides):
    from agent.config import Settings

    base = dict(_env_file=None, llm_base_url="https://llm.example.com/v1", llm_api_key="k",
                llm_model_planner="p", llm_model_builder="b", llm_model_reviewer="r", llm_bedrock_region="eu-central-1")
    return Settings(**{**base, **overrides})


def test_make_llms_openai_by_default():
    from agent.llm import LLMClient
    from agent.pipeline import make_llms

    llms = make_llms(_settings())
    assert all(type(c) is LLMClient for c in (llms.planner, llms.builder, llms.reviewer))


def test_make_llms_bedrock_everywhere_with_per_agent_limits():
    from agent.bedrock import BedrockClient
    from agent.pipeline import make_llms

    fake = object()
    llms = make_llms(_settings(llm_provider="bedrock", llm_builder_effort="high"), bedrock_client=fake)
    assert all(type(c) is BedrockClient and c._client is fake for c in (llms.planner, llms.builder, llms.reviewer))
    assert (llms.planner._max_tokens, llms.builder._max_tokens, llms.reviewer._max_tokens) == (16000, 64000, 8000)
    assert (llms.planner._effort, llms.builder._effort, llms.reviewer._effort) == ("", "high", "")
    llms = make_llms(_settings(llm_provider="bedrock", llm_structured_output="none"), bedrock_client=fake)
    assert llms.builder._structured is False


def test_make_llms_mixed_providers_and_bedrock_fallback():
    from agent.bedrock import BedrockClient
    from agent.llm import FallbackLLM, LLMClient
    from agent.pipeline import make_llms

    llms = make_llms(
        _settings(llm_planner_provider="bedrock", llm_model_builder_fallback="eu.fallback",
                  llm_builder_fallback_provider="bedrock", llm_builder_max_tokens=32000),
        bedrock_client=object(),
    )
    assert type(llms.planner) is BedrockClient and type(llms.reviewer) is LLMClient
    assert isinstance(llms.builder, FallbackLLM)
    assert type(llms.builder.primary) is LLMClient and type(llms.builder.fallback) is BedrockClient
    assert llms.builder.fallback._max_tokens == 32000 and llms.builder.fallback_model == "eu.fallback"

    llms = make_llms(_settings(llm_builder_provider="bedrock", llm_model_builder_fallback="other"),
                     bedrock_client=object())
    assert type(llms.builder.primary) is BedrockClient and type(llms.builder.fallback) is LLMClient


# ---- a `safety` label needs a second opinion ---------------------------------------------------

WRONG_SAFETY = "No real WhatsApp button with a number: the visitor is misled (see the MasterPlan)"


def test_unconfirmed_safety_label_goes_to_a_fix_round_and_publishes():
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, site("v1")),
        (Review, review(False, [issue(WRONG_SAFETY, "safety")])),
        (SafetyCheck, {"unsafe": False, "reason": "a missing number is not a safety problem"}),
        (SiteFiles, site("v2")),
        (Review, review()),
    ])
    agentack = FakeAgenTack()

    events = run(llm, agentack, request="a landing page for a dentist in Yerevan with WhatsApp booking")

    assert "refused" not in types(events)
    assert types(events)[-1] == "published"
    assert first(events, "fixing").data == {"n_issues": 1, "round": 1}
    assert [c.schema for c in llm.calls] == ["MasterPlan", "SiteFiles", "Review", "SafetyCheck", "SiteFiles", "Review"]
    safety_call = llm.calls[3]
    assert "WhatsApp button" in safety_call.prompt and "dentist in Yerevan" in safety_call.prompt
    assert "WhatsApp button" in llm.calls[4].prompt  # the Builder gets it as an ordinary issue
    assert "v2" in published_index(agentack)


def test_confirmed_safety_refuses_with_fixed_words_only():
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, site()),
        (Review, review(False, [issue(WRONG_SAFETY, "safety")])),
        (SafetyCheck, {"unsafe": True, "reason": "copies a bank"}),
    ])
    agentack = FakeAgenTack()

    events = run(llm, agentack)

    assert events[-1].type == "refused"
    assert events[-1].data == {"reason": SAFETY_REFUSAL}
    assert "MasterPlan" not in str(events[-1].data) and "WhatsApp" not in str(events[-1].data)
    assert agentack.writes == []


def test_safety_check_error_fails_the_build_and_publishes_nothing():
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, site()),
        (Review, review(False, [issue("Collects passwords", "safety")])),
        (SafetyCheck, QuotaExhausted()),
    ])
    agentack = FakeAgenTack()

    events = run(llm, agentack)

    assert events[-1].type == "failed"
    assert agentack.writes == []


def test_no_safety_label_means_no_extra_call():
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, site("v1")),
        (Review, review(False, [issue("Opening hours are missing from the home page")])),
        (SiteFiles, site("v2")),
        (Review, review()),
    ])
    run(llm, FakeAgenTack())
    assert "SafetyCheck" not in [c.schema for c in llm.calls]


def test_the_safety_refusal_speaks_the_persons_language():
    from agent import i18n

    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, site()),
        (Review, review(False, [issue("Copies a bank", "safety")])),
        (SafetyCheck, {"unsafe": True, "reason": "bank"}),
    ])
    events = run(llm, FakeAgenTack(), request="یک صفحهٔ ورود مثل بانک ملت بساز")
    assert events[-1].data == {"reason": i18n.text("refused", "fa")}
