#!/usr/bin/env bash
# lib/worktree.sh — git worktree lifecycle helpers (sourced by agent-job).
# Every job gets exactly one worktree on its own agent/<project>/<task>-<slug>
# branch. Nothing here ever touches main/master or the primary checkout.

repo_default_branch() { # repo -> origin/<branch> when known, else HEAD
  local repo="$1" ref="" cand=""
  ref="$(git -C "$repo" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null || true)"
  if [ -n "$ref" ]; then
    printf '%s\n' "$ref"
    return 0
  fi
  for cand in origin/main origin/master; do
    if git -C "$repo" show-ref --verify --quiet "refs/remotes/$cand"; then
      printf '%s\n' "$cand"
      return 0
    fi
  done
  printf 'HEAD\n'
}

repo_has_remote() { [ -n "$(git -C "$1" remote 2>/dev/null)" ]; }

local_branch_exists() { git -C "$1" show-ref --verify --quiet "refs/heads/$2"; }

repo_fetch() {
  local repo="$1"
  if repo_has_remote "$repo"; then
    git -C "$repo" fetch --quiet --prune origin || warn "git fetch origin failed in $repo (continuing)"
  fi
}

worktree_add() { # <repo> <worktree> <branch> <base-ref>
  git -C "$1" worktree add --quiet -b "$3" "$2" "$4"
}

worktree_porcelain() { git -C "$1" status --porcelain 2>/dev/null || true; }
worktree_head() { git -C "$1" rev-parse HEAD 2>/dev/null || true; }
worktree_branch() { git -C "$1" rev-parse --abbrev-ref HEAD 2>/dev/null || true; }

worktree_commit_all() { # <worktree> <message> — committer identity is pinned.
  git -C "$1" add -A
  git -C "$1" -c user.name="${AGENT_COMMIT_NAME:-agent-runner}" \
    -c user.email="${AGENT_COMMIT_EMAIL:-agent-runner@the-team.local}" \
    commit --quiet -m "$2"
}

worktree_diffstat() { git -C "$1" diff --stat "$2" "$3" 2>/dev/null || true; }
worktree_changed_files() { git -C "$1" diff --name-only "$2" "$3" 2>/dev/null || true; }
