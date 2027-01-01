"""The honest summary (Milestone 5, feature 4): made_up, summary, suggestions. No network."""

from agent import details
from agent.events import validate
from agent.pipeline import OWN_PHOTOS, Models, run_pipeline, summary_event
from agent.schemas import MadeUp, MasterPlan, Review, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, plan, review, site
from tests.test_service import AUTH, Env, types

MODELS = Models("m-plan", "m-build", "m-review")
MADE_UP = [
    {"what": "Business name", "value": "Padaria Sol"},
    {"what": "Opening hours", "value": "Mon-Sat 7:00-19:00"},
    {"what": "Phone", "value": "+351 210 000 000"},
]


def honest_site(marker="Fresh bread daily", made_up=MADE_UP, **extra):
    return {**site(marker), "made_up": made_up, **extra}


def run(llm, **kwargs):
    return list(run_pipeline("a bakery", llm=llm, agentack=FakeAgenTack().client(), models=MODELS, **kwargs))


# The requests here name no phone, WhatsApp, email or address: the answer says what helps most (agent/details.py most_useful).
USEFUL, ADD = details.most_useful("a bakery", "local", "en")


def test_summary_comes_right_before_published_and_keeps_the_builders_words():
    built = honest_site(
        summary="A two-page site for Padaria Sol. The name, hours and phone are made up.",
        suggestions=[{"label": "Add real shop details", "message": "Here are my real details: name, hours, phone."}],
    )
    events = run(FakeLLM([(MasterPlan, plan()), (SiteFiles, built), (Review, review())]))
    assert [e.type for e in events][-3:] == ["summary", "preview", "published"]
    summary = next(e.data for e in events if e.type == "summary")
    assert summary == {
        "text": f"A bakery in Lisbon. {USEFUL}",
        "made_up": MADE_UP,
        "suggestions": [
            *ADD,
            {"label": "Add real shop details", "message": "Here are my real details: name, hours, phone."},
        ],
    }
    assert validate("summary", summary) == []


def test_summary_is_cut_to_the_contract():
    built = honest_site(
        made_up=[{"what": "W" * 100, "value": "v " * 200}] * 40 + [{"what": "", "value": "dropped"}],
        summary="word " * 200,
        suggestions=[{"label": "L" * 90, "message": "m " * 300}] * 5 + [{"label": "", "message": "dropped"}],
    )
    events = run(FakeLLM([(MasterPlan, plan()), (SiteFiles, built), (Review, review())]))
    summary = next(e.data for e in events if e.type == "summary")
    assert len(summary["text"]) <= 400 and len(summary["made_up"]) == 30 and len(summary["suggestions"]) == 3
    assert all(len(m["what"]) <= 60 and len(m["value"]) <= 200 for m in summary["made_up"])
    assert all(len(s["label"]) <= 40 and len(s["message"]) <= 200 for s in summary["suggestions"])
    assert validate("summary", summary) == []


def test_empty_summary_and_no_suggestions_get_honest_defaults():
    events = run(FakeLLM([(MasterPlan, plan()), (SiteFiles, honest_site()), (Review, review())]))
    summary = next(e.data for e in events if e.type == "summary")
    assert summary["text"] == f"Padaria Sol: 2 pages. Some details are made up; replace them with real ones. {USEFUL}"
    assert summary["suggestions"] == [
        *ADD,
        {"label": "Add real details", "message": "Here are my real details: Business name, Opening hours, Phone:"},
    ]


def test_nothing_made_up_means_no_made_up_suggestion():
    events = run(FakeLLM([(MasterPlan, plan()), (SiteFiles, honest_site(made_up=[])), (Review, review())]))
    summary = next(e.data for e in events if e.type == "summary")
    assert summary["made_up"] == [] and summary["suggestions"] == [*ADD, OWN_PHOTOS]


def test_own_photos_mean_no_photo_suggestion_and_follow_ups_get_none():
    built = SiteFiles.model_validate(honest_site(made_up=[]))
    assert summary_event(built, MasterPlan(), [], ask_photos=False)["suggestions"] == []
    assert summary_event(built, MasterPlan(), [], ask_photos=True)["suggestions"] == [OWN_PHOTOS]


def test_the_reviewer_sees_the_list_and_can_fail_an_incomplete_one():
    incomplete = review(False, [{"category": "made_up", "detail": "The address Rua do Sol 5 is not in the list."}])
    llm = FakeLLM([
        (MasterPlan, plan()),
        (SiteFiles, honest_site(made_up=MADE_UP[:1])),
        (Review, incomplete),
        (SiteFiles, honest_site(made_up=MADE_UP + [{"what": "Address", "value": "Rua do Sol 5"}])),
        (Review, review()),
    ])
    events = run(llm)
    assert "## What the Builder says it made up\n- Business name: Padaria Sol" in llm.calls[2].prompt
    assert "[made_up]" in llm.calls[3].prompt and "Rua do Sol 5 is not in the list" in llm.calls[3].prompt
    summary = next(e.data for e in events if e.type == "summary")
    assert {"what": "Address", "value": "Rua do Sol 5"} in summary["made_up"]


def test_builder_schema_and_prompt_ask_for_made_up():
    from agent.agents import builder
    from agent.llm import json_schema_for

    props = json_schema_for(SiteFiles)["properties"]
    assert {"files", "made_up", "summary", "suggestions"} <= set(props)
    assert "made_up" in builder.PROMPT and "Be complete" in builder.PROMPT


def test_follow_up_gets_the_previous_list():
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, honest_site()), (Review, review())])
    previous = [MadeUp(what="Opening hours", value="Mon-Sat 7:00-19:00")]
    agentack = FakeAgenTack()
    first = list(run_pipeline("a bakery", llm=llm, agentack=agentack.client(), models=MODELS))
    llm.add((MasterPlan, plan()), (SiteFiles, honest_site("blue")), (Review, review()))
    list(
        run_pipeline(
            "real hours: 8-18", llm=llm, agentack=agentack.client(), models=MODELS, site_id="site_1",
            current_files=first[-1].files, made_up=previous,
        )
    )
    assert "## Made up so far (previous list)\n- Opening hours: Mon-Sat 7:00-19:00" in llm.calls[4].prompt


def test_summary_is_stored_as_the_services_message_and_used_next_time(tmp_path):
    env = Env(tmp_path)
    env.llm.add((MasterPlan, plan()), (SiteFiles, honest_site(summary="Two pages for Padaria Sol.")), (Review, review()))
    _, events = env.build()
    chat_id = events[0][1]["chat_id"]
    chat = env.client.get(f"/v1/chats/{chat_id}", headers=AUTH).json()
    summary_message = chat["messages"][1]
    assert summary_message["role"] == "service" and summary_message["text"] == f"Two pages for Padaria Sol. {USEFUL}"
    assert summary_message["made_up"] == MADE_UP and summary_message["suggestions"]
    assert chat["messages"][2]["text"].startswith("Published version 1:")

    env.llm.add((MasterPlan, plan()), (SiteFiles, honest_site("blue")), (Review, review()))
    _, events = env.build("make it blue", chat_id=chat_id)
    assert types(events)[-1] == "published"
    assert "- Phone: +351 210 000 000" in env.llm.calls[4].prompt  # the stored list reached the Builder
