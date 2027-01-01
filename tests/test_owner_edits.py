"""What the owner changed on the live site outside the chat survives the next AI change (agent/owner_edits.py). Free: no model."""

import base64
import json
import re
from datetime import date

import httpx
import pytest

from agent import autofix, keep, look, share
from agent.config import Settings
from agent.owner_edits import Edits, Guard, _pattern, _times, as_ours, compare, note, only_cleaned, runs, said
from agent.pipeline import SITE_CHANGED, base_css
from agent.schemas import MasterPlan, Review, SiteFile, SiteFiles
from tests.fakes import plan, review
from tests.test_credits import make, settled
from tests.test_service import AUTH, Env, error_code, types

HERO = '<section class="hero"><div class="container"><h1>Haircut and beard</h1><p>A barber shop with hot towels on the shelf.</p></div></section>'
PRICES = ('<section class="section" id="prices"><div class="container"><h2>What we do</h2><ul class="menu">'
          '<li><span>Haircut</span> <span class="price">€25</span></li><li><span>Beard trim</span> <span class="price">€15</span></li></ul></div></section>')
TEAM = ('<section class="section" id="team"><div class="container"><h2>Our barbers</h2><p>Two people with steady hands cut hair here.</p>'
        "<p>Ask for Karen on weekday mornings.</p></div></section>")
HOURS = ('<section class="section" id="hours"><div class="container"><h2>Hours</h2><p>Monday to Friday 9:00 – 18:00.</p>'
         '<p>Call <a href="tel:+37410123456">+374 10 123456</a></p></div></section>')


def html(*parts, title="North Chair", nav='<a href="index.html">Home</a><a href="about.html">About</a>', lang="en"):
    return (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            f'<title>{title}</title><link rel="stylesheet" href="styles.css"></head><body><nav>{nav}</nav><main>{"".join(parts)}</main></body></html>')


ABOUT = html("<h1>About us</h1><p>We opened the shop to cut hair well.</p>")
HOME = html(HERO, PRICES, TEAM, HOURS)


def files(home=HOME, about=ABOUT, css="body{color:#222}", **more):
    out = [SiteFile(path="index.html", content=home), SiteFile(path="about.html", content=about), SiteFile(path="styles.css", content=css)]
    return [f for f in out if f.content] + [SiteFile(path=p.replace("__", "."), content=c) for p, c in more.items()]


def dump(found):
    return {"files": [f.model_dump() for f in found], "summary": "Done."}


FACTS = ("A website for North Chair, a barber shop. Haircut €25, beard trim €15. Open Monday to Friday 9:00 – 18:00, phone +374 10 123456. "
         "Two people cut hair, ask for Karen on weekday mornings.")


class Shop:
    """A published barber's site in a chat, whose live files a test then changes by hand."""

    def __init__(self, tmp_path, first=None, **settings):
        self.env, self.credits = make(tmp_path, llm_fix_mode="full", **settings)
        self.script(first or files())
        _, events = self.env.build(FACTS)
        events = [e for e in events if e[0] != "ping"]
        assert events[-1][0] == "published", events[-1]
        self.chat = events[0][1]["chat_id"]
        self.runs = 1
        self.env.llm.calls.clear()

    @property
    def site(self) -> dict:
        return self.env.agentack.sites["site_1"]

    @property
    def live(self) -> dict[str, str]:
        return {f["path"]: f["content"] for f in self.site["files"]}

    def script(self, new, rounds=1, **planned):
        self.env.llm.add((MasterPlan, plan(**planned)), *[(SiteFiles, new if callable(new) else dump(new))] * rounds, (Review, review()))

    def by_hand(self, path, content=None, swap=None, encoding="utf8"):
        """The owner saves one file: AgenTack makes the next version."""
        now = self.live
        if swap:
            swap = [look.fit_headlines(s) for s in swap]  # as a new site writes its headings
            assert swap[0] in now[path], swap[0]
            content = now[path].replace(*swap)
        left = [f for f in self.site["files"] if f["path"] != path]
        self.site.update(files=[*left, {"path": path, "content": content, "encoding": encoding}] if content is not None else left,
                         version=self.site["version"] + 1)

    def change(self, message, new, **kw):
        self.script(new, **kw)
        resp, events = self.env.build(message, chat_id=self.chat)
        self.runs += 1
        return [e for e in events if e[0] != "ping"][-1]  # on a busy computer a keep-alive can follow the last event


@pytest.fixture
def shop(tmp_path):
    return Shop(tmp_path)


# ---- the cases asked for --------------------------------------------------------------------------------------------------

