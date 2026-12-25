"""schema.org JSON-LD for a local business, written by autofix from facts the site's text states (agent/jsonld.py),
and how agent/checks.py treats it (as data). No browser."""

import json
import re

from agent import checks, jsonld, quality
from tests.fakes import TRIAL_LIMITS
from tests.site_helpers import TODAY, get, run, site

PIN = '<li><span class="icon" data-icon="map-pin"></span><span>12 Valiasr Street, Tehran</span></li>'
CLOCK = '<li><span class="icon" data-icon="clock"></span><span>Mon–Fri 09:00–18:00, Sat 10:00–14:00</span></li>'
PHONE = '<li><span class="icon" data-icon="phone"></span><a href="tel:+982112345678"><bdi dir="ltr">+98 21 1234 5678</bdi></a></li>'


def body(*items, h1="Sepid Dental"):
    return f"<main><h1>{h1}</h1></main><footer><ul class='contact-list'>{''.join(items)}</ul></footer>"


def block(files):
    m = re.search(r'<script type="application/ld\+json" id="agentack-ld">(.*?)</script>', get(files, "index.html").content, re.S)
    return json.loads(m.group(1)) if m else None


def build(*items, name="Sepid Dental", desc="Gentle dental care.", title="Sepid Dental | Dentist", **kw):
    return run(site(body(*items, h1=name), desc=desc, title=title, **kw), name=name)[0]


