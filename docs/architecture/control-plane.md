# Control plane

The control plane decides what should be done and records it. It does not edit your
repositories itself; that happens on the [execution plane](overview.md#planes).

## Hermes Agent

[Hermes Agent](https://github.com/NousResearch/hermes-agent) is third-party software.
`docker/hermes/docker-compose.yml` runs a pinned image of it as `hermes-control`:

- state in `/srv/hermes/data`, secrets in `/srv/hermes/.env`;
- dashboard on `127.0.0.1:9119`, behind a username and password;
- no Docker socket, `no-new-privileges`, CPU, memory and process limits;
- on the external Docker networks `ai-memory` and `the-team`.

## Profiles

Each `profiles/<name>/SOUL.md` describes one role: what it owns, its rules and which
memory bank it uses. The set includes a coordinator (`chief`), a profile per example
project, `research` and `ops-readonly`. `profiles/roster-metadata.json` adds the titles,
floors and short summaries that the office view shows.

`scripts/deploy-hermes.sh` creates a fixed list of profiles. `scripts/setup-projects.sh`
creates a board, a memory bank and a profile for each project in the registry.

## Project registry

`projects.yaml` is the one list of projects. The shape is defined in
`schemas/registry.schema.json`.

| Field | Meaning |
|---|---|
| `id`, `name`, `tagline` | Identity. `id` is lowercase letters, digits and hyphens. |
| `status`, `kind` | `active`, `planned` or `archived`; `product`, `research-programme`, `studio` or `subproject`. |
| `roots`, `repo` | Where the code lives and its default branch. |
| `board`, `bank`, `profile` | Task board, memory bank and Hermes profile. |
| `runner` | The runner account, or `null` if the project has none. |
| `links`, `subprojects`, `parent` | Related pages and nesting. |
| `ops_surface`, `domains` | Optional. Domains become tabs on the project page. |

It is read by a small parser in the API, not a full YAML library. Stick to the constructs
the example file uses: no anchors and no multi-line strings.

## Task contract

A runner only accepts a JSON file that matches `schemas/task.schema.json`.

```json
{
  "task_id": "t_001",
  "project": "harbor",
  "title": "Add a lease-expiry filter",
  "objective": "Let the lease list be filtered to leases ending within 90 days.",
  "acceptance": ["The filter shows only matching leases", "Existing tests pass"],
  "test_commands": ["npm test"],
  "risk": "low",
  "worker": "codex",
  "production_access": false,
  "scope": { "allowed_paths": ["src/features/leasing"] },
  "max_runtime_minutes": 30,
  "schedule": { "mode": "anytime" }
}
```

At admission the runner refuses the task when:

- the schema does not match, or `production_access` is not `false`;
- the worker or risk class is unknown;
- the risk is `high` and there is no `reviewer`, or the worker is `hermes`;
- the reviewer equals the worker;
- an allowed path overlaps a forbidden path or a protected path from `policy.yaml`;
- the project already has the maximum number of active jobs.

`policy.yaml` also describes an intended review flow for each risk class. Only the checks
above are enforced by code. Enforce the rest with branch protection and your own review.

## Tasks on the board

The dashboard saves new tasks as inactive drafts. You can edit, hold and archive them.
Starting one is switched off until you set `TEAM_TASK_START_ENABLED=true`. When it is on,
the API also refuses high-risk work, briefs with a time window or dependency, and a start
that would exceed four active tasks in total or two for one agent. A started task is marked
`ready` on the Hermes board, or queued for the office worker when the brief names `claude`
as the worker.

The office worker runs Claude with no file or shell tools, so its result is text for you to
review, not a code change.

## Sending work to a runner

`scripts/deploy-runners.sh` gives the Hermes container an SSH key for the runner accounts
and adds `runner-<project>` host aliases. The commands on the other side are:

```bash
agent-job enqueue --project harbor --task-file task.json   # store it for the queue worker
agent-job list    --project harbor
agent-job status  --project harbor --task t_001
```

Nothing dispatches board tasks to these queues automatically.
