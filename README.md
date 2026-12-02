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
  → publish:   POST /v1/sites (new site, with a name from the plan) or PUT /v1/sites/{id} (follow-up)
               a refused name (403/409/422): POST once more without "name"; the server picks one
               a 422 about the files goes back to the Builder (counts toward the 2 rounds)
               422 site_limit_reached is not fixable and fails the build
```

A follow-up that only asks for a new name ("call it sweet-lisbon", "rename it to sweet-lisbon") is a
`PATCH /v1/sites/{id}` with no LLM call at all. Trial keys never send a name (AgenTack doesn't allow it).

- Agents never publish and never produce the URL. The URL comes only from AgenTack's response.
- A safety issue from the Reviewer (impersonation, credential collection, scams) ends the run with a refusal.
  Nothing is published, even when the fix rounds have run out. The Planner may also refuse up front.
- An attempt the Reviewer never saw (because it failed code checks every time) is reviewed once before it can
  be published.

Events: `planning`, `building`, `checking`, `reviewing`, `fixing(n_issues, round)`,
`published(url, site_id, version)`, `renamed(url)`, `refused(reason)`, `failed(code)`.

## Layout

```
agent/
  config.py       settings from env / .env
  llm.py          OpenAI-compatible Chat Completions client (httpx); QuotaExhausted on 429 or quota errors
  schemas.py      MasterPlan, SiteFile, SiteFiles, Review, Issue
  agents/         planner.py, builder.py, reviewer.py and their prompts/*.md
  checks.py       local copy of AgenTack's upload rules + external-URL and broken-link checks
  publisher.py    AgenTack API client: verify_key, create_site, replace_site, rename_site
  pipeline.py     orchestrator, yields events
  cli.py          command-line entry point
  service.py      FastAPI service: POST /v1/build (SSE), GET /v1/chats/{id}, GET /healthz
  store.py        SQLite: chats and usage counters
  limits.py       per-key, per-IP and global LLM-call limits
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
| `LLM_PLANNER_BASE_URL`, `LLM_PLANNER_API_KEY` (and `BUILDER`, `REVIEWER`) | optional per-agent provider; empty = the shared one |
| `LLM_MODEL_PLANNER`, `LLM_MODEL_BUILDER`, `LLM_MODEL_REVIEWER` | model name for each agent |
| `LLM_TIMEOUT_SECONDS` | per-request timeout, default 180 |
| `LLM_STRUCTURED_OUTPUT` | `json_schema` (default), `json_object` or `none`; `json_schema` falls back automatically if the provider rejects it |

Switching LLM providers is a config change only: point `LLM_BASE_URL`, `LLM_API_KEY` and the model names at any
OpenAI-compatible endpoint (for example Gemini's OpenAI-compatible endpoint, from Google's documentation).
Each agent can use its own provider. A `QuotaExhausted` on any agent fails that build cleanly
(`failed(quota_exhausted)`); there is no automatic switching between providers.

The service settings (`AGENT_*`) are listed with their defaults in `.env.example`.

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

Rename only (no `--from` needed, no LLM call):

```bash
uv run agentack-agents "call it sweet-lisbon" --site-id <site_id>
```

Exit codes: 0 published or renamed, 1 failed, 2 missing settings, 3 refused.

## The service

```bash
uv run agentack-agents-service        # listens on AGENT_HOST:AGENT_PORT, default 127.0.0.1:8100
```

It runs without an access log on purpose, because access logs would contain client IPs.

`POST /v1/build` with `Authorization: Bearer <your AgenTack key>` and `{"message": "...", "chat_id": null}`.
The key is checked with AgenTack's `GET /v1/account`. The response is a Server-Sent Events stream:
first `chat` with the `chat_id`, then the pipeline events, plus a `: ping` comment every
`AGENT_SSE_PING_SECONDS` (15) so a proxy doesn't close a quiet connection. Send the `chat_id` back for
follow-ups: each chat belongs to one key and one site.

```bash
curl -N http://127.0.0.1:8100/v1/build \
  -H "Authorization: Bearer $AGENTACK_API_KEY" -H "Content-Type: application/json" \
  -d '{"message": "a website for a bakery in Lisbon", "chat_id": null}'
```

If the client disconnects, the build still runs to the end and is saved to the chat.
`GET /v1/chats/{chat_id}` (same Bearer key) returns the messages, the site (id, url, version) and whether
a build is running. Another key gets 404.

Errors use AgenTack's shape, `{"error": {"code": "...", "message": "..."}}`:

| Status | Code | When |
| --- | --- | --- |
| 401 | `unauthorized` | no key, or AgenTack says the key is invalid |
| 403 | `guest_builds_off` | a trial key while `AGENT_GUEST_BUILDS=false` |
| 404 | `not_found` | unknown chat, or a chat owned by another key |
| 409 | `build_running` | this chat already has a build running |
| 422 | `validation_error` | bad request body |
| 429 | `rate_limited` | the key's or IP's cap; `Retry-After` until midnight UTC for daily caps |
| 502 | `agentack_unavailable` | AgenTack could not be reached to check the key |
| 503 | `busy` | `AGENT_MAX_CONCURRENT_BUILDS` running, or the daily LLM-call budget is spent (`Retry-After` until midnight UTC) |

Limits are checked before any LLM call. A build counts once it starts, even if it is later refused or fails,
because it has already used LLM calls. A rename-only message makes no LLM call and doesn't count.
Key kinds come from `GET /v1/account`: `trial` (guest; caps per key, for the key's life), `kept` (free account;
daily caps) and `standard` (full account; daily caps). An unknown kind is treated as `trial`.

## Deploy (Docker, next to AgenTack)

**Internal only until Milestone 4:** the container publishes its port on `127.0.0.1` only (`AGENT_PORT`,
default 8100). There is no public address and no tunnel route.

- `Dockerfile`: multi-stage with uv and Python 3.12 slim, `uv sync --frozen --no-dev`, a non-root user
  (uid 10001), a `HEALTHCHECK` on `/healthz` with Python's urllib. No secret is ever in the image.
- `docker-compose.yml`: one service and one uvicorn worker (the concurrency cap and `build_running` live in
  memory). It uses `env_file: .env`, and the SQLite database lives in the named volume `agent_data` (WAL mode,
  checked at startup). It runs with a read-only root filesystem, a `/tmp` tmpfs, all capabilities dropped,
  and memory and CPU limits (`AGENT_MEM_LIMIT`, `AGENT_CPUS`). It joins AgenTack's existing network
  (`AGENT_DOCKER_NETWORK`, external) and calls the API at `http://api:8000` (`AGENTACK_API_BASE_URL`).
- Graceful stop: on SIGTERM new builds get `503 busy`, and running builds may finish for up to
  `AGENT_SHUTDOWN_GRACE_SECONDS` (default 300; compose's `stop_grace_period` matches). A build still running
  after that is saved to its chat as `failed(shutdown)`.
- The service refuses to start, one line per setting, if a hash secret is missing or shorter than 32
  characters, an LLM key or model is missing, `AGENTACK_API_BASE_URL` is not an http(s) URL, or a limit is
  not a positive whole number.

```bash
docker compose up -d --build --wait
curl -s 127.0.0.1:8100/healthz
```

The step-by-step server setup (deploy key, `.env`, network, checks, updates, logs, backup, stop) is in
[deploy/RUNBOOK.md](deploy/RUNBOOK.md).

## Data

Stored in SQLite at `AGENT_DATA_DIR/agentack-agents.sqlite3`:

- **Chats:** a random chat id, an HMAC-SHA256 of the AgenTack key (with `AGENT_HASH_SECRET`), the site's id,
  URL and version, the person's messages, short summaries of each result ("Published version 2: …",
  "Refused: …"), and the site's current files (needed for follow-ups). Never the AgenTack key, never an
  IP address, never the prompts sent to the models.
- **Usage counters:** builds per key hash, builds per IP hash (HMAC-SHA256 with `AGENT_IP_HASH_SALT`), and
  LLM calls per UTC day. Daily counters are deleted after two days. Guest lifetime counters are kept.
- **Retention:** chats not updated for `AGENT_CHAT_RETENTION_DAYS` (default 30) days are deleted, at startup
  and then every hour.

The person's messages and the site's files are sent to the configured LLM provider(s). **A free LLM tier may
let the provider use prompts to improve its products.** So keep guest builds off (`AGENT_GUEST_BUILDS=false`)
until a paid tier, whose terms rule that out, is configured, and tell signed-in users where their prompts go.

## Tests

```bash
uv run pytest
```

## Logging

Only stage names, timings, token counts, error codes and chat ids are logged. Never API keys, key hashes, IPs,
prompts, messages or generated files. In the CLI, `-v` turns on INFO logs.
