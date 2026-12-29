#!/usr/bin/env bash
# Daily, deterministic housekeeping (no model calls):
#   - prune git worktrees whose agent branch is already merged or older than N days
#   - drop finished queue items older than N days
#   - report disk usage of the runner roots
#
# Never deletes a worktree with uncommitted changes or an unmerged branch.
set -euo pipefail

KEEP_DAYS="${KEEP_DAYS:-14}"
RUNNER_ROOT_BASE="${RUNNER_ROOT_BASE:-/srv/ai-runners}"
EVENTS="${TEAM_EVENTS_PATH:-/srv/the-team/state/events.jsonl}"
dry="${DRY_RUN:-0}"
now_epoch="$(date -u +%s)"

log_event() {
  printf '{"ts":"%s","type":"housekeeping","action":"%s","target":"%s","status":"%s"}\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$2" "$3" >> "$EVENTS"
}

for root in "$RUNNER_ROOT_BASE"/*; do
  [ -d "$root/worktrees" ] || continue
  project="$(basename "$root")"
  for wt in "$root/worktrees"/*; do
    [ -d "$wt" ] || continue
    task="$(basename "$wt")"
    age_days=$(( (now_epoch - $(stat -c %Y "$wt")) / 86400 ))
    [ "$age_days" -ge "$KEEP_DAYS" ] || continue
    if [ -n "$(git -C "$wt" status --porcelain 2>/dev/null)" ]; then
      log_event "worktree_skipped_dirty" "$project/$task" ok
      continue
    fi
    branch="$(git -C "$wt" rev-parse --abbrev-ref HEAD 2>/dev/null || echo '')"
    if git -C "$root/repo" merge-base --is-ancestor "$branch" origin/HEAD 2>/dev/null; then
      if [ "$dry" = "1" ]; then
        echo "would remove merged worktree $project/$task ($age_days days)"
      else
        git -C "$root/repo" worktree remove --force "$wt" && git -C "$root/repo" branch -d "$branch" >/dev/null 2>&1 || true
        log_event "worktree_removed_merged" "$project/$task" ok
      fi
    else
      log_event "worktree_kept_unmerged" "$project/$task" ok
    fi
  done

  # finished queue items
  for state in done failed; do
    for item in "$root/queue/$state"/*.json; do
      [ -e "$item" ] || continue
      age_days=$(( (now_epoch - $(stat -c %Y "$item")) / 86400 ))
      if [ "$age_days" -ge "$KEEP_DAYS" ]; then
        if [ "$dry" = "1" ]; then echo "would prune $state/$item"; else rm -f -- "$item"; fi
      fi
    done
  done
  echo "$project: $(du -sh "$root" 2>/dev/null | cut -f1) used"
done
