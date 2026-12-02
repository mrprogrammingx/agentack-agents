# agentack-agents

Turns a chat request ("a website for a bakery in Lisbon") into a website published on AgenTack.

This is a separate service. It talks to AgenTack only through AgenTack's public HTTP API, using the user's own
AgenTack API key (or the short-lived browser token of AgenTack's `/build` page), and never touches AgenTack's
database or files. AgenTack keeps working when this service is down.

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
  service.py      FastAPI service: POST /v1/build (SSE), GET /v1/chats, GET /v1/chats/{id}, GET /healthz
  store.py        SQLite: chats and usage counters (schema version in PRAGMA user_version)
  limits.py       per-account, per-IP and global LLM-call limits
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

`POST /v1/build` with `Authorization: Bearer <credential>` and `{"message": "...", "chat_id": null}`.
The credential is either an AgenTack API key or a short-lived browser token (`ap_bt_...`, 60 minutes) that
AgenTack's `/build` page gets for a signed-in person. Both are handled the same way: checked with AgenTack's
`GET /v1/account`, used for this request only (also to publish, so the site lands in the person's account),
and never stored or logged. The response is a Server-Sent Events stream: first `chat` with the `chat_id`,
then the pipeline events, plus a `: ping` comment every `AGENT_SSE_PING_SECONDS` (15) so a proxy doesn't
close a quiet connection. Send the `chat_id` back for follow-ups.

**Chats belong to the account, not the key.** `GET /v1/account` returns the `account_id`; a chat is owned by
an HMAC-SHA256 of it (with `AGENT_HASH_SECRET`). So a new browser token every hour, or a rotated key, keeps
its chats, and another account sees none of them. Build counters are per account for the same reason: a
fresh token must not reset a daily cap. An AgenTack that returns no `account_id` gets `502
agentack_unavailable` (the service never falls back to owning chats by key).

```bash
curl -N http://127.0.0.1:8100/v1/build \
  -H "Authorization: Bearer $AGENTACK_API_KEY" -H "Content-Type: application/json" \
  -d '{"message": "a website for a bakery in Lisbon", "chat_id": null}'
```

If the client disconnects, the build still runs to the end and is saved to the chat.
`GET /v1/chats/{chat_id}` (same Bearer credential) returns the messages, the site (id, url, version) and
whether a build is running. Another account gets 404.

`GET /v1/chats?limit=20&cursor=...` lists the account's chats, most recently active first (a follow-up moves a
chat to the top), so the page can show past builds: `{"chats": [{"chat_id", "title", "created_at",
"updated_at", "site", "build"}], "next_cursor"}`. `title` is the first message, cut to 80 characters; no
messages or files. `limit` is 1 to 50 (default 20). Pass `next_cursor` back for the next page; it is `null`
on the last. A chat updated while someone pages can show up on a later page again. Both chat reads send
`Cache-Control: no-store`.

Errors use AgenTack's shape, `{"error": {"code": "...", "message": "..."}}`:

| Status | Code | When |
| --- | --- | --- |
| 401 | `unauthorized` | no key or token, or AgenTack says it is invalid or expired |
| 403 | `guest_builds_off` | a trial key while `AGENT_GUEST_BUILDS=false` |
| 404 | `not_found` | unknown chat, or a chat owned by another account |
| 409 | `build_running` | this chat already has a build running |
| 422 | `validation_error` | bad request body, or a bad `limit` / `cursor` on `GET /v1/chats` |
| 429 | `rate_limited` | the key's or IP's cap; `Retry-After` until midnight UTC for daily caps |
| 502 | `agentack_unavailable` | AgenTack could not be reached to check the key, or returned no `account_id` |
| 503 | `busy` | `AGENT_MAX_CONCURRENT_BUILDS` running, or the daily LLM-call budget is spent (`Retry-After` until midnight UTC) |

Limits are checked before any LLM call. A build counts once it starts, even if it is later refused or fails,
because it has already used LLM calls. A rename-only message makes no LLM call and doesn't count.
Kinds come from `GET /v1/account`: `trial` (guest; caps for the account's life), `kept` (free account;
daily caps) and `standard` (full account; daily caps). An unknown kind is treated as `trial`. A `trial`
credential is refused with `guest_builds_off` before anything else while `AGENT_GUEST_BUILDS=false`.

### Behind Cloudflare (the `/build` page)

AgenTack's `/build` page, on AgenTack's product origin, calls this service from the browser at its own host
(placeholder: `https://build.example.com`), through AgenTack's Cloudflare Tunnel. For that:

- `AGENT_ALLOWED_ORIGIN` is AgenTack's product origin (e.g. `https://www.example.com`): exactly one origin,
  `https` (or `http://localhost` for local work), no path or trailing slash; the service refuses to start
  otherwise. CORS then allows `GET` and `POST` with `Authorization` and `Content-Type` (the preflight of
  `POST /v1/build`), exposes `Retry-After`, sends `Vary: Origin`, and never allows credentials (cookies):
  the page sends its token as a Bearer header. Errors carry the CORS headers too, so the page can read them.
  Empty: no CORS at all.
- `AGENT_CLIENT_IP_HEADER=CF-Connecting-IP`: the per-IP cap uses the visitor's IP from Cloudflare. That is
  safe only because the tunnel is the only way in from outside (the host port is on `127.0.0.1`).
- The stream is sent with `Content-Type: text/event-stream`, `Cache-Control: no-cache, no-transform` (no
  caching, no compression or rewriting on the way) and `X-Accel-Buffering: no`, without a
  `Content-Length`, and starts with the `chat` event at once. A `: ping` every 15 s keeps it under
  Cloudflare's 100-second idle limit (error 524); `AGENT_SSE_PING_SECONDS` must be under 100.

## Deploy (Docker, next to AgenTack)

**Public through AgenTack's tunnel (Milestone 4).** The container still publishes its port on `127.0.0.1`
only (`AGENT_PORT`, default 8100), for the operator's checks. The public host is a route in AgenTack's
Cloudflare Tunnel: AgenTack's `cloudflared` container reaches this one over AgenTack's Docker network at
`http://agentack-agents:8100` (a network alias in `docker-compose.yml`). This repo runs no tunnel of its own.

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

The step-by-step server setup (deploy key, `.env`, network, checks, the tunnel route, updates, logs, backup,
stop) is in [deploy/RUNBOOK.md](deploy/RUNBOOK.md).

## Data

Stored in SQLite at `AGENT_DATA_DIR/agentack-agents.sqlite3`:

- **Chats:** a random chat id, an HMAC-SHA256 of the AgenTack account id (with `AGENT_HASH_SECRET`), the site's id,
  URL and version, the person's messages, short summaries of each result ("Published version 2: …",
  "Refused: …"), and the site's current files (needed for follow-ups). Never the AgenTack key or token,
  never the account id itself, never an IP address, never the prompts sent to the models.