def test_a_price_changed_by_hand_survives_changes_about_something_else(shop):
    shop.by_hand("index.html", swap=("€25", "€30"))
    # The AI writes the page from its memory, with the old price.
    assert shop.change("make it blue", files(css="body{color:#00c}"))[0] == "published"
    assert "€30" in shop.live["index.html"] and "€25" not in shop.live["index.html"] and "#00c" in shop.live["styles.css"]
    prompts = [c.prompt for c in shop.env.llm.calls]
    assert "€30" in prompts[1] and all("“Haircut €30”" in p for p in prompts)  # the live page, and all three are told
    # And the change after that: the chat's own copy has the new price by now, the AI forgets it all the same.
    assert shop.change("make the text bigger", files(css="body{font-size:20px}"))[0] == "published"
    assert "€30" in shop.live["index.html"] and "€25" not in shop.live["index.html"]
    assert [s["outcome"] for s in settled(shop.credits, 3)] == ["charged"] * 3


@pytest.mark.parametrize("message", ["The haircut is now 35 euro", "Change the haircut price to €35", "Change the price of a haircut from 30 to 35",
                                     "Please set haircut to €35 and make the page blue"])
def test_the_price_changes_when_asked(shop, message):
    shop.by_hand("index.html", swap=("€25", "€30"))
    assert shop.change(message, files(HOME.replace("€25", "€35")))[0] == "published"
    assert "€35" in shop.live["index.html"] and "€30" not in shop.live["index.html"]
    # What was asked for now holds: the old hand-made price never comes back.
    assert shop.change("make it blue", files(HOME.replace("€25", "€35")))[0] == "published"
    assert "€35" in shop.live["index.html"]


def test_all_prices_change_when_asked(shop):
    shop.by_hand("index.html", swap=("€25", "€30"))
    assert shop.change("Raise all prices by 10%", files(HOME.replace("€25", "€33").replace("€15", "€16.50")))[0] == "published"
    assert "€33" in shop.live["index.html"] and "€16.50" in shop.live["index.html"]


def test_another_price_can_change_beside_it(shop):
    shop.by_hand("index.html", swap=("€25", "€30"))
    assert shop.change("Change the beard trim price to €20", files(HOME.replace("€15", "€20")))[0] == "published"
    assert "€30" in shop.live["index.html"] and "€20" in shop.live["index.html"] and "€25" not in shop.live["index.html"]


def test_a_request_in_another_language_changes_it_too(shop):
    shop.by_hand("index.html", swap=("€25", "€30"))
    assert shop.change("Սանրվածքը հիմա 35 եվրո է", files(HOME.replace("€25", "€35")), owner_texts_asked=["Haircut €30"], request_language="hy")[0] == "published"
    assert "€35" in shop.live["index.html"]


def test_deleted_text_stays_deleted_until_it_is_asked_for(shop):
    shop.by_hand("index.html", swap=("<p>Ask for Karen on weekday mornings.</p>", ""))
    for message in ("make it blue", "make the heading bigger"):
        assert shop.change(message, files())[0] == "published"
        assert "Karen" not in shop.live["index.html"] and "steady hands" in shop.live["index.html"]
    assert "“Ask for Karen on weekday mornings.”" in shop.env.llm.calls[1].prompt
    assert shop.change("Bring back the line about Karen", files())[0] == "published"
    assert "Ask for Karen" in shop.live["index.html"]
    assert shop.change("make it blue", files())[0] == "published"
    assert "Ask for Karen" in shop.live["index.html"]  # no longer deleted


def test_a_deleted_section_stays_deleted_whole(shop):
    shop.by_hand("index.html", swap=(TEAM, ""))
    assert shop.change("make it blue", files())[0] == "published"
    assert 'id="team"' not in shop.live["index.html"] and "barbers" not in shop.live["index.html"]


