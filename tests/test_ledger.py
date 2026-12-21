"""The ledger: each build's tokens and estimated cost per account, and the operator-only totals."""

from agent import prices, usage
from agent.schemas import MasterPlan, Review, SiteFiles
from tests.fakes import OTHER_KEY, TEST_KEY, plan, review, site
from tests.test_service import AUTH, OTHER, Env

SONNET = "eu.anthropic.claude-sonnet-4-6"
KIMI = "moonshotai.kimi-k2.5"
ADMIN = f"acct-{TEST_KEY}"  # FakeAgenTack's account id for that key


def counted(model, response):
    """A scripted reply that reports usage, as the real clients do."""

    def reply():
        usage.record(model, input=1000, output=100)
        return response

    return reply


def script(env, builder=SONNET):
    env.llm.add(
        (MasterPlan, counted(KIMI, plan())),
        (SiteFiles, counted(builder, site("Fresh bread daily"))),
        (Review, counted(KIMI, review())),
    )


def read(env, headers=AUTH, **params):
    return env.client.get("/v1/admin/usage", headers=headers, params=params)


def test_cost_estimate():
    counts = {"input": 1000, "output": 100, "cache_read": 0, "cache_write": 0}
    assert prices.cost_micros(SONNET, counts) == 4950
    assert prices.cost_micros("unknown.model", counts) is None


def test_build_and_edit_are_saved_per_account(tmp_path):
    env = Env(tmp_path, agent_admin_operators=ADMIN, agent_ask_questions=False)
    script(env)
    _, events = env.build(headers=OTHER)
    script(env, builder="unknown.model")
    env.build("make the heading bigger", chat_id=events[0][1]["chat_id"], headers=OTHER)

    body = read(env).json()
    new, edit = body["totals"]["new"], body["totals"]["follow_up"]
    assert (new["builds"], new["calls"], new["input"], new["output"], new["unpriced_builds"]) == (1, 3, 3000, 300, 0)
    assert new["cost_usd"] == (4950 + 2 * 1080) / 1_000_000
    assert (edit["builds"], edit["unpriced_builds"], edit["cost_usd"]) == (1, 1, 2 * 1080 / 1_000_000)
    [account] = body["accounts"]
    assert set(account["kinds"]) == {"new", "follow_up"}
    assert f"acct-{OTHER_KEY}" not in read(env).text  # hashed, never the id
    assert read(env, account_id=f"acct-{OTHER_KEY}").json()["totals"] == body["totals"]
    assert read(env, account_id="someone-else").json()["accounts"] == []


def test_a_failed_build_is_still_saved(tmp_path):
    env = Env(tmp_path, agent_admin_operators=ADMIN, agent_ask_questions=False)
    env.llm.add((MasterPlan, counted(KIMI, plan())), (SiteFiles, RuntimeError("boom")))
    env.build()
    assert read(env).json()["totals"]["new"]["calls"] == 1


def test_totals_are_for_listed_operators_only(tmp_path):
    env = Env(tmp_path, agent_admin_operators=ADMIN)
    assert read(env, headers=OTHER).status_code == 404
    assert read(env, headers={}).status_code == 401
    assert read(Env(tmp_path / "off")).status_code == 404
