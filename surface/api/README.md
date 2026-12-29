# the-team-api

Control-plane API behind the Team surface and the orchestrator's task-creation path. Python 3.12,
**standard library only** (no pip, no venv), runs as root from a systemd unit on the VPS.

```text
dashboard container ──(Caddy /api/team/*)─► /run/team/team.sock   [mode 0660, group team-ui]
host scripts / queue workers ───────────► 127.0.0.1:8788         [bearer TEAM_API_TOKEN]
                                                   │
                                      one router, one cache, one logger
```

## Files

| File | Role |
|---|---|
| `team_api.py` | service: router, cache, auth, HTTP + unix-socket servers, JSON logging |
| `collectors.py` | one function per data source, each with its own hard timeout |
| `task_control.py` | guarded native board edits inside hermes-control; one transaction checks revision/claims and records the action |
| `tests/test_team_api.py` | offline unittest suite (`python3 surface/api/tests/test_team_api.py`) |
| `the-team-api.service` | systemd unit (root, `/srv/the-team/api/team_api.py`) |
| `team-api.env.example` | `/etc/the-team/team-api.env` template (mode 0600) |

The project registry lives at the repo root: [`projects.yaml`](../../projects.yaml) (installed to
`/srv/the-team/projects.yaml`, `TEAM_PROJECTS_PATH` overrides the path). It is the single source
of truth for the project structure — the UI, `scripts/setup-projects.sh` and the API row shape all
read the same file, so adding a project is one file edit and no code change.

## Run and operate

```bash
# deploy (wave 3): copy the two modules, install the unit, fill the env file
sudo install -d -o root -g team-ui -m 0750 /run/team /srv/the-team/state
sudo install -m 0755 surface/api/team_api.py surface/api/collectors.py /srv/the-team/api/
sudo install -m 0644 surface/api/the-team-api.service /etc/systemd/system/the-team-api.service
sudo install -d -m 0750 /etc/the-team && sudo install -m 0600 surface/api/team-api.env.example /etc/the-team/team-api.env
sudo systemctl daemon-reload && sudo systemctl enable --now the-team-api

# logs are one JSON object per line
sudo journalctl -u the-team-api -f

# resolve configuration without starting anything (token/key printed as "set"/"")
python3 surface/api/team_api.py --print-config --env-file /etc/the-team/team-api.env
```

The socket is created on every start with mode `0660` and group `team-ui` (stale sockets are
removed first). Add the dashboard container's runtime user to `team-ui`; nothing else needs the
socket. TCP is bound to `127.0.0.1` only and requires
`Authorization: Bearer $TEAM_API_TOKEN` on every route — if `TEAM_API_TOKEN` is empty, token auth
is disabled and a warning is logged (development only). The unix socket is trusted: its
permissions are the control.

## Endpoints

Runner usage and budget controls are documented in
[`docs/operations/budgets.md`](../../docs/operations/budgets.md).
`GET /usage` reports today's measured usage and unpriced runs. `GET /budgets`
returns the shared reservation ledger's balances and configured ceilings;
both accept an optional `project` query. `POST /budgets` saves a complete validated
policy through the owner unix-socket surface only. Runner TCP bearer credentials
can read budgets but cannot change them. These controls cover `agent-job` jobs;
Hermes and memory spending are separate.

All routes are JSON and accept both the bare path and the proxied `/api/team/...` or `/api/v1/...`
prefix. `GET` unless noted.

