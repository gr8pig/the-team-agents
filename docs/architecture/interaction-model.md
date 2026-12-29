# Interaction model

One person runs the system. The API calls this role the founder. There are no user
accounts or roles: whoever can reach the API with its token, or through its unix socket,
has full founder rights.

## Where you act

| You want to | Use |
|---|---|
| See what is running, blocked or waiting for you | Dashboard overview, work board and [office](../office.md) |
| Write, edit, hold or start a task | Dashboard (saved as a draft first) |
| Answer a question an agent or plan raised | A project's decisions page |
| Change spend limits | Work board budget controls, through the unix-socket proxy only |
| Talk to an agent | Hermes (its dashboard or a chat platform you connect), or the office view |
| Run code work | `agent-job` on the server |
| Stop everything | `scripts/emergency-stop.sh` |

## What waits for a person

- **Gates** (`GATES.md`): steps an agent must not take, such as creating accounts or
  approving spend. The dashboard lists them.
- **Decisions** (`decisions/<project>.json`): open questions with options. Recording an
  answer stores it. It does not start work by itself.
- **Drafts**: every task created in the dashboard waits until you start it.
- **Results**: a run ends with a branch and a `result.json`. A status other than `success`
  sets `needs_human`. Merging is always your step.

## How agents talk to each other

Coordination is recorded work, not free chat. A task, a comment, a consult or meeting in
the office, or an idea with one peer response and at most one revision. Each has a fixed
end, so two agents cannot keep a conversation going without you.

## Evidence

A runner's result lists the tests the agent says it ran. `agent-job` records the branch,
commit and changed files itself, but it does not re-run the tests and does not compare the
changed files with the task's allowed paths. Read the diff and run CI before merging.
