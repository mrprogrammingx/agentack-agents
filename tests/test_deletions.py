"""Chats go with their site or account, and never on a wrong answer from AgenTack (agent/deletions.py). Free: no model."""

import httpx
import pytest

from agent import deletions
from agent.limits import hmac_hex
from tests.fakes import CREDITS_SECRET, CREDITS_URL, FakeCredits
from tests.test_service import Env

HOUR = 3600
DAY = 24 * HOUR
STATUS = "/internal/v1/sites/status"


class Shelf:
    """A service holding chats: {account: number of sites} plus chats without a site."""

    def __init__(self, tmp_path, **sites):
        self.path, self.credits = tmp_path, FakeCredits()
        self.start()
        for account, count in sites.items():
            for i in range(count):
                self.chat(account, f"{account}-{i}")

    def start(self):
        """The service's start: a restart keeps the clock and the database."""
        now = self.env.clock.now if hasattr(self, "env") else None
        self.env = Env(self.path, credits=self.credits)
        self.store = self.env.app.state.store
        if now:
            self.env.clock.now = now

    def chat(self, account, site=None, name=None):
        self.store.create_chat(name or site, hmac_hex("test-hash-secret", f"account:{account}"), self.env.clock(), site and {
            "site_id": site, "site_url": "u", "site_version": 1, "files": [], "owner_edits": {}})

    def deleted(self, *sites, accounts=()):
        self.credits.sites.update(dict.fromkeys(sites, "deleted"))
        self.credits.deleted_accounts = [*self.credits.deleted_accounts, *accounts]

    def check(self, hours=0.0) -> int:
        """`hours` later, one check. How many chats are left."""
        self.env.clock.now += hours * HOUR
        self.env.app.state.purge()
        return len(self.store.chat_keys())


def names(prefix, n):
    return [f"{prefix}-{i}" for i in range(n)]


# ---- only on a clear word ------------------------------------------------------------------------------------------------

def test_a_live_sites_chat_never_goes_for_its_age_and_one_without_a_site_does(tmp_path):
    shelf = Shelf(tmp_path, ann=1)
    shelf.chat("ann", name="no-site")
    assert shelf.check(29 * 24) == 2
    assert shelf.check(2 * 24) == 1 and shelf.check(3000 * 24) == 1
    assert shelf.store.get_chat("ann-0")


@pytest.mark.parametrize("state", ["live", "unknown", None])
def test_only_the_word_deleted_deletes(tmp_path, state):
    shelf = Shelf(tmp_path, ann=10)
    shelf.credits.status_reply = httpx.Response(200, json={"sites": {"ann-0": state} if state else {}, "deleted_accounts": []})
    assert [shelf.check(13) for _ in range(5)] == [10] * 5


def test_an_empty_or_another_database_deletes_nothing(tmp_path):
    shelf = Shelf(tmp_path, ann=10)
    shelf.credits.sites = dict.fromkeys(names("ann", 10), "unknown")
    assert [shelf.check(13) for _ in range(5)] == [10] * 5


@pytest.mark.parametrize("answer", [
    httpx.ConnectError("down"), httpx.Response(404, json={"error": {"code": "not_found", "message": "no"}}), httpx.Response(500),
    httpx.Response(200, text="<html>"), httpx.Response(200, json={}), httpx.Response(200, json={"sites": {"ann-0": "deleted"}}),
    httpx.Response(200, json={"sites": ["ann-0"], "deleted_accounts": []}),
    httpx.Response(200, json={"sites": {"ann-0": "gone"}, "deleted_accounts": []}),
    httpx.Response(200, json={"sites": {"ann-0": "deleted", "other": "deleted"}, "deleted_accounts": []}),
    httpx.Response(200, json={"sites": {"ann-0": "deleted"}, "deleted_accounts": [None]}),
])
def test_an_unclear_answer_changes_nothing(tmp_path, answer, caplog):
    shelf = Shelf(tmp_path, ann=10)
    shelf.chat("bob", name="old")
    shelf.credits.status_reply = answer
    assert shelf.check() == 11 and shelf.check(31 * 24) == 10  # only the old one without a site; the rest of the clean-up runs
    assert not shelf.store.deletion_marks() and "retention.sites_unknown" in caplog.text


def test_without_credits_settings_site_chats_stay(tmp_path):
    env = Env(tmp_path)
    env.app.state.store.create_chat("c", "o", env.clock(), {"site_id": "s", "site_url": "u", "site_version": 1, "files": [], "owner_edits": {}})
    env.clock.now += 400 * DAY
    env.app.state.purge()
    assert env.app.state.store.get_chat("c")