- **Usage counters:** builds per account hash, builds per IP hash (HMAC-SHA256 with `AGENT_IP_HASH_SALT`), and
  LLM calls per UTC day. Daily counters are deleted after two days. Guest lifetime counters are kept.
- **Retention:** chats not updated for `AGENT_CHAT_RETENTION_DAYS` (default 30) days are deleted, at startup
  and then every hour.
- **Schema version 1 (Milestone 4):** opening a Milestone 3 database deletes its chats and per-key build
  counters once, and renames `key_hash` to `owner_hash` (log line `store.migrated version=1
  chats_deleted=N`). A key hash can't be turned into an account hash without the key, and those chats were
  operators' test chats from the internal-only service. IP and LLM-call counters are kept.

The person's messages and the site's files are sent to the configured LLM provider(s). **A free LLM tier may
let the provider use prompts to improve its products.** So keep guest builds off (`AGENT_GUEST_BUILDS=false`)
until a paid tier, whose terms rule that out, is configured, and tell signed-in users where their prompts go.

## Tests

```bash
uv run pytest
```

## Logging

Only stage names, timings, token counts, error codes and chat ids are logged. Never API keys, browser tokens,
key or account hashes, account ids, IPs, prompts, messages or generated files. In the CLI, `-v` turns on INFO logs.
