"""Questions before building (Milestone 5, feature 1): asked, answered, skipped, limits. No network."""

import logging
import threading

import pytest

from agent import i18n
from agent.questions import DETAILS, NAME_TEXT, clean_questions, ensure_name_question, localize, resolve_answers
from agent.schemas import InterfaceTexts, MasterPlan, Question, Review, SafetyCheck, SiteFiles
from tests.fakes import TEST_KEY, plan, review, site
from tests.test_service import AUTH, Env, error_code, types


def q(qid="goal", text="What should visitors do first?", options=None, recommended="visit", allow_custom=False):
    return {
        "id": qid,
        "text": text,
        "options": options
        or [
            {"value": "visit", "label": "Visit the shop", "description": "Opening hours and a map"},
            {"value": "order_ahead", "label": "Order ahead", "description": "A menu with a call to order"},
        ],
        "recommended": recommended,
        "allow_custom": allow_custom,
    }


NAME_Q = q(
    "name",
    "What is the bakery called?",
    [
        {"value": "padaria_sol", "label": "Padaria Sol", "description": ""},
        {"value": "forno_azul", "label": "Forno Azul", "description": ""},
    ],
    "padaria_sol",
    allow_custom=True,
)
QUESTIONS = [NAME_Q, q()]  # what the Planner writes
ASKED = [*QUESTIONS, DETAILS]  # what the person is asked: ours comes last


def ask(env, questions=QUESTIONS, **plan_overrides):
    """Script the Planner's first call to ask questions."""
    env.llm.add((MasterPlan, {**plan(**plan_overrides), "questions": questions}))


def answer(env, chat_id, answers, script=True):
    from tests.test_service import parse_sse

    if script:  # the revise call, then a normal build
        env.llm.add((MasterPlan, plan(site_name="Forno Azul")), (SiteFiles, site()), (Review, review()))
    resp = env.client.post("/v1/build", json={"chat_id": chat_id, "answers": answers}, headers=AUTH)
    return resp, parse_sse(resp.text) if resp.status_code == 200 else None


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


# ---- cleaning the Planner's questions ----------------------------------------------------------

def test_clean_questions_keeps_good_ones_and_fixes_the_recommendation():
    out = clean_questions([Question.model_validate(q(recommended="nonsense"))])
    assert out == [{**q(), "recommended": "visit"}, DETAILS]  # an unknown recommendation becomes the first option


def test_clean_questions_drops_bad_and_personal_ones_keeps_two_and_adds_details():
    bad = [
        q("phone", "What is your phone number?"),  # personal data: never asked
        q("mail", "Which email should customers use?"),
        q("addr", "What's the shop's street address?"),
        q("one", options=[{"value": "a", "label": "A", "description": ""}]),  # fewer than 2 options
        q("long", "x" * 121),  # over 120 characters
        q("Bad Id!", "Fine question?"),  # id cleaned to bad_id
        q("bad_id", "Duplicate id?"),
    ]
    good = [q(f"q{i}", f"Question {i}?") for i in range(4)]
    out = clean_questions([Question.model_validate(x) for x in bad + good])
    assert [x["id"] for x in out] == ["bad_id", "q0", "details"]


def test_clean_questions_cuts_option_texts():
    long_options = [
        {"value": "v" * 80, "label": "L" * 80, "description": "d " * 120},
        {"value": "b", "label": "B", "description": ""},
        {"value": "c", "label": "C", "description": ""},
        {"value": "d", "label": "D", "description": ""},
        {"value": "e", "label": "E", "description": ""},
    ]
    out, _details = clean_questions([Question.model_validate(q(options=long_options, recommended="b"))])
    assert len(out["options"]) == 4
    first = out["options"][0]
    assert len(first["value"]) <= 60 and len(first["label"]) <= 60 and len(first["description"]) <= 160