# ---- twice, 12 hours apart -------------------------------------------------------------------------------------------------

def test_a_deleted_sites_chat_goes_after_two_reports_12_hours_apart(tmp_path):
    shelf = Shelf(tmp_path, ann=10)
    shelf.store.set_draft("ann-0", 0, [], shelf.env.clock())
    shelf.deleted("ann-0")
    assert shelf.check() == 10
    assert [shelf.check(1) for _ in range(11)] == [10] * 11
    assert shelf.check(1) == 9 and shelf.store.get_chat("ann-0") is None and shelf.store.draft_round("ann-0") is None
    shelf.check(1)
    assert not shelf.store.deletion_marks()


def test_the_wait_survives_restarts(tmp_path):
    shelf = Shelf(tmp_path, ann=10)
    shelf.deleted("ann-0")
    shelf.check()
    shelf.start()
    assert shelf.check(6) == 10
    shelf.start()
    assert shelf.check(5.9) == 10
    shelf.start()
    assert shelf.check(0.2) == 9


@pytest.mark.parametrize("between", ["live", "unknown"])
def test_a_different_answer_in_between_starts_the_wait_again(tmp_path, between):
    shelf = Shelf(tmp_path, ann=10)
    shelf.deleted("ann-0")
    shelf.check()
    shelf.credits.sites["ann-0"] = between
    shelf.check(6)
    shelf.deleted("ann-0")
    assert shelf.check(7) == 10 and shelf.check(11) == 10 and shelf.check(1) == 9


def test_no_answer_in_between_keeps_the_wait(tmp_path):
    shelf = Shelf(tmp_path, ann=10)
    shelf.deleted("ann-0")
    shelf.check()
    shelf.credits.status_reply = httpx.Response(503)
    assert shelf.check(6) == 10 and shelf.check(7) == 10  # no second report yet
    shelf.credits.status_reply = None
    assert shelf.check(1) == 9


# ---- the brake -------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("total, gone, left", [
    (100, 10, 90), (100, 11, 100),  # more than 10 chats
    (40, 8, 32), (40, 9, 40),  # more than 20%
])
def test_too_many_at_once_deletes_none(tmp_path, caplog, total, gone, left):
    shelf = Shelf(tmp_path, ann=total)
    shelf.deleted(*names("ann", gone))
    shelf.check()
    assert shelf.check(12) == left
    blocked = [r for r in caplog.records if "retention.blocked" in r.getMessage()]
    assert bool(blocked) == (left == total) and all(r.levelname == "ERROR" and "NOTHING was deleted" in r.getMessage() for r in blocked)


def test_a_held_back_batch_is_forgotten_once_agentack_is_right_again(tmp_path):
    shelf = Shelf(tmp_path, ann=40)
    shelf.deleted(*names("ann", 40))
    shelf.check()
    assert shelf.check(12) == 40
    shelf.credits.sites.clear()
    assert shelf.check(1) == 40 and not shelf.store.deletion_marks()


