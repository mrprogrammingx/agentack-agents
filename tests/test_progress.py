"""Real progress events (Milestone 5, feature 2): plan, file, checks, review; streaming. No network."""

import json

import httpx
import pytest

from agent.llm import LLMClient
from agent.pipeline import Models, run_pipeline
from agent.schemas import MasterPlan, Review, SiteFiles
from agent.stream_paths import FilePaths
from tests.fakes import FakeAgenTack, FakeLLM, page, plan, review, site

MODELS = Models("m-plan", "m-build", "m-review")


def run(llm, **kwargs):
    return list(run_pipeline("a bakery", llm=llm, agentack=FakeAgenTack().client(), models=MODELS, **kwargs))


# ---- partial JSON --------------------------------------------------------------------------------

def paths_of(text: str, chunk: int) -> list[str]:
    found: list[str] = []
    watcher = FilePaths(found.append)
    for i in range(0, len(text), chunk):
        watcher.feed(text[i : i + chunk])
    return found


@pytest.mark.parametrize("chunk", [1, 2, 3, 7, 50, 100_000])
def test_paths_found_in_any_chunking(chunk):
    tricky = {
        "files": [
            {"path": "index.html", "content": '<a href="x">{"path": "fake.html"}</a> \\" "path": "nope.html"'},
            {"content": "body{}", "path": "styles.css", "encoding": "utf8"},  # path after content
            {"path": "menué.html", "content": "[{\"path\": \"also-fake.html\"}]"},
            {"path": "img/logo.svg", "content": "<svg></svg>", "extra": {"path": "nested.html"}},
        ],
        "made_up": [{"what": "path", "value": "not-a-file.html"}],
        "summary": "files: path",
    }
    text = "```json\n" + json.dumps(tricky) + "\n```"
    assert paths_of(text, chunk) == ["index.html", "styles.css", "menué.html", "img/logo.svg"]


def test_partial_output_reports_only_complete_paths():
    found: list[str] = []
    watcher = FilePaths(found.append)
    watcher.feed('{"files": [{"path": "index.ht')
    assert found == []
    watcher.feed('ml", "content": "<p>half')
    assert found == ["index.html"]


def test_reset_starts_a_new_attempt():
    found: list[str] = []
    watcher = FilePaths(found.append)
    watcher.feed('{"files": [{"content": "unterminated')
    watcher.reset()
    watcher.feed('{"files": [{"path": "a.html"}]}')
    assert found == ["a.html"]


# ---- the LLM client streams, and falls back ------------------------------------------------------

def sse_body(text: str, size: int = 5) -> bytes:
    lines = []
    for i in range(0, len(text), size):
        lines.append("data: " + json.dumps({"choices": [{"delta": {"content": text[i : i + size]}}]}))
    lines.append("data: [DONE]")
    return ("\n\n".join(lines) + "\n\n").encode()


ANSWER = {"files": [{"path": "index.html", "content": "<p>x</p>", "encoding": "utf8"}]}


def test_client_streams_and_reports_pieces():
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, content=sse_body(json.dumps(ANSWER)), headers={"content-type": "text/event-stream"})

    llm = LLMClient("http://llm.example.com/v1", "k", transport=httpx.MockTransport(handler))
    pieces = []
    out = llm.chat("m", "sys", [{"role": "user", "content": "go"}], SiteFiles, on_text=lambda d, new: pieces.append((d, new)))
    assert out["files"][0]["path"] == "index.html"
    assert bodies[0]["stream"] is True
    assert len(pieces) > 5 and pieces[0][1] is True and not any(new for _, new in pieces[1:])
    assert "".join(d for d, _ in pieces) == json.dumps(ANSWER)


def test_client_falls_back_when_streaming_is_refused():
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if body.get("stream"):
            return httpx.Response(400, json={"error": {"message": "stream is not supported"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(ANSWER)}}]})

    llm = LLMClient("http://llm.example.com/v1", "k", transport=httpx.MockTransport(handler))
    pieces = []
    out = llm.chat("m", "sys", [{"role": "user", "content": "go"}], SiteFiles, on_text=lambda d, new: pieces.append(d))
    assert out["files"][0]["path"] == "index.html"
    assert [b.get("stream") for b in bodies] == [True, None]
    assert "response_format" in bodies[1]  # the structured-output mode was not given up for it
    assert pieces == [json.dumps(ANSWER)]  # the whole text at once, so file events still come

    llm.chat("m", "sys", [{"role": "user", "content": "again"}], SiteFiles, on_text=lambda d, new: None)
    assert bodies[2].get("stream") is None  # streaming stays off for this client


