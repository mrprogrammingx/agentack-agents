# Runbook: agentack-agents next to AgenTack

**Internal only until Milestone 4.** The service listens on `127.0.0.1:8100` on the server and nowhere
else: no public address, no tunnel route. It becomes public in Milestone 4, together with the chat page.

Assumes a server where AgenTack already runs from `/opt/agentack` with Docker Compose. Placeholders:
`/opt/agentack-agents` for this repo, `<git-host>` and `<owner>` for where the repo lives, `example.com`
for any domain.

## 1. Clone with a read-only deploy key

```bash
ssh-keygen -t ed25519 -N "" -C "agentack-agents deploy" -f ~/.ssh/agentack_agents_deploy
cat ~/.ssh/agentack_agents_deploy.pub
```

Add the printed public key to the repository as a **read-only** deploy key (no write access). Then:

```bash
sudo mkdir -p /opt/agentack-agents && sudo chown "$USER" /opt/agentack-agents
GIT_SSH_COMMAND="ssh -i ~/.ssh/agentack_agents_deploy -o IdentitiesOnly=yes" \
  git clone git@<git-host>:<owner>/agentack-agents.git /opt/agentack-agents
cd /opt/agentack-agents
git config core.sshCommand "ssh -i ~/.ssh/agentack_agents_deploy -o IdentitiesOnly=yes"
```

## 2. Create .env

```bash
cp .env.example .env
chmod 600 .env
openssl rand -hex 32   # for AGENT_HASH_SECRET
openssl rand -hex 32   # for AGENT_IP_HASH_SALT (a different value)
```

Edit `.env`:

- `AGENTACK_API_BASE_URL=http://api:8000`: AgenTack's API over the Docker network, never the internet.
- `AGENT_HASH_SECRET`, `AGENT_IP_HASH_SALT`: the two values above (at least 32 characters each). Keep them:
  changing them orphans every chat and counter.
- `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL_PLANNER`, `LLM_MODEL_BUILDER`, `LLM_MODEL_REVIEWER`.
- `AGENT_GUEST_BUILDS=false`: leave it off (README "Data").
- Limits, `AGENT_DAILY_LLM_CALLS` and `AGENT_SHUTDOWN_GRACE_SECONDS` as wanted (positive whole numbers).

The service refuses to start, with one line naming the setting, if any of this is missing or invalid.

## 3. AgenTack key for the service: not needed

The service never uses a key of its own: every request brings the person's own AgenTack key, which is
checked with `GET /v1/account` and never stored. Leave `AGENTACK_API_KEY` empty on the server. (It is only
for running the CLI.)

## 4. Join AgenTack's network

```bash
docker network ls
```

Pick AgenTack's network (with AgenTack's own compose file it is `agentack_net`) and set it in `.env`:

```bash
AGENT_DOCKER_NETWORK=agentack_net
```

## 5. Start

```bash
docker compose up -d --build --wait
```

`--wait` returns once the healthcheck passes. One container, one uvicorn worker, the SQLite database in the
named volume `agentack-agents_agent_data`.

## 6. Check

On the server:

```bash
curl -s 127.0.0.1:8100/healthz
```

Expect `{"status":"ok"}`. Check that the service can reach AgenTack's API over the network:

```bash
docker compose exec agents python -c "import urllib.request; print(urllib.request.urlopen('http://api:8000/v1/healthz', timeout=5).read())"
```

Then one streamed build with a **test** key (a standard key you own; the site it makes is real and public).
`read -rs` keeps the key out of the shell history:

```bash
read -rs KEY
curl -N http://127.0.0.1:8100/v1/build -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" -d '{"message": "a one-page website for a flower shop", "chat_id": null}'
```

Expect `event: chat`, then `planning`, `building`, `checking`, `reviewing` (maybe `fixing`), a `: ping`
every 15 seconds, and `published` with the URL, after 3 to 6 minutes. Delete the test site afterwards from
the AgenTack dashboard.

## 7. Update

```bash
cd /opt/agentack-agents
git pull --ff-only
docker compose up -d --build --wait
```

Replacing the container stops the old one gracefully: no new builds, running builds finish for up to
`AGENT_SHUTDOWN_GRACE_SECONDS` (default 300). A build still running after that is saved to its chat as
`failed(shutdown)`. To avoid waiting, update when no build is running (`docker compose logs` shows
`build.start` and `build.end`).

## 8. Logs, backup, stop

Logs (stage names, timings, token counts, error codes and chat ids only; no access log):

```bash
docker compose logs -f agents
```

Backup: copy the database with SQLite's online backup (safe while the service runs; the same as
`sqlite3 .backup`), streamed out of the container:

```bash
docker compose exec -T agents python -c "import sqlite3, sys; src = sqlite3.connect('/data/agentack-agents.sqlite3'); dst = sqlite3.connect('/tmp/backup.sqlite3'); src.backup(dst); dst.close(); sys.stdout.buffer.write(open('/tmp/backup.sqlite3', 'rb').read())" > agentack-agents-$(date +%F).sqlite3
```

Or stop first and copy the file: `docker compose stop`, then
`docker run --rm -v agentack-agents_agent_data:/data -v "$PWD":/out busybox cp /data/agentack-agents.sqlite3 /out/`,
then `docker compose start`. The backup holds people's messages and site files: keep it private, and delete it
after the retention period.

Stop:

```bash
docker compose stop   # graceful; waits for running builds up to the grace period
docker compose down   # also removes the container; the data volume stays
```

`docker compose down -v` also deletes the volume, which means all chats. Only do that on purpose.
