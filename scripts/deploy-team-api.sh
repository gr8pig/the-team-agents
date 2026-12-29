#!/usr/bin/env bash
# Deploy the-team-api (host systemd service + unix socket + loopback port).
# Run from the Mac. Idempotent.
set -euo pipefail

VPS_HOST="${VPS_HOST:?set VPS_HOST, e.g. admin@203.0.113.10}"
VPS_KEY="${VPS_KEY:-$HOME/.ssh/id_ed25519_team_vps}"
SSH=(ssh -4 -i "$VPS_KEY" -o IdentitiesOnly=yes -o BatchMode=yes "$VPS_HOST")
SCP=(scp -q -4 -i "$VPS_KEY" -o IdentitiesOnly=yes)
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/teamapi.XXXXXX")"
trap 'rm -r "$TMP" 2>/dev/null || true' EXIT

cp "$REPO_ROOT/surface/api/team_api.py" "$REPO_ROOT/surface/api/collectors.py" "$REPO_ROOT/surface/api/task_control.py" "$REPO_ROOT/surface/api/office_memory.py" "$REPO_ROOT/surface/api/office_ideas.py" "$REPO_ROOT/surface/api/office_chat.py" "$REPO_ROOT/surface/api/office_recall.py" \
   "$REPO_ROOT/surface/api/the-team-api.service" "$REPO_ROOT/GATES.md" \
   "$REPO_ROOT/projects.yaml" "$TMP/"
