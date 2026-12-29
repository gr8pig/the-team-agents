#!/usr/bin/env bash
# Deploy the office worker: the service that answers office chats and meetings by
# running Claude Code under a separate `run-office` account, plus the proactive
# timer and the scoped MCP tools. Idempotent.
#
#   bash scripts/deploy-office-worker.sh
#
# Run from your own machine, after deploy-team-api.sh and deploy-runners.sh.
#
#   VPS_HOST                required, e.g. admin@203.0.113.10
#   VPS_KEY                 SSH key (default ~/.ssh/id_ed25519_team_vps)
#   OFFICE_CLAUDE_ENV_FROM  project whose runner already has a Claude sign-in; its
#                           Claude settings are copied to run-office on the server
#                           (default: the first project in projects.yaml with a runner)
#
# run-office gets no sudo and no docker group. It can read, never write, the
# repository clones of the projects that have a runner in projects.yaml.
set -euo pipefail

VPS_HOST="${VPS_HOST:?set VPS_HOST, e.g. admin@203.0.113.10}"
VPS_KEY="${VPS_KEY:-$HOME/.ssh/id_ed25519_team_vps}"
SSH=(ssh -4 -i "$VPS_KEY" -o IdentitiesOnly=yes -o BatchMode=yes "$VPS_HOST")
SCP=(scp -q -4 -i "$VPS_KEY" -o IdentitiesOnly=yes)
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# One line per project with a runner: <id> <runner-user>
ROWS="$(python3 -I - "$REPO_ROOT" <<'PY'
import re, sys
from pathlib import Path
root = Path(sys.argv[1])
sys.path.insert(0, str(root / "surface" / "api"))
import collectors
document = collectors.parse_registry_yaml((root / "projects.yaml").read_text(encoding="utf-8"))
for row in document["projects"]:
    project, runner = row.get("id"), row.get("runner")
    if not runner:
        continue
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", project) or not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", runner):
        sys.exit("FATAL: unexpected value in projects.yaml: %r %r" % (project, runner))
    print(project, runner)
PY
)"
[ -n "$ROWS" ] || { echo "FATAL: no project in projects.yaml has a runner" >&2; exit 2; }
RUNNER_PROJECTS="$(printf '%s\n' "$ROWS" | awk '{print $1}' | tr '\n' ' ')"
RUNNER_USERS="$(printf '%s\n' "$ROWS" | awk '{print $2}' | tr '\n' ' ')"
ENV_FROM="${OFFICE_CLAUDE_ENV_FROM:-$(printf '%s\n' "$ROWS" | awk 'NR == 1 {print $1}')}"
printf '%s' "$ENV_FROM" | grep -Eq '^[a-z0-9][a-z0-9-]{0,31}$' || { echo "FATAL: bad OFFICE_CLAUDE_ENV_FROM" >&2; exit 2; }

echo "== 1. staging the office worker, MCP tools, guard and systemd units"
"${SCP[@]}" \
  "$REPO_ROOT/scripts/office-claude-worker.py" \
  "$REPO_ROOT/scripts/office-tools-mcp.py" \
  "$REPO_ROOT/runners/lib/claude_subscription.py" \
  "$REPO_ROOT/scripts/the-team-office-worker.service" \
  "$REPO_ROOT/scripts/the-team-office-proactive.service" \
  "$REPO_ROOT/scripts/the-team-office-proactive.timer" \
  "$VPS_HOST:/tmp/"

echo "== 2. provisioning run-office, its groups and state directories"
"${SSH[@]}" "sudo bash -s -- '$ENV_FROM' '$RUNNER_PROJECTS' '$RUNNER_USERS'" <<'REMOTE'
set -euo pipefail
env_from="$1"; runner_projects="$2"; runner_users="$3"

groupadd -f team-office
if ! id -u run-office >/dev/null 2>&1; then
  useradd --create-home --home-dir /srv/ai-runners/office --shell /bin/bash -g team-office run-office
fi
# run-office never gets sudo or docker.
for grp in sudo docker adm systemd-journal; do
  if id -nG run-office 2>/dev/null | tr ' ' '\n' | grep -qx "$grp"; then
    gpasswd -d run-office "$grp" >/dev/null
  fi
done
# Share the Claude subscription lock group, and the runner groups for read-only repo access.
claude_grp="$(stat -c %G /srv/ai-runners/shared/claude-pro 2>/dev/null || echo root)"
if [ "$claude_grp" != root ]; then
  usermod -aG "$claude_grp" run-office
