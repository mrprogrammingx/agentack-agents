"""Lead finder pieces without the service: understanding, Nominatim, Overpass, rows and the CSV. No network."""

import csv
import io
import socket
import threading

import httpx
import pytest

from agent.leads import categories as cats
from agent.leads import csvout, overpass
from agent.leads.geocode import GeocodeError, Place
from agent.leads.overpass import OverpassError, build_query, rows_from_osm, website_status
from agent.leads.understand import LeadError, LeadQuery, searched_line, understand
from agent.llm import json_schema_for
from tests.fakes import FakeLLM
from tests.leads_fakes import (
    AUSTIN, BARBERS, OVERPASS_MAIN, OVERPASS_MIRROR, UA, FakeNominatim, FakeOverpass, element, lead_query,
)


@pytest.fixture(autouse=True)
def no_dns(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("tried a real DNS lookup"))


def place(**overrides) -> Place:
    values = dict(name="Austin, Travis County, Texas, United States", osm_type="relation", osm_id=113314,
                  lat=30.27, lon=-97.74, south=30.09, north=30.51, west=-97.93, east=-97.56)
    values.update(overrides)
    return Place(**values)


# ---- categories ---------------------------------------------------------------------------------

def test_category_ids_are_unique_and_simple():
    ids = [c.id for c in cats.CATEGORIES]
    assert len(ids) == len(set(ids)) and all(i.replace("_", "").isalnum() and i.islower() for i in ids)
    assert "barber: hairdresser/barber" in cats.menu()


def test_a_selector_with_two_tags_needs_both():
    nails = cats.BY_ID["nails"]
    assert nails.matches({"shop": "beauty", "beauty": "nails"})
    assert not nails.matches({"shop": "beauty"})


# ---- understanding ------------------------------------------------------------------------------

def run_understand(answer: dict, request="barbershops in Austin without a website"):
    llm = FakeLLM([(LeadQuery, answer)])
    return understand(llm, "m-leads", request), llm


def test_request_becomes_parameters_and_the_request_is_marked_as_data():
    u, llm = run_understand(lead_query(ignored=["open late"]), "barbershops in Austin without a website, open late")
    assert u.place == "Austin" and [c.id for c in u.categories] == ["barber"]
    assert u.website_filter == "no_site" and u.ignored == ["open late"]
    assert llm.calls[0].schema == "LeadQuery" and "<request>" in llm.calls[0].prompt


def test_categories_not_on_the_list_are_ignored_not_searched():
    u, _ = run_understand(lead_query(categories=["barber", "nurses", "barber"]))
    assert [c.id for c in u.categories] == ["barber"]
    assert u.ignored == ["category 'nurses' (not on the list)"]


def test_no_category_on_the_list_stops_the_job():
    with pytest.raises(LeadError) as exc:
        run_understand(lead_query(categories=["nurses"]))
    assert exc.value.code == "not_understood"


@pytest.mark.parametrize("place", ["", "Austin, TX", "Dallas", "!!!"])
def test_a_place_not_written_in_the_request_stops_the_job(place):
    with pytest.raises(LeadError) as exc:
        run_understand(lead_query(place=place))
    assert exc.value.code == "no_place"


def test_place_words_match_without_case_or_punctuation():
    u, _ = run_understand(lead_query(place="congress ave austin"), "Barbers on Congress Ave., Austin")
    assert u.place == "congress ave austin"


def test_the_schema_fits_structured_output():
    from agent.llm import fits_bedrock_limits

    assert fits_bedrock_limits(json_schema_for(LeadQuery))


def test_searched_line():
    u, _ = run_understand(lead_query())
    assert searched_line(u, place()) == (
        "Searched: hairdresser/barber in Austin, Travis County, Texas, United States · no website · OpenStreetMap"
    )


# ---- Nominatim ----------------------------------------------------------------------------------

def test_geocoder_sends_the_user_agent_and_reads_the_first_place():
    fake = FakeNominatim({"austin": [AUSTIN, AUSTIN]})
    found = fake.geocoder().find("Austin")
    assert found.osm_type == "relation" and found.area_id() == 3_600_113_314 and found.others == 1
    sent = fake.requests[0]
    assert sent.headers["user-agent"] == UA and sent.url.params["format"] == "jsonv2"
    assert sent.url.path == "/search"