def test_files_the_owner_added_survive(shop):
    offer = html("<h1>Winter offer</h1><p>Two haircuts for €40 until March.</p>", title="Offer")
    shop.by_hand("offer.html", offer)
    shop.by_hand("prices.txt", "Haircut 25\n" * 300)
    shop.by_hand("photo.jpg", base64.b64encode(b"\xff\xd8photo").decode(), encoding="base64")
    shop.by_hand("extra.css", ".offer{color:red}")
    before = shop.live
    assert shop.change("make it blue", files(css="body{color:#00c}"))[0] == "published"  # the AI returns none of them
    for path in ("offer.html", "prices.txt", "photo.jpg", "extra.css"):
        assert re.sub(r"\?v=[0-9a-f]{10}", "", shop.live[path]) == before[path], path  # only the stylesheets' cache mark
    assert "Haircut 25\nHaircut 25" not in "".join(c.prompt for c in shop.env.llm.calls)  # a data file is named, not sent
    # The AI rewrites the page and the data file.
    worse = files(offer__html=offer.replace("€40", "€45"), prices__txt="nothing")
    assert shop.change("make it green", worse)[0] == "published"
    assert "€40" in shop.live["offer.html"] and shop.live["prices.txt"] == before["prices.txt"]
    assert shop.change("Delete the offer page", files())[0] == "published"
    assert "offer.html" not in shop.live and "prices.txt" in shop.live


def test_the_site_changes_during_a_build(shop):
    def meanwhile():
        shop.by_hand("index.html", swap=("€25", "€30"))
        return dump(files(css="body{color:#00c}"))

    puts = len([w for w in shop.env.agentack.writes if w[0] == "PUT"])
    last = shop.change("make it blue", meanwhile)
    assert last == ("failed", {"code": "site_changed", "status": 409, "reason": SITE_CHANGED})
    assert SITE_CHANGED == "Your site changed while I was working, so I didn't publish. Send your message again."
    assert "€30" in shop.live["index.html"] and "#00c" not in shop.live["styles.css"] and shop.site["version"] == 2
    assert len([w for w in shop.env.agentack.writes if w[0] == "PUT"]) == puts + 1  # tried once
    assert shop.env.llm.schemas == ["MasterPlan", "SiteFiles", "Review"]  # and not built again
    assert [s["outcome"] for s in settled(shop.credits, 2)] == ["charged", "failed"]
    # Sent again: it starts from the new version and works.
    assert shop.change("make it blue", files(css="body{color:#00c}"))[0] == "published"
    assert "€30" in shop.live["index.html"] and "#00c" in shop.live["styles.css"]


def test_agentack_cannot_be_read(tmp_path):
    shop = Shop(tmp_path, agent_standard_follow_ups_per_day=1)
    shop.env.agentack.unreadable = True
    for message in ("make it blue", "Add a way to reply"):
        resp, _ = shop.env.build(message, chat_id=shop.chat)
        assert resp.status_code == 502 and error_code(resp) == "agentack_unavailable"
        assert "you weren't charged" in resp.json()["error"]["message"]
    assert shop.env.llm.calls == [] and len(shop.credits.reserves) == 1 and shop.site["version"] == 1
    assert len(shop.env.client.get(f"/v1/chats/{shop.chat}", headers=AUTH).json()["messages"]) == 3  # nothing half-saved
    # The day's one change is still there, and the chat is free.
    shop.env.agentack.unreadable = False
    assert shop.change("Add a way to reply", files())[0] == "published"


@pytest.mark.parametrize("answer", [httpx.ConnectError("down"), httpx.ReadTimeout("slow"), httpx.Response(200, json={"files": []}),
                                    httpx.Response(200, text="<html>"), httpx.Response(429, json={"error": {"code": "rate_limited"}})])
def test_no_usable_answer_stops_before_any_model(shop, monkeypatch, answer):
    handle = shop.env.agentack._handle

    def broken(request):
        if request.url.path.endswith("/content"):
            if isinstance(answer, Exception):
                raise answer
            return answer
        return handle(request)

    monkeypatch.setattr(shop.env.agentack, "_handle", broken)
    resp, _ = shop.env.build("make it blue", chat_id=shop.chat)
    assert resp.status_code == 502 and shop.env.llm.calls == [] and len(shop.credits.reserves) == 1


def test_a_site_that_was_deleted_says_so(shop):
    shop.env.agentack.sites.clear()
    resp, _ = shop.env.build("make it blue", chat_id=shop.chat)
    assert resp.status_code == 404 and "no longer on AgenTack" in resp.json()["error"]["message"] and shop.env.llm.calls == []


def test_add_a_way_to_reply_starts_from_the_live_site(shop):
    shop.by_hand("index.html", swap=("€25", "€30"))
    with_form = HOME.replace("<h2>Hours</h2>", '<h2>Hours</h2><p><a class="button" href="mailto:hi@north.example">Reply by email</a></p>')
    assert shop.change("Add a way to reply: hi@north.example", files(with_form))[0] == "published"
    assert "€30" in shop.live["index.html"] and "mailto:hi@north.example" in shop.live["index.html"]