def test_resolve_answers():
    assert resolve_answers(QUESTIONS, "skip") == [
        {"id": "name", "question": NAME_Q["text"], "answer": "Padaria Sol", "own": False,
         "value": QUESTIONS[0]["recommended"]},
        {"id": "goal", "question": QUESTIONS[1]["text"], "answer": "Visit the shop", "own": False,
         "value": QUESTIONS[1]["recommended"]},
    ]
    resolved = resolve_answers(QUESTIONS, {"name": "Pão Quente", "goal": "order_ahead"})
    assert [(r["answer"], r["own"]) for r in resolved] == [("Pão Quente", True), ("Order ahead", False)]
    for bad in ({"nope": "x"}, {"goal": "my own goal"}, {"name": ""}, {"name": "x" * 201}):
        with pytest.raises(ValueError):
            resolve_answers(QUESTIONS, bad)


# ---- the flow ------------------------------------------------------------------------------------

def test_vague_request_gets_questions_and_the_stream_ends(env):
    ask(env)
    resp, events = env.build("a website for my bakery")

    assert resp.status_code == 200
    assert types(events) == ["chat", "planning", "questions"]
    assert events[-1][1] == {"questions": ASKED}
    assert env.llm.schemas == ["PlanWithQuestions"]  # one Planner call, nothing built
    assert env.agentack.writes == []

    chat_id = events[0][1]["chat_id"]
    chat = env.client.get(f"/v1/chats/{chat_id}", headers=AUTH).json()
    assert chat["questions"] == ASKED
    assert chat["messages"][-1]["questions"] == ASKED
    assert chat["build"] == {"running": False}  # never builds in the background while waiting
    listing = env.client.get("/v1/chats", headers=AUTH).json()["chats"]
    assert listing[0]["waiting_for_answers"] is True


def test_detailed_request_gets_no_questions(env):
    env.script_build()  # the Planner's call returns an empty questions list
    _, events = env.build("a two-page website for Padaria Sol in Lisbon, warm colors, menu and hours")
    assert "questions" not in types(events)
    assert types(events)[-1] == "published"
    assert env.llm.schemas[0] == "PlanWithQuestions"


def test_answers_revise_the_plan_once_then_build(env):
    ask(env)
    chat_id = env.build("a website for my bakery")[1][0][1]["chat_id"]

    resp, events = answer(env, chat_id, {"name": "Forno Azul de Lisboa", "goal": "order_ahead"})

    assert resp.status_code == 200
    assert types(events)[:3] == ["chat", "planning", "plan"]
    assert types(events)[-1] == "published"
    assert env.llm.schemas == ["PlanWithQuestions", "MasterPlan", "SiteFiles", "Review"]
    revise_prompt = env.llm.calls[1].prompt
    assert "Forno Azul de Lisboa (the person's own words)" in revise_prompt
    assert "Order ahead" in revise_prompt and "## Your draft plan" in revise_prompt
    assert "a website for my bakery" in revise_prompt  # the original request

    chat = env.client.get(f"/v1/chats/{chat_id}", headers=AUTH).json()
    assert chat["questions"] is None
    assert chat["messages"][2]["role"] == "user" and chat["messages"][2]["text"].startswith("Answers: ")


def test_skip_uses_every_recommended_option(env):
    ask(env)
    chat_id = env.build("a website for my bakery")[1][0][1]["chat_id"]
    _, events = answer(env, chat_id, "skip")
    assert types(events)[-1] == "published"
    prompt = env.llm.calls[1].prompt
    assert "-> Padaria Sol" in prompt and "-> Visit the shop" in prompt


def test_build_allowance_is_untouched_until_building_starts(tmp_path):
    env = Env(tmp_path, keys={TEST_KEY: "kept"}, agent_free_new_sites_per_day=1)
    ask(env)
    chat_id = env.build("a website for my bakery")[1][0][1]["chat_id"]
    ask(env)
    second = env.build("a website for my cafe")[1][0][1]["chat_id"]  # still allowed: nothing built yet

    assert answer(env, chat_id, "skip")[1][-1][0] == "published"  # counts now
    resp, _ = answer(env, second, "skip", script=False)
    assert resp.status_code == 429 and error_code(resp) == "rate_limited"
    # The refused answer leaves the chat waiting, so it can be answered tomorrow.
    assert env.client.get(f"/v1/chats/{second}", headers=AUTH).json()["questions"] == ASKED


