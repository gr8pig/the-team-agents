<div align="center">

# The Team

**Run a small company of AI coding agents on one server you own, and stay the person in charge.**

[![CI](https://github.com/gr8pig/the-team-agents/actions/workflows/ci.yml/badge.svg)](https://github.com/gr8pig/the-team-agents/actions/workflows/ci.yml)
[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB)
![Node 22.18+](https://img.shields.io/badge/node-22.18%2B-5FA04E)
![API dependencies: none](https://img.shields.io/badge/API%20dependencies-stdlib%20only-lightgrey)

[Quick start](#quick-start) · [What you get](#what-you-get) · [How it works](#how-it-works) · [The story](docs/STORY.md) · [Docs](docs/README.md)

<img src="docs/screenshots/office.png" alt="The office view: agents as colleagues on floors, one floor per project" width="100%">

</div>

## Why

Coding agents are good at doing work and bad at knowing when to stop and ask. Run
several of them across several projects and you get a second problem: nobody, including
you, can see what was decided last week, what is waiting, or what it cost.

The Team is the glue that fixes that on a single Linux box:

- **One registry, many projects.** Add a project to `projects.yaml` and it gets a task
  board, a memory bank, an agent profile and a page in the dashboard.
- **Agents ask, you answer.** Questions that need a human land in a decision register
  and a "needs you" list. An answer is recorded. It is never executed by itself.
- **Work is fenced in.** Every run happens as a low-privilege user, in its own git
  worktree, on its own `agent/…` branch, and the runner pushes only that branch. Turn on
  branch protection so nothing else can reach `main`.
- **Money is reserved before it is spent.** Per-project budgets, off-peak queueing, and
  unknown costs shown as unknown instead of free.
- **You can see all of it from your phone.**

## Quick start

The demo runs on a laptop with fictional data. No server, no API keys, no model calls.

```bash
git clone https://github.com/gr8pig/the-team-agents.git
cd the-team-agents
./quickstart.sh
```

Then open <http://localhost:3012>. You need Python 3.11+ and Node 22.18+.

More in [docs/QUICKSTART.md](docs/QUICKSTART.md), including how to add your own project.
To run it for real on a VPS, see [docs/DEPLOY.md](docs/DEPLOY.md).

## What you get

| | |
|---|---|
| <img src="docs/screenshots/overview.png" alt="Overview page"> | <img src="docs/screenshots/work-board.png" alt="Work board"> |
| **Overview.** What is running, what is blocked, and what is waiting for you. | **Work board.** Every task across every project, in bands by state. |
| <img src="docs/screenshots/project.png" alt="A project page"> | <img src="docs/screenshots/decisions.png" alt="Decision register"> |
| **Project pages.** One per project, split by business area, with budget and recent runs. | **Decisions.** The questions agents could not answer alone, answered in one place. |
| <img src="docs/screenshots/task.png" alt="A piece of work, top to bottom"> | <img src="docs/screenshots/runs.png" alt="Runs page"> |
| **A piece of work.** Brief, plan, execution, output and verdict, top to bottom. | **Runs.** Each job with its log, result and token use. |

<p align="center">
  <img src="docs/screenshots/mobile-overview.png" alt="Overview on a phone" width="30%">
  &nbsp;&nbsp;
  <img src="docs/screenshots/mobile-office.png" alt="Office on a phone" width="30%">
</p>

### The office

The office draws your agents as colleagues in a small building, one floor per project.
Click a worker to see what is on their desk, what they remember, and what they are
waiting for. It began as a bit of fun and turned into the fastest way to see who is
stuck. Walking around is decoration; it never starts work. See [docs/office.md](docs/office.md).

## How it works

```mermaid
flowchart LR
  you([You]) --> ui[Dashboard] --> api[Team API]
  api --> boards[Agent profiles<br/>and task boards]
  api --> runs[Run records<br/>and budgets]
  boards --> queue[Per-project queue]
  queue --> job[agent-job<br/>low-privilege user]
  job --> wt[git worktree<br/>agent branch]
  wt --> cli[Claude Code<br/>or Codex CLI]
  boards <--> mem[(Long-term memory)]
```

| Part | Where | What it is |
|---|---|---|
| Dashboard | `surface/ui` | React and Vite. Reads well on a phone. |
| Team API | `surface/api` | Python standard library only. Binds to loopback. |
| Runners | `runners/` | One task, one worktree, one branch. Budget and policy checks before a run. |
| Policies | `policies/`, `schemas/` | Risk classes, protected paths, budgets, prices, off-peak calendar. |
| Registry | `projects.yaml` | The single list of projects everything else is generated from. |
| Human gates | `GATES.md`, `decisions/` | What only a person may clear, and questions waiting for an answer. |
| Operations | `scripts/`, `docker/` | Deploy, health check, backup, housekeeping, emergency stop. |

**Not included:** the agent runtime ([Hermes Agent](docs/DEPLOY.md)), the memory service
(Hindsight), the coding CLIs (Claude Code, Codex) and the models. You bring your own
accounts and keys. The demo needs none of them.

Full write-up: [architecture overview](docs/architecture/overview.md) and
[threat model](docs/architecture/threat-model.md).

## What it will not do

Stated plainly, because these are the things people assume:

- It does not deploy to production. Branch protection, CI and releases stay yours.
- It does not copy a card on a board into a runner queue by itself. A person, or an
  agent you instructed, starts the run.
- It does not run the second-model review for you. That is a command you run.
- It is not hardened for strangers. It is built for one operator on one server. Never
  expose the API to the internet; read [SECURITY.md](SECURITY.md) first.

## The story

This grew out of three months of running real projects through it: an afternoon
migration, an evening of attacking it on purpose, and a long tail of making it cheap
and dull. The short version, including the parts that went wrong, is in
[docs/STORY.md](docs/STORY.md).

> Nothing shipped itself. That was the point.

## Repository layout

```text
projects.yaml     the project registry (fictional examples; replace with yours)
surface/api/      the Team API
surface/ui/       the dashboard
runners/          agent-job, queue worker, budget and policy checks
policies/         policy, budgets, pricing, scheduling
schemas/          task, result, review and registry schemas
profiles/         one agent profile per project (examples)
decisions/        decision registers (example)
demo/             laptop demo with fictional data
scripts/          deploy and operations scripts
docker/           compose files for the third-party services
docs/             quick start, deploy, architecture, operations
```

## Licence

[PolyForm Noncommercial 1.0.0](LICENSE). You may use, change and share it for any
noncommercial purpose. Commercial use needs a separate licence from the author.

Every project, person and number in the demo data is invented.
