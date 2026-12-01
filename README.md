# agentack-agents

Turns a chat request ("a website for a bakery in Lisbon") into a website published on AgenTack.

This is a separate service. It talks to AgenTack only through AgenTack's public HTTP API, using the user's own
AgenTack API key, and never touches AgenTack's database or files. AgenTack keeps working when this service is down.

## How it works

Three agents in plain Python. Each agent is one system prompt plus one LLM call, and its output is validated
against a Pydantic schema.

```
user request
  → Planner:   request → MasterPlan
  → Builder:   MasterPlan [+ issues] [+ current files] → SiteFiles
  → checks:    AgenTack's upload rules, sandbox rules, broken links (no LLM)  ── errors ──▶ Builder
  → Reviewer:  request + MasterPlan + files → Review {pass, issues}            ── fail ───▶ Builder
  → at most 2 fix rounds in total, then the best attempt is published anyway
  → publish:   POST /v1/sites (new site) or PUT /v1/sites/{id} (follow-up)
               a 422 from AgenTack goes back to the Builder (counts toward the 2 rounds)
```

- Agents never publish and never produce the URL. The URL comes only from AgenTack's response.
- A safety issue from the Reviewer (impersonation, credential collection, scams) ends the run with a refusal.
  Nothing is published, even when the fix rounds have run out. The Planner may also refuse up front.
- An attempt the Reviewer never saw (because it failed code checks every time) is reviewed once before it can
  be published.

Events: `planning`, `building`, `checking`, `reviewing`, `fixing(n_issues)`, `published(url, site_id)`,
`refused(reason)`, `failed(code)`.

## Layout

```
agent/
  config.py       settings from env / .env
  llm.py          OpenAI-compatible Chat Completions client (httpx); QuotaExhausted on 429 or quota errors
  schemas.py      MasterPlan, SiteFile, SiteFiles, Review, Issue
  agents/         planner.py, builder.py, reviewer.py and their prompts/*.md
  checks.py       local copy of AgenTack's upload rules + external-URL and broken-link checks
  publisher.py    AgenTack API client: verify_key, create_site, replace_site
  pipeline.py     orchestrator, yields events
  cli.py          command-line entry point
tests/            FakeLLM + FakeAgenTack (httpx MockTransport); no network calls
```

## Setup

```bash
uv sync
cp .env.example .env   # then fill in the values
```

| Variable | Meaning |
| --- | --- |
| `AGENTACK_API_BASE_URL` | AgenTack API, default `http://localhost:8000` |
| `AGENTACK_API_KEY` | your AgenTack API key (used by the CLI) |
| `LLM_BASE_URL` | base URL of an OpenAI-compatible API, without `/chat/completions` |
| `LLM_API_KEY` | key for that API |
| `LLM_MODEL_PLANNER`, `LLM_MODEL_BUILDER`, `LLM_MODEL_REVIEWER` | model name for each agent |
| `LLM_TIMEOUT_SECONDS` | per-request timeout, default 180 |
| `LLM_STRUCTURED_OUTPUT` | `json_schema` (default), `json_object` or `none`; `json_schema` falls back automatically if the provider rejects it |

Switching LLM providers is a config change only: point `LLM_BASE_URL`, `LLM_API_KEY` and the model names at any
OpenAI-compatible endpoint (for example Gemini's OpenAI-compatible endpoint, from Google's documentation).

## Usage

```bash
uv run agentack-agents "a website for a bakery in Lisbon"
uv run agentack-agents -v "a landing page for a yoga studio" --out out/yoga
```

Follow-up on an existing site (sends a PUT to the same site). The CLI needs the site's current files, so keep
them with `--out` on the first run:

```bash
uv run agentack-agents "make it blue and add a contact page" --site-id <site_id> --from out/yoga --out out/yoga
```

Exit codes: 0 published, 1 failed, 2 missing settings, 3 refused.

## Tests

```bash
uv run pytest
```

## Logging

Only stage names, timings, token counts and error codes are logged. Never API keys, prompts or generated file
contents. `-v` turns on INFO logs.
