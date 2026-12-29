# Cost-lean execution

Waiting costs nothing: ordering, dependencies and time windows are decided by Python with
no model calls (`runners/lib/scheduling.py`).

## Scheduling a task

```json
"schedule": {
  "mode": "off_peak",
  "not_before": "2027-01-10T20:00:00+01:00",
  "priority": "low",
  "depends_on": ["t_001"]
}
```

| Field | Effect |
|---|---|
| `mode` | `off_peak` or `anytime` |
| `not_before` | Earliest start, with a timezone |
| `priority` | `low`, `medium` or `high`, used to order the queue |
| `depends_on` | Task ids in the same project that must have ended with `success` |

`agent-job enqueue` sets `off_peak` for Codex tasks that have no schedule, and `anytime`
for the rest. `agent-job run` checks the same rules and exits `4` if the task must wait.

## Off-peak calendar

`off_peak` is for providers that charge less at certain hours. The shipped
`policies/scheduling.json` describes DeepSeek's windows and only works with the `codex`
engine and a model listed in the file (set by `AGENT_CODEX_MODEL`). A task starts only when
its whole maximum runtime, plus a buffer, fits outside the peak hours.

**The calendar expires.** It has `verified_at` and `valid_until` dates, and the file in
this repository may already be past them. When it is, off-peak tasks are held rather than
run at an unverified price. Check your provider's current price page, update the hours,
models and both dates, and redeploy the runners. Or set `"mode": "anytime"`.

## Other ways to spend less

- Keep tasks small, with a short `max_runtime_minutes` (5 to 240).
- Set `budget.max_cost_usd` on a task.
- Use `--dry-run` to check a task file before paying for it.
- Leave paid idea reviews off (`TEAM_IDEA_REVIEWS_ENABLED=false`, the default).
- Lower `AGENT_CLAUDE_MAX_TURNS` (40 by default).

See [budgets](budgets.md) for hard limits.
