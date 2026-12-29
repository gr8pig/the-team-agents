#!/usr/bin/env bash
# create-runner.sh <project> <repo-url> — create a low-privilege runner account.
#
#   run-<project>  : no sudo, no docker group, home /srv/ai-runners/<project>/home
#   bin/ lib/ schemas/ policies/ : the toolchain, root-owned and read-only to the runner
#   repo/          : clone of <repo-url>
#   worktrees/     : one worktree per job (created by agent-job)
#   runs/          : task.json / result.json / state.json / logs per job
#   agent.env      : 0640 root:run-<project>, placeholders only (never real secrets in git)
# The layout is enforced by install-runner-tooling.sh. Re-running is safe.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$SCRIPT_DIR/../runners/lib/common.sh" ]; then
  # shellcheck source=../runners/lib/common.sh
  . "$SCRIPT_DIR/../runners/lib/common.sh"
else
  log() { printf '%s [create-runner] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }
  warn() { log "WARN: $*"; }
  die() { log "ERROR: $*"; exit "${2:-1}"; }
  have_cmd() { command -v "$1" >/dev/null 2>&1; }
  need_cmd() { have_cmd "$1" || die "missing required command: $1"; }
fi
AGENT_LOG_TAG=create-runner

usage() { sed -n '2,12p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' >&2; }
if [ "$#" -lt 2 ]; then
  usage
  exit 2
fi
PROJECT="$1"
REPO_URL="$2"
printf '%s' "$PROJECT" | grep -Eq '^[a-z0-9][a-z0-9-]{1,31}$' || die "invalid project id '$PROJECT'" 2

RUNNER_USER="run-$PROJECT"
ROOT_DIR="/srv/ai-runners/$PROJECT"
REPO_SRC="${THE_TEAM_REPO:-$(cd "$SCRIPT_DIR/.." && pwd)}"
[ -d "$REPO_SRC/runners" ] || die "no runners/ next to $SCRIPT_DIR (set THE_TEAM_REPO=<repo>)" 2

AS_ROOT=""
if [ "$(id -u)" -ne 0 ]; then
  need_cmd sudo
  AS_ROOT="sudo"
fi
as_root() { if [ -n "$AS_ROOT" ]; then "$AS_ROOT" "$@"; else "$@"; fi; }
as_user() {
  if have_cmd sudo; then
    sudo -u "$RUNNER_USER" -H "$@"
  else
    su -s /bin/bash -c "$(printf '%q ' "$@")" "$RUNNER_USER"
  fi
}

# ------------------------------------------------------------------- account
HOME_DIR="$ROOT_DIR/home"
as_root install -d -o root -g root -m 0755 "$(dirname "$ROOT_DIR")"
if id -u "$RUNNER_USER" >/dev/null 2>&1; then
  log "user $RUNNER_USER already exists"
  [ "$(getent passwd "$RUNNER_USER" | cut -d: -f6)" = "$HOME_DIR" ] ||
    warn "$RUNNER_USER has another home directory; expected $HOME_DIR"
else
  log "creating user $RUNNER_USER (home $HOME_DIR)"
  as_root useradd --no-create-home --user-group --home-dir "$HOME_DIR" --shell /bin/bash "$RUNNER_USER"
fi
for grp in sudo docker adm systemd-journal; do
  if id -nG "$RUNNER_USER" 2>/dev/null | tr ' ' '\n' | grep -qx "$grp"; then
    as_root gpasswd -d "$RUNNER_USER" "$grp" >/dev/null
    log "removed $RUNNER_USER from group $grp (runners never get docker/sudo)"
  fi
done

# ------------------------------------------------------------ toolchain + directories
as_root bash "$SCRIPT_DIR/install-runner-tooling.sh" "$REPO_SRC" "$ROOT_DIR" "$RUNNER_USER"

# --------------------------------------------------------------------- clone
if as_root test -d "$ROOT_DIR/repo/.git"; then
  log "repo already cloned at $ROOT_DIR/repo (leaving as is)"
else
  log "cloning $REPO_URL -> $ROOT_DIR/repo"
  as_user git clone --quiet "$REPO_URL" "$ROOT_DIR/repo"
fi

# ------------------------------------------------------------------ agent.env
ENV_FILE="$ROOT_DIR/agent.env"
if as_root test -f "$ENV_FILE"; then
  log "agent.env already present — left untouched ($ENV_FILE)"
else
  tmp_env="$(mktemp "${TMPDIR:-/tmp}/runner-env.XXXXXX")"
  cat >"$tmp_env" <<EOF
# agent.env — wiring and engine credentials for $RUNNER_USER. root:$RUNNER_USER 0640; never in git.
RUNNER_ROOT=$ROOT_DIR
AGENT_REPO_DIR=$ROOT_DIR/repo
AGENT_SCHEMA_DIR=$ROOT_DIR/schemas
AGENT_POLICY_FILE=$ROOT_DIR/policies/policy.yaml
AGENT_BUDGET_LEDGER=$ROOT_DIR/state/budget-ledger.json
PATH=$ROOT_DIR/bin:/usr/local/bin:/usr/bin:/bin

# --- Codex / DeepSeek worker -------------------------------------------------
DEEPSEEK_API_KEY=
OPENAI_BASE_URL=https://api.deepseek.com

# --- Claude Code worker (Vertex AI) ------------------------------------------
CLAUDE_CODE_USE_VERTEX=1
CLOUD_ML_REGION=us-east5
ANTHROPIC_VERTEX_PROJECT_ID=
GOOGLE_APPLICATION_CREDENTIALS=$ROOT_DIR/home/vertex-sa.json
EOF
  as_root install -m 0640 -o root -g "$RUNNER_USER" "$tmp_env" "$ENV_FILE"
  find "$tmp_env" -delete
  log "wrote $ENV_FILE (0640 root:$RUNNER_USER, placeholders only)"
fi

cat <<EOF

runner $RUNNER_USER is ready.
next steps (human, on the host):
  1. fill the engine credentials in $ENV_FILE (DEEPSEEK_API_KEY, Vertex service account)
  2. put the Vertex SA json at $ROOT_DIR/home/vertex-sa.json (readable by $RUNNER_USER only)
  3. smoke test:  sudo -u $RUNNER_USER $ROOT_DIR/bin/agent-job list --project $PROJECT --json
  4. start a job: sudo -u $RUNNER_USER $ROOT_DIR/bin/agent-job run --engine codex \\
       --project $PROJECT --task-file /path/to/task.json
EOF
log "create-runner complete"