def test_facts_present_make_a_dentist_with_only_those_facts():
    data = block(build(PIN, CLOCK, PHONE))
    assert data["@context"] == "https://schema.org" and data["@type"] == "Dentist" and data["name"] == "Sepid Dental"
    assert data["description"] == "Gentle dental care." and data["telephone"] == "+982112345678"
    assert data["address"] == {"@type": "PostalAddress", "streetAddress": "12 Valiasr Street, Tehran"}
    assert data["openingHoursSpecification"] == [
        {"@type": "OpeningHoursSpecification", "dayOfWeek": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"], "opens": "09:00", "closes": "18:00"},
        {"@type": "OpeningHoursSpecification", "dayOfWeek": ["Saturday"], "opens": "10:00", "closes": "14:00"},
    ]
    assert set(data) == {"@context", "@type", "name", "description", "telephone", "address", "openingHoursSpecification"}
    for never in ("aggregateRating", "review", "priceRange", "image", "url"):
        assert never not in data


def test_missing_facts_are_left_out_and_without_a_place_or_hours_there_is_nothing():
    only_address = block(build(PIN, name="Padaria Sol", desc=None, title="Padaria Sol"))
    assert only_address["@type"] == "LocalBusiness" and set(only_address) == {"@context", "@type", "name", "address"}
    assert block(build(PHONE, name="Padaria Sol", title="Padaria Sol", desc="Fresh bread.")) is None  # a phone alone: not a local business we can say
    dentist_phone = block(build(PHONE))
    assert dentist_phone["@type"] == "Dentist" and set(dentist_phone) == {"@context", "@type", "name", "description", "telephone"}
    assert block(build()) is None


def test_the_name_must_be_in_the_text_and_only_the_home_page_carries_the_block():
    assert block(run(site(body(PIN, h1="Other name")), name="Padaria Sol")[0]) is None  # the plan's name is not on the site
    files = site(body(PIN))
    files.append(type(files[0])(path="contact.html", content=files[0].content, encoding="utf8"))
    out, _ = run(files, name="Sepid Dental")
    assert "agentack-ld" in get(out, "index.html").content and "agentack-ld" not in get(out, "contact.html").content


def test_facts_from_other_pages_count_but_the_block_is_on_the_home_page():
    files = site("<main><h1>Sepid Dental</h1></main>")
    files.append(type(files[0])(path="contact.html", content=files[0].content.replace("<main><h1>Sepid Dental</h1></main>", body(PIN, CLOCK)), encoding="utf8"))
    out, _ = run(files, name="Sepid Dental")
    assert block(out)["address"]["streetAddress"] == "12 Valiasr Street, Tehran" and "openingHoursSpecification" in block(out)


def test_persian_text_keeps_its_letters_and_persian_days_and_digits_are_read():
    pin = '<li><span class="icon" data-icon="map-pin"></span><span>تهران، خیابان ولیعصر، پلاک ۱۲</span></li>'
    clock = '<li><span class="icon" data-icon="clock"></span><span>شنبه تا چهارشنبه ۹:۰۰ تا ۱۸:۰۰؛ پنج‌شنبه ۱۰:۰۰ تا ۱۴:۰۰</span></li>'
    files = run(site(body(pin, clock, PHONE, h1="دندان‌پزشکی سپید"), lang="fa", desc="مراقبت آرام", title="دندان‌پزشکی سپید"), name="دندان‌پزشکی سپید", language="fa")[0]
    data = block(files)
    assert data["@type"] == "Dentist" and data["name"] == "دندان‌پزشکی سپید" and data["address"]["streetAddress"].startswith("تهران")
    days = [s["dayOfWeek"] for s in data["openingHoursSpecification"]]
    assert days == [["Monday", "Tuesday", "Wednesday", "Saturday", "Sunday"], ["Thursday"]]  # Saturday to Wednesday
    assert data["openingHoursSpecification"][0]["opens"] == "09:00" and data["openingHoursSpecification"][0]["closes"] == "18:00"
    assert "دندان‌پزشکی سپید" in get(files, "index.html").content.split("agentack-ld")[1]  # not \u-escaped
    assert checks.check_site(files, checks.ACCOUNT_LIMITS) == []


def test_quotes_and_a_closing_script_tag_in_the_text_cannot_end_the_block_or_break_the_page():
    nasty = 'Dr. "Z" & Sons </script><script>alert(1)</script> <!-- x -->'
    escaped = nasty.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    files = run(site(body(PIN, h1=escaped), desc=escaped, title="T"), name=nasty)[0]
    html = get(files, "index.html").content
    assert block(files)["name"] == nasty and block(files)["description"] == nasty
    ld = html.split('id="agentack-ld">')[1].split("</script>")[0]
    assert "<" not in ld and ">" not in ld and "&" not in ld
    assert html.count("</script>") == 1 and "<script>alert" not in html
    assert checks.check_site(files, checks.ACCOUNT_LIMITS) == []


def test_serialise_refuses_what_does_not_round_trip():
    assert jsonld.serialise({"a": "x</script>y"}) == '{"a":"x\\u003c/script\\u003ey"}'
    import pytest

    with pytest.raises(Exception):
        jsonld.serialise({"a": {1, 2}})


def test_a_failure_means_no_json_ld_and_the_page_is_unchanged(monkeypatch):
    first = run(site(body(PIN, CLOCK)), name="Sepid Dental")[0]
    monkeypatch.setattr(jsonld, "serialise", lambda data: (_ for _ in ()).throw(ValueError("boom")))
    monkeypatch.setattr(jsonld, "facts", jsonld.facts)
    out = run(site(body(PIN, CLOCK)), name="Sepid Dental")[0]
    assert block(out) is None and "agentack-ld" not in get(out, "index.html").content
    assert get(out, "index.html").content.replace("\n", "") != "" and checks.check_site(out, checks.ACCOUNT_LIMITS) == []
    assert block(first) is not None


def test_idempotent_and_a_follow_up_rewrites_the_block_from_the_new_text():
    first = build(PIN, CLOCK, PHONE)
    second, notes = run(first, name="Sepid Dental")
    assert [f.model_dump() for f in second] == [f.model_dump() for f in first] and "wrote the JSON-LD" not in notes
    changed = [f.model_copy(update={"content": f.content.replace("+982112345678", "+982188887777")}) if f.path == "index.html" else f for f in first]
    third, _ = run(changed, name="Sepid Dental")
    assert block(third)["telephone"] == "+982188887777" and get(third, "index.html").content.count("agentack-ld") == 1


def test_a_page_with_its_own_json_ld_is_left_alone():
    own = '<script type="application/ld+json">{"@context":"https://schema.org","@type":"Dentist","name":"Mine"}</script>'
    out = run(site(body(PIN), head=own), name="Sepid Dental")[0]
    assert "agentack-ld" not in get(out, "index.html").content and get(out, "index.html").content.count("ld+json") == 1


def test_guest_sites_and_sites_without_base_css_get_none():
    out, _ = run(site(body(PIN)), name="Sepid Dental", allow_svg=False, allow_scripts=False)
    assert block(out) is None and checks.check_site(out, TRIAL_LIMITS) == []
    assert "<script" not in get(out, "index.html").content
    out, _ = run([f for f in site(body(PIN)) if f.path != "base.css"], name="Sepid Dental")
    assert block(out) is None


# ---- opening hours: only what the text states ------------------------------------------------------------

def hours(text, icon="clock"):
    item = f'<li><span class="icon" data-icon="{icon}"></span><span>{text}</span></li>'
    data = block(build(PIN, item))
    return data.get("openingHoursSpecification", [])


def test_hours_forms_that_are_read():
    assert hours("Daily 8:00-20:00")[0]["dayOfWeek"] == list(__import__("calendar").day_name)
    assert hours("Saturday 10am - 2pm")[0] | {"@type": 0} == {"@type": 0, "dayOfWeek": ["Saturday"], "opens": "10:00", "closes": "14:00"}
    lunch = hours("Mon-Fri 9:00-13:00, 15:00-19:00")
    assert [(s["opens"], s["closes"]) for s in lunch] == [("09:00", "13:00"), ("15:00", "19:00")] and lunch[0]["dayOfWeek"] == lunch[1]["dayOfWeek"]
    assert hours("Mon, Wed & Fri 09:00–17:00")[0]["dayOfWeek"] == ["Monday", "Wednesday", "Friday"]


def test_hours_that_are_vague_or_clash_are_left_out_never_guessed():
    assert hours("Open 09:00-18:00") == []                      # no days
    assert hours("Mon-Fri 9-18") == []                          # no minutes or am/pm: could be anything
    assert hours("Closed on Sunday") == []
    assert hours("Mon-Fri 09:00-18:00; Wed 10:00-12:00") == []  # the same day, two ranges that overlap
    assert hours("Mon-Fri 18:00-18:00") == []
    assert hours("Mon-Fri 25:00-26:00") == []


def test_a_line_with_days_and_times_but_nothing_saying_it_is_the_shops_hours_is_not_used():
    li = "<li>Mon 18:00-19:00 sourdough class</li>"
    assert "openingHoursSpecification" not in block(build(PIN, li))
    with_word = "<li>Opening hours: Mon-Fri 08:00-12:00</li>"
    assert block(build(PIN, with_word))["openingHoursSpecification"][0]["opens"] == "08:00"


# ---- agent/checks.py: ld+json is data -----------------------------------------------------------------------

def page_with(script, **kw):
    return site(body(PIN), head=script, **kw)


def test_ld_json_is_checked_as_json_not_as_a_script():
    # Text a script check would flag (fetch( , a line starting with "import ") is just text in JSON.
    data = '{"@context":"https://schema.org","@type":"LocalBusiness","name":"fetch(x) import localStorage XMLHttpRequest"}'
    ok = page_with(f'<script type="application/ld+json">{data}</script>')
    assert checks.check_site(run(ok, name="Sepid Dental")[0], checks.ACCOUNT_LIMITS) == []
    bad = page_with('<script type="application/ld+json">{"name": </script>')
    assert any("not valid JSON" in i.detail for i in checks.check_site(run(bad, name="Sepid Dental")[0], checks.ACCOUNT_LIMITS))
    # a real script is still judged as code
    code = page_with("<script>fetch('/x')</script>")
    assert any("fetch()" in i.detail for i in checks.check_site(run(code, name="Sepid Dental")[0], checks.ACCOUNT_LIMITS))
    # nothing here loads from the network, and the quality check never reads the block as page text
    assert not any("network" in i.detail for i in checks.check_site(run(ok, name="Sepid Dental")[0], checks.ACCOUNT_LIMITS))
    assert quality.check_quality(run(ok, name="Sepid Dental")[0], today=TODAY) == []


def test_guest_rules_still_forbid_every_script_including_ld_json():
    ok = page_with('<script type="application/ld+json">{"@type":"LocalBusiness"}</script>')
    assert any("<script>" in i.detail for i in checks.check_site(run(ok, name="Sepid Dental", allow_scripts=False)[0], TRIAL_LIMITS))
