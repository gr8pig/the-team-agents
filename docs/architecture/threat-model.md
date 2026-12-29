# Threat model

This system runs AI agents that execute commands on a server you own. Read this before you
put anything valuable on that server.

## What needs protecting

Your repositories, git host credentials, model API keys and subscription tokens, memory
banks, the server itself, and anything in production.

## Who or what can go wrong

- A model that misreads a task or makes a destructive change.
- Prompt injection from a web page, issue, email or dependency output.
- A malicious dependency run by a test command.
- A leaked token in a log or a commit.
- Operator error.
- Internet scanning of the server.

## Trust boundaries

| Boundary | What it gives |
|---|---|
| Unix socket of the Team API | Full founder rights. Protected only by file permissions (`0660`, group `team-ui`). |
| Loopback TCP of the Team API | Full founder rights with the bearer token, except changing budgets. |
| Dashboard reverse proxy | Passes requests to the socket, so anyone who passes its login is the founder. |
| Runner account | A normal Linux user with its own checkout and credentials. No `sudo`, no `docker`. |
| Hermes container | Its own filesystem and `/srv/hermes/data`; SSH to runner accounts. |

## Controls

| Risk | Control in this repository | Limit of the control |
|---|---|---|
| Agent damages the server | Unprivileged runner user, systemd hardening on the queue worker | A user account is not a sandbox. It can read what the server makes world-readable and can use the network. |
| Agent changes `main` | Separate worktree and branch; only that branch is pushed | The deploy key or token may still allow more. Turn on branch protection. |
| Agent touches sensitive code | Admission checks on allowed and protected paths; paths written into the prompt | Changed files are **not** checked after the run. |
| Claude ignores permissions | `--dangerously-skip-permissions` is never used; the subscription path refuses `bypassPermissions` | Whatever permission mode and allow rules you configure still apply. |
| Runaway spend | Reservations in a shared ledger, per-run runtime limit | Hermes, Hindsight and the office worker spend outside the ledger. See [budgets](../operations/budgets.md). |
| Secret in a log | Pattern-based redaction of runner logs and results | Patterns miss things. Do not give agents secrets they do not need. |
| Injected instructions | Fixed prompt rules; office worker has no file or shell tools | Prompt rules are not enforcement. Assume injection can succeed and limit what the account can do. |
| Task started by accident | Drafts by default; start needs an explicit switch and confirmation | The switch is one environment variable. |
| Lost data | Encrypted nightly backup | Backups stay on the same server until you copy them off. |

## Known weak points

Fix or accept these before you rely on the system.

1. **The Team API token is in each runner's `agent.env`.** A compromised agent can call the
   API on loopback with founder rights. Remove the variable if your runners do not need it.
2. **Re-check secret file modes after changes.** The deploy scripts keep
   `/etc/the-team/team-api.env` root-only (mode `600`). It holds the token and the DeepSeek
   key. Keep it that way if you edit or replace it.
3. **No cross-site request check in the API.** It does not check `Origin` or
   `Content-Type`. `deploy-team-ui.sh` adds a proxy rule that refuses writes a browser does
   not mark same-origin ([DEPLOY](../DEPLOY.md#7-dashboard)). If you use another proxy, or
   build the `Caddyfile` by hand, add the same rule, or a website you visit could send
   writes with your login.
4. **No token means no authentication.** An empty `TEAM_API_TOKEN` disables the check on
   the TCP listener. That is for the laptop demo only.
5. **The API runs as root** because it needs the Docker CLI and reads several services'
   files. Treat a bug in it as a root bug.
6. **No outbound network filter.** Agents can reach the internet.
7. **Your admin account** probably has `sudo` and may be in the `docker` group. Anyone who
   gets it gets the server.

## Secrets

Keep them in `.env` files outside the repository with mode `600`, or in your provider's
secret store. Never put them in task files, profiles, memory or chat. Use a separate deploy
key per repository and project-specific API keys, so you can revoke one without the rest.

## Do not

- Expose the Team API, Hermes dashboard or Hindsight ports to the internet.
- Mount `/var/run/docker.sock` into the Hermes container or give it to a runner.
- Give a runner production credentials.
- Run production on the same server unless you accept that a host compromise reaches it.

## Reporting

See [SECURITY.md](../../SECURITY.md).