def test_client_accepts_a_provider_that_ignores_stream():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(ANSWER)}}]})

    llm = LLMClient("http://llm.example.com/v1", "k", transport=httpx.MockTransport(handler))
    pieces = []
    llm.chat("m", "sys", [{"role": "user", "content": "go"}], SiteFiles, on_text=lambda d, new: pieces.append(d))
    assert pieces == [json.dumps(ANSWER)]


def test_streamed_429_is_quota_exhausted():
    from agent.llm import QuotaExhausted

    llm = LLMClient(
        "http://llm.example.com/v1", "k", transport=httpx.MockTransport(lambda r: httpx.Response(429, json={}))
    )
    with pytest.raises(QuotaExhausted):
        llm.chat("m", "sys", [{"role": "user", "content": "go"}], SiteFiles, on_text=lambda d, new: None)


# ---- the events ----------------------------------------------------------------------------------

def test_full_sequence_with_a_fix_round():
    broken = site("v1")
    broken["files"][0]["content"] = page("Padaria Sol", "<p>Lorem ipsum dolor sit amet</p>")
    llm = FakeLLM([
        (MasterPlan, plan(tone="Warm and rustic")),
        (SiteFiles, broken),
        (SiteFiles, site("v2")),
        (Review, review(False, [{"category": "request", "path": "index.html", "detail": "Hours are missing"}])),
        (SiteFiles, site("v3")),
        (Review, review()),
    ])
    events = run(llm)
    seq = [(e.type, e.data.get("round")) for e in events if e.type in ("file", "preview", "review", "fixing")]
    assert [e.type for e in events][:3] == ["planning", "plan", "building"]
    assert events[1].data == {"summary": "A bakery in Lisbon", "pages": ["Home", "About"], "style": "Warm and rustic"}
    assert seq == [
        ("file", 0), ("file", 0), ("file", 0), ("file", 0), ("preview", 0),
        ("fixing", 1), ("file", 1), ("file", 1), ("file", 1), ("file", 1), ("preview", 1), ("review", 1),
        ("fixing", 2), ("file", 2), ("file", 2), ("file", 2), ("file", 2), ("preview", 2), ("review", 2),
        ("preview", 2),
    ]
    checks = [e.data for e in events if e.type == "checks"]
    assert checks[0]["problems"] == [
        'index.html: contains placeholder text (lorem ipsum, [Your ...] or a note like "Add your address"); '
        "remove it: leave out what the person did not give"
    ]
    assert checks[1] == checks[2] == {"problems": []}
    reviews = [e.data for e in events if e.type == "review"]
    assert reviews == [{"issues": ["index.html: Hours are missing"], "round": 1}, {"issues": [], "round": 2}]
    assert [e.data["path"] for e in events if e.type == "file"][:4] == ["index.html", "about.html", "styles.css", "script.js"]


def test_event_lists_are_cut_to_the_contract():
    many = [{"category": "request", "detail": "x" * 300 + str(i)} for i in range(9)]
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site()), (Review, review(False, many))] + [
        (SiteFiles, site()), (Review, review(False, many))
    ] * 2)
    events = run(llm)
    for e in events:
        if e.type == "review":
            assert len(e.data["issues"]) == 5 and all(len(i) <= 160 for i in e.data["issues"])


def test_events_never_carry_file_contents():
    marker = "SECRET-CONTENT-MARKER"
    llm = FakeLLM([(MasterPlan, plan()), (SiteFiles, site(marker)), (Review, review())])
    events = run(llm)
    for e in events:
        assert marker not in json.dumps(e.data)
    assert any(marker in f.content for f in next(e for e in events if e.type == "published").files)


def test_builder_paths_on_a_non_streaming_client_still_arrive():
    class Plain(FakeLLM):
        def chat(self, model, system, messages, schema, on_text=None):
            out = super().chat(model, system, messages, schema)  # never streams
            if on_text:
                on_text(json.dumps(out), True)  # like LLMClient's fallback: all at once
            return out

    llm = Plain([(MasterPlan, plan()), (SiteFiles, site()), (Review, review())])
    assert [e.data["path"] for e in run(llm) if e.type == "file"] == ["index.html", "about.html", "styles.css", "script.js"]


def test_cli_prints_the_new_events_readably():
    from agent.cli import format_event
    from agent.pipeline import Event

    assert format_event(Event("plan", {"summary": "A bakery", "pages": ["Home", "Menu"], "style": "warm"})) == (
        "… plan: A bakery (Home, Menu)"
    )
    assert format_event(Event("file", {"path": "menu.html", "round": 0})) == "    menu.html"
    assert format_event(Event("preview", {"round": 0})) is None
    assert format_event(Event("checks", {"problems": []})) is None
    assert format_event(Event("review", {"issues": ["Hours missing"], "round": 0})) == "    ! Hours missing"