def test_a_new_chat_is_refused_before_planning_when_the_allowance_is_gone(tmp_path):
    env = Env(tmp_path, keys={TEST_KEY: "kept"}, agent_free_new_sites_per_day=1)
    env.script_build()
    env.build()
    resp, _ = env.build("a website for my cafe")
    assert resp.status_code == 429
    assert env.llm.schemas == ["PlanWithQuestions", "SiteFiles", "Review"]  # no second Planner call


def test_plan_limits_per_account_and_ip(tmp_path):
    env = Env(tmp_path, agent_plans_per_day=2, agent_plans_per_ip_per_day=3)
    for _ in range(2):
        ask(env)
        assert env.build("a website")[0].status_code == 200
    resp, _ = env.build("a website")
    assert resp.status_code == 429 and error_code(resp) == "rate_limited"
    assert "Retry-After" in resp.headers

    other = {"Authorization": "Bearer other-key"}
    ask(env)
    assert env.build("a website", headers=other)[0].status_code == 200  # third plan from this IP
    resp, _ = env.build("a website", headers=other)
    assert resp.status_code == 429  # the IP's plan limit, though this account has used only one
    ask(env)
    assert env.build("a website", headers=other, ip="198.51.100.9")[0].status_code == 200  # another network


def test_the_questions_call_counts_toward_the_global_budget(tmp_path):
    env = Env(tmp_path, agent_daily_llm_calls=1)
    ask(env)
    env.build("a website for my bakery")
    resp, _ = env.build("another")
    assert resp.status_code == 503 and error_code(resp) == "busy"


def test_answers_for_a_chat_that_is_not_waiting(env):
    env.script_build()
    chat_id = env.build()[1][0][1]["chat_id"]
    resp, _ = answer(env, chat_id, "skip", script=False)
    assert resp.status_code == 409 and error_code(resp) == "not_waiting"


def test_a_chat_is_answered_only_once(env):
    ask(env)
    chat_id = env.build("a website for my bakery")[1][0][1]["chat_id"]
    assert answer(env, chat_id, "skip")[0].status_code == 200
    resp, _ = answer(env, chat_id, "skip", script=False)
    assert resp.status_code == 409 and error_code(resp) == "not_waiting"


@pytest.mark.parametrize(
    "answers",
    [{"unknown": "x"}, {"goal": "my own goal"}, {"name": "x" * 201}, {"name": ""}, "everything", ["skip"]],
)
def test_bad_answers(env, answers):
    ask(env)
    chat_id = env.build("a website for my bakery")[1][0][1]["chat_id"]
    resp = env.client.post("/v1/build", json={"chat_id": chat_id, "answers": answers}, headers=AUTH)
    assert resp.status_code == 422 and error_code(resp) == "validation_error"
    assert env.client.get(f"/v1/chats/{chat_id}", headers=AUTH).json()["questions"] == ASKED


@pytest.mark.parametrize(
    "body",
    [
        {"answers": "skip"},  # no chat_id
        {"message": "hi", "answers": "skip", "chat_id": "x"},  # both
        {"chat_id": "x"},  # neither
        {"chat_id": "x", "answers": "skip", "images": [{"name": "a.png", "role": "logo", "data": "AA=="}]},
    ],
)
def test_bad_body_shapes(env, body):
    resp = env.client.post("/v1/build", json=body, headers=AUTH)
    assert resp.status_code == 422 and error_code(resp) == "validation_error"