fi
for rgrp in $runner_users; do
  if getent group "$rgrp" >/dev/null 2>&1; then
    usermod -aG "$rgrp" run-office
  fi
done

install -d -o run-office -g team-office -m 0750 /srv/ai-runners/office
install -d -o root -g team-office -m 0750 /srv/ai-runners/office/lib
install -d -o root -g team-office -m 2775 /srv/the-team/state/office /srv/the-team/state/ideas
find /srv/the-team/state/ideas /srv/the-team/state/office -maxdepth 1 -type f -name '*.sqlite3*' \
  -exec chgrp team-office {} + -exec chmod 0664 {} +

install -d -m 0755 /srv/the-team/scripts
install -m 0755 /tmp/office-claude-worker.py /tmp/office-tools-mcp.py /srv/the-team/scripts/
install -o root -g team-office -m 0644 /tmp/claude_subscription.py /srv/ai-runners/office/lib/claude_subscription.py
install -m 0644 /tmp/the-team-office-worker.service /tmp/the-team-office-proactive.service \
  /tmp/the-team-office-proactive.timer /etc/systemd/system/
rm -f /tmp/office-claude-worker.py /tmp/office-tools-mcp.py /tmp/claude_subscription.py \
  /tmp/the-team-office-worker.service /tmp/the-team-office-proactive.service /tmp/the-team-office-proactive.timer

# Copy the Claude settings server-side, without printing them.
umask 077
python3 - "$env_from" <<'PY'
import os, sys
from pathlib import Path
src = Path("/srv/ai-runners") / sys.argv[1] / "agent.env"
dst = Path("/srv/ai-runners/office/agent.env")
keep = ("CLAUDE_CODE_OAUTH_TOKEN", "TEAM_CLAUDE_PROVIDER", "ANTHROPIC_MODEL")
lines = []
if src.is_file():
    for raw in src.read_text().splitlines():
        if "=" in raw and not raw.lstrip().startswith("#"):
            key, value = raw.split("=", 1)
            if key.strip() in keep:
                lines.append(f"{key.strip()}={value.strip()}")
if not any(line.startswith("TEAM_CLAUDE_PROVIDER=") for line in lines):
    lines.append("TEAM_CLAUDE_PROVIDER=claudeai")
if not any(line.startswith("ANTHROPIC_MODEL=") for line in lines):
    lines.append("ANTHROPIC_MODEL=sonnet")
tmp = dst.with_name(".agent.env.new")
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
with os.fdopen(fd, "w") as handle:
    handle.write("\n".join(lines) + "\n")
os.replace(tmp, dst)
PY
chown root:team-office /srv/ai-runners/office/agent.env
chmod 0640 /srv/ai-runners/office/agent.env

# The API token the scoped MCP tools use on 127.0.0.1.
token_file=/srv/ai-runners/office/api.token
rm -f "$token_file"
grep -m1 '^TEAM_API_TOKEN=' /etc/the-team/team-api.env | cut -d= -f2- > "$token_file"
[ -s "$token_file" ] || { echo "FATAL: no TEAM_API_TOKEN in /etc/the-team/team-api.env" >&2; exit 1; }
chown root:team-office "$token_file"
chmod 0640 "$token_file"

# Read-only access to the runner repository clones.
for project in $runner_projects; do
  rdir="/srv/ai-runners/$project"
  if [ -d "$rdir/repo" ]; then
    chmod g+rx "$rdir/repo"
    chmod -R g+rX "$rdir/repo/.git" 2>/dev/null || true
  fi
done
sudo -u run-office -H git config --global --replace-all safe.directory '*'

command -v gh >/dev/null 2>&1 || echo "note: gh is not installed; read-only GitHub inspection will be unavailable"

systemctl daemon-reload
systemctl enable --now the-team-office-worker.service
systemctl enable --now the-team-office-proactive.timer
systemctl restart the-team-office-worker.service
sleep 2
systemctl is-active the-team-office-worker.service
systemctl is-active the-team-office-proactive.timer
REMOTE

echo "== 3. checking the Claude sign-in and the shared guard for run-office"
"${SSH[@]}" 'sudo -u run-office -H bash -lc "set -a; . /srv/ai-runners/office/agent.env; set +a; claude auth status && python3 /srv/ai-runners/office/lib/claude_subscription.py status"'
