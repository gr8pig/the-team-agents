# Runbook

Commands are run on the server unless noted. See [DEPLOY](../DEPLOY.md) for installation.

## Where things are

| What | Path |
|---|---|
| Team API code, config | `/srv/the-team/api/`, `/etc/the-team/team-api.env` |
| State: events, decisions, budgets, office | `/srv/the-team/state/` |
| Backups | `/srv/the-team/backups/` |
| Hermes | `/srv/hermes/` (compose file, `.env`, `data/`) |
| Hindsight | `/srv/hindsight/` (compose file, `.env`, `postgres/`) |
| Runners | `/srv/ai-runners/<project>/` (`repo/`, `worktrees/`, `runs/`, `queue/`, `agent.env`) |

## Is it healthy?

```bash
sudo systemctl start the-team-healthcheck.service; sudo journalctl -u the-team-healthcheck -n 20 --no-pager
systemctl status the-team-api
sudo curl -s --unix-socket /srv/the-team/run/team.sock http://localhost/health
sudo docker compose --project-directory /srv/hermes ps
sudo docker compose --project-directory /srv/hindsight ps
systemctl list-timers 'the-team-*'
```

The health check prints one JSON line per check and exits `0` healthy, `1` degraded or `2`
down. The timer runs it every five minutes and appends to
`/srv/the-team/state/events.jsonl`. Set `RUNNER_PROJECTS` in
`the-team-healthcheck.service` to your own project ids.

## Logs

```bash
sudo journalctl -u the-team-api -n 100 --no-pager
sudo journalctl -u the-team-runner-<project> -n 100 --no-pager
sudo tail -n 50 /srv/ai-runners/<project>/runs/queue-worker.log
sudo docker compose --project-directory /srv/hermes logs --tail=100
```

## Run a task

A task file is described in the [control plane](../architecture/control-plane.md#task-contract)
document. Run the commands as the runner user:

```bash
J="sudo -u run-<project> -H /srv/ai-runners/<project>/bin/agent-job"

# check schema and policy; creates nothing, calls no model
$J run --engine codex --project <project> --task-file /tmp/task.json --dry-run

# run now (add --push, or --push --pr with the GitHub CLI installed)
$J run --engine codex --project <project> --task-file /tmp/task.json

# or leave it for the queue worker
$J enqueue --project <project> --task-file /tmp/task.json

$J list --project <project>
$J status --project <project> --task t_001
```

The task file must be readable by the runner user. `--engine` must match the task's
`worker`. A task id can be used once; give follow-up work a new id.

| Exit code | Meaning |
|---|---|
| `0` | Success |
| `1` | The engine failed |
| `2` | Refused: invalid file or policy |
| `3` | Blocked by budget |
| `4` | Deferred: time window or dependency |
| `124` | Runtime limit reached |

## A queued task is not starting

Queue files move between `pending/`, `deferred/`, `running/`, `done/`, `failed/` and
`blocked/` under `queue/`. The reason for a wait is in `queue/decisions/<task_id>.json`.

| Reason | What to do |
|---|---|
| Waiting for a window or dependency | Wait, or check that the dependency ended with `success`. |
| Pricing calendar is stale | Verify your provider's prices and update `policies/scheduling.json`. See [cost-lean execution](cost-lean.md). |
| Budget exhausted or unavailable | See [budgets](budgets.md). |
| Claude subscription held | Below. |

## Claude subscription hold

When the subscription path meets a usage limit or a sign-in error, it writes a hold and
stops all Claude work that shares the state directory. It does not retry or switch accounts.

```bash
sudo python3 /srv/ai-runners/<project>/lib/claude_subscription.py status
sudo python3 /srv/ai-runners/<project>/lib/claude_subscription.py clear   # after fixing the cause
```

## Updating

Pull the repository on your computer and re-run the deploy script for the part that
changed. Container images are pinned in the compose files; change the tag on purpose, take
a [backup](backups.md) first, and read the vendor's release notes.

## Housekeeping

A daily timer removes worktrees older than 14 days that are merged and clean, and prunes old
`done` and `failed` queue files. Preview it with
`sudo DRY_RUN=1 /usr/local/bin/the-team-housekeeping`.