def test_new_sites_and_renames_read_nothing(tmp_path):
    shop = Shop(tmp_path)
    asked = [(m, p) for m, p, _ in shop.env.agentack.requests]
    assert ("GET", "/v1/sites/site_1/content") not in asked and "base_version" not in shop.env.agentack.requests[-1][2]
    shop.env.agentack.unreadable = True
    _, events = shop.env.build("call it sweet-lisbon", chat_id=shop.chat)
    assert events[-1][0] == "renamed"


def test_the_setting_is_on_and_can_be_switched_off(tmp_path):
    assert Settings(_env_file=None).agent_read_live_site is True
    shop = Shop(tmp_path, agent_read_live_site=False)
    shop.env.agentack.unreadable = True
    shop.by_hand("index.html", swap=("€25", "€30"))
    assert shop.change("make it blue", files(css="body{color:#00c}"))[0] == "published"
    assert "€25" in shop.live["index.html"]  # as before: the chat's own copy
    assert all("content" not in p for _, p, _ in shop.env.agentack.requests)
    assert "base_version" not in shop.env.agentack.requests[-1][2]


def test_the_update_names_the_version_it_started_from(shop):
    shop.by_hand("index.html", swap=("€25", "€30"))
    shop.change("make it blue", files())
    [put] = [b for m, _, b in shop.env.agentack.requests if m == "PUT"]
    assert put["base_version"] == 2


# ---- when code can't put it back ----------------------------------------------------------------------------------------------

def test_words_with_no_place_left_go_back_to_the_ai_then_nothing_is_published(shop):
    note_ = '<section class="section" id="x"><div class="container"><p>Closed on 7 January.</p></div></section>'
    shop.by_hand("index.html", swap=('<section class="section" id="hours">', note_ + '<section class="section" id="hours">'))
    new = files(html(f'<div class="hero">{HERO}</div>', f"<div>{PRICES}</div>", f"<div>{TEAM}</div>", f"<div>{HOURS}</div>"))
    last = shop.change("make it blue", new, rounds=2)
    assert last[0] == "refused" and "Closed on 7 January" in last[1]["reason"] and shop.site["version"] == 2
    assert [s["outcome"] for s in settled(shop.credits, 2)] == ["charged", "failed"]


def test_a_refusal_names_the_text_and_is_free(shop, monkeypatch):
    shop.by_hand("index.html", swap=("€25", "€30"))
    monkeypatch.setattr(Guard, "restore", lambda self, found: found)
    last = shop.change("make it blue", files(), rounds=2)
    assert last[0] == "refused" and "“Haircut €30”" in last[1]["reason"] and "€30" in shop.live["index.html"]
    assert "put it back exactly" in shop.env.llm.calls[2].prompt  # the fix round was told
    assert [s["outcome"] for s in settled(shop.credits, 2)] == ["charged", "failed"]


@pytest.mark.parametrize("language", ["en", "hy", "ar", "fa", "ru", "xx"])
def test_the_reason_for_deleted_text_that_is_back(language):
    text = keep.reason([("back", "Ask for Karen " * 9)] * 3, [], language)
    assert "Ask for Karen" in text and len(text) <= 300


# ---- our clean-up steps ----------------------------------------------------------------------------------------------------------

OURS = [*files(), base_css("local"), SiteFile(path="robots.txt", content=autofix.ROBOTS_TEXT)]


def test_our_clean_up_does_not_undo_the_owners_changes(tmp_path):
    year = date.today().year  # ours follows the calendar; the owner's own year stays
    foot = f'<footer class="site-footer"><div class="container"><p>© {year} North Chair</p></div></footer>'
    shop = Shop(tmp_path, first=[f.model_copy(update={"content": f.content.replace("</body>", foot + "</body>")}) if f.path.endswith("html") else f for f in OURS])
    shop.by_hand("index.html", swap=(f"© {year} North Chair", "© 2019 North Chair"))
    shop.by_hand("index.html", swap=("A barber shop with hot towels on the shelf.", "Our address is not yet provided, please ask for it."))
    shop.by_hand("styles.css", shop.live["styles.css"] + ".for-later{color:#123456}")
    shop.by_hand("robots.txt", None)
    shop.by_hand("base.css", shop.live["base.css"] + "\n.mine{color:#abcdef}")
    now = shop.live
    # The AI leaves everything as it is but for the About page.
    new = [SiteFile(path=p, content=c) for p, c in now.items() if p != "base.css"]
    new = [f.model_copy(update={"content": f.content.replace("to cut hair well", "to cut hair very well")}) for f in new]
    assert shop.change("say very well on the about page", new)[0] == "published"
    assert shop.live["index.html"] == now["index.html"]
    assert "2019" in shop.live["index.html"] and "not yet provided" in shop.live["index.html"]
    assert ".for-later" in shop.live["styles.css"] and ".mine" in shop.live["base.css"]
    assert "robots.txt" not in shop.live and "very well" in shop.live["about.html"]


