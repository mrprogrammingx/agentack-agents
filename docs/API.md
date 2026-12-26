# agentack-agents API

The contract between this service and AgenTack's `/build` page. The page is built from this file
only, so everything it can rely on is here. `tests/test_api_doc.py` checks that every event name,
field, type and limit below matches what the service sends.

Placeholders: `https://build.example.com` is this service, `https://www.example.com` is AgenTack's
product origin (`AGENT_ALLOWED_ORIGIN`).

## Conventions

- Every route except `GET /healthz` and `GET /preview/...` needs `Authorization: Bearer <credential>`:
  an AgenTack API key or a build token (`ap_bt_...`). Both are checked with AgenTack's
  `GET /v1/account`, used for that request only, never stored or logged. Over 512 characters: `401`.
- Chats belong to the **account**, not the key or token: a new token or a rotated key sees the same
  chats; another account gets `404` for them.
- Lengths are in characters (Unicode code points) unless they say bytes. Times are ISO 8601 UTC
  strings like `2026-12-02T10:15:00+00:00`.
- Errors are JSON, `{"error": {"code": "...", "message": "..."}}`. `message` is a plain English
  sentence for logs or a fallback; the page should explain the `code` in its own words.
  `site_not_supported` also has a `reason` (see "Sites without a chat").
- CORS: only `AGENT_ALLOWED_ORIGIN`, for `GET`, `POST` and `DELETE`, with the `Authorization` and
  `Content-Type` request headers; `Retry-After` is exposed; no credentials (cookies).
- Responses to `GET /v1/chats` and `GET /v1/chats/{chat_id}` carry `Cache-Control: no-store`.

## Routes

| Method and path | Auth | Answer |
| --- | --- | --- |
| `GET /healthz` | none | `200 {"status": "ok"}` |
| `POST /v1/build` | Bearer | `200` Server-Sent Events stream (see "Events"), or an error |
| `GET /v1/chats` | Bearer | `200` one page of the account's chats |
| `GET /v1/chats/{chat_id}` | Bearer | `200` one chat with its messages |
| `GET /v1/sites/{site_id}/chat` | Bearer | `200` a site's chat, or whether one can be started (see "Sites without a chat") |
| `GET /v1/admin/usage` | Bearer, admin | `200` token and estimated-cost totals (see "Usage totals") |
| `GET /preview/{token}/{path}` | the token | a draft file, only inside a frame (see "Draft previews") |
| `POST /v1/leads/jobs` | Bearer, operator | `202` a lead search was started (see "Lead searches") |
| `GET /v1/leads/categories` | Bearer, operator | `200` the categories a lead search can ask for |
| `GET /v1/leads/jobs` | Bearer, operator | `200` the operator's 20 latest lead searches |
| `GET /v1/leads/jobs/{job_id}` | Bearer, operator | `200` one lead search's status |
| `GET /v1/leads/jobs/{job_id}/csv` | Bearer, operator | `200` the finished search's CSV |
| `DELETE /v1/leads/jobs/{job_id}` | Bearer, operator | `204` the search is stopped (if running) and deleted with its CSV |

### POST /v1/build

`Content-Type: application/json`. The whole body is at most **8 MiB (8,388,608 bytes)**; bigger is
`413 payload_too_large` before anything else is read.

| Field | Type | Rules |
| --- | --- | --- |
| `message` | string | 1 to 4,000 characters. Required unless `answers` is sent; not allowed with `answers`. |
| `chat_id` | string or null | At most 100 characters. `null` or absent: a new chat. Required with `answers`. |
| `site_id` | string or null | One of the account's sites on AgenTack, to start its chat from the live site (see "Sites without a chat"). 1 to 100 of `A-Za-z0-9_-`. Only with `message`, never with `chat_id`. |
| `answers` | object or the string `"skip"` | Only for a chat waiting for answers (see "Questions"). |
| `images` | array of Image | 0 to 10 images. Only with `message` (a new build or a follow-up). |

Any other field is `422 validation_error`.

The 8 MiB body limit covers all images together (base64 is a third larger than the file), so 10 photos fit when
their files add up to about 6 MB, 600 KB each on average. A page that lets people add photos should shrink them
before sending.