mkdir -p "$TMP/decisions"
cp "$REPO_ROOT"/runners/lib/{budget,usage,policy,scheduling}.py "$TMP/"
COPYFILE_DISABLE=1 LC_ALL=C tar --no-xattrs -C "$REPO_ROOT" -czf "$TMP/budget-source.tar.gz" policies schemas scripts/init-runner-budgets.sh
COPYFILE_DISABLE=1 LC_ALL=C tar --no-xattrs -C "$REPO_ROOT" -czf "$TMP/profiles.tar.gz" profiles
if compgen -G "$REPO_ROOT/decisions/*.json" > /dev/null; then
  cp "$REPO_ROOT"/decisions/*.json "$TMP/decisions/"
fi

echo "== staging"
"${SSH[@]}" 'sudo groupadd -f team-ui && sudo groupadd -f team-office && sudo install -d -m 755 /srv/the-team/api && sudo install -d -o root -g team-ui -m 750 /srv/the-team/run && sudo install -d -m 755 /srv/the-team/decisions && sudo install -d -m 755 /srv/the-team/state && sudo install -d -m 750 /srv/the-team/state/decisions'
"${SCP[@]}" "$TMP/team_api.py" "$TMP/collectors.py" "$TMP/task_control.py" "$TMP/office_memory.py" "$TMP/office_ideas.py" "$TMP/office_chat.py" "$TMP/office_recall.py" "$VPS_HOST:/tmp/"
"${SCP[@]}" "$TMP/budget.py" "$TMP/usage.py" "$TMP/policy.py" "$TMP/scheduling.py" "$VPS_HOST:/tmp/"
"${SCP[@]}" "$TMP/budget-source.tar.gz" "$TMP/profiles.tar.gz" "$VPS_HOST:/tmp/"
"${SSH[@]}" 'sudo install -d -m 0755 /srv/the-team/repo-stage /srv/the-team/schemas /srv/the-team/profiles && sudo tar -C /srv/the-team/repo-stage -xzf /tmp/budget-source.tar.gz && sudo tar -C /srv/the-team -xzf /tmp/profiles.tar.gz && sudo install -m 0644 /srv/the-team/repo-stage/schemas/*.json /srv/the-team/schemas/ && sudo bash /srv/the-team/repo-stage/scripts/init-runner-budgets.sh /srv/the-team/repo-stage && sudo rm /tmp/budget-source.tar.gz /tmp/profiles.tar.gz'
"${SSH[@]}" 'sudo install -m 0644 /srv/the-team/repo-stage/policies/scheduling.json /srv/the-team/api/scheduling.json'
"${SCP[@]}" "$TMP/the-team-api.service" "$TMP/GATES.md" "$VPS_HOST:/tmp/"
"${SCP[@]}" "$TMP/projects.yaml" "$VPS_HOST:/tmp/"
if compgen -G "$TMP/decisions/*.json" > /dev/null; then
  "${SSH[@]}" 'mkdir -p /tmp/decisions'
  scp -q -4 -i "$VPS_KEY" -o IdentitiesOnly=yes "$TMP"/decisions/*.json "$VPS_HOST:/tmp/decisions/"
  "${SSH[@]}" 'sudo install -m 0644 /tmp/decisions/*.json /srv/the-team/decisions/ && sudo rm -r /tmp/decisions'
else
  echo "   (no decisions/*.json to stage — skipping)"
fi
"${SSH[@]}" 'sudo install -m 0644 /tmp/team_api.py /tmp/collectors.py /tmp/task_control.py /tmp/office_memory.py /tmp/office_ideas.py /tmp/office_chat.py /tmp/office_recall.py /tmp/budget.py /tmp/usage.py /tmp/policy.py /tmp/scheduling.py /srv/the-team/api/ && \
  sudo install -m 0644 /tmp/the-team-api.service /etc/systemd/system/the-team-api.service && \
  sudo install -m 0644 /tmp/GATES.md /srv/the-team/GATES.md && \
  sudo install -m 0644 /tmp/projects.yaml /srv/the-team/projects.yaml && \
  sudo rm /tmp/team_api.py /tmp/collectors.py /tmp/task_control.py /tmp/office_memory.py /tmp/office_ideas.py /tmp/office_chat.py /tmp/office_recall.py /tmp/budget.py /tmp/usage.py /tmp/policy.py /tmp/scheduling.py /tmp/the-team-api.service /tmp/GATES.md /tmp/projects.yaml'

echo "== staging bounded idea review worker (disabled by default)"
"${SSH[@]}" 'sudo install -d -m 0755 /srv/the-team/scripts'
"${SCP[@]}" "$REPO_ROOT/scripts/office-idea-review.py" "$REPO_ROOT/scripts/office-ideas-tools.py" "$VPS_HOST:/tmp/"
"${SCP[@]}" "$REPO_ROOT/scripts/the-team-idea-reviews.service" "$REPO_ROOT/scripts/the-team-idea-reviews.timer" "$VPS_HOST:/tmp/"
"${SSH[@]}" 'sudo install -m 0755 /tmp/office-idea-review.py /tmp/office-ideas-tools.py /srv/the-team/scripts/ && sudo install -m 0644 /tmp/the-team-idea-reviews.service /tmp/the-team-idea-reviews.timer /etc/systemd/system/ && sudo rm /tmp/office-idea-review.py /tmp/office-ideas-tools.py /tmp/the-team-idea-reviews.service /tmp/the-team-idea-reviews.timer'

echo "== env file defaults"
"${SSH[@]}" 'sudo sh -c "sed -i \"s|^TEAM_API_UNIX=.*|TEAM_API_UNIX=/srv/the-team/run/team.sock|\" /etc/the-team/team-api.env; grep -q \"^TEAM_ROOT=\" /etc/the-team/team-api.env || cat >> /etc/the-team/team-api.env <<EOF
TEAM_ROOT=/srv/the-team
TEAM_GATES_PATH=/srv/the-team/GATES.md
TEAM_PROJECTS_PATH=/srv/the-team/projects.yaml
TEAM_EVENTS_PATH=/srv/the-team/state/events.jsonl
TEAM_DECISIONS_DIR=/srv/the-team/decisions
TEAM_DECISIONS_STATE_DIR=/srv/the-team/state/decisions
TEAM_RUNNER_ROOT=/srv/ai-runners
TEAM_HERMES_DATA=/srv/hermes/data
TEAM_HERMES_PROFILES_DIR=/srv/hermes/data/profiles
TEAM_KANBAN_DIR=/srv/hermes/data/kanban/boards
TEAM_HERMES_CONTAINER=hermes-control
TEAM_HINDSIGHT_URL=http://127.0.0.1:8888
TEAM_API_UNIX=/srv/the-team/run/team.sock
TEAM_API_UNIX_GROUP=team-ui
TEAM_API_HOST=127.0.0.1
TEAM_API_PORT=8788
EOF
"; sudo chown root:root /etc/the-team/team-api.env; sudo chmod 600 /etc/the-team/team-api.env; sudo grep -c . /etc/the-team/team-api.env'

echo "== env file decisions defaults (idempotent; covers an env file that already had TEAM_ROOT)"
"${SSH[@]}" 'sudo sh -c "grep -q \"^TEAM_DECISIONS_DIR=\" /etc/the-team/team-api.env || echo TEAM_DECISIONS_DIR=/srv/the-team/decisions >> /etc/the-team/team-api.env; grep -q \"^TEAM_DECISIONS_STATE_DIR=\" /etc/the-team/team-api.env || echo TEAM_DECISIONS_STATE_DIR=/srv/the-team/state/decisions >> /etc/the-team/team-api.env"'

echo "== starting"
"${SSH[@]}" 'sudo systemctl daemon-reload && sudo systemctl enable the-team-api >/dev/null && sudo systemctl restart the-team-api && sleep 3 && systemctl is-active the-team-api'

echo "== probes"
"${SSH[@]}" 'sudo curl -s -m 10 --unix-socket /srv/the-team/run/team.sock http://localhost/health | head -c 400; echo; TOKEN=$(sudo grep -m1 ^TEAM_API_TOKEN= /etc/the-team/team-api.env | cut -d= -f2-); curl -s -m 20 -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8788/overview | head -c 700; echo; echo "--- unauthenticated TCP must be 401:"; curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8788/overview; echo "--- decisions/harbor:"; sudo curl -s -m 10 --unix-socket /srv/the-team/run/team.sock http://localhost/decisions/harbor | python3 -c "import json,sys; d=json.load(sys.stdin); print(\"ok=\", d.get(\"ok\"), \"counts=\", d.get(\"counts\"))"'

echo "== journal tail"
"${SSH[@]}" 'sudo journalctl -u the-team-api -n 5 --no-pager | tail -5'
