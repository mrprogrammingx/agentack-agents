# agentack-agents

Turns a chat request ("a website for a bakery in Lisbon") into a website published on AgenTack.

This is a separate service. It talks to AgenTack only through AgenTack's public HTTP API, using the user's own
AgenTack API key (or the short-lived browser token of AgenTack's `/build` page), and never touches AgenTack's
database or files. AgenTack keeps working when this service is down.

## How it works

Three agents in plain Python. Each agent is one system prompt plus one LLM call, and its output is validated
against a Pydantic schema.

```
user request [+ up to 10 of the person's images: checked, stripped of metadata, resized, images/*.webp]
  → Planner:   request → MasterPlan; the first message of a new chat may also get ≤ 3 questions,
               and then the chat waits; the answers (or "skip") make one more Planner call
               (AGENT_ASK_QUESTIONS=false: never asks; new chats build straight away)
  → Builder:   MasterPlan [+ issues] [+ current files] [+ image notes] → SiteFiles + made_up,
               summary, suggestions (streamed: each file is reported as it starts)
  → checks:    AgenTack's upload rules, sandbox rules, broken links (no LLM)  ── errors ──▶ Builder
  → Reviewer:  request + MasterPlan + files → Review {pass, issues}            ── fail ───▶ Builder
  → at most 2 fix rounds in total, then the best attempt is published anyway
  → publish:   POST /v1/sites (new site, with a name from the plan) or PUT /v1/sites/{id} (follow-up)
               a follow-up starts from the live files (GET /v1/sites/{id}/content) and sends their version as
               base_version: a site changed meanwhile (409 site_changed) is left alone and the build fails
               a refused name (403/409/422): POST once more without "name"; the server picks one
               a 422 about the files goes back to the Builder (counts toward the 2 rounds)
               an account that is full by then is not fixable and fails the build (site_limit)
```

A follow-up that only asks for a new name ("call it sweet-lisbon", "rename it to sweet-lisbon") is a
`PATCH /v1/sites/{id}` with no LLM call at all. Trial keys never send a name (AgenTack doesn't allow it).

- Agents never publish and never produce the URL. The URL comes only from AgenTack's response.
- A safety issue from the Reviewer (impersonation, credential collection, scams) ends the run with a refusal.
  Nothing is published, even when the fix rounds have run out. The Planner may also refuse up front.
- An attempt the Reviewer never saw (because it failed code checks every time) is reviewed once before it can
  be published.

- The Builder lists everything it invented (`made_up`: name, hours, prices, people, quotes, ...), and the
  Reviewer fails a site whose list is clearly incomplete. The `summary` event shows the list before
  `published`, with ready follow-up messages ("Add real shop details").
- A new site is built in one of five **design styles** (`clinic`, `shop`, `local`, `portfolio`, `event`;
  `agent/design/styles/`), picked by the Planner (`clinic` if unknown). Its `base.css` names it on the
  first line. A follow-up keeps it unless the person asks for a different look; a site from before
  styles keeps its old look.
- A new site gets free finishing touches in code (`agent/finish.py`), the same on every plan: secondary text is made
  easy to read (7:1), labels above section headings go unless they hold a fact, every second plain section puts its
  heading beside its list, lists that only repeat the page go, and a first screen without a photo gets a drawn pattern (`data-motif` in `base.css`).
- A stock photo is kept only when the vision model finds that its subject, season and mood fit (at most 12 looks a
  build). One nobody looked at is kept only when its tags name the search, and never opens a page.
- A site that asks visitors to reply, book or order needs a contact. The questions ask for it; when it is still
  missing, the site has no such request and the `summary` says so, with a ready message to add it.
  `agent/dead_ends.py` makes sure of it in code: buttons, menu links, sentences and booking pages that ask go.
- Each build round's files are the chat's **draft**, previewable for 30 minutes at a signed link, only
  inside a frame; a refusal deletes it at once, publishing replaces it with the live URL.
- Guest and Free accounts get the limits AgenTack gives them in `GET /v1/account` ("uploads": files, sizes, file
  types), in the checks and in every agent's prompt; without them the build doesn't start (`502`). Also no scripts
  (structured data included), forms, embeds, credential fields or refresh. The exact files are checked once more
  right before publishing, after every step in code.
- An account with no room for a new site (`sites` in `GET /v1/account`) gets `403 site_limit` before any model call; a
  guest with no updates left, `403 update_limit`. Changes to existing sites are not affected by the site limit.

- `AGENT_ASK_QUESTIONS` (default `true`): `false` turns questions off. The Planner is then called without
  the questions part of its task and a new chat builds straight away, exactly as before Milestone 5: the
  build allowance is counted when the request arrives and the plan limits don't apply. Chats already
  waiting for answers can still be answered.

### Lead finder (operator-only)

A second, separate feature: finds small businesses without a website in OpenStreetMap, as sales leads, and
returns them as a CSV. Off unless `AGENT_LEADS_ENABLED=true`, and then only for the AgenTack accounts in
`AGENT_LEADS_OPERATORS`; everyone else gets `404`. Routes, status, CSV columns and failure codes:
[docs/API.md](docs/API.md), "Lead searches".

```
"barbershops in Austin without a website"
  → understand: one model call (Bedrock, its own IAM role) → place words, categories from a fixed list,
                website filter; anything else is listed as ignored. The place must be in the request.
  → locate:     Nominatim (≤ 1 request/s, our User-Agent, cached in memory)
  → search:     one Overpass query from the category list (busy: backoff, then the next mirror)
  → [check websites, optional: the URL guard, agent/leads/netguard.py]
  → CSV:        formula-safe cells, JSON for nested values, BOM, OpenStreetMap attribution per row
```

A search runs in a background thread (one at a time by default) and is polled, so Cloudflare's 100 s
limit never applies. Every row comes from OpenStreetMap; the model never adds a business or a detail.

The categories are listed by `GET /v1/leads/categories`. Contact tags OpenStreetMap already holds (phone,
mobile, email, WhatsApp, Facebook, Instagram) get their own columns, phone numbers also in E.164
(`phonenumbers`, offline), and the businesses with the most ways to reach them come first.

Events (all of them, with every field and limit, are in [docs/API.md](docs/API.md)): `chat`, `questions`,
`planning`, `plan`, `building`, `file`, `preview`, `checking`, `checks`, `reviewing`, `review`, `fixing`,
`summary`, `published`, `renamed`, `refused`, `failed`.

## Layout

```
agent/
  config.py       settings from env / .env
  llm.py          OpenAI-compatible Chat Completions client (httpx), streaming with a non-streaming
                  fallback; QuotaExhausted on 429 or quota errors. Also the parts both clients share: the
                  prompt-embedded schema with parse-and-retry-once, FallbackLLM, and Bedrock's schema limits
  bedrock.py      Amazon Bedrock client (boto3 Converse / ConverseStream) with the same chat() contract
  schemas.py      MasterPlan, PlanWithQuestions, Question, SiteFile, SiteFiles (+ MadeUp, Suggestion), Review, Issue
  events.py       the public SSE events: names, fields, types, limits (docs/API.md matches it, by test)
  questions.py    cleaning the Planner's questions, checking answers
  stream_paths.py file paths from the Builder's partial JSON output
  images.py       the person's images: type by bytes, metadata stripped, resized to WebP (Pillow)
  dead_ends.py    a new site without a contact: nothing on it asks visitors to book, reply or write
  facts.py        every fact the owner gave is on a new site: put back in words for visitors, or named to the owner
  keep.py         a change that would harm a live site (something lost unasked, a new serious fault) is not published
  owner_edits.py  what the owner changed on the live site by hand: found, told to the agents, put back if lost
  mend.py         what a check finds and code can put right, put right for free: a paid fix round is only for writing
  orders.py       what the person asks of us (design, buttons, "no reviews") never stands on the site, in 12 languages; quoted words stay
  bare.py         no section with only a title or a photo, no empty column, no label with nothing or only a dash after it
  wording.py      words put right in code: empty headlines, invented claims, the Reviewer's corrections, hours once
  mood.py         a cafe or a home party gets a light, warm page unless the person asks for dark
  finish.py       free design touches on a new site: readable text, fewer labels, varied sections, drawn first screens
  screenshots.py  uploaded screenshots: found by a vision model, their photos cut out; off by default
  preview.py      signed draft-preview tokens and the headers drafts are served with
  agents/         planner.py, builder.py, reviewer.py and their prompts/*.md
  checks.py       local copy of AgenTack's upload rules (per kind) + external-URL and broken-link checks
  quality.py      final check before publishing: empty picture slots, logos not uploaded, wrong year, no web font
  share.py        share tags (Open Graph, Twitter) and the generated SVG icon, written in code by autofix
  action_bar.py   the phone-only quick-contact bar, built from the contact links a page already has
  examples.py     sample hours, address, prices or menu on a new site, marked "Example", until the owner sends real ones
  hours.py        opening hours and days the owner never gave are not published
  states.py       links and buttons stay readable under the pointer, the keyboard and a press
  design/…/shared.css `section.photo-words`: a large photo with big words; code remakes hand-made ones
  section_styles.py  a change keeps the rules of parts still on the site; a section with no styles is a fault
  repair.py       `python -m agent.repair SITE_ID [--apply]`: fix a live site's vanishing hover, nothing else
  invented.py     the fact check: every sentence is held against the owner's words; invented services, rooms, features and "free" go
  look.py         a new site's own look: first screen by business and photo, headline sizes, photo sections (styles/look2.css)
  jsonld.py       schema.org JSON-LD for a local business, only from facts the site's text states
  publisher.py    AgenTack API client: verify_key, create_site, replace_site, rename_site
  pipeline.py     orchestrator, yields events
  cli.py          command-line entry point
  service.py      FastAPI service: POST /v1/build (SSE), GET /v1/chats, GET /v1/chats/{id},
                  GET /preview/{token}/{path}, GET /healthz
  store.py        SQLite: chats, drafts and usage counters (schema version in PRAGMA user_version)
  limits.py       per-account, per-IP and global LLM-call limits (and the lead finder's own)
  leads/          the lead finder: categories.py (fixed list + OSM tags), understand.py (the model call),
                  geocode.py (Nominatim), overpass.py (query, mirrors, rows), csvout.py, netguard.py
                  (safe fetching of URLs from requests and data), jobs.py (background jobs)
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
| `LLM_MODEL_BUILDER_FALLBACK`, `LLM_BUILDER_FALLBACK_BASE_URL`, `LLM_BUILDER_FALLBACK_API_KEY` | optional second Builder, used when the first fails `LLM_BUILDER_ATTEMPTS` (3) times or is out of quota (then skipped for 15 minutes) |
| `LLM_TIMEOUT_SECONDS` | per-request timeout, default 180 |
| `LLM_STRUCTURED_OUTPUT` | `json_schema` (default), `json_object` or `none`; `json_schema` falls back automatically if the provider rejects it |
| `LLM_PROVIDER` | `openai` (default: the OpenAI-compatible settings above) or `bedrock` (Amazon Bedrock) for every agent |
| `LLM_PLANNER_PROVIDER`, `LLM_BUILDER_PROVIDER`, `LLM_REVIEWER_PROVIDER`, `LLM_BUILDER_FALLBACK_PROVIDER` | optional per-agent provider; empty = `LLM_PROVIDER` |
| `LLM_BEDROCK_REGION` | region of the Bedrock client; empty = `AWS_REGION` |
| `LLM_PLANNER_EFFORT`, `LLM_BUILDER_EFFORT`, `LLM_REVIEWER_EFFORT` | Bedrock only: `low`, `medium` or `high`; empty = the model's default |
| `LLM_PLANNER_MAX_TOKENS`, `LLM_BUILDER_MAX_TOKENS`, `LLM_REVIEWER_MAX_TOKENS` | Bedrock only: output-token cap, default 16000 / 64000 / 4000 (the Builder fallback uses the Builder's) |
| `PIXABAY_API_KEY`, `PEXELS_API_KEY` | optional; stock photos for new sites whose person sent no photos of their own (Pixabay first). Empty = none |

Switching LLM providers is a config change only: point `LLM_BASE_URL`, `LLM_API_KEY` and the model names at any
OpenAI-compatible endpoint (for example Gemini's OpenAI-compatible endpoint, from Google's documentation).
Each agent can use its own provider. A `QuotaExhausted` on any agent fails that build cleanly
(`failed(quota_exhausted)`); the only automatic switch is the optional Builder fallback.

### Amazon Bedrock

Any agent can run on Amazon Bedrock instead: set `LLM_PROVIDER=bedrock` (or one agent's
`LLM_<AGENT>_PROVIDER=bedrock`) and put Bedrock model or inference-profile IDs in `LLM_MODEL_*`, for example
`LLM_MODEL_BUILDER=eu.anthropic.claude-sonnet-5-5`. Rolling back is the same setting set back to `openai`.

- **Region and data location.** Use an EU region in `LLM_BEDROCK_REGION` (or `AWS_REGION`) and the `eu.`
  cross-region inference profiles, so requests stay on EU infrastructure. A `global.` profile may route
  anywhere.
- **Credentials** come from boto3's default chain; nothing else in this service reads them, they are never
  logged, and they aren't checked at startup (a missing or wrong one fails the first call with
  `llm_http_403`). On a server outside AWS, create an IAM user that may only invoke the chosen models and put
  `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` and `AWS_REGION` in `.env`; `docker compose` passes `.env` to the
  container. On AWS, leave the keys out and give the instance or task an IAM role instead. For the CLI on your
  own machine, `.env` is not enough for the keys (boto3 reads the process environment, not `.env`): export
  them or use an AWS profile.
- A bedrock agent needs no `LLM_BASE_URL` or `LLM_API_KEY`. Agents can mix providers, and the Builder
  fallback can be on either.
- Structured output: schemas within Bedrock's limits (the Builder's and the Reviewer's) are sent as
  `outputConfig.textFormat`. The Planner's schemas have too many optional fields, so the Planner relies on the
  schema in the prompt, as with `LLM_STRUCTURED_OUTPUT=none`. Every reply is still validated and retried once.
- Errors map to the same `failed.code` values as before. A throttled request is retried once after a few
  seconds; still throttled, or a service quota hit, is `quota_exhausted` (and the Builder switches to its
  fallback, if there is one).

- **The lead finder's model** (`LLM_MODEL_LEADS`, e.g. `eu.anthropic.claude-haiku-4-5-20251001-v1:0`) is
  always on Bedrock, in `LLM_BEDROCK_REGION`. With `LLM_LEADS_ROLE_ARN` set, it calls Bedrock as that IAM
  role (session name `leads`), assumed with the default chain's credentials (the instance role) and
  refreshed before it expires, so it can be limited to the one model. Only `bedrock:InvokeModel` is needed
  (no streaming). A refused AssumeRole fails the search with `llm_http_403`. Setup: deploy/RUNBOOK.md,
  section 11.

The service settings (`AGENT_*`, `LEADS_*`) are listed with their defaults in `.env.example`.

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

**The full contract (every route, field, event, limit and error) is [docs/API.md](docs/API.md);** AgenTack's
`/build` page is built from it, and `tests/test_api_doc.py` keeps it in step with the code. The summary below
covers the main points.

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
| 403 | `forbidden` | a draft preview opened outside a frame |
| 404 | `not_found` | unknown chat, a chat owned by another account, or a bad or expired preview link |
| 409 | `build_running` | this chat already has a build running |
| 409 | `not_waiting` | `answers` for a chat that isn't waiting for answers |
| 413 | `payload_too_large` | a request body over 8 MiB |
| 422 | `validation_error` | bad request body or answers, or a bad `limit` / `cursor` on `GET /v1/chats` |
| 422 | `image_invalid` | an image that isn't PNG, JPEG or WebP by its bytes, bad base64, or over 40 megapixels |
| 422 | `image_too_large` | the images can't be made small enough for the account's limits |
| 429 | `rate_limited` | the account's or IP's build or plan cap; `Retry-After` until midnight UTC for daily caps |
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
  otherwise. CORS then allows `GET`, `POST` and `DELETE` (the lead search routes) with `Authorization` and `Content-Type` (the preflight of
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

- **Instance metadata.** On EC2 with an instance role, this container is the only one on the host that may
  reach the metadata service: it leaves through its own network (`AGENT_EGRESS_SUBNET`, its default
  route), and `deploy/imds-guard.sh` drops metadata traffic from every other subnet (deploy/RUNBOOK.md, 11a).

## Data

Stored in SQLite at `AGENT_DATA_DIR/agentack-agents.sqlite3`:

- **Chats:** a random chat id, an HMAC-SHA256 of the AgenTack account id (with `AGENT_HASH_SECRET`), the site's id,
  URL and version, the person's messages, short summaries of each result ("Published version 2: …",
  "Refused: …"), and the site's current files (needed for follow-ups). Never the AgenTack key or token,
  never the account id itself, never an IP address, never the prompts sent to the models.
- **Waiting chats:** while a chat waits for answers, its draft plan, the questions, the request and the
  person's images (already cleaned WebP) are kept with it; answering or sending a message clears them.
  Unanswered chats go with the normal retention.
- **Made-up details:** the published site's `made_up` list, so the next follow-up can update it.
- **Drafts:** the latest build round's files of each chat, until it is published, refused, replaced by a
  newer round or the chat is deleted. Preview tokens are not stored (they are signed).
- **Images:** only as cleaned WebP files of the site (no EXIF, no GPS, no other metadata). The original
  uploads are never stored or logged. Stock photos: only the Planner's short search words go to Pixabay or Pexels
  (never the request or anything about the person); the photos are cleaned and saved in the site the same way.
- **Usage counters:** builds per account hash, builds per IP hash (HMAC-SHA256 with `AGENT_IP_HASH_SALT`),
  plans (first messages of new chats) per account and per IP hash, and LLM calls per UTC day. Daily counters are deleted after two days. Guest lifetime counters are kept.
- **Ledger:** for each build and model: the account hash, new or follow-up, how it ended, call and token counts
  and the estimated cost. Numbers and model names only, and kept: it is not deleted with the chat.
- **Lead searches:** an account hash, the status, how the request was understood (the "Searched: ..." line
  and the ignored parts) and, once done, the CSV (gzip). Never the request itself; nothing in between
  (geocoder and Overpass answers stay in memory). Deleted `AGENT_LEADS_RETENTION_HOURS` (default 24) after
  the search finished, or at once with `DELETE`. The CSV can hold businesses' phone numbers and emails as
  OpenStreetMap has them; that is personal data when the business is one person, so keep downloads only as
  long as needed. Only the place words go to Nominatim and only category tags and the area go to Overpass;
  both get `LEADS_USER_AGENT`. The request goes to the lead finder's model on Bedrock.
- **Retention:** a chat with a site is kept as long as the site is on AgenTack. At startup and then every hour the
  service asks AgenTack's internal app which sites and accounts were deleted, and deletes a chat only after two clear
  reports at least 12 hours apart, never many at once except expired guest sites (`agent/deletions.py`; docs/API.md, "How long chats are kept").
  Without an answer, or without the credits settings, they stay. Chats without a site are
  deleted after `AGENT_CHAT_RETENTION_DAYS` (default 30) days without activity; finished lead searches after `AGENT_LEADS_RETENTION_HOURS`.
- **Schema version 1 (Milestone 4):** opening a Milestone 3 database deletes its chats and per-key build
  counters once, and renames `key_hash` to `owner_hash` (log line `store.migrated version=1
  chats_deleted=N`). A key hash can't be turned into an account hash without the key, and those chats were
  operators' test chats from the internal-only service. IP and LLM-call counters are kept.
- **Schema version 2 (Milestone 5):** adds `pending` and `made_up` to chats and the `drafts` table (log line
  `store.migrated version=2`). Nothing is deleted.
- **Schema version 3 (lead finder):** adds the `lead_jobs` table (log line `store.migrated version=3`).
  Nothing is deleted.
- **Schema version 6 (owner's edits):** adds `owner_edits` to chats: the texts, files and deletions the owner made on
  the live site by hand (log line `store.migrated version=6`). Nothing is deleted; older code ignores the column.
- **Schema version 7 (deleted sites):** adds the `deletion_marks` table: since when AgenTack has called a site or account
  deleted (log line `store.migrated version=7`). Nothing is deleted; older code ignores the table, but deletes chats
  with a site for their age again, so raise `AGENT_CHAT_RETENTION_DAYS` before going back to it.

The person's messages and the site's files are sent to the configured LLM provider(s). **A free LLM tier may
let the provider use prompts to improve its products.** So keep guest builds off (`AGENT_GUEST_BUILDS=false`)
until a paid tier, whose terms rule that out, is configured, and tell signed-in users where their prompts go.

## The owner's own changes

A site can also be changed outside the chat: by hand in AgenTack, or by uploading files. With
`AGENT_READ_LIVE_SITE=true` (the default) a change reads the live site before any model call, and starts from it.
`agent/owner_edits.py` compares it with the files this service last published. The texts, page titles, picture texts,
links, files and deletions that differ are the owner's: the agents are told to keep them, code puts back what a
model or a clean-up step undid, and a change that would still lose one isn't published. They are remembered with the
chat, and let go only when a message asks for it. Changes AgenTack makes itself (a cleaned SVG) don't count.
Hand-made styles are where the next change starts from, but code doesn't check them rule by rule.

## Edit mode

Two settings choose whether the Builder writes every file again (`full`) or returns only its changes (`patch`:
find-and-replace pairs, whole new files and deletions):

- Wording never needs a fix round: the Reviewer quotes the wrong sentence and writes the right one (`words`/`instead`,
  `not_given`), and `agent/wording.py` swaps it. A promise the person never made that is still there is cut before publishing.
- `LLM_FIX_MODE` (default `patch`): fix rounds, when the checks or the Reviewer send a site back. The Builder is
  asked to change only what the issues name, and is sent `base.css`, which it may not change, only if an issue
  names it. It sees the summary, made-up list and suggestions and corrects what a fix made false; code keeps a
  made-up detail listed while it is on a page and drops it once it is gone.
- `LLM_EDIT_MODE` (default `full`): the person's own edits. `patch` here also makes fix rounds `patch`.

`agent/patch.py` applies all of the changes or none (a `find` may differ from the file in spaces and line breaks
only), then the merged site goes through the same checks, review and publish. When they don't fit, the Builder
writes the whole site. The logs say `builder.patch_applied` or `builder.patch_rejected`.

## Tests

```bash
uv run pytest
```

## Logging

Only stage names, timings, token counts, error codes, chat ids and lead job ids (with row counts) are logged;
never a lead request, place, business name or contact detail. Never API keys, browser tokens,
key or account hashes, account ids, IPs, prompts, messages, answers, images or generated files. In the CLI, `-v` turns on INFO logs.
