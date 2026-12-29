"""docs/API.md is the contract for AgenTack's /build page: it must match the code exactly.

1. Every event and object documented under "Events" has exactly the fields, types, limits and
   "required" marks of agent/events.py, and nothing is missing on either side.
2. Real streams (questions, answers, a fix round, a rename, a refusal, a failure) send every
   documented event, and every event they send conforms.
3. Every error code the service can answer with is in the "Errors" table.
"""

import json
import logging
import re
from pathlib import Path

from agent import events
from agent.schemas import MasterPlan, Review, SiteFiles
from tests.fakes import page, plan, review, site
from tests.test_questions import answer, ask
from tests.test_service import AUTH, Env, parse_sse

ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / "docs" / "API.md").read_text(encoding="utf-8")


def section(text: str, heading: str) -> str:
    """The text under a "## heading" up to the next "## "."""
    start = text.index(f"\n## {heading}\n")
    end = text.find("\n## ", start + 1)
    return text[start : end if end > 0 else None]


def doc_tables(text: str, level: str) -> dict[str, list[tuple]]:
    """{name: [(field, type, max_length, max_items, required)]} for each `{level} \\`name\\`` heading."""
    out: dict[str, list[tuple]] = {}
    parts = re.split(rf"^{level} `([a-zA-Z_]+)`\s*$", text, flags=re.M)
    for name, body in zip(parts[1::2], parts[2::2]):
        rows = []
        for line in body.splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) < 6 or not cells[0].startswith("`"):
                continue
            field, ftype, max_len, max_items, required = cells[:5]
            rows.append(
                (
                    field.strip("`"),
                    ftype,
                    int(max_len) if max_len else None,
                    int(max_items) if max_items else None,
                    {"yes": True, "no": False}[required],
                )
            )
        out[name] = rows
    return out


EVENTS_DOC = section(DOC, "Events")
OBJECTS_DOC = EVENTS_DOC[EVENTS_DOC.index("### Objects") :]


def test_every_event_is_documented_exactly():
    documented = doc_tables(EVENTS_DOC[: EVENTS_DOC.index("### Objects")], "###")
    assert set(documented) == set(events.EVENTS)
    for name, fields in events.EVENTS.items():
        assert documented[name] == [tuple(f) for f in fields], name


def test_every_object_is_documented_exactly():
    documented = doc_tables(OBJECTS_DOC, "####")
    assert set(documented) == set(events.OBJECTS)
    for name, fields in events.OBJECTS.items():
        assert documented[name] == [tuple(f) for f in fields], name


def test_terminal_events_are_documented():
    line = next(line for line in EVENTS_DOC.splitlines() if line.startswith("The stream ends after"))
    assert re.findall(r"`(\w+)`", line) == list(events.TERMINAL)


def collect(resp) -> list[tuple[str, dict]]:
    assert resp.status_code == 200, resp.text
    return [e for e in parse_sse(resp.text) if e[0] != "ping"]


