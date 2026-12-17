"""No "Write your own" option on any question: the platform's own box (`allow_custom`) is where the person writes.

A live name question showed "Write your own (recommended)" as an option, and the platform's "Write your own" box
below it. No network.
"""

import pytest

from agent import i18n
from agent.questions import DETAILS, clean_questions, no_write_own, write_own
from agent.schemas import Question
from tests.test_questions import ask, env, q, types  # noqa: F401 (env is a fixture)


def opt(label, value=None):
    return {"value": value or label.lower().replace(" ", "_"), "label": label, "description": ""}


NAMES = [opt("Write your own", "write_own"), opt("Open Bazaar"), opt("Daily Findings")]


def labels(question):
    return [o["label"] for o in question["options"]]


def test_the_live_name_question_loses_write_your_own_and_recommends_no_name():
    planner_q = q("name", "What is your shop called?", NAMES, "write_own", allow_custom=False)

    out = clean_questions([Question.model_validate(planner_q)])

    assert out[-1] == DETAILS
    name = out[0]
    assert labels(name) == ["Open Bazaar", "Daily Findings", "No name"]
    assert name["recommended"] == "no_name"
    assert name["allow_custom"] is True


def test_the_live_name_question_reaches_the_person_without_it(env):  # noqa: F811
    planner_q = q("name", "What is your shop called?", NAMES, "write_own", allow_custom=True)
    ask(env, questions=[planner_q], site_name="Open Bazaar", name_suggestions=["Daily Findings"])

    _, events = env.build("a small shop that sells second-hand things")

    assert types(events) == ["chat", "planning", "questions"]
    name = events[-1][1]["questions"][0]
    assert labels(name) == ["Open Bazaar", "Daily Findings", "No name"]
    assert name["recommended"] == "no_name" and name["allow_custom"] is True
    assert env.agentack.writes == []


def test_a_name_question_left_with_one_option_gets_no_name():
    out = no_write_own(q("shop_name", "Name?", [opt("Other"), opt("Open Bazaar")], "open_bazaar"))
    assert labels(out) == ["Open Bazaar", "No name"]
    assert out["recommended"] == "open_bazaar" and out["allow_custom"] is True


def test_a_name_question_with_nothing_but_write_your_own_is_not_asked():
    # "No name" alone is one option: under the contract's two.
    assert no_write_own(q("name", "Name?", [opt("Write your own"), opt("Something else")], "write_your_own")) is None


def test_another_question_recommends_its_first_option_left():
    options = [opt("Visit the shop"), opt("Custom", "custom"), opt("Order ahead")]
    out = no_write_own(q("goal", options=options, recommended="custom"))
    assert labels(out) == ["Visit the shop", "Order ahead"]
    assert out["recommended"] == "visit_the_shop" and out["allow_custom"] is True


def test_another_question_keeps_its_recommendation_when_still_there():
    out = no_write_own(q("goal", options=[opt("Visit the shop"), opt("Order ahead"), opt("Other")],
                         recommended="order_ahead"))
    assert labels(out) == ["Visit the shop", "Order ahead"] and out["recommended"] == "order_ahead"


def test_another_question_left_with_one_option_is_removed():
    planner = [q("goal", options=[opt("Visit the shop"), opt("Other")], recommended="other"), q("style", "Which look?")]
    out = clean_questions([Question.model_validate(x) for x in planner])
    assert [x["id"] for x in out] == ["style", "details"]


def test_a_question_without_such_an_option_is_left_alone():
    question = q()
    assert no_write_own(question) is question


@pytest.mark.parametrize("label", [
    "Write your own", "Write your own (recommended)", "Other", "Custom", "Something else", "Type your own name",
    "نام خودتان را بنویسید", "سایر", "چیز دیگری",  # fa
    "اكتب اسمك", "أخرى", "غير ذلك",  # ar
    "Напишите свой вариант", "Другое",  # ru
    "Напишіть свій варіант", "Інше",  # uk
    "Գրեք ձերը", "Այլ",  # hy
    "Escribe el tuyo", "Otro",  # es
    "Écrivez le vôtre", "Autre",  # fr
    "Eigenen Namen eingeben", "Andere",  # de
    "Escreva o seu", "Outro",  # pt
    "Scrivi il tuo", "Altro",  # it
    "Kendin yaz", "Diğer",  # tr
    "Escribe tu nombre", "Name it yourself", "Otra cosa", "Schreiben Sie Ihren Namen", "Введите своё имя", "خودم می‌نویسم",
])
def test_write_your_own_in_every_language(label):
    assert write_own(opt(label, "v"))


@pytest.mark.parametrize("label", [
    "Open Bazaar", "Daily Findings", "Other gifts", "Custom cakes", "Digital products", "Schreibwaren", "Scrivania",
    "Tapenade", "Yaz koleksiyonu", "Kendi tasarımımız", "My own brand", "Visit the shop",
    # A verb to write as an infinitive or a noun, or with words of a real option around it
    "Artículos para escribir", "Material para escribir", "Penne e scrivere", "Zum Schreiben", "کتاب‌های نویسندگان ایرانی",
    "Введение в йогу", "Введение", "Schreiben", "Escribir", "Écrire", "كتابة", "نویسنده", "Sonbahar ve yaz", "Write a blog",
])
def test_real_options_stay(label):
    assert not write_own(opt(label, "v"))


def test_a_value_alone_is_enough():
    assert write_own({"value": "write_own", "label": "✍️", "description": ""})


def test_our_own_options_never_match():
    ours = [v for t in i18n.TEXTS.values() for k, v in t.items()
            if k.startswith(("kinds.", "name.no_name", "details.")) and not k.endswith(".d") and k != "kinds.again"]
    assert ours and not [x for x in ours if write_own(opt(x, "v"))]
