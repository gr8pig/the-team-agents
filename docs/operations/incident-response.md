# Incident response

Stop first, then look, then rotate.

## 1. Stop

Stop the queue workers **first**. They restart automatically and would pick up the next task.

```bash
sudo systemctl stop 'the-team-runner-*'
sudo systemctl stop the-team-office-worker the-team-office-proactive.timer the-team-idea-reviews.timer
bash scripts/emergency-stop.sh --dry-run    # see what it would do
bash scripts/emergency-stop.sh
```

`emergency-stop.sh` ends agent processes owned by `run-*` users and pauses Hermes cron jobs
if the `hermes` command is available on the host. It does not stop the Hermes container. If
Hermes itself may be affected:

```bash
sudo docker compose --project-directory /srv/hermes stop
```

Copy the script to the server if the repository is not there.

If the dashboard may be exposed, stop your reverse proxy and `the-team-api`.

## 2. Look

- `runs/<task>/` under `/srv/ai-runners/<project>/`: task, result, `stdout.log`,
  `stderr.log`, `postcheck.json`.
- `journalctl` for `the-team-api`, the runner units and `ssh`.
- `docker compose logs` for Hermes and Hindsight.
- On your git host: branches, deploy key use and audit log.
- `sudo last` and `/var/log/auth.log` for logins.

Copy what you need somewhere safe before cleaning up. Housekeeping removes old worktrees.

## 3. Rotate

Rotate anything the affected account could read. A runner can read its own `agent.env`,
its SSH keys and its CLI sign-in files.

| Secret | How |
|---|---|
| Model API keys, subscription tokens | Revoke at the provider, issue new ones, redeploy |
| Deploy keys and git tokens | Delete on the git host, create new |
| Team API token | `bash scripts/rotate-team-token.sh` (written for the example projects and a Vertex key; edit it for yours) or change it by hand in `team-api.env` and each `agent.env`, then restart `the-team-api` |
| Dashboard password | New hash for the proxy, restart it |
| Hindsight database password | `bash scripts/deploy-hindsight.sh --rotate-db-password`, then check that Hindsight starts; an existing PostgreSQL volume also needs `ALTER ROLE` |
| age key | Make a new pair; old backups still need the old key |

## 4. Recover

Restore from [backups](backups.md) if state was damaged. If the host itself may be
compromised, such as unexpected root activity or unknown keys, rebuild it rather than
cleaning it.

## 5. Resume

```bash
sudo docker compose --project-directory /srv/hermes start
sudo systemctl start the-team-runner-<project> the-team-office-worker
sudo systemctl start the-team-office-proactive.timer
hermes cron resume --profile <profile>     # only if you paused them
```

Then write down what happened and what you changed so it does not happen again.