def test_a_message_instead_of_answers_drops_the_questions_and_builds(env):
    ask(env)
    chat_id = env.build("a website for my bakery")[1][0][1]["chat_id"]
    env.llm.add((MasterPlan, plan()), (SiteFiles, site()), (Review, review()))
    _, events = env.build("it's called Padaria Sol, warm colors", chat_id=chat_id)
    assert "questions" not in types(events) and types(events)[-1] == "published"
    assert env.llm.schemas[1] == "MasterPlan"  # a plain Planner call: questions are asked only once
    prompt = env.llm.calls[1].prompt
    assert "a website for my bakery" in prompt and "Padaria Sol, warm colors" in prompt
    assert env.client.get(f"/v1/chats/{chat_id}", headers=AUTH).json()["questions"] is None


def test_follow_ups_never_ask(env):
    env.script_build()
    chat_id = env.build()[1][0][1]["chat_id"]
    env.script_build("blue")
    _, events = env.build("make it blue", chat_id=chat_id)
    assert "questions" not in types(events)
    assert env.llm.schemas[3] == "MasterPlan"  # not PlanWithQuestions


def test_refusal_wins_over_questions(env):
    ask(env, refusal="Can't copy a bank's login page.")
    _, events = env.build("my bank's login page")
    assert types(events)[-1] == "refused"
    assert env.client.get(f"/v1/chats/{events[0][1]['chat_id']}", headers=AUTH).json()["questions"] is None


def test_only_one_answer_at_a_time_wins(env):
    """Two answers racing for the same chat: one builds, the other is not_waiting or build_running."""
    ask(env)
    chat_id = env.build("a website for my bakery")[1][0][1]["chat_id"]
    gate = threading.Event()

    def slow_plan():
        gate.wait(5)
        return plan()

    env.llm.add((MasterPlan, slow_plan), (SiteFiles, site()), (Review, review()))
    results = []
    first = threading.Thread(target=lambda: results.append(answer(env, chat_id, "skip", script=False)))
    first.start()
    for _ in range(200):
        if env.app.state.builds.get(chat_id):
            break
        threading.Event().wait(0.01)
    resp, _ = answer(env, chat_id, "skip", script=False)
    gate.set()
    first.join(5)
    assert resp.status_code == 409 and error_code(resp) in ("build_running", "not_waiting")
    assert results[0][1][-1][0] == "published"


# ---- AGENT_ASK_QUESTIONS=false: builds straight away, as before Milestone 5 ----------------------

def test_ask_questions_is_on_by_default():
    from agent.config import Settings

    assert Settings(_env_file=None).agent_ask_questions is True


def test_questions_off_builds_straight_away(tmp_path):
    env = Env(tmp_path, agent_ask_questions=False)
    env.script_build()
    resp, events = env.build("a website for my bakery")  # vague, but nothing is asked

    assert resp.status_code == 200
    assert "questions" not in types(events) and types(events)[-1] == "published"
    assert types(events)[:3] == ["chat", "planning", "plan"]
    assert env.llm.schemas == ["MasterPlan", "SiteFiles", "Review"]  # no PlanWithQuestions call
    assert "You may ask questions" not in env.llm.calls[0].prompt
    chat = env.client.get(f"/v1/chats/{events[0][1]['chat_id']}", headers=AUTH).json()
    assert chat["questions"] is None


def test_questions_off_counts_the_build_up_front_and_no_plans(tmp_path):
    from agent.limits import hmac_hex, utc_day

    env = Env(tmp_path, keys={TEST_KEY: "kept"}, agent_ask_questions=False,
              agent_free_new_sites_per_day=1, agent_plans_per_day=1)
    env.llm.add((MasterPlan, plan(refusal="No fake bank pages.")))
    assert types(env.build("a bank login page")[1])[-1] == "refused"  # counted on arrival, as before M5
    resp, _ = env.build("a bakery")
    assert resp.status_code == 429 and error_code(resp) == "rate_limited"
    owner = hmac_hex("test-hash-secret", f"account:acct-{TEST_KEY}")
    assert env.app.state.store.usage(utc_day(env.clock()), "plan", owner) == 0  # plan limits don't apply