def test_a_logo_the_owner_added_as_svg_stays(tmp_path):
    shop = Shop(tmp_path, first=OURS)
    shop.by_hand("logo.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><circle cx="4" cy="4" r="4"/></svg>')
    shop.by_hand("index.html", swap=("<h1", '<img src="logo.svg" alt="North Chair logo" width="90" height="90"><h1'))
    home = shop.live["index.html"]
    assert shop.change("make it blue", files(home, css="body{color:#00c}"))[0] == "published"
    assert "logo.svg" in shop.live and 'src="logo.svg"' in shop.live["index.html"]


# ---- AgenTack's own changes ---------------------------------------------------------------------------------------------------------

DRAWING = ('<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9" onload="x()" style="FILL : Red;foo:1"><metadata>q</metadata>'
           '<style>.a{fill:red}</style><g id="a" data-x="1"><path d="M0,0 L 9 9" fill = "RED"/></g><script>x</script><title> hi  you </title></svg>')
# What AgenTack's cleaner (app/storage/svgclean.py) really makes of it.
CLEANED = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9" style="fill:Red"><style>.a{fill:red}</style><g id="a"><path d="M0,0 L 9 9" fill="RED"/></g>'
           "<title> hi  you </title></svg>")


def test_a_cleaned_svg_is_not_the_owners_change():
    assert only_cleaned(DRAWING, CLEANED)
    assert not only_cleaned(DRAWING, CLEANED.replace("9 9", "8 8"))
    assert not only_cleaned(DRAWING, CLEANED.replace(".a{fill:red}", ".a{fill:blue}"))
    assert not only_cleaned(DRAWING, CLEANED.replace("hi  you", "hello"))
    assert not only_cleaned(DRAWING, CLEANED.replace('<path d="M0,0 L 9 9" fill="RED"/>', ""))
    assert not only_cleaned(DRAWING, "<svg") and not only_cleaned("<!DOCTYPE svg><svg/>", "<svg/>")
    a, b = SiteFile(path="d.svg", content=DRAWING), SiteFile(path="d.svg", content=CLEANED)
    assert not compare([a], [b]) and compare([b], [a.model_copy(update={"content": CLEANED.replace("RED", "blue")})]).changed == {"d.svg"}


@pytest.mark.parametrize("letter,accent", [("P", "#a4581f"), ("Ա", "#ffeeaa"), ("&", "#123456")])
def test_our_icon_is_recognised_after_cleaning(letter, accent):
    drawn = share.favicon_svg(letter, accent)
    cleaned = drawn.replace(share.FAVICON_MARK, "").strip()
    page = SiteFile(path="index.html", content=HOME)
    for icon in (drawn, cleaned):
        found = share._add_icon([page, SiteFile(path=share.FAVICON, content=icon), SiteFile(path="styles.css", content=":root{--accent:#0055aa}")], "Z", set())
        assert next(f for f in found if f.path == share.FAVICON).content == share.favicon_svg("Z", "#0055aa")
    own = cleaned.replace('rx="14"', 'rx="2"')
    found = share._add_icon([page, SiteFile(path=share.FAVICON, content=own)], "Z", set())
    assert next(f for f in found if f.path == share.FAVICON).content == own


def test_agentacks_encoding_is_not_a_change():
    page = SiteFile(path="index.html", content=HOME)
    sent = SiteFile(path="index.html", content=base64.b64encode(HOME.encode()).decode(), encoding="base64")
    assert as_ours(sent) == page and as_ours(page) == page
    dot = SiteFile(path="a.gif", content="GIF", encoding="utf8")
    assert as_ours(dot).encoding == "base64" and base64.b64decode(as_ours(dot).content) == b"GIF"
    old = SiteFile(path="old.html", content=base64.b64encode("café".encode("latin-1")).decode(), encoding="base64")
    assert as_ours(old) == old


# ---- finding the changes ------------------------------------------------------------------------------------------------------------

def changed(was, now):
    return {(w.was, w.text) for w in compare(files(was), files(now)).words if w.kind == "text"}