| Path | Returns |
|---|---|
| `/health` | `{"status":"ok","checks":{...}}` — docker, hindsight, kanban, runs root, gates, socket; cheap probes only |
| `/overview` | host load/mem/disk, docker containers, DeepSeek wallet, counters, hindsight totals |
| `/team` | Hermes profiles (description, bank, gateway state), runner accounts, engine versions |
| `/capabilities?profile=<name>` | Selected profile's enabled/disabled CLI tools, source command and collection time. Configuration only; credentials and runtime are not tested. Cached for 60 seconds; failed refreshes explicitly mark the last successful inventory stale. |
| `/tasks?board=<id>` | kanban rows from the read-only board DB; `boards` array when no `board` is given |
| `/tasks` (**POST**) | create an inactive draft via `hermes kanban create --initial-status blocked --created-by team-surface`; saving never dispatches it |
| `/tasks/{board}/{id}` | Task brief, recorded result and the latest 100 task comments in chronological order; unknown board/task → 404 |
| `/tasks/{board}/{id}/comments` (**POST**) | Append `{"text":"..."}` (1–4000 characters) through `hermes kanban comment --author founder`. Validates the board/task before writing; no automatic retries. |
| `/tasks/{board}/{id}/actions` (**POST**) | Edit, start, hold or archive a native card. Requires the current integer `revision`. Active/claimed cards and stale revisions are refused. Start additionally requires explicit confirmation and `TEAM_TASK_START_ENABLED=true` (G8 activation). |
| `/runs?project=<p>` | runs from `/srv/ai-runners/<p>/runs/*/state.json` + `result.json` |
| `/runs/{project}/{task_id}/log?stream=stdout&tail=200` | bounded log tail (32 KB / 5000 lines) |
| `/projects` | one row per `projects.yaml` entry: registry fields + `open_tasks`, `running_tasks`, `runs_recent`, `runs_failed`, `bank_facts`, `degraded_sources` |
| `/projects/{id}` | that row plus `tasks` (its board), `runs` (most recent 20) and `parents`/`siblings` when the project has a parent; unknown id → 404 `{"ok":false,"error":"unknown project"}` |
| `/memory` | hindsight banks (facts, documents, last document) + API version |
| `/gates` | parsed `GATES.md` table rows + open count |
| `/events?limit=100` | tail of `/srv/the-team/state/events.jsonl` |
| `/decisions/{project}` | the project's decision register plus live `gate_status`/`answer` overlays and counts; unknown id → 404 `{"ok":false,"error":"unknown project"}` |
| `/decisions/{project}/{item_id}` (**POST**) | record one answer (`choice`/`option`/`note`) to an append-only log; recorded only, nothing executes |

```bash
curl -s --unix-socket /run/team/team.sock http://localhost/api/team/overview | jq
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8788/gates | jq
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"board":"beacon","title":"Fix the thing","body":"Details","assignee":"beacon","priority":"medium"}' \
  http://127.0.0.1:8788/tasks
```

## Fail-soft contract

A failing collector returns `{"ok": false, "error": "..."}` inside its section and the endpoint
still answers **HTTP 200** with `degraded: true` (and `degraded_sources: [...]`). A section that
still has a cached value is served with `ok: true, stale: true` plus the error, and the response
is marked degraded. One broken source never 500s a page; only a bug in the router itself can
(it is caught and returned as 500 with `{"ok":false,"error":"internal error"}`).

| Source | Cache TTL | Hard timeout |
|---|---|---|
| docker (`docker ps`) | 10 s | 5 s |
| hindsight (`/health`, `/v1/default/banks`, `/version`, `/{bank}/stats`) | 10 s | 3 s per call (2 s for stats) |
| team roster / engines (`docker exec … hermes gateway list`, `claude --version`) | 10 s | 5 s |
| wallet (`api.deepseek.com/user/balance`) | 300 s | 3 s |
| gates (`GATES.md`) | 60 s | file read |
| projects registry (`projects.yaml`, stdlib YAML-subset reader) | 30 s | file read |
| kanban sqlite, runs, log tail, events | none (direct) | 2 s sqlite, 32 KB bounded reads |
| `POST /tasks` (`docker exec … kanban create`) | none | 30 s |

Behaviour rules baked into the code: every external call passes an argv **array** (never a shell
string), no secret is ever logged or returned (the wallet key only ever becomes an
`Authorization` header, and error strings run through a redactor), the only writes in the service
are task draft creation, task feedback/controls and `POST /decisions/{project}/{item_id}` (append-only, recorded not executed),
and log lines are always `{"ts","level","msg","dur_ms",...}`.

## Data-source contracts

* **Kanban**: `<TEAM_KANBAN_DIR>/<board>.db` or `<board>/kanban.db`, opened with
  `file:...?mode=ro`. The reader introspects `PRAGMA table_info` and maps whatever columns exist
  (`id`/`task_id`, `title`/`name`/`summary`, `status`/`state`/`column`, `assignee`/`owner`/
  `profile`, `priority`, `branch`/`branch_name`, `project`, `created_at`, `updated_at`); `last_event` comes
  from the latest timestamp in `task_events` or `events` when one exists, and fills in a
  missing `updated_at`. Native task feedback is read from `task_comments`. Verify the real schema with
  `sqlite3 /srv/hermes/data/kanban/<board>.db '.schema'` in the deploy wave and adjust
  `collectors._COLUMNS` if Hermes uses different names.
  Native Unix-second timestamps are converted to ISO strings, and priorities 0/1/2 map
  back to the API's low/medium/high labels.
  Native `task_events` additionally supplies a revision, latest activity and block reason;
  `task_runs` supplies the latest attempt, heartbeat, summary and attempt count. Task details
  include the most recent 50 events and 10 attempts. The board refreshes every 15 seconds.
  A surface-created card remains a draft while blocked for `initial_status` with no attempt.
  Legacy board formats remain readable, with controls unavailable.