def test_real_streams_send_every_documented_event_and_conform(tmp_path, caplog):
    caplog.set_level(logging.ERROR)
    env = Env(tmp_path, llm_fix_mode="full")  # the scripted Builder answers with whole sites
    seen: list[tuple[str, dict]] = []

    # Questions, then answers, with a code-check fix round and a Reviewer fix round.
    ask(env, [
        {"id": "name", "text": "What is it called?", "options": [
            {"value": "a", "label": "Padaria Sol", "description": ""},
            {"value": "b", "label": "Forno Azul", "description": "A blue oven"}],
         "recommended": "a", "allow_custom": True},
    ])
    first = env.client.post("/v1/build", json={"message": "a website for my bakery"}, headers=AUTH)
    seen += collect(first)
    chat_id = seen[0][1]["chat_id"]
    broken = site("v1")
    broken["files"][0]["content"] = page("Padaria Sol", "<p>Lorem ipsum</p>")
    env.llm.add(
        (MasterPlan, plan()),
        (SiteFiles, broken),
        (SiteFiles, {**site("v2"), "made_up": [{"what": "Hours", "value": "8-18"}], "summary": "Two pages."}),
        (Review, review(False, [{"category": "request", "detail": "Add the hours"}])),
        (SiteFiles, {**site("v3"), "made_up": [{"what": "Hours", "value": "8-18"}], "summary": "Two pages."}),
        (Review, review()),
    )
    resp, events_ = answer(env, chat_id, {"name": "b"}, script=False)
    seen += [e for e in events_ if e[0] != "ping"]  # a busy computer gets a keep-alive line in between

    # A rename, a refusal, a failure.
    seen += collect(env.client.post("/v1/build", json={"message": "call it forno-azul", "chat_id": chat_id}, headers=AUTH))
    env.llm.add((MasterPlan, plan(refusal="No fake bank pages.")))
    seen += collect(env.client.post("/v1/build", json={"message": "a bank login page"}, headers=AUTH))
    from agent.llm import QuotaExhausted

    env.llm.add((MasterPlan, plan()), (SiteFiles, QuotaExhausted()))
    seen += collect(env.client.post("/v1/build", json={"message": "Padaria Sol florist, detailed request"}, headers=AUTH))

    assert {name for name, _ in seen} == set(events.EVENTS)
    for name, data in seen:
        assert events.validate(name, data) == [], (name, data)
        json.dumps(data)  # plain JSON
    assert "event.contract" not in caplog.text


def test_error_codes_are_documented():
    """Every error code in the service and the limits appears in the Errors table."""
    source = "".join((ROOT / "agent" / f).read_text() for f in ("service.py", "limits.py", "images.py"))
    codes = set(re.findall(r'(?:ApiError|LimitExceeded)\(\s*\d{3},\s*"(\w+)"', source))
    codes |= set(re.findall(r'ImageError\("(\w+)"', source))
    codes |= {"payload_too_large", "validation_error"}
    codes |= {"no_credits", "too_many_failures", "daily_cap"}  # AgenTack's credits answers, passed on as they are
    table = section(DOC, "Errors")
    documented = set(re.findall(r"^\| \d{3} \| `(\w+)` \|", table, flags=re.M))
    assert codes <= documented, codes - documented
    assert documented <= codes, documented - codes


def test_lead_failure_codes_are_documented():
    """Every code a lead search can fail with is in "Lead searches", "Failure codes", and nothing else is."""
    source = "".join(p.read_text() for p in sorted((ROOT / "agent" / "leads").glob("*.py")))
    codes = set(re.findall(r'(?:LeadError|GeocodeError|OverpassError)\(\s*"(\w+)"', source))
    codes |= {"shutdown", "internal_error"}  # recorded by the service and the job runner without a LeadError
    text = section(DOC, "Lead searches")
    listed = text[text.index("### Failure codes") : text.index("### The CSV")]
    documented = set(re.findall(r"`(\w+)`", listed)) - {"error", "code", "AGENT_LEADS_MAX_SECONDS"}
    model = {"quota_exhausted", "llm_timeout", "llm_unreachable", "llm_invalid_output"}
    assert codes | model <= documented, (codes | model) - documented
    assert documented - model <= codes, documented - model - codes


def test_documented_routes_are_the_apps_routes(tmp_path):
    env = Env(tmp_path)  # the lead routes are registered (and answer 404) even while the feature is off
    app_routes = {
        f"{method} {route.path}"
        for route in env.app.routes
        if getattr(route, "methods", None) and not route.path.startswith(("/docs", "/redoc", "/openapi"))
        for method in route.methods - {"HEAD"}
    }
    documented = set(re.findall(r"^\| `((?:GET|POST|DELETE) [^`]+)` \|", section(DOC, "Routes"), flags=re.M))
    assert app_routes == {r.replace("{path}", "{path:path}") if r.startswith("GET /preview") else r for r in documented}