def test_what_counts_as_a_change():
    assert changed(HOME, HOME.replace("€25", "€30")) == {("Haircut €25", "Haircut €30")}
    assert changed(HOME, HOME.replace("<p>Ask for Karen on weekday mornings.</p>", "")) == {("Ask for Karen on weekday mornings.", "")}
    assert changed(HOME, HOME.replace("<h2>Hours</h2>", "<h2>Hours</h2><p>Closed on 7 January.</p>")) == {("", "Closed on 7 January.")}
    assert changed(HOME, html(HERO, TEAM, PRICES, HOURS)) == set()  # moved
    assert changed(HOME, HOME.replace("Two people", "<strong>Two</strong>\n people").replace("<h2>Hours", "<!-- x --><h2>  Hours")) == set()  # drawn differently
    assert changed(HOME, HOME.replace("body>", "body>\n")) == set()
    link = compare(files(), files(HOME.replace("tel:+37410123456", "tel:+37499000000")))
    assert [(w.kind, w.key, w.text) for w in link.words] == [("link", "+374 10 123456", "tel:+37499000000")]
    title = compare(files(), files(html(HERO, PRICES, TEAM, HOURS, title="North Chair Yerevan")))
    assert [(w.kind, w.text) for w in title.words] == [("title", "North Chair Yerevan")]


def test_edits_are_kept_as_plain_json():
    edits = compare(files(), files(HOME.replace("€25", "€30"), about="", notes__txt="x"))
    assert Edits.from_dict(json.loads(json.dumps(edits.as_dict()))) == edits
    assert edits.added == {"notes.txt"} and edits.gone == {"about.html"} and not Edits.from_dict(None)
    assert "“Haircut €30”" in note(edits) and "notes.txt" in note(edits) and note(Edits()) == ""


def test_rows_menus_and_unclosed_tags_are_read_as_a_reader_does():
    assert [r.text for r in runs(PRICES)] == ["What we do", "Haircut €25", "Beard trim €15"]
    assert [r.text for r in runs('<nav><a href="a">Home</a> <a href="b">Menu</a></nav><p>See <a href="b">our menu</a>.</p>')] == ["Home", "Menu", "See our menu ."]
    assert [r.text for r in runs("<ul><li>One<li>Two</ul><p>Three")] == ["One", "Two", "Three"]
    assert said("a<script>b</script><!-- c --><style>d</style>&amp;<b>e</b>") == "a & e"


def test_the_quick_count_finds_what_the_pattern_finds():
    import random
    dice = random.Random(1)
    parts = ["a", "ab", "€", "25", "2", ".", ",", " ", "  ", "é", "-", "30", "\u00a0", "\n", "Հ", "'"]
    for _ in range(5000):
        words = "".join(dice.choices(parts, k=dice.randint(1, 25)))
        i = dice.randrange(len(words))
        text = " ".join(words[i:i + dice.randint(1, 6)].split())
        assert _times(text, words) == (len(_pattern(text).findall(words)) if text else 0), (text, words)


# ---- the guard ----------------------------------------------------------------------------------------------------------------------

def guard(live, request, was=HOME, **planned):
    asked = keep.Asked(request, MasterPlan.model_validate(plan(**planned)))
    found = files(live)
    return Guard(compare(files(was), found), found, asked, planned.get("owner_texts_asked", []))


HAND = HOME.replace("€25", "€30").replace("Monday to Friday 9:00 – 18:00.", "Every day 10:00 – 20:00.")


@pytest.mark.parametrize("request_,free", [
    ("make it blue", set()), ("Make the prices bold and bigger", set()), ("Change the colours to green", set()),
    ("Add a new service: shave 12 euro", set()), ("Change the beard trim to 18 euro", set()), ("Remove the team section", set()),
    ("The haircut is 35 euro now", {"Haircut €30"}), ("Change our opening hours to 9 to 19", {"Every day 10:00 – 20:00."}),
    ("Update the prices", {"Haircut €30"}), ("Rewrite all the texts in a warmer tone", {"Haircut €30", "Every day 10:00 – 20:00."}),
    ("Remove the hours section", {"Every day 10:00 – 20:00."}), ("Start over with a completely new site", {"Haircut €30", "Every day 10:00 – 20:00."})])
def test_only_what_is_asked_for_is_let_go(request_, free):
    g = guard(HAND, request_)
    assert {"Haircut €30", "Every day 10:00 – 20:00."} - {w.text for w in g.written} == free