**Image** (the person's own photos or logo):

| Field | Type | Rules |
| --- | --- | --- |
| `name` | string | 1 to 100 characters, e.g. the file name. Used only to name the saved file. |
| `role` | string | 1 to 80 characters: `"logo"`, `"photo"`, or a short caption ("our shop front"). It becomes the image's alt text. |
| `data` | string | The file's bytes in standard base64. A `data:image/...;base64,` prefix is accepted and ignored. |

What happens to an image:

1. Its real type is read from its bytes: PNG, JPEG or WebP only (`422 image_invalid` otherwise, also
   for bad base64 or more than 40 megapixels). The name or a declared type never counts.
2. It is turned upright (EXIF orientation), then every piece of metadata is removed (EXIF, GPS
   location, ICC, XMP, comments).
3. It is resized (longest side at most 1,600 px; a `logo` at most 800 px) and saved as WebP, as small
   as needed to fit the account's upload limits:

   | Account kind | Per image | All images of the site together |
   | --- | --- | --- |
   | `trial` (guest) | 512,000 bytes | 1,500,000 bytes (the site as a whole stays under 2,000,000) |
   | `kept`, `standard` | 1,048,576 bytes | 3,000,000 bytes (keeps the upload under AgenTack's 5 MiB) |

   If it can't fit (for example a follow-up on a site that is already full): `422 image_too_large`.
4. It is saved in the site as `images/<safe-name>.webp`. `<safe-name>` is the `name` without its
   extension, in lowercase letters, digits and hyphens, at most 40 characters (`image-1`, `image-2`,
   ... when nothing is left); a repeated name gets `-2`, `-3`. In a follow-up, an image with the same
   path replaces the old one.
5. The Builder gets each image's path, pixel size, byte size and role (never the image itself) and
   uses it where it fits, with alt text from the role. Images count toward the site's file and size
   limits. Image data is never logged and never sent in an event.

**Screenshots** (only when the operator set `LLM_MODEL_SCREENSHOTS`). Before any other model sees them, each
image except a `logo` is checked by a vision model, which gets a copy without metadata. A normal photo is used
as described above. A screenshot is never used itself: the photos in it are cut out along the plain gaps
around them (clear of rounded corners; the same photo in two screenshots once) and saved as
`images/<safe-name>-1.webp`, `-2`, ... (at most 10 pictures in all, within the limits above). A picture that
could not be checked (after a second try), or a screenshot with no photo whose edges are certain, is left out;
the build goes on and the `summary` event's text says so. The request format does not change.

The answer is `200` with a stream, or one of the errors below, sent before the stream starts.

### What a message does

| The chat | `message` | What runs |
| --- | --- | --- |
| new (`chat_id` null) | any | Planner (may ask questions, see "Questions", unless the operator turned them off), then the build |
| waiting for answers | any | The questions are dropped; the Planner plans from all of the chat's messages without asking again; then the build |
| no site yet (an earlier build failed or was refused) | any | Planner (no questions; earlier messages count as part of the request), then the build |
| has a site | `call it <name>` / `rename it to <name>` | Rename only, no LLM call: `renamed` |
| has a site | anything else | A follow-up: the live site is read, then Planner (never asks), build, and an update of the same site |

A follow-up starts from the site as it is on AgenTack now, and keeps what its owner changed there by hand unless the
message asks to change it (`AGENT_READ_LIVE_SITE=false` turns this off). If the site can't be read, the request is
answered `502 agentack_unavailable` before any stream; `404 not_found` if the site no longer exists. Neither counts
toward an allowance or reserves AI credits.

A chat with a site is kept as long as the site is: see "How long chats are kept".

### Questions

Only the **first message of a new chat** can get questions, and only when it is vague ("a website for
my bakery"); a detailed request gets none, except when the site needs a detail the request leaves out: a way for
visitors to reply, book or order. Then the `details` question below comes, alone if there is nothing else to ask.
Follow-ups never ask.

The service operator can turn questions off (`AGENT_ASK_QUESTIONS=false`). Then no stream ever sends
`questions`: every new chat goes straight from `planning` to `plan` and the build, the build allowance
is counted when the request arrives, and the plan limits below don't apply. A chat that was already
waiting when questions were turned off can still be answered. The page should handle both: show
questions when they come, and never wait for them. The Planner never asks for personal
or secret data (no phone numbers, emails, addresses, passwords, payment or identity details).

When there are questions, the last one is always the service's own, with `id` `details`: the business
details the person wants **shown publicly on the site** (WhatsApp or phone, address, opening hours), with
the options `none` ("Nothing to add", recommended) and `later`, and `allow_custom: true` for their own
text (up to 200 characters). When the site asks visitors to reply, book or order and no contact was given, this
question asks for that contact instead and recommends `later`. What they write there is used on the site as given. The Planner asks at
most 2 questions of its own, so a stream still sends at most 3.

If the request names no business, project or person (the plan's site name does not appear in it), the
first question is always the service's own `name` question, even when the Planner asked nothing: the
Planner's suggested names as options (`name_1`, `name_2`, …; the first is recommended, or `no_name` when
there is only one) and `allow_custom: true`. A name made from the person's Telegram, WhatsApp or Instagram username
(the handle itself, or with "shop", "store", "official", "online", "the" or "my" added or dropped, or a start of it
of at least 4 letters: "Openss Store" or "Open Shop" for `@openss`), or one the Planner explains by a username, is
never offered, unless the person wrote that name themselves.

No question ever has an option meaning "Write your own", "Other", "Custom" or "Something else": the service removes
one the Planner writes and sets `allow_custom: true` instead, so the page's own box is the only place to write. If the
removed option was recommended, the `name` question recommends `no_name` (added when missing) and another question its
first remaining option. A question left with fewer than 2 options is not asked (the `name` question first gets
`no_name`).

A shop asks what it sells in its **first** questions. When the plan is a shop and the request names no goods, the
questions always hold one on the kinds of goods: the Planner's if it asked one, otherwise the service's own, with `id`
`kinds`: "Which things do you sell? For example: candles, ceramics, phone accessories, kids' clothes.", the options
`home_gifts` ("Home decor & gifts"), `clothes` ("Clothes & accessories"), `beauty` ("Beauty & personal care") and
`skip` (recommended), and `allow_custom: true` for the person's own words. It comes after the `name` question and
before `details`; when the set is full, it takes the place of the Planner's own question. A Planner question on the
kinds that recommends a vague option ("A mix of things") is replaced by this one, under the Planner's `id`. A chosen
kind counts as goods named and captions a photo tile as written. A vague answer, or `skip`, builds at once with
general shop photos and no kinds of goods named.

There is only ever **one** round of questions: an answers stream never sends `questions`.

The service's own questions (`name`, `details`, `kinds`) and the `refused` reason are written in the language
the person writes in, whatever it is: the service's own texts for common languages, otherwise the
Planner's translation of the same sentences, otherwise English. Option values never change with the
language.

When there are questions, the stream sends `chat`, `planning`, then `questions`, and **ends**. Nothing
is built while the chat waits. The person then answers in the same chat:

```json
{"chat_id": "<chat_id>", "answers": {"name": "Padaria Sol", "goal": "order_ahead", "style": "warm and rustic"}}
```

or skips them all (every recommended option is used):

```json
{"chat_id": "<chat_id>", "answers": "skip"}
```

Rules for `answers`:

- Keys are question `id`s of the questions the chat is waiting for; an unknown id is
  `422 validation_error`. A question without an answer gets its `recommended` option.
- A value is 1 to 200 characters: either one of that question's option `value`s, or the person's
  own text when the question has `allow_custom: true` (otherwise `422 validation_error`).
- Sending `answers` to a chat that isn't waiting is `409 not_waiting`. Answering uses the
  questions up: a second `answers` for the same chat is `409 not_waiting`.

Answering starts the build stream (`chat`, `planning`, `plan`, `building`, ...). Unanswered chats are
deleted with the normal chat retention (see "How long chats are kept").

### Limits

All are checked before any LLM call and answered as errors before the stream starts.

- **Build allowance** (per account: new sites and follow-ups, per UTC day, or for the account's life
  for guests; and builds per IP per day): used only when building starts. Showing questions doesn't
  use it. A new chat checks it before planning (so nobody answers questions only to be refused) and
  counts it when building starts. If it ran out in between (another tab), the stream ends with
  `failed` `rate_limited`.
- **Room for a site**: `GET /v1/account` says how many sites the account has and may have. A new site (also the
  answers to its questions, which stay unanswered) when it is full: `403 site_limit`, and nothing is counted or
  reserved. Changes and renames of existing sites still work. A guest who has used all updates: `403 update_limit`.
- **Plans** (`AGENT_PLANS_PER_DAY`, default 20 per account; `AGENT_PLANS_PER_IP_PER_DAY`, default 30
  per IP; per UTC day): every first message of a new chat counts one plan, whether or not it asks
  questions. Over the limit: `429 rate_limited`. With questions turned off, plans aren't counted: the
  build allowance covers every Planner call.
- **Global**: every LLM call (the questions call included) counts toward the service's daily budget;
  when it is spent, `503 busy`.
- **AI credits** (only when `AGENT_CREDITS_URL` and `AGENT_CREDITS_SECRET` are set, see "AI credits"):
  a build, an edit and an answered set of questions each reserve credits with AgenTack before their
  first model call. Refused: `402 no_credits`, `429 too_many_failures` or `503 daily_cap`; no answer from
  AgenTack: `503 credits_unavailable`.
- A rename-only message makes no LLM call and counts toward nothing (it reserves no credits either).

### GET /v1/chats

Query: `limit` (1 to 50, default 20), `cursor` (the `next_cursor` of the previous page). Answer:

```json
{
  "chats": [
    {
      "chat_id": "…",
      "title": "a website for my bakery in Lisbon",
      "created_at": "2026-12-02T10:15:00+00:00",
      "updated_at": "2026-12-02T10:19:30+00:00",
      "site": {"id": "…", "url": "https://padaria-sol.sites.example.com/", "version": 2},
      "build": {"running": false},
      "waiting_for_answers": false
    }
  ],
  "next_cursor": null
}
```

Most recently active first. `title` is the first message, at most 80 characters. `site` is `null`
until something is published. `build` is `{"running": true, "stage": "<last event name>"}` while a
build runs. `next_cursor` is `null` on the last page. A bad `limit` or `cursor` is
`422 validation_error`.

### GET /v1/chats/{chat_id}

```json
{
  "chat_id": "…",
  "created_at": "…",
  "updated_at": "…",
  "messages": [
    {"role": "user", "text": "a website for my bakery", "at": "…"},
    {"role": "service", "text": "A few questions before building.", "at": "…", "questions": ["…Question objects…"]},
    {"role": "user", "text": "Answers: Name: Padaria Sol; Main goal: Order ahead", "at": "…"},
    {"role": "service", "text": "A warm two-page site…", "at": "…", "made_up": ["…MadeUp objects…"], "suggestions": ["…Suggestion objects…"]},
    {"role": "service", "text": "Published version 1: https://padaria-sol.sites.example.com/", "at": "…"}
  ],
  "site": {"id": "…", "url": "…", "version": 1},
  "build": {"running": false},
  "questions": null,
  "draft": null
}
```

- `messages[].role` is `user` or `service`. A service message may also carry `questions` (the
  questions it asked), `made_up` and `suggestions` (the honest summary), or, with `Failed: <code>`, the `reason` of
  the `failed` event when it had one (chats saved before 2026-12-26 have none); nothing else.
- `questions`: the Question objects the chat is waiting for, or `null`.
- `draft`: `{"url", "round"}` for the latest draft of a build that isn't published yet (a fresh
  30-minute preview link each time this is read), or `null`.
- Unknown chat or another account's chat: `404 not_found`.

## Events

`POST /v1/build` answers `Content-Type: text/event-stream` with `Cache-Control: no-cache,
no-transform` and `X-Accel-Buffering: no`. Each event is `event: <name>` and `data: <one JSON
object>`, followed by a blank line. A comment line `: ping` comes after every 15 seconds without
an event; ignore it. Read the stream with `fetch()` (it needs the Authorization header).

The stream ends after `questions`, `published`, `renamed`, `refused` or `failed`. If the connection
drops, the build still runs to the end and is saved: read the chat with `GET /v1/chats/{chat_id}`.

Typical order of a new build without questions (round 0 is the first build, round 1 and 2 are fix
rounds):

```
chat, planning, plan, building, file × n, preview, checking, checks, reviewing, review,
[fixing, file × n, preview, checking, checks, reviewing, review]  (up to 2 fix rounds),
summary, preview (the live URL), published
```

Every event can be the last one sent with `refused` or `failed` instead. A rename sends `chat`,
`renamed`. Events are real progress only: nothing is invented, and no event ever carries a prompt,
model reasoning, a key or token, image data or file contents.

Types: `string`, `integer`, `boolean`, `X[]` (a list of X), or an object defined under "Objects".
"Max length" is the longest a string (or each string of a list) can be; "Max items" is the longest a
list can be. Every field is always present unless "Required" says no.

### `chat`

The chat this stream belongs to: always the first event. Keep `chat_id` for follow-ups and answers.

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `chat_id` | string | 64 | | yes | The chat's id (random, URL-safe). |

### `questions`

The Planner needs answers before building. The stream ends; answer with `answers` (see "Questions").

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `questions` | Question[] | | 3 | yes | 1 to 3 questions. |

### `planning`

The Planner started. No fields.

### `plan`

The plan the site is built from.

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `summary` | string | 300 | | yes | What the site is, in a sentence or two. |
| `pages` | string[] | 60 | 8 | yes | The page titles, home first. |
| `style` | string | 100 | | yes | The look and tone, in a few words. |

### `building`

The Builder started writing the site (round 0). No fields.

### `file`

The Builder started writing a file: sent once per path per round, as soon as its path appears in
the Builder's output. The contents are never sent.

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `path` | string | 200 | | yes | The file's path in the site, e.g. `index.html`, `menu.html`. |
| `round` | integer | | | yes | 0 for the first build, 1 or 2 for a fix round. |

### `preview`

A draft is ready to look at (after each build round), or, right before `published`, the live site.

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `url` | string | 2048 | | yes | A draft preview URL (see "Draft previews"), or the live site's URL. |
| `round` | integer | | | yes | The round the draft comes from; for the live site, the round that was published. |

### `checking`

The code checks started (AgenTack's upload rules, links, the sandbox rules). No fields.

### `checks`

The result of the code checks. An empty list means they all passed. Otherwise it holds one plain progress line
in the person's language ("Fixing a few details…"): the problems themselves (file names, CSS, line numbers) go to
the Builder and the log, never to the person.

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `problems` | string[] | 160 | 5 | yes | Empty when all passed, else one plain progress line to show. |

### `reviewing`

The Reviewer started. No fields.

### `review`

The Reviewer's result. An empty list means it approved the site. Otherwise it holds one plain progress line in the
person's language ("Fixing a few details…"); the Reviewer's own notes go to the Builder and the log, never to the
person.

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `issues` | string[] | 160 | 5 | yes | Empty when approved, else one plain progress line to show. |
| `round` | integer | | | yes | The round that was reviewed. |

### `fixing`

A fix round started.

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `n_issues` | integer | | | yes | How many problems the round fixes. |
| `round` | integer | | | yes | 1 or 2. |

### `summary`

The honest summary of what was built, sent right before `published`. It is also saved as a service
message of the chat.

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `text` | string | 400 | | yes | What the site has, in plain words. On a site we built it may end with a sentence, in the page's language, naming up to five details still missing that the person can send next. When visitors should reply, book or order but no contact was given, it says that the site has no way to do so yet. A fact the person gave that could not be put on the site is named first ("Not on the site yet: …"). |
| `made_up` | MadeUp[] | | 30 | yes | Everything the Builder invented (name, address, hours, prices, people, quotes, ...). Empty only when nothing was. |
| `suggestions` | Suggestion[] | | 3 | yes | Ready follow-up messages, e.g. "Add real shop details". For a missing contact or address the first ones are the service's own ("Add a contact"): their `message` ends with a colon, for the person to finish before sending. For a fact that is not on the site yet the first one is "Add what's missing", with the whole message ready to send. |

### `published`

The site is live. The stream ends.

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `url` | string | 2048 | | yes | The live site, from AgenTack's answer. |
| `site_id` | string | 200 | | yes | AgenTack's site id. |
| `version` | integer | | | yes | 1 for a new site, then one more per follow-up. |

### `renamed`

A rename-only message changed the site's address. The stream ends.

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `url` | string | 2048 | | yes | The site's new URL. |
| `site_id` | string | 200 | | yes | AgenTack's site id. |
| `name` | string | 30 | | yes | The new name. |

### `refused`

The request can't be built (impersonation, collecting credentials, a scam), or a change would have harmed the live
site: it lost a fact, page, section or text of the owner's the person didn't ask to lose, or had a serious fault the live site doesn't have.
`reason` says which in the person's language; the live site stays as it is, and no AI credits are charged. Nothing is
published and any draft of this chat is deleted at once. The stream ends.

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `reason` | string | 300 | | yes | A short, polite reason for the person. |

### `failed`

The build stopped. The stream ends.

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `code` | string | 64 | | yes | See "Failure codes". |
| `status` | integer | | | no | AgenTack's HTTP status, when AgenTack refused the upload. |
| `problems` | string[] | 160 | 5 | no | Not sent any more: a new site is published with what is left (only safety and AgenTack's own rules stop it); a change that would harm a live site ends with `refused`. |
| `reason` | string | 500 | | no | Why the upload was refused, in AgenTack's own words (English, may name a file and end with an upgrade link), or, with `trial_limit` and `upload_rules` without a `status`, in this service's. Plain text: escape it. |

### Objects

#### `Question`

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `id` | string | 30 | | yes | Lowercase letters, digits and `_`, starting with a letter; unique in the chat. The key in `answers`. |
| `text` | string | 120 | | yes | The question. |
| `options` | Option[] | | 4 | yes | 2 to 4 options. |
| `recommended` | string | 60 | | yes | The `value` of the recommended option (always one of `options`). |
| `allow_custom` | boolean | | | yes | Whether the person may write their own answer instead. |

#### `Option`

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `value` | string | 60 | | yes | What to send back in `answers`. |
| `label` | string | 60 | | yes | The button text. |
| `description` | string | 160 | | yes | One line under the label (may be empty). |

#### `MadeUp`

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `what` | string | 60 | | yes | What kind of detail, e.g. "Opening hours". |
| `value` | string | 200 | | yes | The invented value as it appears on the site. |

#### `Suggestion`

| Field | Type | Max length | Max items | Required | Meaning |
| --- | --- | --- | --- | --- | --- |
| `label` | string | 40 | | yes | The button text, e.g. "Add real shop details". |
| `message` | string | 200 | | yes | The follow-up message to send (the person may edit it first). |

### Failure codes

`failed.code` is one of: `quota_exhausted` (the LLM provider's quota), `llm_timeout`,
`llm_unreachable`, `llm_invalid_output`, `llm_http_<status>`, `rate_limited` (the build allowance ran
out between planning and building), `internal_error`, `shutdown`
(the service restarted mid-build),
`site_limit` (the account got its last site while this one was being built), `update_limit` (the same for a guest's
updates), `trial_limit` without a `status` (a guest or Free site still broke AgenTack's upload rules after the last fix
round, so it was not sent; `upload_rules` for a paid account), or AgenTack's own code when it refused the upload (for
example `trial_limit`, `validation_error`, `site_changed`, `agentack_timeout`, `agentack_unreachable`; then `status` is set).
Whenever AgenTack says why, `reason` holds its sentence.
`site_changed` (`status` 409): the site was changed while this build ran, so nothing was published and no AI credits
are charged; it isn't tried again. `reason` says so in this service's words and asks to send the message again.

## Usage totals

`GET /v1/admin/usage` is for AgenTack's admin pages. Only the accounts in `AGENT_ADMIN_OPERATORS` get an
answer; everyone else, and everyone while it is empty, gets `404`.

| Query | Type | Rules |
| --- | --- | --- |
| `days` | integer | 1 to 366, default 30: how far back to add up. |
| `account_id` | string | Optional: only this AgenTack account. |

```json
{"since": "2026-11-21T10:15:00+00:00",
 "totals": {"new": {"builds": 1, "calls": 6, "input": 38836, "output": 10815, "cache_read": 0,
                    "cache_write": 0, "unpriced_builds": 0, "cost_usd": 0.2143}},
 "accounts": [{"account": "<hash>", "kinds": {"new": {}}}]}
```

`totals` and each account's `kinds` have the keys `new` and `follow_up`, each only when it has something;
every entry has the fields shown for `new` above. `accounts` holds the 100 accounts that cost the most,
dearest first. `account` is this service's hash of the account id, not the id: to name an account, ask with
`account_id`. A build is one run of the models: a new chat's questions and the build after the answers are two.
`cost_usd` is an estimate from list prices; builds in `unpriced_builds` used a model without a price and
are partly or wholly missing from it.

## AI credits

Off unless **both** `AGENT_CREDITS_URL` and `AGENT_CREDITS_SECRET` are set (one without the other, or a
URL that is not an internal address, stops the service from starting). Off: no calls to AgenTack and no
change in behaviour. On, AgenTack keeps the balances; this service asks it before a run calls a model and
tells it how the run ended. Nothing the browser sends reaches these calls.

| Setting | Value |
| --- | --- |
| `AGENT_CREDITS_URL` | AgenTack's internal app on the Docker network, e.g. `http://api:8002` (this container must share that network; never a public address). An `http(s)` origin without path, user or query; a public IP address is refused. |
| `AGENT_CREDITS_SECRET` | The Bearer for it: the same value as AgenTack's `AGENTACK_CREDITS_SECRET`, at least 32 characters. Never logged. |

**Reserve.** `POST /v1/build` reserves once per run, after the credential and this service's own limits
(`rate_limited`, `busy`) and before the chat is saved or any model call (the Planner's questions call
included): `POST {AGENT_CREDITS_URL}/internal/v1/credits/reserve` with
`{"account_id", "request_id", "action"}`. `account_id` is the one `GET /v1/account` returned for the
caller's credential; `request_id` is a new random 32-character id for each run; `action` is `"edit"` when the
chat already has a published site, else `"build"`. Answering questions is a new run with a new reservation.
A rename-only message makes no model call and reserves nothing. The calls have a 5 second timeout, are
never redirected and carry `Authorization: Bearer <secret>`.

| AgenTack answers | The build route answers |
| --- | --- |
| `200 {"allowed": true}` | the stream starts |
| `402 no_credits`, `429 too_many_failures`, `503 daily_cap` | the same status, code and message (and `Retry-After` when AgenTack sends one), no stream, no model call, nothing saved; the build allowance counted for the attempt is given back |
| `404 unknown_account` | `401 unauthorized` |
| anything else: a timeout, a connection error, `401`, `5xx`, a redirect, a refusal whose code doesn't fit its status, `200` without `allowed: true`, a body that isn't JSON | `503 credits_unavailable` (`Retry-After: 60`): no build without an answer |

**Settle.** Every reservation is settled once, when the run ends, even if the browser left:
`POST {AGENT_CREDITS_URL}/internal/v1/credits/settle` with `{"request_id", "outcome", "cost_usd"}`.

| How the run ended | `outcome` |
| --- | --- |
| a new site or a change was published (`published`) | `charged` |
| the stream ended with `questions` (or a rename only) | `questions` (nothing is charged) |
| `refused` or `failed`, a crash, a request that failed after reserving | `failed` |
| cut short by shutdown, or the run's thread was stopped | `cancelled` |

`cost_usd` is the run's model cost in US dollars, from the same token counts and list prices as "Usage
totals", for every outcome: `0` when no model was called, left out when a model has no price (and for a
run cut short by shutdown). A settlement that can't be sent is kept in the database and retried with
backoff (30 s, doubling to 10 min), also after a restart, for up to an hour; a `400`, `404`, `409`, `410` or
`422` answer is not retried. AgenTack gives an unsettled reservation back after 15 minutes, so a delivery
that is never reported is free.

## Sites without a chat

A site has no chat when it was uploaded, made with another tool, or its chat was deleted. Its owner can start one:

1. `GET /v1/sites/{site_id}/chat` says what there is. It changes nothing and counts toward nothing, but reads the live
   site when there is no chat: ask once when the page opens, not in a loop. `Cache-Control: no-store`.

   ```json
   {"chat_id": null, "can_start": true, "reason": null, "message": null}
   ```

   - `chat_id`: the account's most recently active chat for the site. Open it as usual; `can_start` is then `false`.
   - `can_start: true`: no chat, and the first message can start one.
   - `can_start: false` with a `reason`: the AI can't change this site; `message` says why in plain English.
   - Errors: `404 not_found` (no such site, or another account's), `502 agentack_unavailable`, `401 unauthorized`.
2. `POST /v1/build` with `{"message": "...", "site_id": "..."}` (and `images`, if any) starts the chat with that message.
   It is a normal change: the same owner check, allowance of changes, AI credits (`edit`) and stream as a message in a
   chat that has a site. It never asks questions and it updates that site, never makes a new one. The first event,
   `chat`, has the new `chat_id`: send it with the next message, without `site_id`. A `call it <name>` message renames.

The chat is saved with the first message, also when that change is refused or fails. If the site has a chat already, the
message goes to that chat. While a change to the site runs, another one is `409 build_running`.

What the chat knows is only the live site. Prices, numbers, emails and link targets on it stay unless a message asks to
change them. On a site this service didn't build, scripts and data files also stay untouched (unless a message names the
file), its fonts stay, and the AI changes only the places it needs to.

A site the AI can't work on is `422 site_not_supported` with one of these `reason`s, before anything is counted or charged:

| `reason` | The site | A way on for the owner |
| --- | --- | --- |
| `too_many_files` | has more files than the account may upload | remove files, or a bigger plan |
| `too_large` | is bigger in all, or has a bigger file, than the account may upload with AI | smaller pictures, or a bigger plan |
| `scripts_or_forms` | guest and Free accounts: has JavaScript, a form, an iframe or another thing those sites may not hold | Pro |
| `file_type` | has a file type the account may not upload (a video on a Free account) | remove it, or Pro |
| `encoding` | has pages or stylesheets that aren't UTF-8 | upload them again as UTF-8 |
| `too_much_text` | wasn't built here and has over 200,000 bytes of HTML and CSS | edit by hand or upload |
| `script_app` | wasn't built here and has almost no words in its HTML: a script writes the pages (a React or Vue app) | change it where it was made, and upload |
| `not_supported` | breaks another upload rule | edit by hand or upload |

## How long chats are kept

- **A chat with a site** is kept as long as the site is on AgenTack, whatever its age.
- **When the site or the account is deleted**, its chats are deleted 12 to 13 hours later (drafts too).
- **A chat without a site** is deleted after `AGENT_CHAT_RETENTION_DAYS` (default 30) days without activity, or with its
  account.

This service has no key of its own, so AgenTack tells it what was deleted. Every hour, and at startup, it asks AgenTack's
internal app, with the secret and address of "AI credits":
`POST {AGENT_CREDITS_URL}/internal/v1/sites/status` with `{"site_ids": ["...", ...]}` (0 to 200 ids; more go in further
requests). The answer is `200 {"sites": {"<id>": "live" | "deleted" | "expired" | "unknown"}, "deleted_accounts": ["acct_..."]}`.
`expired` is a guest site that AgenTack's own clean-up removed; an AgenTack that never says it is fine too.

A wrong answer must not cost anyone their chat (`agent/deletions.py`):

- **Only `deleted` and `expired` count.** `unknown`, or an id missing from `sites`, is not deleted. An error, a timeout, a `404` from an
  AgenTack without the route, another word or an id that wasn't asked about changes nothing at all.
- **Twice, at least 12 hours apart.** The first report is kept in the database. `live`, `unknown` or a missing id in between
  starts the wait again; a check without an answer doesn't.
- **The brake.** A check that would delete more than 10 chats, or more than 20% of all chats with a site, deletes none and
  logs the error `retention.blocked`. `expired` sites are left out of both numbers (many guest sites go every day), but
  they wait too while a check is blocked. One account per check may go over it, if AgenTack named the account itself as deleted
  as well as each of its sites, both twice. An account called deleted that still has a live site is ignored
  (`retention.contradiction`). What the brake holds back waits for the operator (deploy/RUNBOOK.md, step 8).

Without the credits settings no chat with a site is ever deleted.

Sites deleted before AgenTack kept a record of deletions stay `unknown`, and so do their chats. The operator clears those
once, by hand and by chat id (deploy/RUNBOOK.md, step 8); nothing does it by itself.

## Draft previews

After each build round the service keeps that round's files as the chat's **draft** and sends
`preview` with a URL like:

```
https://build.example.com/preview/<token>/index.html
```

- **The token** is an HMAC-SHA256 (with `AGENT_HASH_SECRET`) of the chat id, the round and an expiry
  time. It is unguessable, valid for **30 minutes**, and only for that chat's draft of that round:
  after a newer round, or once the draft is deleted, it answers `404`. Treat the URL as a secret for
  the person: anyone with it can see the draft while it is valid.
- **Load it only in an iframe** on the `/build` page: `<iframe src="<url>" sandbox="allow-scripts
  allow-forms allow-popups">`. Relative links inside the draft (`about.html`, `styles.css`,
  `images/logo.webp`) work in the frame.
- **Not outside a frame:** a request a browser marks as a page load of its own (`Sec-Fetch-Dest`
  `document`, or anything other than `iframe` and a page's sub-resources such as `style`, `script`,
  `image`, `font`) is `403 forbidden`, so a draft can't be shared as free hosting.
- **Headers:** `Content-Type` from the extension; `Content-Security-Policy: sandbox allow-scripts
  allow-forms allow-popups; frame-ancestors <AGENT_ALLOWED_ORIGIN>` (`'none'` when that is empty);
  `X-Robots-Tag: noindex, nofollow`; `Cache-Control: no-store`; `X-Content-Type-Options: nosniff`;
  `Referrer-Policy: no-referrer`.
- **Paths:** `{path}` is a file of the draft; an empty path or one ending in `/` means `index.html`
  in that folder. Only AgenTack's extensions are served (`html css js svg png jpg jpeg webp gif avif
  ico woff2 woff ttf otf mp4 webm txt json`); anything else is `404`.
- **Refusals:** when the Planner or the Reviewer refuses, the chat's draft is deleted at once and
  every token for it stops working.
- **After publishing**, the draft is deleted and the last `preview` carries the live site's URL
  instead (open it in a new tab: the live site has its own rules for frames).
- `GET /v1/chats/{chat_id}` returns a fresh preview link for the current draft as `draft`.

## Lead searches

Finds small businesses in OpenStreetMap, by default those without a website, as sales leads. **Operator-only:**
these routes exist only while `AGENT_LEADS_ENABLED=true`, and only for the AgenTack accounts listed in
`AGENT_LEADS_OPERATORS`. Everyone else, and everyone while the feature is off, gets `404 not_found`
(also for a bad body), so the routes don't show that they exist.

A search runs in the background for up to `AGENT_LEADS_MAX_SECONDS` (default 900), much longer than
Cloudflare allows a request to stay open, so nothing streams: start it, then poll its status.

### Categories

`GET /v1/leads/categories` (`Cache-Control: no-store`) lists everything a search can ask for:

```json
{"categories": [{"id": "barber", "label": "hairdresser/barber", "synonyms": ["barbershop", "hairdresser", "hair salon"]}]}
```

A request may name up to 6, by label or synonym. One that fits none fails with `not_understood`, whose
`error.message` points to this route.

### Start

`POST /v1/leads/jobs` with `{"request": "barbershops in Austin without a website"}` (3 to 500
characters, no other fields) answers `202`:

```json
{"job_id": "...", "status": "queued", "status_url": "https://build.example.com/v1/leads/jobs/..."}
```

Limits, checked before it starts: one search at a time (`AGENT_LEADS_MAX_CONCURRENT`; otherwise `503 busy`
with `Retry-After: 60`); `AGENT_LEADS_JOBS_PER_DAY` per account per UTC day (`429 rate_limited`); and the
lead finder's own daily LLM budget, `AGENT_LEADS_DAILY_LLM_CALLS` (`503 busy`), separate from the builds'
budget. The service restarting: `503 busy`.

### What happens

1. **understanding**: one model call turns the request into a place (the words as written in the
   request), categories from a fixed list (`agent/leads/categories.py`) and a website filter. Anything it
   can't express is listed in `ignored`, never searched.
2. **locating**: the place is looked up with OpenStreetMap's geocoder (Nominatim), at most once per
   second. A place larger than `LEADS_MAX_AREA_KM` (default 60 km) is refused; a small one (a ZIP code,
   an address) is searched within `LEADS_RADIUS_KM` (default 5 km).
3. **searching_osm**: one Overpass query for every named business of those categories there. Busy servers
   are retried with backoff, then the next mirror.
4. **checking_websites** (only with `LEADS_CHECK_WEBSITES=true`): up to `LEADS_MAX_WEBSITE_CHECKS`
   websites from OpenStreetMap are requested once each, under the URL rules below.
5. **writing**: the CSV.

Every row comes from OpenStreetMap; the model never adds a business or a detail.

Rows are ordered by `contact_score` (most ways to reach the business first), then name; the row limit
keeps the first ones.

### Status

`GET /v1/leads/jobs/{job_id}` (`Cache-Control: no-store`):

| Field | Type | Meaning |
| --- | --- | --- |
| `job_id` | string | |
| `status` | string | `queued`, `running`, `done` or `failed` |
| `stage` | string or null | while running: one of the stages above |
| `created_at`, `finished_at` | time or null | |
| `expires_at` | time or null | when the search and its CSV are deleted (`AGENT_LEADS_RETENTION_HOURS`, default 24, after it finished) |
| `searched` | string or null | how the request was understood, e.g. `Searched: hairdresser/barber in Austin, Travis County, Texas, United States · no website · OpenStreetMap` |
| `ignored` | list of strings | parts of the request that were not searched |
| `notes` | list of strings | e.g. several places matched, more matches than the row limit |
| `counts` | object | `osm_elements`, `rows`, `websites_checked` once known |
| `error` | object or null | `{"code", "message"}` when `failed` |
| `csv_url` | string or null | once `done` |

`GET /v1/leads/jobs` returns `{"jobs": [...]}`, the same objects, newest first.

### Failure codes

`error.code` is one of: `not_understood` (no category on the list fits), `no_place` (the request names no
place), `place_not_found`, `area_too_large`, `geocode_unavailable`, `osm_unavailable` (no Overpass server
answered in time), `too_long` (over `AGENT_LEADS_MAX_SECONDS`), `shutdown` (the service stopped mid-search),
`internal_error`, or the model's: `quota_exhausted`, `llm_timeout`, `llm_unreachable`,
`llm_invalid_output`, `llm_http_<status>`.

### The CSV

`GET /v1/leads/jobs/{job_id}/csv`: `text/csv; charset=utf-8`, `Content-Disposition: attachment`,
`Cache-Control: no-store`. Before it is done, or for a failed search: `409 not_ready`. UTF-8 with a byte
order mark, CRLF line endings, one header row:

| Column | Content |
| --- | --- |
| `name` | the business's name in OpenStreetMap |
| `category` | the category's label, e.g. `hairdresser/barber` |
| `source` | `OpenStreetMap` |
| `link` | its page on OpenStreetMap's website: `/node/<id>`, `/way/<id>` or `/relation/<id>` there |
| `address_or_area` | from its `addr:*` tags; empty if it has none |
| `phone`, `email` | from its tags, only when OpenStreetMap has them |
| `website_status` | `none_in_osm` (no website tag in OpenStreetMap: not proof that it has no website, as OpenStreetMap's coverage of small businesses is patchy), `link_in_bio_only` (only a social profile tag), `has_site` |
| `website` | the website, or the social profile for `link_in_bio_only` |
| `website_check` | `reachable`, `broken` (404, 410, 5xx), `unreachable` or `refused` (not allowed by the URL rules); empty if not checked |
| `opening_hours` | OpenStreetMap's `opening_hours` value, as written there |
| `attribution` | `© OpenStreetMap contributors, ODbL 1.0` |
| `phone_e164` | the first valid number of `phone`, else of `mobile`, as E.164 (`+` and digits). A number written without a country code is read in the searched place's country; empty if it isn't valid |
| `mobile`, `whatsapp` | from the `mobile` / `whatsapp` tags (or `contact:` ones), as written |
| `facebook`, `instagram` | from those tags, or the website tag when it points there; a URL or a handle, as written |
| `contact_score` | 0 to 5: one point each for a phone or mobile, email, WhatsApp, Facebook, Instagram |
| `contact_source` | `osm`, or empty when `contact_score` is 0 |

New columns are added at the end, so read columns by their header name.

Cells that start with `=`, `+`, `-`, `@`, a tab or a carriage return get a leading `'`, so nothing runs as a
formula (a phone number like `+1 512 ...` shows as `'+1 512 ...`). Lists and objects are JSON.

Data from OpenStreetMap is © OpenStreetMap contributors under the Open Database License: keep the
attribution with it, and sharing the data outside the company has share-alike terms.

### URL rules

A URL from a request or from data (in v1: a website tag) is fetched only if it is http or https on port
80 or 443, with no user or password, and every address its host resolves to is public (no loopback,
private, link-local such as 169.254.169.254, shared, multicast or reserved address, also inside IPv6). The
connection goes to the address that was checked; every redirect (at most 3) is checked again; a response
is cut off after 256 KiB and 10 seconds in all.

## Errors

Before the stream starts (and for the lead search routes):

| Status | Code | When |
| --- | --- | --- |
| 401 | `unauthorized` | No credential, one over 512 characters, or AgenTack says it is invalid or expired (`WWW-Authenticate: Bearer`). |
| 402 | `no_credits` | AI credits are on and AgenTack says the account has none (see "AI credits"). |
| 403 | `guest_builds_off` | A guest (trial) credential while guest builds are off. |
| 403 | `site_limit` | A new site for an account that has as many as it may have. Nothing was started. |
| 403 | `update_limit` | A change by a guest who has used all site updates. Nothing was started. |
| 403 | `forbidden` | `GET /preview/...` outside a frame. |
| 404 | `not_found` | Unknown chat, another account's chat, a site that is gone or another account's, or a preview token that is invalid, expired, for another round, or deleted. Every lead search route for anyone but an operator, or while the lead finder is off; another operator's lead search. |
| 409 | `build_running` | This chat, or its site, already has a build running. |
| 409 | `not_waiting` | `answers` for a chat that isn't waiting for answers. |
| 409 | `not_ready` | The CSV of a lead search that is still running or failed. |
| 413 | `payload_too_large` | The request body is over 8 MiB. |
| 422 | `validation_error` | A bad body (fields, lengths, `answers`), or a bad `limit` / `cursor`. |
| 422 | `site_not_supported` | The AI can't change this site; `reason` says why (see "Sites without a chat"). Nothing was counted or charged. |
| 422 | `image_invalid` | An image that isn't PNG, JPEG or WebP by its bytes, isn't valid base64, or is over 40 megapixels. |
| 422 | `image_too_large` | The images can't be made small enough for the account's limits. |
| 429 | `rate_limited` | The account's or IP's build allowance or plan limit, or the daily lead searches; `Retry-After` (seconds) for daily limits. |
| 429 | `too_many_failures` | AI credits are on and AgenTack refuses the account for now because of too many failed runs. |
| 502 | `agentack_unavailable` | AgenTack couldn't be reached to check the credential, or returned no account id, or no upload limits for a guest or Free account; or the live site couldn't be read for a change. |
| 503 | `daily_cap` | AI credits are on and AgenTack's daily cap for credits is reached. |
| 503 | `credits_unavailable` | AI credits are on and AgenTack's credits app gave no usable answer; nothing was built (`Retry-After`). |
| 503 | `busy` | The service runs its maximum number of builds (or lead searches), is restarting, or spent its daily LLM budget (or the lead finder's) (`Retry-After`). |

Inside the stream, problems arrive as `refused` or `failed` (see "Events").
