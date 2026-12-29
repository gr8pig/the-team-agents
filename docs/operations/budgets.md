# Budgets

Before a runner starts, `agent-job` reserves money in a shared ledger. If nothing is left,
the run is refused with exit code `3` and no model is called.

## Settings

On a deployed server the settings are in `/srv/the-team/state/budgets/config.json`. The
first deploy copies `policies/budgets.json` there; later deploys keep your edits.

```json
{
  "enabled": true,
  "currency": "USD",
  "timezone": "Europe/Berlin",
  "reset_hour": 3,
  "daily_usd": 1,
  "per_run_usd": 1,
  "project_daily_usd": 1,
  "projects": {}
}
```

`daily_usd` is the ceiling across all projects, and `project_daily_usd` applies to each
project. Override one project with
`"projects": {"harbor": {"daily_usd": 2, "per_run_usd": 0.5}}`. All fields are required and
unknown fields are rejected.

Change them in the dashboard under **Work board → Daily usage and budget → Budget
controls**, or edit the file. The API accepts budget changes only through its unix socket,
so the controls work behind your reverse proxy and not with the bearer token.

Enforcement needs `AGENT_BUDGET_CONFIG` and `AGENT_BUDGET_LEDGER` in the runner's
`agent.env`, and the runner user in the `team-runners` group. A runner without the first
variable runs **unlimited**.

## How a reservation works

The amount reserved is the smallest of the per-run limit, what is left today overall, what
is left today for the project, and the task's own `budget.max_cost_usd`. After the run it
becomes the recorded cost. If the cost is unknown (timeout, crash, unpriced model) the full
reservation stays, across day boundaries, until you settle it. With the default limits one
unsettled run blocks all further runs.

- **Claude Code** also receives `--max-budget-usd`. That is the CLI's own estimate.
- **Codex** is limited only at admission, so one run can overshoot.

Token costs are estimated from `policies/pricing.json`, installed as
`/srv/the-team/state/budgets/pricing.json` and overwritten on each deploy. Check the prices
against your provider and add your models. No price is guessed for an unknown model.

## Settle an unknown run

Check the real cost with your provider, then:

```bash
sudo python3 /srv/ai-runners/<project>/lib/budget.py settle \
  --ledger /srv/the-team/state/budgets/usage/ledger.json \
  --project <project> --task t_001 \
  --result /srv/ai-runners/<project>/runs/t_001/result.json \
  --amount-usd 0.03
```

## What the ledger does not cover

It counts `agent-job` runs and, if you turn them on, paid idea reviews. Hermes agents,
Hindsight's fact extraction and the office worker spend outside it. Set a spending limit at
each provider as well. The office worker has its own daily turn cap
(`TEAM_OFFICE_DAILY_TURNS`, 40 by default).
