# Deploy on your own server

These steps put the whole system on one Linux server that you control. Try the
[laptop demo](QUICKSTART.md) first, and read the [threat model](architecture/threat-model.md):
this runs AI agents that execute commands on your machine.

The scripts reflect one particular setup. Read each one before you run it, and expect to
edit project names, models and paths for yours.

## Prerequisites

**The server.** Ubuntu 24.04 (the target of `install-host.sh`), with a DNS name if you want
the dashboard in a browser. You need an admin user with SSH key login and `sudo` that does
not ask for a password: the deploy scripts connect non-interactively.

**Third-party software, not included in this repository:**

| Software | Needed for | Who installs it |
|---|---|---|
| Docker with the Compose plugin | Hermes, Hindsight, the dashboard | You |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) | Profiles and task boards | Pulled as a pinned image by `docker/hermes` |
| [Hindsight](https://github.com/vectorize-io/hindsight) and PostgreSQL with pgvector | Long-term memory | Pulled as pinned images by `docker/hindsight` |
| Claude Code CLI and/or Codex CLI | Runners and the office worker | You, system-wide on the server, so that `claude` and `codex` are on the runners' `PATH` |
| [age](https://github.com/FiloSottile/age) | Encrypted backups | `install-host.sh` on the server; you on your computer |
| Caddy | Dashboard web server | Pulled by the dashboard's `Dockerfile` |

**Your own accounts, keys and subscriptions.** Nothing is provided. As shipped, Hermes
profiles, Hindsight's fact extraction and the Codex runner use a DeepSeek API key. Claude
work uses your [Claude subscription](operations/claude-accounts.md), an API key or Vertex
AI. To use other providers, edit the compose files and scripts. You also need a git host
and one deploy key or token per repository.

**Your computer.** A clone of this repository, `bash`, `ssh`, `scp`, `tar`, `openssl`,
`python3` and `age`.

## Before you start

1. Replace the example projects in [`projects.yaml`](../projects.yaml) and `profiles/`
   with yours (see [add your own project](QUICKSTART.md#add-your-own-project)). Several
   scripts also name the example projects directly; search them for `harbor` and `beacon`.
2. Edit [`GATES.md`](../GATES.md) and `policies/`, in particular the spend limits in
   `policies/budgets.json`.
3. Point the scripts at your server. All `deploy-*.sh` scripts, `setup-projects.sh`,
   `configure-kanban-tools.sh` and `rotate-team-token.sh` run **on your computer** and read:

   ```bash
   export VPS_HOST=admin@203.0.113.10
   export VPS_KEY=~/.ssh/id_ed25519_team_vps   # this is the default
   ssh -i "$VPS_KEY" "$VPS_HOST" 'sudo -n true && echo ok'
   ```

## 1. Prepare the server

Install Docker on the server. Then, from a clone of the repository **on the server**:

```bash
sudo bash scripts/install-host.sh --restart-docker
sudo groupadd -f team-ui && sudo groupadd -f team-office
```

`install-host.sh` installs packages and Node, creates the `/srv` directories and the
`ai-memory` and `the-team` Docker networks, and turns on Docker log rotation. It is safe to
re-run. The API's systemd unit expects both groups to exist.

Check: `docker network ls` shows the two networks.

## 2. Memory: Hindsight

```bash
export DEEPSEEK_API_KEY=...        # on macOS the scripts can also read it from the Keychain
bash scripts/deploy-hindsight.sh
```

This writes `/srv/hindsight/` (compose file and a root-only `.env` with a database password
and the model key), starts the two containers and waits for the health check.

By hand instead: copy `docker/hindsight/docker-compose.yml` to `/srv/hindsight/`, fill in
`.env` from `.env.example` with mode `600`, and run `sudo docker compose up -d` there.

Check on the server: `curl -fsS http://127.0.0.1:8888/health`.

## 3. Control plane: Hermes

```bash
bash scripts/deploy-hermes.sh
```

This writes `/srv/hermes/`, starts `hermes-control`, and creates one profile for every
`profiles/<name>/SOUL.md`, with the memory bank that profile names.

By hand instead: copy `docker/hermes/docker-compose.yml` to `/srv/hermes/`, fill in `.env`
from `.env.example` with mode `600`, and start it with Compose.

Check on the server: `sudo docker exec hermes-control hermes profile list`. The Hermes
dashboard is on port `9119`, reached [through an SSH tunnel](architecture/network.md#ports-and-sockets).

## 4. Runners

Run this after Hermes, because it sets up SSH from the Hermes container to the runners.

```bash
export DEEPSEEK_API_KEY=...        # the script stops without it, even for Claude-only use
bash scripts/deploy-runners.sh     # or: --project <id>
```

For every project in `projects.yaml` with a `runner`, this creates a `run-<project>` user
with no `sudo` or `docker`, installs read-only tooling in `/srv/ai-runners/<project>/`,
writes `agent.env`, clones the repository, and starts `the-team-runner-<project>`. Each
such project needs a `repo.remote`. It also creates the API token in
`/etc/the-team/team-api.env`.

Before the clone can work, give the runner user read access to the repository. The script
configures `github.com` to use `<runner home>/.ssh/id_ed25519_github`; the runner home is
usually `/srv/ai-runners/<project>/home`. If the first run stops at the clone, add the
deploy key and run it again. Add write access only if runners should push.

Sign Claude in separately unless you set `VERTEX_PROJECT` (see the script header). For a
subscription token, follow [Claude sign-ins](operations/claude-accounts.md).

Re-running rewrites `/etc/the-team/team-api.env`, so run step 5 again afterwards and
re-apply your own edits to that file.

Check:

```bash
sudo /srv/the-team/repo-stage/scripts/install-runner-tooling.sh --check /srv/ai-runners/<project> run-<project>
systemctl is-active the-team-runner-<project>
```

`scripts/create-runner.sh <project> <repo-url>` is a manual alternative, run on the server.
It creates the account and files but no queue service.

## 5. Team API

```bash
bash scripts/deploy-team-api.sh
```

This installs the API under `/srv/the-team/api/` with its systemd unit, copies
`projects.yaml`, `GATES.md`, `profiles/` and `decisions/`, sets up the budget files, and
starts `the-team-api`. It listens on `127.0.0.1:8788` (bearer token) and on the unix socket
`/srv/the-team/run/team.sock`. Settings are in `/etc/the-team/team-api.env`; the variables
are explained in `surface/api/team-api.env.example`.

Check on the server:

```bash
sudo grep -c '^TEAM_API_TOKEN=.' /etc/the-team/team-api.env    # must print 1
sudo curl -s --unix-socket /srv/the-team/run/team.sock http://localhost/health
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8788/overview   # must print 401
```

An empty token turns authentication off on the TCP port.

## 6. Health checks and backups

```bash
bash scripts/deploy-observability.sh
```

This installs timers for the health check, nightly encrypted backup and housekeeping. If
`~/.the-team/age.key` does not exist on your computer it is created; only the public key
goes to the server. **Keep a copy of that key.** Set `RUNNER_PROJECTS` in
`the-team-healthcheck.service`, or in `team-api.env`, to your project ids.

Check: `systemctl list-timers 'the-team-*'`, then [run a backup](operations/backups.md#run-one-now-and-check-it).

## 7. Dashboard

The dashboard is a static build served by Caddy, which also forwards `/api/team/*` to the
API's socket (`surface/ui/Caddyfile`). Everything except `/healthz` is behind basic auth,
and whoever passes it has [full owner rights](architecture/interaction-model.md).

Make a bcrypt hash of your dashboard password, then deploy from your computer:

```bash
docker run --rm -it caddy:2-alpine caddy hash-password     # anywhere with Docker, e.g. the server

export TEAM_UI_USER=you
export TEAM_UI_PASSWORD_HASH='<the hash, in single quotes>'
bash scripts/deploy-team-ui.sh
```

The script builds the image on the server, keeps the user name and hash in a root-only
`/etc/the-team/team-ui.env` and publishes the container on `127.0.0.1:8080` (change with
`TEAM_UI_BIND`). It also adds a proxy rule that refuses writes to the API unless the
browser marks them same-origin, so another website cannot use your logged-in browser to
send them. If you serve the dashboard some other way, you need the same rule.

The container listens on plain HTTP. Put your own TLS terminator for `team.example.com` in
front of it, or reach it through `ssh -L 8080:127.0.0.1:8080`. Browsers send the header the
rule needs only over HTTPS or on `localhost`.

Check: the script prints `200` for `/healthz` and `401` for the page and the API without a
password.

## 8. Projects

```bash
bash scripts/setup-projects.sh --dry-run
bash scripts/setup-projects.sh
```

For each project in `projects.yaml` this creates what is missing: a Hermes task board, a
Hindsight bank and a Hermes profile with its `SOUL.md`. It never writes to an existing
bank. The model it sets on profiles is in the script.

Check: the summary table ends with `RESULT: ok`, and the project pages show a board.

## 9. Optional parts

| Part | How |
|---|---|
| Office chats and meetings | `bash scripts/deploy-office-worker.sh`, after steps 4 and 5. Installs a worker under a `run-office` user that runs Claude Code with a subscription sign-in copied from one runner (`OFFICE_CLAUDE_ENV_FROM`). See [the office view](office.md) |
| Paid idea reviews | Off by default. Set `TEAM_IDEA_REVIEWS_ENABLED=true` and enable `the-team-idea-reviews.timer` |
| Starting tasks from the dashboard | Off by default. Set `TEAM_TASK_START_ENABLED=true` and restart `the-team-api` |
| Kanban tools for Hermes profiles | `bash scripts/configure-kanban-tools.sh --check`; written for specific profiles |

## Finish

1. Restrict where runner accounts may log in from:
   [SSH for runners](architecture/network.md#ssh-for-runners).
2. Work through the [known weak points](architecture/threat-model.md#known-weak-points).
3. Check the whole system with the [runbook](operations/runbook.md#is-it-healthy).
4. Prove the runner path without spending anything: a `--dry-run`
   [task](operations/runbook.md#run-a-task).
