# The office view

`/office` draws your agents as workers in a small isometric building. It is another view of
the same data as the rest of the dashboard: tasks, decisions, runs, budgets and notes.

**Walking around is decoration.** Movement happens in your browser. It never changes a task,
starts an agent or records that work happened.

**Preview sample office** (or `?demo=1`) shows built-in sample data with no API.

## The building

There is one floor per project in the registry, plus an executive floor for the
coordinator. The example project `beacon` has two floors, one for outreach desks and one
for the lab; that split is written into the UI (`surface/ui/src/pages/team/office-model.ts`).
Change floors with the elevator or open the directory, which shows blocked and running
counts. Each floor has four rooms: engineering, boardroom, studio and research lab.

Workers come from the agent profiles. Their state is read from the task feed and gateway
status:

| State | Meaning |
|---|---|
| Needs you | Has a blocked task waiting for your input |
| Working | Has a running task or an active reply |
| Available | Its gateway is running |
| Gateway offline | Its gateway is not running |
| Unknown | The feed could not be read. No activity is guessed. |

## What you can do

**Needs you** collects, across floors, blocked tasks, decisions that block a build, failed
replies and suggestions.

Click a worker for four tabs:

- **Work:** what is waiting on your answer, the tasks on their desk, *Plan a task* (saved as
  a draft) and *Talk to*.
- **Briefing:** a short role summary, plain or detailed, and the persona card.
- **Memory:** keyword search over recorded notes and tasks, the working notes, and locally
  stored long-term notes. You can add a working note.
- **Ideas:** suggestions to and from colleagues.

Below the floor are panels for the **Team** roster, the **Project** (tasks, decisions,
runner jobs with logs, budgets and usage, a daily journal), **Collaboration** and **Ideas**.
On the executive floor the project panel is a company overview, where an instruction can be
turned into a task draft. Collaboration is hidden in the sample office.

## Chats, consults and meetings

These are queued by the API and answered by a separate worker,
`scripts/office-claude-worker.py`, which runs Claude Code with a subscription sign-in and
no file or shell tools. Without that worker, messages stay queued. It stops at a daily turn
cap and when the [subscription is on hold](operations/runbook.md#claude-subscription-hold).

A consult has two agents. A meeting has up to four.

The Collaboration panel also has an email intake list. This repository does not include a
mail reader, so it stays empty unless you send items to `POST /office/intake` yourself.
Treat any such text as untrusted.

## Ideas

An agent or you can write a short proposal: what was observed, the benefit, the smallest
experiment, what is uncertain and the sources. A colleague can respond once and the author
can revise once. You accept, defer or reject it. An accepted idea becomes one blocked task
draft. Paid automatic reviews are off unless you set `TEAM_IDEA_REVIEWS_ENABLED=true`.

## Controls

| Key | Action |
|---|---|
| `Space` | Pause or resume animation |
| `I` | Everything waiting on you |
| `⌘K` or `Ctrl+K` | Jump to a worker, floor or record |
| `M` | Move mode |
| `F` | Camera follows the selected worker |
| `N` | Day or night |
| `R` | Send everyone to their desks |
| `[` `]` | Previous or next floor |
| `+` `-`, arrows | Zoom and pan |
| `?` | Shortcut help |
| `Esc` | Leave move mode or close a panel |

Drag to pan and pinch to zoom on touch screens. Positions and preferences are saved in your
browser's local storage. Sound is off until you turn it on.
