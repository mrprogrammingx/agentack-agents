# Runbook: agentack-agents next to AgenTack

The service's host port is `127.0.0.1:8100`, for checks on the server only. The public address is a route
in **AgenTack's** Cloudflare Tunnel: AgenTack's `cloudflared` container reaches this service over AgenTack's
Docker network at `http://agentack-agents:8100`. Steps 1 to 8 set the service up; step 9 makes it public for
AgenTack's `/build` page.

Assumes a server where AgenTack already runs from `/opt/agentack` with Docker Compose and its Cloudflare
Tunnel (AgenTack's `deploy/RUNBOOK.md`). Placeholders: `/opt/agentack-agents` for this repo, `<git-host>`
and `<owner>` for where the repo lives, `www.example.com` for AgenTack's product host (where `/build` runs),
`build.example.com` for this service's public host, `<product-domain>` for their zone (`example.com`).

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
- `AGENT_CLIENT_IP_HEADER=CF-Connecting-IP`: the visitor's IP, set by Cloudflare. Correct only because the
  tunnel is the only way in from outside.
- `AGENT_ALLOWED_ORIGIN=https://www.example.com`: AgenTack's product origin, where its `/build` page runs
  (scheme and host only: no path, no trailing slash).
- `AGENT_SSE_PING_SECONDS=15`: keep the default (it must stay under Cloudflare's 100 s idle limit).
- `AGENT_PUBLIC_URL=https://build.example.com`: this service's public address, used in draft preview links
  (no trailing slash). Without it the links would carry the tunnel's internal address.
- `AGENT_PLANS_PER_DAY=20`, `AGENT_PLANS_PER_IP_PER_DAY=30`: how many new chats (the Planner's first call,
  which may only ask questions) an account and an IP may start per UTC day.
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
within 30 days: it still holds the chats of sites and accounts deleted since.

`retention.blocked` in the logs: AgenTack called so many sites deleted at once that no chat was deleted (docs/API.md, "How
long chats are kept"). It repeats every hour until AgenTack's answer changes or you let the batch go. Look at what is
waiting, and check on AgenTack that those sites really are gone:

```bash
docker compose exec -T agents python -m agent.deletions
```

Only if they are, let them go with the next hourly check:

```bash
docker compose exec -T agents python -m agent.deletions --approve
```

Once, after the first AgenTack release with `/internal/v1/sites/status`: chats of sites deleted before it are never deleted
by themselves (AgenTack calls those sites `unknown`). List them. It changes nothing and shows only the chat id, the site
address and the last activity:

```bash
docker compose exec -T agents python -m agent.deletions --list-unknown
```

The last line counts all sites: most must be `live`, else AgenTack answers from the wrong database; stop there. Check each
site in AgenTack's admin pages (an address alone proves little: the site may have been renamed, or its name taken by
another). Take a backup, then delete the ones you name, with the `=` sign and commas:

```bash
docker compose exec -T agents python -m agent.deletions --delete-unknown=CHAT_ID_1,CHAT_ID_2
```

It asks AgenTack again, and deletes none if one of them isn't the chat of an unknown site. Only the backup undoes it.

Stop:

```bash
docker compose stop   # graceful; waits for running builds up to the grace period
docker compose down   # also removes the container; the data volume stays
```

`docker compose down -v` also deletes the volume, which means all chats. Only do that on purpose.

## 9. Go public: the tunnel route for the build host (Milestone 4)

Order: AgenTack first (it must return `account_id` and issue the `ap_bt_` tokens), then this service, then
the route. Nothing is public until the route exists, and deleting the route takes it offline again.

### 9a. Check AgenTack

After AgenTack's own update, check that `GET /v1/account` returns `account_id`, from inside this service's
container and with a key you own (`-e KEY` passes the variable without putting it on the command line;
only `True` or `False` is printed):

```bash
read -rs KEY; export KEY
docker compose exec -e KEY agents python -c "import json, os, urllib.request; r = urllib.request.Request('http://api:8000/v1/account', headers={'Authorization': 'Bearer ' + os.environ['KEY']}); print('account_id' in json.load(urllib.request.urlopen(r, timeout=5)))"
unset KEY
```

Expect `True`. With `False`, stop: every build and chat read would answer `502 agentack_unavailable`.

### 9b. Update this service and its .env

```bash
cd /opt/agentack-agents
git pull --ff-only
```

In `.env`, add or change exactly these lines (step 2 explains each):

```bash
AGENT_CLIENT_IP_HEADER=CF-Connecting-IP
AGENT_ALLOWED_ORIGIN=https://www.example.com
AGENT_GUEST_BUILDS=false
AGENT_SSE_PING_SECONDS=15
```

```bash
docker compose up -d --build --wait
docker compose logs agents | grep store.migrated
```

The first start on a Milestone 3 database prints `store.migrated version=1 chats_deleted=N`: chats were owned
by key, are now owned by account, and the old test chats are deleted once (README "Data"). Usage counters
per IP and the daily LLM-call count are kept.

Check that the tunnel's network can reach the service by its alias (the same path `cloudflared` takes):

```bash
docker run --rm --network agentack_net busybox wget -qO- http://agentack-agents:8100/healthz
```

Expect `{"status":"ok"}` (use your `AGENT_DOCKER_NETWORK` if it isn't `agentack_net`).

### 9c. Add the route in Cloudflare

1. Cloudflare dashboard → **Zero Trust** → **Networks** → **Tunnels** → `agentack` (AgenTack's tunnel) →
   **Public hostnames** (newer dashboards: **Published application routes**) → **Add**.
2. Subdomain `build`, domain `<product-domain>` (check the dropdown: the form offers every zone of the
   account), path empty.
3. Service type **HTTP**, URL `agentack-agents:8100` (the full service URL is
   `http://agentack-agents:8100`): the Docker network alias, never a public hostname or the server's IP.
4. Leave **Additional application settings** as they are: no HTTP Host Header, no Access application on this
   host (an Access login in front would block the page's CORS preflight; the service checks every request
   with AgenTack itself).
5. Save. Cloudflare creates the DNS record for `build.example.com` (type `Tunnel`); if a record already
   exists, allow it to be replaced.

Zone settings that would break the stream or the page's calls, for `build.example.com` only:

- **Caching → Cache Rules:** no rule may cache this host. (Cloudflare doesn't cache `POST` or
  `text/event-stream` by default; a "cache everything" rule would.)
- **Security:** if Under Attack mode, a managed challenge or Bot Fight Mode applies to the whole zone, skip
  it for this host: a challenge page answers the page's `fetch` with HTML, and the build fails.

### 9d. Check from outside

From any computer:

```bash
curl -s https://build.example.com/healthz
```

Expect `{"status":"ok"}`. The CORS preflight the `/build` page sends:

```bash
curl -s -o /dev/null -D - -X OPTIONS https://build.example.com/v1/build -H "Origin: https://www.example.com" -H "Access-Control-Request-Method: POST" -H "Access-Control-Request-Headers: authorization, content-type"
```

Expect `200`, `access-control-allow-origin: https://www.example.com` and `authorization` and `content-type` in
`access-control-allow-headers`. The same request with `-H "Origin: https://other.example.net"` gets `400` and
no `access-control-allow-origin`.

The stream through Cloudflare, with a key you own (the site it makes is real; delete it afterwards):

```bash
read -rs KEY
curl -N https://build.example.com/v1/build -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" -d '{"message": "a one-page website for a flower shop", "chat_id": null}'
```

Expect `event: chat` at once, then the stages one by one as they happen and `: ping` every 15 seconds. If
everything arrives together at the end, something is buffering: check the cache rules above. A `524` means
the pings aren't arriving. Then the account's chat list:

```bash
curl -s https://build.example.com/v1/chats -H "Authorization: Bearer $KEY"
unset KEY
```

Last, sign in on `https://www.example.com/build` and build once from the page.

### 9e. Take it offline again

**Zero Trust** → **Networks** → **Tunnels** → `agentack` → **Public hostnames** → delete the `build` route,
and delete the DNS record `build.example.com` if it stays. The service keeps running on the server.

## 10. Update to Milestone 5 (questions, live progress, draft previews, summary, photos)

Nothing changes in Cloudflare: draft previews are served by this service on the same build host
(`/preview/...`), with `Cache-Control: no-store`.

1. Get the code and add the new settings to `.env`:

   ```bash
   cd /opt/agentack-agents
   git pull --ff-only
   ```

   ```bash
   AGENT_PUBLIC_URL=https://build.example.com
   AGENT_PLANS_PER_DAY=20
   AGENT_PLANS_PER_IP_PER_DAY=30
   ```

2. Rebuild (the image now contains Pillow, for the images) and start:

   ```bash
   docker compose up -d --build --wait
   ```

   ```bash
   docker compose logs agents | grep -E "store.migrated|error"
   ```

   Expect `store.migrated version=2` once (chats get two columns and a drafts table; nothing is deleted) and no
   `error:` lines (a bad `AGENT_PUBLIC_URL` stops the start with one line naming it).

3. Check that Pillow can write WebP inside the container:

   ```bash
   docker compose exec agents python -c "from PIL import features; print(features.check('webp'))"
   ```

   Expect `True`.

4. Check from outside: a vague request gets questions, and the stream ends there.

   ```bash
   read -rs KEY
   curl -N https://build.example.com/v1/build -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" -d '{"message": "a website for my bakery"}'
   ```

   Expect `event: chat`, `event: planning`, then `event: questions` (or, if the model found the request
   clear enough, the build). Answer with the `chat_id` it printed (`skip` uses the recommended choices):

   ```bash
   curl -N https://build.example.com/v1/build -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" -d '{"chat_id": "<chat_id>", "answers": "skip"}'
   unset KEY
   ```

   Expect `plan`, `building`, `file` lines as files start, `preview`, `checks`, `review`, `summary`, then
   `published`. Opening a `preview` URL directly in a browser tab must answer `403 forbidden` (drafts
   open only inside the `/build` page's frame); `curl` (which sends no `Sec-Fetch-Dest`) gets the page.

5. If the page shows nothing for a while during building, the Builder's provider may not stream: the log
   then has `llm.stream_rejected`, and the `file` events arrive together at the end of each round. Builds
   still work.


## 11. Lead finder (operator-only, OpenStreetMap)

Off until step 11e. Nothing changes in Cloudflare: the routes are under `/v1/leads/` on the same build
host and answer `404` to everyone but the accounts in `AGENT_LEADS_OPERATORS`.

### 11a. Check who can reach the instance metadata service

The instance role's credentials are served by the instance metadata service (IMDS). With a hop limit of 2,
**every** container on the host can reach it, not only this one; the hop limit can't tell containers apart.
From your machine:

```bash
aws ec2 describe-instances --profile agentack --region eu-north-1 --filters Name=instance-state-name,Values=running --query 'Reservations[].Instances[].{id:InstanceId,role:IamInstanceProfile.Arn,tokens:MetadataOptions.HttpTokens,hops:MetadataOptions.HttpPutResponseHopLimit,ipv6:MetadataOptions.HttpProtocolIpv6}' --output table
```

Expect `tokens` = `required` (IMDSv2 only) and `ipv6` = `disabled` (the guard below covers the IPv4
address only). On the server, which containers are on which networks, and
from which networks IMDS answers (this only asks for a token, never for credentials, and uses this
service's own image, so nothing is downloaded):

```bash
docker ps --format '{{.Names}}\t{{.Networks}}'
```

```bash
for net in $(docker network ls --format '{{.Name}}' | grep -vE '^(host|none)$'); do printf '%s: ' "$net"; docker run --rm --network "$net" --entrypoint python agentack-agents:local -c "import urllib.request as u
try:
    u.urlopen(u.Request('http://169.254.169.254/latest/api/token', method='PUT', headers={'X-aws-ec2-metadata-token-ttl-seconds': '60'}), timeout=2).read(); print('IMDS reachable')
except Exception as e:
    print('blocked', type(e).__name__)"; done
```

`IMDS reachable` on any network other than this service's means the containers there can use the instance
role too. The fix keeps the hop limit at 2 and lets only this service through:

- This service has a network of its own, `agentack-agents-egress` (subnet `AGENT_EGRESS_SUBNET`, default
  `10.203.0.0/28`), and it is the container's default route (`gw_priority`), so everything it sends outside
  Docker leaves from that subnet. It stays on AgenTack's network for the API and the tunnel.
- `deploy/imds-guard.sh` drops traffic to 169.254.169.254 from every container except that subnet, in a
  chain of its own jumped to from `DOCKER-USER`. A systemd unit runs it after Docker starts.

Before turning it on, check that no AgenTack container needs the metadata service (each must print `env`,
or use keys it passes to boto3 itself):

```bash
docker exec <container> python -c "import boto3; c = boto3.Session().get_credentials(); print(c.method if c else 'none')"
```

1. Update and restart this service (its container is recreated on the new network):

   ```bash
   cd /opt/agentack-agents
   git pull --ff-only
   docker compose up -d --build --wait
   ```

   ```bash
   docker network inspect agentack-agents-egress --format '{{json .IPAM.Config}}'
   ```

   ```bash
   docker compose exec agents python -c "import socket, struct; r = [l.split() for l in open('/proc/net/route')][1:]; print([socket.inet_ntoa(struct.pack('<L', int(x[2], 16))) for x in r if x[1] == '00000000'])"
   ```

   The default gateway printed must be the egress network's gateway (by default `10.203.0.1`).

2. Install the guard and its unit (as root):

   ```bash
   install -m 0755 deploy/imds-guard.sh /usr/local/sbin/agentack-agents-imds-guard
   ```

   ```bash
   cat > /etc/systemd/system/agentack-agents-imds-guard.service <<'EOF'
   [Unit]
   Description=Only agentack-agents may reach the instance metadata service
   After=docker.service
   Requires=docker.service
   PartOf=docker.service

   [Service]
   Type=oneshot
   RemainAfterExit=yes
   ExecStart=/usr/local/sbin/agentack-agents-imds-guard 10.203.0.0/28
   ExecStop=/usr/local/sbin/agentack-agents-imds-guard --remove

   [Install]
   WantedBy=multi-user.target docker.service
   EOF
   systemctl daemon-reload
   systemctl enable --now agentack-agents-imds-guard
   ```

   Use the same subnet as `AGENT_EGRESS_SUBNET`. `iptables -S DOCKER-USER` now starts with the jump to
   `AGENTS-IMDS-GUARD`.

3. Check: run the network loop above again. Expect `IMDS reachable` only on `agentack-agents-egress`, and
   `blocked` on AgenTack's network and `bridge`. Then AgenTack still works (an upload, a site page) and
   its containers still print `env`.

To undo: `systemctl disable --now agentack-agents-imds-guard` (its stop removes the rules).

Anyone who can run Docker on the host can still attach a container to `agentack-agents-egress`; the guard
is about the containers that run there, not about root.

### 11b. The role for the lead finder's model

The lead finder calls Bedrock as a role of its own, `agentack-agents-leads`, that may only invoke Claude
Haiku 4.5 through the `eu.` profile. The instance role assumes it (session name `leads`). Run these from
your machine with the admin profile. First, the profile and the model ARNs it routes to:

```bash
aws bedrock get-inference-profile --profile agentack --region eu-north-1 --inference-profile-identifier eu.anthropic.claude-haiku-4-5-20251001-v1:0 --query '{profile:inferenceProfileArn,models:models[].modelArn}'
```

Put the instance role's ARN, the profile ARN and the model ARNs into two files (the trust policy and the
permissions), then create the role:

```json
{"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"AWS": "<instance role ARN>"}, "Action": "sts:AssumeRole"}]}
```

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {"Sid": "Profile", "Effect": "Allow", "Action": "bedrock:InvokeModel", "Resource": "<profile ARN>"},
    {"Sid": "ModelsBehindTheProfile", "Effect": "Allow", "Action": "bedrock:InvokeModel",
     "Resource": ["<model ARN 1>", "<model ARN 2>", "..."],
     "Condition": {"StringEquals": {"bedrock:InferenceProfileArn": "<profile ARN>"}}}
  ]
}
```

```bash
aws iam create-role --profile agentack --role-name agentack-agents-leads --assume-role-policy-document file://leads-trust.json --max-session-duration 3600
```

```bash
aws iam put-role-policy --profile agentack --role-name agentack-agents-leads --policy-name invoke-haiku-4-5-eu --policy-document file://leads-permissions.json
```

And let the instance role assume it (an inline policy on the instance role):

```json
{"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "sts:AssumeRole", "Resource": "arn:aws:iam::<account>:role/agentack-agents-leads"}]}
```

```bash
aws iam put-role-policy --profile agentack --role-name <instance role name> --policy-name assume-agentack-agents-leads --policy-document file://instance-assume-leads.json
```

### 11c. Update the service and its .env

```bash
cd /opt/agentack-agents
git pull --ff-only
```

Add to `.env` (still off). The Nominatim and Overpass addresses come from OpenStreetMap's own
documentation; list the main Overpass server first and a mirror after it. Respect both usage policies.

```bash
AGENT_LEADS_ENABLED=false
LEADS_USER_AGENT=agentack-leads/1.0 (+https://www.example.com/contact)
LEADS_NOMINATIM_URL=https://nominatim.example.com
LEADS_OVERPASS_URLS=https://overpass.example.com/api/interpreter,https://overpass-mirror.example.net/api/interpreter
LLM_MODEL_LEADS=eu.anthropic.claude-haiku-4-5-20251001-v1:0
LLM_LEADS_ROLE_ARN=arn:aws:iam::<account>:role/agentack-agents-leads
```

```bash
docker compose up -d --build --wait
```

```bash
docker compose logs agents | grep -E "store.migrated|error"
```

Expect `store.migrated version=3` once and no `error:` lines.

### 11d. One test call as the role

One model call, through the same code the lead finder uses (it assumes the role first). No other test.

```bash
docker compose exec -T agents python - <<'EOF'
from agent.config import Settings
from agent.leads.jobs import make_deps
from agent.leads.understand import understand
deps = make_deps(Settings())
u = understand(deps.llm, deps.model, "barbershops in Austin without a website")
print(u.place, [c.id for c in u.categories], u.website_filter, u.ignored)
EOF
```

Expect something like `Austin ['barber'] no_site []`. `llm_http_403` means the role, its trust policy or
the instance role's AssumeRole permission is wrong.

### 11e. Turn it on for the operators

Your AgenTack account id is in AgenTack's answer to `GET /v1/account` with your key:

```bash
read -rs KEY
curl -s https://api.example.com/v1/account -H "Authorization: Bearer $KEY"
```

In `.env`:

```bash
AGENT_LEADS_ENABLED=true
AGENT_LEADS_OPERATORS=<your account id>
```

```bash
docker compose up -d --wait
```

A search from outside, its status, and the CSV:

```bash
curl -s https://build.example.com/v1/leads/jobs -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" -d '{"request": "barbershops in Austin without a website"}'
```

```bash
curl -s https://build.example.com/v1/leads/jobs/<job_id> -H "Authorization: Bearer $KEY"
```

```bash
curl -s -o leads.csv https://build.example.com/v1/leads/jobs/<job_id>/csv -H "Authorization: Bearer $KEY"
unset KEY
```

Another account's key must get `404` on all three. To turn it off: `AGENT_LEADS_ENABLED=false` and
`docker compose up -d --wait`; searches already finished are deleted by the usual retention.

## 12. Reading uploaded screenshots (off by default)

A screenshot someone uploads is replaced by the photos cut out of it (`agent/screenshots.py`). It uses Amazon
Nova 2 Lite with an IAM user of its own that may only invoke that model.

### 12a. The IAM user and key (your machine, admin profile)

Check where the `eu.` profile routes; the regions must be the ones in `deploy/iam-screenshots.json`:

```bash
aws bedrock get-inference-profile --profile agentack --region eu-north-1 --inference-profile-identifier eu.amazon.nova-2-lite-v1:0 --query '{profile:inferenceProfileArn,models:models[].modelArn}'
```

```bash
aws iam create-user --profile agentack --user-name agentack-agents-screenshots
```

```bash
sed "s/ACCOUNT_ID/$(aws sts get-caller-identity --profile agentack --query Account --output text)/g" deploy/iam-screenshots.json > /tmp/iam-screenshots.json
```

```bash
aws iam put-user-policy --profile agentack --user-name agentack-agents-screenshots --policy-name invoke-nova-2-lite-eu --policy-document file:///tmp/iam-screenshots.json
```

```bash
aws iam create-access-key --profile agentack --user-name agentack-agents-screenshots
```

The secret is shown once. Put it only in `.env` files.

### 12b. Try it on one screenshot first (your machine)

```bash
read -r "KEY_ID?Access key ID: " && read -rs "SECRET?Secret access key: " && echo
```

```bash
LLM_MODEL_SCREENSHOTS=eu.amazon.nova-2-lite-v1:0 LLM_SCREENSHOTS_ACCESS_KEY_ID="$KEY_ID" LLM_SCREENSHOTS_SECRET_ACCESS_KEY="$SECRET" uv run python -m agent.screenshots ~/Desktop/screenshot.png
```

The cut-outs are in `out/screenshot-preview/`.

### 12c. Turn it on (server)

```bash
cd /opt/agentack-agents
git pull --ff-only
```

Add to `.env`:

```bash
LLM_MODEL_SCREENSHOTS=eu.amazon.nova-2-lite-v1:0
LLM_SCREENSHOTS_REGION=eu-north-1
LLM_SCREENSHOTS_ACCESS_KEY_ID=<key id>
LLM_SCREENSHOTS_SECRET_ACCESS_KEY=<secret>
```

```bash
docker compose up -d --build --wait
```

To turn it off, empty `LLM_MODEL_SCREENSHOTS` and run `docker compose up -d --wait`.