def test_geocoder_waits_a_second_between_requests_across_threads():
    now, sleeps = [100.0], []

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    geocoder = FakeNominatim().geocoder(clock=lambda: now[0], sleep=sleep)
    threads = [threading.Thread(target=geocoder.find, args=(p,)) for p in ("Austin", "78704", "Texas")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sleeps == [1.0, 1.0]


def test_geocoder_caches_answers_in_memory():
    fake = FakeNominatim()
    geocoder = fake.geocoder()
    assert geocoder.find("Austin") == geocoder.find("  austin ")
    assert len(fake.requests) == 1


def test_unknown_place_is_none_and_errors_are_geocode_unavailable():
    assert FakeNominatim({}).geocoder().find("Atlantis") is None
    with pytest.raises(GeocodeError) as exc:
        FakeNominatim(status=503).geocoder().find("Austin")
    assert exc.value.code == "geocode_unavailable"


def test_small_places_get_at_least_the_radius():
    tiny = place(osm_type="node", south=30.239, north=30.241, west=-97.761, east=-97.759, lat=30.24, lon=-97.76)
    south, west, north, east = tiny.bbox(5)
    assert north - south == pytest.approx(10 / 111.32, rel=0.01)
    assert place().size_km() == pytest.approx(46, rel=0.1)


# ---- Overpass -----------------------------------------------------------------------------------

def test_query_for_an_area_without_websites():
    q = build_query([cats.BY_ID["barber"], cats.BY_ID["nails"]], place(), radius_km=5, website_filter="no_site", limit=100)
    assert "area(id:3600113314)->.a;" in q
    assert 'nwr["shop"="hairdresser"]["name"][!"website"][!"contact:website"][!"url"](area.a);' in q
    assert 'nwr["shop"="beauty"]["beauty"="nails"]["name"]' in q
    assert q.endswith("out center tags 100;") and "[timeout:60]" in q


def test_query_for_a_box_with_any_website():
    q = build_query([cats.BY_ID["bakery"]], place(osm_type="node"), radius_km=5, website_filter="any", limit=10)
    assert "area(" not in q and "[!" not in q
    assert 'nwr["shop"="bakery"]["name"](30.090000,-97.930000,30.510000,-97.560000);' in q


def test_main_server_busy_then_mirror(caplog):
    sleeps = []
    fake = FakeOverpass(script={OVERPASS_MAIN: [(429, b"busy"), (504, b"gateway"), (429, b"busy")]})
    found = fake.overpass(sleep=sleeps.append).run("q", deadline=float("inf"))
    assert found == BARBERS
    assert [u for u, _ in fake.requests] == [OVERPASS_MAIN] * 3 + [OVERPASS_MIRROR]
    assert sleeps == [2.0, 4.0]  # exponential backoff between attempts on the same server


def test_retry_after_is_respected_up_to_the_cap():
    sleeps = []
    fake = FakeOverpass(script={OVERPASS_MAIN: [(429, b"busy")]})
    fake.overpass(sleep=sleeps.append).run("q", deadline=float("inf"))
    assert sleeps == [2.0]
    fake = FakeOverpass(script={OVERPASS_MAIN: [(503, b"")]})
    fake.script[OVERPASS_MAIN] = [(503, b"")]

    def handler_with_header(request):
        fake.requests.append((str(request.url), ""))
        if len(fake.requests) == 1:
            return httpx.Response(429, headers={"Retry-After": "120"})
        return httpx.Response(200, json={"elements": []})

    sleeps.clear()
    from agent.leads.overpass import Overpass

    Overpass([OVERPASS_MAIN], UA, transport=httpx.MockTransport(handler_with_header), sleep=sleeps.append,
             jitter=lambda a, b: 0.0).run("q", deadline=float("inf"))
    assert sleeps == [30.0]


def test_runtime_error_remark_and_bad_json_are_retried():
    fake = FakeOverpass(script={OVERPASS_MAIN: [(200, {"remark": "runtime error: Query timed out", "elements": []}),
                                                (200, b"not json")]})
    assert fake.overpass().run("q", deadline=float("inf")) == BARBERS
    assert len(fake.requests) == 3


def test_every_server_failing_is_osm_unavailable():
    fake = FakeOverpass(script={OVERPASS_MAIN: [(504, b"")] * 3, OVERPASS_MIRROR: [(504, b"")] * 3})
    with pytest.raises(OverpassError) as exc:
        fake.overpass().run("q", deadline=float("inf"))
    assert exc.value.code == "osm_unavailable" and len(fake.requests) == 6


def test_network_errors_move_on_and_hard_errors_skip_the_server():
    fake = FakeOverpass(script={OVERPASS_MAIN: [(400, b"bad query")]})
    assert fake.overpass().run("q", deadline=float("inf")) == BARBERS
    assert [u for u, _ in fake.requests] == [OVERPASS_MAIN, OVERPASS_MIRROR]
    fake = FakeOverpass(script={OVERPASS_MAIN: [(0, httpx.ConnectTimeout("slow"))] * 3})
    assert fake.overpass().run("q", deadline=float("inf")) == BARBERS


def test_the_deadline_stops_retries():
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    fake = FakeOverpass(script={OVERPASS_MAIN: [(429, b"")] * 3, OVERPASS_MIRROR: [(429, b"")] * 3})
    with pytest.raises(OverpassError):
        fake.overpass(sleep=sleep, clock=lambda: now[0]).run("q", deadline=5.0)
    assert len(fake.requests) <= 2


def test_answers_over_the_size_cap_are_dropped():
    fake = FakeOverpass(elements=[element(i, name=f"Shop {i}", shop="hairdresser") for i in range(200)])
    with pytest.raises(OverpassError):
        fake.overpass(max_bytes=1000).run("q", deadline=float("inf"))


# ---- rows ---------------------------------------------------------------------------------------

def test_rows_from_osm_without_websites():
    rows = rows_from_osm(BARBERS, [cats.BY_ID["barber"]], "no_site", 100)
    assert [r["name"] for r in rows] == ["=HYPERLINK(\"x\")", "Fade Lab", "Sharp Cuts"]
    sharp = rows[2]
    assert sharp == {
        "name": "Sharp Cuts", "category": "hairdresser/barber", "source": "OpenStreetMap",
        "link": "https://www.openstreetmap.org/node/1", "address_or_area": "12 Congress Ave, Austin 78701",
        "phone": "+1 512 555 0101", "email": "", "website_status": "none_in_osm", "website": "", "website_check": "",
        "opening_hours": "Tu-Sa 09:00-18:00", "attribution": overpass.ATTRIBUTION,
        "phone_e164": "+15125550101", "mobile": "", "whatsapp": "", "facebook": "", "instagram": "",
        "contact_score": 1, "contact_source": "osm",
    }
    assert rows[1]["website_status"] == "link_in_bio_only" and rows[1]["website"] == "https://instagram.com/fadelab"
    assert rows[0]["link"] == "https://www.openstreetmap.org/way/2"


@pytest.mark.parametrize(
    "website_filter, names",
    [
        ("any", ["=HYPERLINK(\"x\")", "Fade Lab", "Sharp Cuts", "Has Site Barbers"]),
        ("has_site", ["Has Site Barbers"]),
        ("link_in_bio_only", ["Fade Lab"]),
    ],
)
def test_website_filters(website_filter, names):
    assert [r["name"] for r in rows_from_osm(BARBERS, [cats.BY_ID["barber"]], website_filter, 100)] == names


def test_row_limit_and_status_from_tags():
    assert len(rows_from_osm(BARBERS, [cats.BY_ID["barber"]], "any", 2)) == 2
    assert website_status({"url": "x"}) == "has_site" and website_status({"facebook": "x"}) == "link_in_bio_only"
    assert website_status({"website": "  "}) == "none_in_osm"


# ---- CSV ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("start", ["=", "+", "-", "@", "\t", "\r"])
def test_formula_starts_get_a_quote(start):
    assert csvout.cell(f"{start}cmd") == f"'{start}cmd"


def test_csv_has_a_bom_crlf_fixed_columns_and_json_for_nested_values():
    data = csvout.to_csv([{"name": "Café Ñ", "phone": "+1 512", "website": ["=a", "b"], "attribution": "x"}])
    assert data.startswith(b"\xef\xbb\xbf") and b"\r\n" in data
    text = data.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text, newline="")))
    assert rows[0] == list(csvout.COLUMNS)
    row = dict(zip(rows[0], rows[1]))
    assert row["name"] == "Café Ñ" and row["phone"] == "'+1 512" and row["website"] == '["=a","b"]'
    assert csvout.cell({"a": 1}) == '{"a":1}' and csvout.cell(None) == "" and csvout.cell(3) == "3"
    assert csvout.cell('["x"]') == '["x"]'


