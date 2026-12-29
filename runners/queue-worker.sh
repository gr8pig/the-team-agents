#!/usr/bin/env bash
# queue-worker.sh <project> — consume /srv/ai-runners/<project>/queue/*.json
#
# Each queue item is a task JSON (schemas/task.schema.json) plus an optional
# "engine" field ("claude"|"codex"). The worker runs agent-job exactly once per
# item and records the outcome by moving the item to done/ or failed/.
#
# Runs as the low-privilege runner user under systemd (the-team-runner@<project>).
set -euo pipefail

PROJECT="${1:?usage: queue-worker.sh <project>}"
RUNNER_ROOT="${RUNNER_ROOT:-/srv/ai-runners/$PROJECT}"
QUEUE="$RUNNER_ROOT/queue"
POLL_SECONDS="${QUEUE_POLL_SECONDS:-5}"
BUDGET_RETRY_SECONDS="${QUEUE_BUDGET_RETRY_SECONDS:-60}"
WORKER_BIN="${AGENT_JOB_BIN:-$RUNNER_ROOT/bin/agent-job}"
SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$SELF_DIR/lib/scheduling.py" ]; then
  SCHEDULER="$SELF_DIR/lib/scheduling.py"
else
  SCHEDULER="$SELF_DIR/../lib/scheduling.py"
fi

log() { printf '%s [queue-worker %s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$PROJECT" "$*" >&2; }

mkdir -p "$QUEUE/pending" "$QUEUE/deferred" "$QUEUE/running" "$QUEUE/done" "$QUEUE/failed" "$QUEUE/blocked" "$RUNNER_ROOT/runs"
next_budget_retry=0

log "watching $QUEUE/pending (poll ${POLL_SECONDS}s, bin $WORKER_BIN)"
while :; do
  retry_args=()
  if [ "$(date +%s)" -ge "$next_budget_retry" ]; then
    next_budget_retry=$(( $(date +%s) + BUDGET_RETRY_SECONDS ))
    retry_args=(--retry-blocked)
  fi
  # Python owns validation, dependencies, ordering, discount windows and the
  # atomic claim. Waiting tasks stay durable without waking a model.
  job="$(python3 "$SCHEDULER" claim --runner-root "$RUNNER_ROOT" --project "$PROJECT" \
    ${retry_args[@]+"${retry_args[@]}"})" || { log "admission unavailable; keeping tasks stored"; sleep "$POLL_SECONDS"; continue; }
  if [ -z "$job" ]; then sleep "$POLL_SECONDS"; continue; fi

  base="$(basename "$job")"
  task_id="$(basename "$base" .json)"
  # Engine selector: explicit "engine" wins, then the task's "worker", then claude.
  engine="$(python3 -c 'import json,sys;d=json.load(open(sys.argv[1]));print(d.get("engine") or d.get("worker") or "claude")' "$QUEUE/running/$base" 2>/dev/null || echo claude)"
  # Keep held subscription work durable without retrying the model or rotating
  # accounts. A conservative hold can also delay later jobs in this queue.
  if [ "$engine" = claude ] && [ "${TEAM_CLAUDE_PROVIDER:-}" = claudeai ]; then
    if ! python3 "$RUNNER_ROOT/lib/claude_subscription.py" check; then
      mv "$QUEUE/running/$base" "$QUEUE/pending/$base"
      sleep 60
      continue
    fi
  fi
  log "running $task_id (engine=$engine)"
  set +e
  "$WORKER_BIN" run --engine "$engine" --project "$PROJECT" --task-file "$QUEUE/running/$base" >> "$RUNNER_ROOT/runs/queue-worker.log" 2>&1
  rc=$?
  set -e
  case "$rc" in
    0) mv "$QUEUE/running/$base" "$QUEUE/done/$base";;
    3) next_budget_retry=$(( $(date +%s) + BUDGET_RETRY_SECONDS )); mv "$QUEUE/running/$base" "$QUEUE/blocked/$base";;
    4) mv "$QUEUE/running/$base" "$QUEUE/deferred/$base";;
    *) mv "$QUEUE/running/$base" "$QUEUE/failed/$base";;
  esac
  log "$task_id finished rc=$rc"
done
