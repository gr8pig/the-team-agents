# Architecture overview

The Team runs AI coding agents on one Linux server, inside limits that you set. This
repository holds the glue: a stdlib Python API, a React dashboard, the runner scripts,
schemas, policy files and deploy scripts. The agent runtime, the memory service, the
coding CLIs and the models are third-party software that is not included.

## Planes

```mermaid
flowchart TB
  op([You: browser and SSH])

  subgraph surface[Human surface]
    ui[Dashboard<br/>surface/ui]
    api[Team API<br/>surface/api]
  end

  subgraph control[Control plane]
    hermes[Hermes Agent container<br/>profiles and task boards]
  end

  subgraph memory[Memory plane]
    hindsight[Hindsight]
    pg[(PostgreSQL + pgvector)]
  end

  subgraph execution[Execution plane]
    queue[Per-project queue]
    job[agent-job<br/>run-project user]
    wt[git worktree on an agent branch]
    cli[Claude Code or Codex CLI]
  end

  office[Office worker, optional<br/>run-office user]
  git[(Your git host)]
  models[(Model providers)]

  op --> ui --> api
  api -->|boards and drafts| hermes
  api -->|run records and budgets| job
  api -->|health and bank statistics| hindsight
  api -->|queued chats| office
  hermes -->|SSH| queue
  hermes <--> hindsight
  hindsight --- pg
  queue --> job --> wt --> cli
  job -.->|push only when asked| git
  cli --> models
  hermes --> models
  hindsight --> models
  office --> models
```

| Plane | What it does | In this repository | Third party |
|---|---|---|---|
| Human surface | Dashboard and its API | `surface/ui`, `surface/api` | Node, Python, a web server or reverse proxy |
| Control | Agent profiles, task boards, coordination | `docker/hermes`, `profiles/`, `scripts/deploy-hermes.sh` | Hermes Agent (container image) |
| Memory | Long-term memory for Hermes profiles | `docker/hindsight`, `scripts/deploy-hindsight.sh` | Hindsight, PostgreSQL with pgvector, an LLM API for extraction |
| Execution | One task, one worktree, one branch | `runners/`, `schemas/`, `policies/` | git, Claude Code CLI or Codex CLI, a model API or subscription |
| Office worker (optional) | Answers chats in the office view | `scripts/office-claude-worker.py` | Claude Code CLI with a subscription sign-in |
| Operations | Health check, backup, housekeeping, emergency stop | `scripts/` | systemd, age |

## Files that configure it

| File | Purpose |
|---|---|
| `projects.yaml` | Project registry. Drives pages, boards, memory banks and profiles. |
| `policies/policy.yaml` | Risk classes, protected paths, concurrency. |
| `policies/budgets.json`, `policies/pricing.json` | Spend limits and the prices used to estimate cost. |
| `policies/scheduling.json` | Dated off-peak price calendar. |
| `GATES.md`, `decisions/` | Things only a person may clear, and questions waiting for an answer. |

## Rules the code enforces

- Runner accounts are removed from `sudo` and `docker` groups (`scripts/create-runner.sh`).
- Every run gets its own git worktree and an `agent/<project>/…` branch. Pushing is
  opt-in and only ever pushes that branch (`runners/agent-job`).
- A task file must say `production_access: false` (`runners/lib/policy.py`).
- When budgets are enabled, money is reserved before a runner starts
  (`runners/lib/budget.py`).
- Queueing, time windows and dependencies are decided by Python, with no model calls
  (`runners/lib/scheduling.py`).
- The Hermes container does not get the Docker socket (`docker/hermes`).
- The API answers with a degraded section, not an error page, when a data source is down.

## What it does not do

- A task on a Hermes board is **not** copied into a runner queue. A runner gets work when
  you, or an agent you instruct, call `agent-job` with a task file.
- Second-model review (`runners/agent-review`) is a command you run. The queue does not
  run or require it.
- Runners do not read or write long-term memory.
- There is no production deployment pipeline. Branch protection, CI and releases are yours.

## Read next

- [Control plane](control-plane.md)
- [Memory and context](memory-and-context.md)
- [Interaction model](interaction-model.md)
- [Threat model](threat-model.md)
- [Network](network.md)
- [Deploy](../DEPLOY.md)