@pytest.mark.parametrize("ai", [
    HOME,  # all of it lost
    HOME.replace("€25", "€30"), HAND.replace("€30", "€28"),
    HAND.replace('<li><span>Haircut</span> <span class="price">€30</span></li>', ""),  # a row left out
    HAND.replace("<p>Every day 10:00 – 20:00.</p>", ""),
    HAND.replace("€30", "€300"), HAND.replace("€30", "€30.50"), HAND.replace("Every day", "every day"),
    HAND.replace('<span>Haircut</span> <span class="price">€30</span>', "Haircut, from €25"),
])
def test_code_puts_the_words_back_where_they_stood(ai):
    g = guard(HAND, "make it blue")
    [page, *_] = done = g.restore(files(ai))
    words = said(page.content)
    assert "Haircut €30 Beard trim €15" in words and "Hours Every day 10:00 – 20:00." in words
    assert "€25" not in words and "9:00 – 18:00" not in words and words.count("Haircut") == said(HAND).count("Haircut")
    assert g.missing(done) == [] and g.issues(done) == [] and g.restore(done) == done


def test_words_written_in_other_tags_are_left_alone():
    table = HAND.replace('<ul class="menu"><li><span>Haircut</span> <span class="price">€30</span></li>', '<table><tr><td>Haircut</td><td>€30</td></tr></table><ul class="menu">')
    g = guard(HAND, "show the haircut in a table")
    assert g.restore(files(table))[0].content == table


def test_something_asked_for_may_stand_between_the_owners_words():
    more = HAND.replace("<span>Haircut</span>", "<span>Haircut</span> <small>with a wash</small>")
    g = guard(HAND, "Add 'with a wash' to the haircut")
    assert g.restore(files(more))[0].content == more and not g.missing(files(more))
    assert "€30" in g.restore(files(more.replace("€30", "€25")))[0].content


def test_words_moved_to_another_page_are_not_lost():
    moved = [SiteFile(path="index.html", content=html(HERO, TEAM, HAND[HAND.index('<section class="section" id="hours"'):HAND.index("</main>")])),
             SiteFile(path="prices.html", content=html(PRICES.replace("€25", "€30")))]
    g = guard(HAND, "Move the price list to its own page", asked_to_go=["What we do"])
    assert not [w for w in g.missing(moved)]


def test_a_translation_keeps_the_owners_numbers():
    hy = HAND.replace('lang="en"', 'lang="hy"').replace("Haircut", "Սանրվածք").replace("Every day", "Ամեն օր")
    g = guard(HAND, "Թարգմանիր կայքը հայերեն")
    assert g.restore(files(hy))[0].content == hy and not g.missing(files(hy))
    assert g.missing(files(hy.replace("€30", "€25")))


@pytest.mark.parametrize("live,ai,gone", [
    (HOME.replace('<li><span>Beard trim</span> <span class="price">€15</span></li>', ""), HOME, "Beard trim"),
    (HOME.replace("<p>Two people with steady hands cut hair here.</p>", ""),
     HOME.replace("<p>Two people with steady hands cut hair here.</p>", "<p>Welcome in. Two people with steady hands cut hair here.</p>"), "steady hands"),
    (HOME.replace("<p>Ask for Karen on weekday mornings.</p>", ""), HOME.replace("Ask for Karen", "Ask <b>for</b> Karen"), "Karen"),
])
def test_code_takes_deleted_text_out_again(live, ai, gone):
    g = guard(live, "make it blue")
    [page, *_] = done = g.restore(files(ai))
    assert gone not in page.content and "What we do" in page.content and not g.missing(done)
    assert "Welcome in." in page.content or "Welcome in." not in ai


def test_a_short_deleted_word_does_not_block_what_is_asked_for():
    live = HOME.replace('<a href="about.html">About</a>', "")
    assert ">About</a>" not in guard(live, "make it blue").restore(files())[0].content
    assert ">About</a>" in guard(live, "Add an About link to the menu").restore(files())[0].content


def test_a_page_the_owner_removed_stays_away():
    old, live = files(), files(HOME.replace('<a href="about.html">About</a>', ""), about="")
    for request, there in (("make it blue", False), ("Add an about page", True)):
        g = Guard(compare(old, live), live, keep.Asked(request, MasterPlan.model_validate(plan())))
        done = {f.path: f.content for f in g.restore(old)}
        assert ("about.html" in done) is there and ("about.html" in done["index.html"]) is there


def test_the_title_a_link_and_a_picture_text_are_the_owners_too():
    pic = HOME.replace("<h1>", '<img src="a.jpg" alt="Chair"><h1>')
    live = pic.replace('alt="Chair"', 'alt="Our &quot;red&quot; chair"').replace("tel:+37410123456", "tel:+37499000000").replace("<title>North Chair", "<title>Best &amp; North")
    g = guard(live, "make it blue", was=pic)
    done = g.restore(files(pic))
    assert not g.missing(done)
    for part in ("tel:+37499000000", "<title>Best &amp; North</title>", 'alt="Our &quot;red&quot; chair"'):
        assert part in done[0].content