def test_the_operator_can_let_a_right_batch_go(tmp_path, monkeypatch, capsys):
    shelf = Shelf(tmp_path, ann=40)
    shelf.deleted(*names("ann", 15))
    shelf.check()
    shelf.deleted("ann-20")
    shelf.check(11)
    monkeypatch.setenv("AGENT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(deletions.time, "time", lambda: shelf.env.clock.now + HOUR)
    deletions.main([])
    assert "16 waiting" in capsys.readouterr().out and shelf.check(1) == 40  # looking approves nothing
    deletions.main(["--approve"])
    assert "15 approved" in capsys.readouterr().out
    shelf.credits.sites["ann-0"] = "live"  # an approval doesn't outlive AgenTack's word
    assert shelf.check(0.5) == 26 and shelf.store.get_chat("ann-0") and shelf.store.get_chat("ann-20")


# ---- expired guest sites -------------------------------------------------------------------------------------------------

def test_many_expired_guest_sites_go_without_the_brake(tmp_path, caplog):
    shelf = Shelf(tmp_path, ann=10, guests=40)
    shelf.credits.sites = dict.fromkeys(names("guests", 40), "expired") | {"ann-0": "deleted", "ann-1": "deleted"}
    assert shelf.check() == 50 and shelf.check(11) == 50
    assert shelf.check(1) == 8 and "retention.blocked" not in caplog.text


def test_expired_guest_sites_do_not_loosen_the_brake(tmp_path, caplog):
    shelf = Shelf(tmp_path, ann=10, guests=40)
    shelf.credits.sites = dict.fromkeys(names("guests", 40), "expired") | dict.fromkeys(names("ann", 3), "deleted")
    shelf.check()
    assert shelf.check(12) == 50 and "retention.blocked chats=3 with_site=3 of=10" in caplog.text  # a held check deletes nothing at all


def test_only_guest_chats_and_all_expired(tmp_path):
    shelf = Shelf(tmp_path, guests=12)
    shelf.credits.sites = dict.fromkeys(names("guests", 12), "expired")
    shelf.check()
    assert shelf.check(12) == 0


def test_expired_then_live_starts_again_and_expired_then_deleted_goes_on(tmp_path):
    shelf = Shelf(tmp_path, ann=10)
    shelf.credits.sites = {"ann-0": "expired", "ann-1": "expired"}
    shelf.check()
    shelf.credits.sites = {"ann-0": "live", "ann-1": "deleted"}
    shelf.check(6)
    shelf.credits.sites = {"ann-0": "expired", "ann-1": "deleted"}
    assert shelf.check(6) == 9 and shelf.store.get_chat("ann-0") and shelf.check(12) == 8


# ---- the operator's clean-up of unknown sites ----------------------------------------------------------------------------

@pytest.fixture
def desk(tmp_path, monkeypatch, capsys):
    """A shelf with 5 sites, two of them unknown to AgenTack, and the command line on it."""
    shelf = Shelf(tmp_path, ann=5)
    shelf.chat("ann", name="no-site")
    shelf.credits.sites = {"ann-1": "unknown", "ann-2": "unknown", "ann-3": "deleted", "ann-4": "expired"}
    shelf.store.set_draft("ann-1", 0, [], shelf.env.clock())
    for name, value in {"AGENT_DATA_DIR": str(tmp_path), "AGENT_CREDITS_URL": CREDITS_URL, "AGENT_CREDITS_SECRET": CREDITS_SECRET}.items():
        monkeypatch.setenv(name, value)
    real = deletions.credits.Credits
    monkeypatch.setattr(deletions.credits, "Credits", lambda url, secret: real(url, secret, transport=shelf.credits.transport()))

    def run(*args):
        code = deletions.main(list(args))
        return code, capsys.readouterr().out

    def left():
        return {c["chat_id"] for c in shelf.store.chat_keys()}

    shelf.run, shelf.left, shelf.all = run, left, left()
    return shelf


def test_the_list_shows_only_unknown_sites_and_changes_nothing(desk):
    desk.store.add_message("ann-1", "user", "my secret words", desk.env.clock())
    before = desk.env.db_path.read_bytes()
    code, out = desk.run("--list-unknown")
    lines = out.splitlines()
    assert code == 0 and [line.split()[0] for line in lines] == ["ann-1", "ann-2", "2"]
    assert " u  last activity 20" in lines[0] and "deleted 1, expired 1, live 1, unknown 2" in lines[-1] and "secret" not in out
    assert desk.left() == desk.all and desk.env.db_path.read_bytes() == before and not desk.store.deletion_marks()


def test_only_the_named_chats_are_deleted(desk):
    code, out = desk.run("--delete-unknown=ann-1")
    assert (code, out) == (0, "1 chats deleted\n") and desk.left() == desk.all - {"ann-1"} and desk.store.draft_round("ann-1") is None
    assert desk.run("--delete-unknown=ann-1")[0] == 1


def test_an_id_that_starts_with_a_dash_can_be_named(desk):
    desk.chat("ann", "gone", name="-dash_1")
    desk.credits.sites["gone"] = "unknown"
    assert desk.run("--delete-unknown=-dash_1, ann-2")[0] == 0 and desk.left() == desk.all - {"ann-2"}


@pytest.mark.parametrize("other", ["ann-0", "ann-3", "ann-4", "no-site", "nobody"])
def test_one_wrong_id_and_none_is_deleted(desk, other):
    code, out = desk.run(f"--delete-unknown=ann-1,{other}")
    assert code == 1 and other in out and "Nothing was deleted" in out and desk.left() == desk.all


@pytest.mark.parametrize("args", [["--list-unknown"], ["--delete-unknown=ann-1"]])
def test_without_a_clear_answer_the_clean_up_stops(desk, monkeypatch, args):
    desk.credits.status_reply = httpx.Response(404)
    code, out = desk.run(*args)
    assert code == 1 and "no clear answer" in out and desk.left() == desk.all
    monkeypatch.setenv("AGENT_CREDITS_URL", "")
    monkeypatch.setenv("AGENT_CREDITS_SECRET", "")
    assert desk.run(*args)[0] == 1 and desk.left() == desk.all


def test_an_empty_agentack_is_warned_about_and_deletes_nothing(desk):
    desk.credits.sites = dict.fromkeys(names("ann", 5), "unknown")
    assert "WARNING" in desk.run("--list-unknown")[1]
    assert desk.run("--delete-unknown=ann-1")[0] == 1 and desk.left() == desk.all


@pytest.mark.parametrize("args", [["--delete-unknown="], ["--list-unknown", "--approve"], ["--list-unknown", "--delete-unknown=ann-1"]])
def test_unclear_commands_are_refused(desk, args):
    with pytest.raises(SystemExit):
        desk.run(*args)
    assert desk.left() == desk.all


def test_unknown_sites_never_go_by_themselves(desk):
    desk.check()
    for _ in range(5):
        desk.check(24 * 100)
    assert {"ann-1", "ann-2"} <= desk.left()


# ---- accounts ----------------------------------------------------------------------------------------------------------------

def test_a_deleted_scale_account_goes_whole(tmp_path, caplog):
    shelf = Shelf(tmp_path, scale=30, ann=14)
    shelf.chat("scale", name="unfinished")
    shelf.deleted(*names("scale", 30), "ann-0", accounts=["scale"])
    assert shelf.check() == 45 and shelf.check(11) == 45
    assert shelf.check(1) == 13 and "retention.blocked" not in caplog.text


def test_an_account_seen_half_deleted_waits_for_the_whole(tmp_path, caplog):
    shelf = Shelf(tmp_path, scale=30, ann=14)
    shelf.deleted(*names("scale", 30))
    shelf.check()  # AgenTack was still at it: the sites are gone, the account is not yet
    shelf.deleted(accounts=["scale"])
    assert shelf.check(1) == 44 and shelf.check(11) == 44
    assert shelf.check(1) == 14 and "retention.blocked" not in caplog.text


def test_many_sites_deleted_without_the_account_are_held_back(tmp_path):
    shelf = Shelf(tmp_path, scale=30, ann=14)
    shelf.deleted(*names("scale", 30))
    shelf.check()
    assert shelf.check(12) == 44


def test_two_big_accounts_at_once_are_held_back(tmp_path, caplog):
    shelf = Shelf(tmp_path, a=30, b=30, ann=14)
    shelf.deleted(*names("a", 30), *names("b", 30), accounts=["a", "b"])
    shelf.check()
    assert shelf.check(12) == 74 and "retention.blocked" in caplog.text


def test_a_deleted_accounts_site_still_needs_its_own_word(tmp_path):
    shelf = Shelf(tmp_path, bob=2, ann=14)
    shelf.chat("bob", name="unfinished")
    shelf.credits.sites["bob-1"] = "unknown"
    shelf.deleted("bob-0", accounts=["bob"])
    shelf.check()
    assert shelf.check(12) == 15 and shelf.store.get_chat("bob-1")


def test_a_deleted_account_with_a_live_site_is_a_wrong_answer(tmp_path, caplog):
    shelf = Shelf(tmp_path, bob=1, ann=14)
    shelf.chat("bob", name="unfinished")
    shelf.deleted(accounts=["bob"])
    shelf.check()
    assert shelf.check(12) == 16 and "retention.contradiction" in caplog.text


def test_accounts_without_chats_here_leave_no_trace(tmp_path):
    shelf = Shelf(tmp_path, ann=1)
    shelf.deleted(accounts=["someone"])
    shelf.check()
    assert not shelf.store.deletion_marks()


# ---- the question -------------------------------------------------------------------------------------------------------------

def test_many_sites_are_asked_about_in_parts_with_the_secret(tmp_path):
    shelf = Shelf(tmp_path, ann=450)
    shelf.check()
    asked = [(b, h) for p, b, h in shelf.credits.requests if p == STATUS]
    assert [len(b["site_ids"]) for b, _ in asked] == [200, 200, 50] and all(set(b) == {"site_ids"} for b, _ in asked)
    assert all(h["authorization"] == f"Bearer {CREDITS_SECRET}" for _, h in asked) and CREDITS_URL


def test_one_failed_part_stops_the_whole_check(tmp_path):
    shelf = Shelf(tmp_path, ann=250)
    shelf.deleted("ann-0")
    shelf.check()
    answer, calls = shelf.credits.handler, []

    def half(request):
        calls.append(1)
        return answer(request) if len(calls) == 1 else httpx.Response(500)

    shelf.credits.handler = half
    shelf.start()
    assert shelf.check(13) == 250