# ---- contacts and categories --------------------------------------------------------------------

@pytest.mark.parametrize(
    "raw, country, expected",
    [
        ("(201) 555-0123", "US", "+12015550123"),
        ("+44 161 496 0000", "", "+441614960000"),
        ("0161 496 0000", "GB", "+441614960000"),
        ("0161 496 0000", "", ""),  # no country to read a national number with
        ("call us; +1 201-555-0123", "US", "+12015550123"),
        ("12", "US", ""),
    ],
)
def test_e164(raw, country, expected):
    assert overpass.e164(raw, country) == expected


def test_every_contact_tag_is_surfaced_scored_and_sorted_first():
    elements = [
        element(1, name="Aaa None", shop="hairdresser"),
        element(2, name="Zed All", shop="hairdresser", phone="(201) 555-0123", contact__mobile="+1 201 555 0124",
                contact__email="a@example.com", contact__whatsapp="+1 201 555 0124",
                contact__facebook="zed", instagram="zed.cuts"),
        element(3, name="Mid Mobile", shop="hairdresser", mobile="(201) 555-0125"),
        element(4, name="Web Social", shop="hairdresser", website="https://www.facebook.com/websocial"),
        element(5, name="Look Alike", shop="hairdresser", website="https://notfacebook.com/x"),
    ]
    rows = rows_from_osm(elements, [cats.BY_ID["barber"]], "any", 100, "US")
    assert [(r["name"], r["contact_score"]) for r in rows] == [
        ("Zed All", 5), ("Mid Mobile", 1), ("Web Social", 1), ("Aaa None", 0), ("Look Alike", 0),
    ]
    zed, mid, web = rows[:3]
    assert zed["phone_e164"] == "+12015550123" and zed["mobile"] == "+1 201 555 0124"
    assert zed["whatsapp"] and zed["facebook"] == "zed" and zed["instagram"] == "zed.cuts"
    assert mid["phone"] == "(201) 555-0125" and mid["phone_e164"] == "+12015550125"
    assert web["facebook"] == "https://www.facebook.com/websocial" and web["website_status"] == "has_site"
    assert rows[3]["contact_source"] == ""
    # The row limit keeps the most reachable ones.
    assert [r["name"] for r in rows_from_osm(elements, [cats.BY_ID["barber"]], "any", 1, "US")] == ["Zed All"]


def test_new_columns_come_after_the_v1_ones():
    assert csvout.COLUMNS[:12][-1] == "attribution"
    assert csvout.COLUMNS[12:] == (
        "phone_e164", "mobile", "whatsapp", "facebook", "instagram", "contact_score", "contact_source",
    )
    assert csvout.cell(0) == "0"


def test_the_model_sees_the_other_words_for_a_category():
    menu = cats.menu()
    assert "accountant: accountant (also: " in menu and "bookkeeper" in menu
    for cid in ("roofer", "cleaning", "gardener", "mover", "childcare", "caterer", "chiropractor"):
        assert cid in cats.BY_ID


def test_the_country_comes_from_the_geocoder():
    assert FakeNominatim().geocoder().find("Austin").country == "US"
    assert FakeNominatim().geocoder().find("78704").country == ""