def test_a_whole_site_uploaded_by_the_owner_is_theirs():
    new = html(*(f"<section><h2>Part {i}</h2><p>Sentence number {i} is written by the owner.</p></section>" for i in range(80)))
    g = guard(new, "make it blue")
    assert len(g.written) == 160 and "every other text on index.html" in g.told()
    ai = new.replace("Sentence number 7 is", "Sentence seven is").replace("<p>Sentence number 40 is written by the owner.</p>", "")
    assert said(g.restore(files(ai))[0].content) == said(new)


# ---- saved with the chat -----------------------------------------------------------------------------------------------------------------

def test_an_older_database_gets_the_column_and_keeps_its_chats(tmp_path):
    import sqlite3

    from agent.store import SCHEMA_VERSION, Store
    path = tmp_path / "db.sqlite3"
    store = Store(path)
    store.create_chat("kept", "owner", 5)
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE chats DROP COLUMN owner_edits")
        conn.execute("PRAGMA user_version = 5")
    store = Store(path)
    assert store.get_chat("kept")["owner_edits"] is None
    store.set_site("kept", now=6, url="u", site_id="s", version=1, files=files(), owner_edits={"words": []})
    store.set_site("kept", now=7, url="v")  # a rename leaves it alone
    assert Store(path).get_chat("kept")["owner_edits"] == {"words": []}
    with sqlite3.connect(path) as conn:  # rolled back and forward again: the old code sets 5, the column stays
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        conn.execute("PRAGMA user_version = 5")
    assert Store(path).get_chat("kept")["owner_edits"] == {"words": []}


def test_the_busy_chat_is_not_read(tmp_path):
    env = Env(tmp_path, llm_fix_mode="full")
    env.script_build()
    _, events = env.build()
    chat = events[0][1]["chat_id"]
    env.app.state.builds.reserve(chat, 0)
    resp, _ = env.build("make it blue", chat_id=chat)
    assert error_code(resp) == "build_running" and all("content" not in p for _, p, _ in env.agentack.requests)
    env.app.state.builds.release(chat)
    env.script_build()
    assert types(env.build("make it blue", chat_id=chat)[1])[-1] == "published"


def test_what_changed_while_the_setting_was_off_is_not_undone(shop):
    """The same after a rollback: the notes in the chat are older than the site."""
    shop.by_hand("index.html", swap=("€25", "€30"))
    shop.by_hand("index.html", swap=("<p>Ask for Karen on weekday mornings.</p>", ""))
    assert shop.change("make it blue", files())[0] == "published"
    shop.env.settings.agent_read_live_site = False
    reads = len(shop.env.agentack.requests)
    assert shop.change("The haircut is now 35 euro, and bring back the line about Karen", files(HOME.replace("€25", "€35")))[0] == "published"
    assert all("content" not in p for _, p, _ in shop.env.agentack.requests[reads:])  # it was really off
    shop.env.settings.agent_read_live_site = True
    assert "€35" in shop.live["index.html"] and "Karen" in shop.live["index.html"]
    assert shop.change("make it green", files(HOME.replace("€25", "€35")))[0] == "published"
    assert "€35" in shop.live["index.html"] and "€30" not in shop.live["index.html"] and "Karen" in shop.live["index.html"]


# ---- why a build failed, in a reopened chat ------------------------------------------------------------------------------------------------

def test_a_reopened_chat_has_the_reason_next_to_the_code(shop):
    def meanwhile():
        shop.by_hand("index.html", swap=("€25", "€30"))
        return dump(files())

    code, data = shop.change("make it blue", meanwhile)
    assert code == "failed" and data["reason"] == SITE_CHANGED
    messages = shop.env.client.get(f"/v1/chats/{shop.chat}", headers=AUTH).json()["messages"]
    assert (messages[-1]["text"], messages[-1]["reason"]) == ("Failed: site_changed", SITE_CHANGED)
    # A failure without a reason, and a message saved before this field existed: no "reason" at all.
    shop.env.app.state.store.add_message(shop.chat, "service", "Failed: trial_limit", 9)
    last = shop.env.client.get(f"/v1/chats/{shop.chat}", headers=AUTH).json()["messages"][-1]
    assert last["text"] == "Failed: trial_limit" and set(last) == {"role", "text", "at"}