* **Hindsight**: `GET /health`, `GET /v1/default/banks` (bank_id, fact_count, last_document_at),
  `GET /v1/default/banks/{id}/stats` (`total_documents`), `GET /version` (`api_version`).
* **Runs**: written by `runners/agent-job` — `state.json` (`state`, `engine`, `branch`,
  `started_at`, `finished_at`, `exit_code`, `updated_at`) and `result.json` (`status`, `commit`,
  `duration_s`, `needs_human`, `log_path`).
* **Projects registry**: `projects.yaml` is parsed by a small stdlib reader
  (`collectors.parse_registry_yaml`) that covers exactly the subset that file uses — block
  mappings/sequences, flow mappings/sequences, quoted scalars, `#` comments, `null`/`true`/`false`.
  PyYAML is deliberately not a dependency; anything outside the subset fails the collector. The
  `/projects*` rollups reuse the cached `tasks`, `runs` and `memory` payloads (no extra I/O), so a
  project row is one registry read plus dict lookups. `runs_recent`/`runs_failed` count runs started
  in the last 24 h — the same window as `/overview`'s `runs_failed_24h` — and a bank that does not
  exist yet reports `bank_facts: null` without being marked degraded. A missing or unparseable
  registry answers `{"ok":false,"error":"registry unavailable","degraded":true}` at HTTP 200 on the
  `/projects*` routes only; every other route keeps working.
* **Runners**: one directory per project under `/srv/ai-runners`; the account is `run-<project>`,
  `repo_present` is `<dir>/repo/.git`, engine wrappers are `<dir>/bin/agent-{claude,codex}`.
* **Decision register**: a static per-project snapshot at `<TEAM_DECISIONS_DIR>/<project>.json`
  (`/srv/the-team/decisions/<project>.json` on the VPS, `decisions/<project>.json` in the repo —
  `TEAM_DECISIONS_DIR` picks the root path exactly the way `gates_path` does). Answers go to an
  API-owned, append-only log at `<TEAM_DECISIONS_STATE_DIR>/<project>.jsonl`
  (`/srv/the-team/state/decisions/<project>.jsonl`, directory created 0750 on first write): one
  JSON line per answer, never rewritten, latest line per item wins. Answering an item is
  **recorded only** — nothing on this surface flips a flag, clears a gate, or executes anything.

## Not verifiable without the VPS

Written and tested locally; these need the real host in the deploy wave (they degrade rather than
break until then):

1. the exact Hermes kanban DB path/schema and the `hermes kanban create --json` output field name
   (the writer accepts `task_id`, `id` or `key`);
2. the shape of `hermes gateway list --json` (JSON lists and a plain-text fallback are both parsed;
   anything unrecognised leaves `gateway_running: null`);
3. whether `hermes-control` exposes `hermes` on `PATH` inside the container (the collector needs
   `docker exec hermes-control hermes ...` to exist);
4. real wallet/container/hindsight values, and `team-ui` group membership for the socket;
5. the Caddy rewrite that maps `/api/team/*` onto the socket path.

## Tests

```bash
python3 surface/api/tests/test_team_api.py
```

Fully offline: the fixture builds a temp `/srv`-like tree (fake runs, fake kanban sqlite DB, fake
`GATES.md`, fake `/proc` files) and injects `collectors.Env` with a fake command runner and HTTP
fetcher. It covers health, overview degradation (failing and stale wallet), board rows, task
creation validation + single CLI invocation, log tail bounding, gates parsing, 404s, prefix
handling, token auth on TCP, and that both transports share one router.

Running the service on macOS (dev only) works against whichever sources exist — point
`TEAM_PROC_LOADAVG` / `TEAM_PROC_MEMINFO` at fixture files, since macOS has no `/proc`; the host
section then reports `{"ok": false}` and the payload is marked degraded instead of failing.


## Office colleague suggestions

`/office/ideas` provides durable agent suggestions, scoped inboxes, revision-checked
peer discussions, founder decisions, blocked experiment drafts and sourced outcomes.
Agent MCP/CLI tools and the opt-in budgeted review worker are documented in
[office.md](../../docs/office.md). Deployment stages the worker;
it does not enable paid reviews or alter task-start authorization.