def test_questions_off_still_lets_a_waiting_chat_be_answered(tmp_path):
    env = Env(tmp_path)
    ask(env)
    chat_id = env.build("a website for my bakery")[1][0][1]["chat_id"]
    off = Env(tmp_path, agent_ask_questions=False)  # the operator turned questions off; same database
    _, events = answer(off, chat_id, "skip")
    assert types(events)[-1] == "published"


# ---- the name question: asked whenever the request gives no name, whatever the Planner wrote -----

def names(question):
    return [o["label"] for o in question["options"]]


def test_name_question_added_when_the_planner_asks_nothing():
    out = ensure_name_question([], "a landing page for a dentist in Yerevan", "Nour Dental", ["Smile Yerevan", "Ararat Dental"])
    assert [x["id"] for x in out] == ["name", "details"]
    name_q = out[0]
    assert name_q["text"] == NAME_TEXT
    assert names(name_q) == ["Nour Dental", "Smile Yerevan", "Ararat Dental"]
    assert name_q["recommended"] == "name_1" and name_q["allow_custom"] is True
    assert out[1] == DETAILS


def test_name_question_goes_first_and_keeps_the_total_at_three():
    planner_qs = clean_questions([Question.model_validate(q("goal")), Question.model_validate(q("style", "Which style?"))])
    out = ensure_name_question(planner_qs, "a website for my bakery", "Padaria Sol", [])
    assert [x["id"] for x in out] == ["name", "goal", "details"]


def test_one_name_gets_a_no_name_option():
    out = ensure_name_question([], "a bakery", "Padaria Sol", [])
    assert [o["value"] for o in out[0]["options"]] == ["name_1", "no_name"]


def test_duplicate_and_long_names_are_cleaned():
    out = ensure_name_question([], "a bakery", "Padaria Sol", ["padaria sol", "x" * 90, "  Forno   Azul "])
    assert names(out[0])[0] == "Padaria Sol" and names(out[0])[2] == "Forno Azul"
    assert len(names(out[0])[1]) <= 60 and len(names(out[0])) == 3


@pytest.mark.parametrize(
    "request_text, site_name",
    [
        ("a website for Padaria Sol in Lisbon", "Padaria Sol"),
        ("a website for PADARIA SOL", "Padaria Sol"),
        ("لندینگ پیج برای کلینیک\u200cنور", "کلینیکنور"),  # a zero-width joiner does not hide the name
    ],
)
def test_no_name_question_when_the_request_names_it(request_text, site_name):
    assert ensure_name_question([], request_text, site_name, ["Other"]) == []


def test_no_name_question_when_the_planner_already_asks_for_the_name():
    planner_qs = clean_questions([Question.model_validate(q("clinic_name", "What is the clinic called?"))])
    assert ensure_name_question(planner_qs, "a dentist site", "Nour", ["Smile"]) == planner_qs


def test_no_name_question_without_any_name_to_offer():
    assert ensure_name_question([], "a dentist site", "", []) == []


def test_cleaning_is_logged_with_reasons_but_never_the_question_text(caplog):
    caplog.set_level(logging.INFO, logger="agent.questions")
    clean_questions([Question.model_validate(q("phone", "What is your phone number?")), Question.model_validate(q())])
    assert "questions.cleaned wrote=2 kept=1 dropped=personal" in caplog.text
    assert "phone number" not in caplog.text


def test_vague_request_without_planner_questions_still_asks_the_name(env):
    """The dentist build of 2026-12-11: the Planner returned no question, so the site was built nameless."""
    ask(env, questions=[], site_name="کلینیک دندانپزشکی نور", name_suggestions=["لبخند ایروان"])
    _, events = env.build("ی لندینگ پیج طراحی کن واسه ی دندون پزشک تو ایروان که قسمت رزرو وقت در واتساپ هم داشته باشه")

    assert types(events) == ["chat", "planning", "questions"]
    asked = events[-1][1]["questions"]
    assert [x["id"] for x in asked] == ["name", "details"]
    assert names(asked[0]) == ["کلینیک دندانپزشکی نور", "لبخند ایروان"]
    assert env.agentack.writes == []


def test_answering_the_added_name_question_builds_with_that_name(env):
    ask(env, questions=[], site_name="Nour Dental", name_suggestions=["Smile Yerevan"])
    _, events = env.build("a landing page for a dentist in Yerevan")
    chat_id = events[0][1]["chat_id"]

    resp, events = answer(env, chat_id, {"name": "Ararat Smile"})

    assert resp.status_code == 200 and types(events)[-1] == "published"
    revise_prompt = env.llm.calls[1].prompt
    assert "Ararat Smile (the person's own words)" in revise_prompt


# ---- our own questions speak the person's language ----------------------------------------------


DENTIST_FA = "ی لندینگ پیج طراحی کن واسه ی دندون پزشک تو ایروان که قسمت رزرو وقت در واتساپ هم داشته باشه"


@pytest.mark.parametrize(
    "request_text, code, language",
    [
        (DENTIST_FA, "fa", "fa"),
        (DENTIST_FA, "ar", "fa"),  # Persian-only letters win over a wrong code
        ("Сайт для стоматологии в Ереване", "", "ru"),
        ("Сайт для стоматології у Єревані", "uk", "uk"),
        ("Կայք ատամնաբուժական կլինիկայի համար", "ru", "hy"),  # Armenian letters are Armenian
        ("موقع لعيادة أسنان في دبي", "", "ar"),
        ("یک صفحهٔ ورود مثل بانک ملت بساز", "", "fa"),  # Persian ی and ک, none of پ چ ژ گ
        ("میرے کلینک کے لیے ویب سائٹ بنائیں", "ur", "ur"),  # Urdu shares those letters
        ("Una web para mi panadería en Sevilla", "es", "es"),
        ("東京の歯科医院のサイトを作って", "ja", "ja"),
        ("a website for a dentist in Yerevan", "en", "en"),
        ("a website", "", "en"),
    ],
)
def test_the_language_is_the_one_the_person_writes_in(request_text, code, language):
    assert i18n.resolve_language(request_text, code) == language


def test_without_a_code_the_plans_language_then_english():
    assert i18n.resolve_language("site para a padaria", "", "pt") == "pt"
    assert i18n.resolve_language("a site", "", "") == "en"
    assert i18n.resolve_language("a site", "not a code!", "") == "en"


JA = InterfaceTexts(
    name_question="お店やプロジェクトの名前は何ですか？サイトに表示されます。",
    details_question="サイトに何を載せますか？WhatsAppや電話、住所、営業時間…（公開されます）",
    details_none="追加なし",
    details_none_note="これらの情報は載せません。",
    details_later="あとで追加する",
    details_later_note="いつでもこのチャットで送ってください。",
    no_name="名前なし",
    no_name_note="名前の代わりに短い説明を使います。",
    refused="このサイトは作成できません。人をだますために使われるおそれがあります。",
)


def test_a_language_without_our_own_texts_uses_the_planners_translation():
    assert i18n.text("details", "ja", JA) == JA.details_question
    assert i18n.text("refused", "ja", JA) == JA.refused


def test_our_own_texts_beat_the_planners_and_bad_translations_fall_back_to_english():
    assert i18n.text("details", "es", InterfaceTexts(details_question="algo raro")) == i18n.TEXTS["es"]["details"]
    too_long = InterfaceTexts(details_question="あ" * 121, details_none="<b>x</b>")
    assert i18n.text("details", "ja", too_long) == i18n.TEXTS["en"]["details"]
    assert i18n.text("details.none", "ja", too_long) == i18n.TEXTS["en"]["details.none"]
    assert i18n.text("details", "ja", None) == i18n.TEXTS["en"]["details"]


def test_built_in_texts_fit_the_api_limits():
    for language, texts in i18n.TEXTS.items():
        for key, (_field, limit) in i18n.FIELDS.items():
            assert 0 < len(texts[key]) <= limit, (language, key)


def test_the_planner_is_told_to_name_the_language_and_translate_every_sentence():
    from agent.agents import planner as planner_agent

    assert "request_language" in planner_agent.PROMPT
    for field, _limit in i18n.FIELDS.values():
        assert f"`{field}`" in planner_agent.PROMPT


def test_a_japanese_request_gets_japanese_questions(env):
    ask(env, questions=[], site_name="さくら歯科", name_suggestions=["ひかり歯科"], request_language="ja",
        interface_texts=JA.model_dump())
    _, events = env.build("東京の歯科医院のサイトを作って")
    name_q, details_q = events[-1][1]["questions"]
    assert name_q["text"] == JA.name_question
    assert details_q["text"] == JA.details_question
    assert [o["label"] for o in details_q["options"]] == [JA.details_none, JA.details_later]
    assert [o["value"] for o in details_q["options"]] == ["none", "later"]


def test_answers_keep_the_persons_language_for_later_texts(env):
    ask(env, questions=[], site_name="さくら歯科", name_suggestions=["ひかり歯科"], request_language="ja",
        interface_texts=JA.model_dump())
    _, events = env.build("東京の歯科医院のサイトを作って")
    chat_id = events[0][1]["chat_id"]
    env.llm.add(
        (MasterPlan, plan(site_name="さくら歯科")),  # the revise call forgets the language fields
        (SiteFiles, site()),
        (Review, review(False, [{"category": "safety", "detail": "x"}])),
        (SafetyCheck, {"unsafe": True}),
    )
    resp, events = answer(env, chat_id, "skip", script=False)
    assert events[-1] == ("refused", {"reason": JA.refused})


def test_every_language_has_every_text():
    keys = set(i18n.TEXTS["en"])
    assert all(set(texts) == keys for texts in i18n.TEXTS.values())


def test_persian_request_gets_persian_questions_with_the_same_option_values(env):
    ask(env, questions=[], site_name="کلینیک دندانپزشکی نور", name_suggestions=["لبخند ایروان"])
    _, events = env.build(DENTIST_FA)
    asked = events[-1][1]["questions"]
    name_q, details_q = asked
    assert name_q["text"] == i18n.text("name", "fa")
    assert details_q["text"] == i18n.text("contact", "fa")  # patients book, and the request gives no number
    assert [o["value"] for o in details_q["options"]] == ["none", "later"] and details_q["recommended"] == "later"
    assert [o["label"] for o in details_q["options"]] == [i18n.text("details.none", "fa"), i18n.text("details.later", "fa")]
    assert not any(c.isascii() and c.isalpha() for c in details_q["text"].replace("WhatsApp", ""))


def test_persian_answers_still_resolve(env):
    ask(env, questions=[], site_name="کلینیک نور", name_suggestions=["لبخند"])
    _, events = env.build(DENTIST_FA)
    chat_id = events[0][1]["chat_id"]
    resp, events = answer(env, chat_id, {"name": "name_2", "details": "+374 98765432"})
    assert resp.status_code == 200 and types(events)[-1] == "published"
    assert "لبخند" in env.llm.calls[1].prompt and "+374 98765432" in env.llm.calls[1].prompt


def test_the_planners_own_questions_are_kept_as_written():
    planner_q = clean_questions([Question.model_validate(q("clinic_name", "اسم کلینیک چیه؟"))])
    out = localize(planner_q, "ru")
    assert out[0]["text"] == "اسم کلینیک چیه؟"  # the Planner's own question: untouched
    assert out[1]["text"] == i18n.text("details", "ru")


def test_english_requests_still_get_the_english_details_question(env):
    ask(env)
    _, events = env.build("a website for my bakery")
    assert events[-1][1]["questions"][-1] == DETAILS
