#!/usr/bin/env bash
# Deploy the execution plane: runner accounts, tooling, engine credentials, repo
# clones, queue workers, and the Hermes -> runner SSH trust.
#
#   bash scripts/deploy-runners.sh [--project <id>|all]
#
# Run from your own machine. Idempotent. Projects, runner accounts and repository
# remotes come from projects.yaml (every project whose `runner` is not null).
#
#   VPS_HOST             required, e.g. admin@203.0.113.10
#   VPS_KEY              SSH key (default ~/.ssh/id_ed25519_team_vps)
#   DEEPSEEK_API_KEY     Codex/DeepSeek key; on macOS it may come from the Keychain
#                        (KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT)
#   RUNNER_PROJECTS      space-separated project ids, instead of all of them
#   RUNNER_SSH_HOSTNAME  address Hermes uses to reach the runners (default: host of VPS_HOST)
#   VERTEX_PROJECT       optional: run Claude workers through Vertex AI (VERTEX_SA is the
#                        service-account file already on the server, VERTEX_REGION,
#                        VERTEX_MODEL). Without it, sign Claude in separately.
set -euo pipefail

VPS_HOST="${VPS_HOST:?set VPS_HOST, e.g. admin@203.0.113.10}"
VPS_KEY="${VPS_KEY:-$HOME/.ssh/id_ed25519_team_vps}"
SSH=(ssh -4 -i "$VPS_KEY" -o IdentitiesOnly=yes -o BatchMode=yes "$VPS_HOST")
SCP=(scp -q -4 -i "$VPS_KEY" -o IdentitiesOnly=yes)
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUNNER_SSH_HOSTNAME="${RUNNER_SSH_HOSTNAME:-${VPS_HOST#*@}}"
KEYCHAIN_SERVICE="${KEYCHAIN_SERVICE:-Codex DeepSeek API Key}"
KEYCHAIN_ACCOUNT="${KEYCHAIN_ACCOUNT:-${USER:-}}"

VERTEX_PROJECT="${VERTEX_PROJECT:-}"
VERTEX_SA="${VERTEX_SA:-/etc/the-team-vertex-sa.json}"
VERTEX_REGION="${VERTEX_REGION:-global}"
VERTEX_MODEL="${VERTEX_MODEL:-}"
TEAM_API_PORT="${TEAM_API_PORT:-8788}"

WHICH="all"
while [ $# -gt 0 ]; do case "$1" in --project) WHICH="$2"; shift 2;; *) echo "unknown arg: $1" >&2; exit 2;; esac; done
if [ "$WHICH" = all ]; then ONLY="${RUNNER_PROJECTS:-}"; else ONLY="$WHICH"; fi

# Values below are interpolated into remote shell commands, so check their shape.
printf '%s' "$RUNNER_SSH_HOSTNAME" | grep -Eq '^[A-Za-z0-9.:-]+$' || { echo "FATAL: bad RUNNER_SSH_HOSTNAME" >&2; exit 2; }
# One line per selected project: <id> <runner-user> <repo-remote>
ROWS="$(python3 -I - "$REPO_ROOT" $ONLY <<'PY'
import re, sys
from pathlib import Path
root, wanted = Path(sys.argv[1]), sys.argv[2:]
sys.path.insert(0, str(root / "surface" / "api"))
import collectors
document = collectors.parse_registry_yaml((root / "projects.yaml").read_text(encoding="utf-8"))
rows = {row["id"]: row for row in document["projects"]}
for project in wanted or [pid for pid, row in rows.items() if row.get("runner")]:
    row = rows.get(project) or {}
    runner, remote = row.get("runner"), (row.get("repo") or {}).get("remote")
    if not runner or not remote:
        sys.exit("FATAL: %s needs a runner and a repo remote in projects.yaml" % project)
    for value, shape in ((project, r"[a-z0-9][a-z0-9-]{0,31}"), (runner, r"[a-z_][a-z0-9_-]{0,31}"),
                         (remote, r"[A-Za-z0-9_@:/.~+-]+")):
        if not re.fullmatch(shape, value):
            sys.exit("FATAL: unexpected value in projects.yaml: %r" % value)
    print(project, runner, remote)
PY
)"
[ -n "$ROWS" ] || { echo "FATAL: no project in projects.yaml has a runner" >&2; exit 2; }
PROJECTS="$(printf '%s\n' "$ROWS" | awk '{print $1}')"
user_for() { printf '%s\n' "$ROWS" | awk -v p="$1" '$1 == p {print $2}'; }
repo_for() { printf '%s\n' "$ROWS" | awk -v p="$1" '$1 == p {print $3}'; }

echo "== secrets"
DS_KEY="${DEEPSEEK_API_KEY:-}"
if [ -z "$DS_KEY" ] && command -v security >/dev/null 2>&1; then
  DS_KEY="$(security find-generic-password -a "$KEYCHAIN_ACCOUNT" -s "$KEYCHAIN_SERVICE" -w 2>/dev/null || true)"
fi
[ -n "$DS_KEY" ] || { echo "FATAL: set DEEPSEEK_API_KEY (or store it in the macOS Keychain)" >&2; exit 1; }
TEAM_TOKEN="$("${SSH[@]}" 'sudo grep -m1 ^TEAM_API_TOKEN= /etc/the-team/team-api.env 2>/dev/null | cut -d= -f2-' || true)"
if [ -z "$TEAM_TOKEN" ]; then
  TEAM_TOKEN="$(openssl rand -hex 32)"
  echo "== creating /etc/the-team/team-api.env"
fi
TMP="$(mktemp -d "${TMPDIR:-/tmp}/runners.XXXXXX")"
trap 'rm -r "$TMP" 2>/dev/null || true' EXIT
umask 077
printf 'TEAM_API_TOKEN=%s\nDEEPSEEK_API_KEY=%s\nTEAM_API_UNIX=/run/team/team.sock\nTEAM_API_PORT=%s\n' \
  "$TEAM_TOKEN" "$DS_KEY" "$TEAM_API_PORT" > "$TMP/team-api.env"
"${SCP[@]}" "$TMP/team-api.env" "$VPS_HOST:/tmp/team-api.env"
# Root only: systemd reads it for the services. Runners get their own agent.env.
"${SSH[@]}" 'sudo groupadd -f team-runners && sudo install -d -m 750 -o root -g team-runners /etc/the-team && sudo install -m 600 -o root -g root /tmp/team-api.env /etc/the-team/team-api.env && sudo rm /tmp/team-api.env && sudo ls -la /etc/the-team/'

echo "== staging runner tooling"
COPYFILE_DISABLE=1 LC_ALL=C tar --no-xattrs -C "$REPO_ROOT" -czf "$TMP/runners.tar.gz" runners schemas policies scripts/init-runner-budgets.sh scripts/runner-claude-env.py scripts/install-runner-tooling.sh
"${SCP[@]}" "$TMP/runners.tar.gz" "$VPS_HOST:/tmp/runners.tar.gz"
"${SSH[@]}" 'sudo install -d -m 755 /srv/the-team/repo-stage && sudo tar --no-same-owner -C /srv/the-team/repo-stage -xzf /tmp/runners.tar.gz && sudo rm /tmp/runners.tar.gz && sudo ls /srv/the-team/repo-stage'
"${SSH[@]}" 'sudo bash /srv/the-team/repo-stage/scripts/init-runner-budgets.sh /srv/the-team/repo-stage'

for p in $PROJECTS; do
  u="$(user_for "$p")"; repo="$(repo_for "$p")"; root="/srv/ai-runners/$p"
  echo "== $p ($u)"

  # 1. account (no sudo, no docker) and root-owned, read-only tooling
  "${SSH[@]}" "id -u $u >/dev/null 2>&1 || sudo useradd --no-create-home --user-group --home-dir $root/home --shell /bin/bash $u; sudo usermod -aG team-runners $u"
  "${SSH[@]}" "sudo bash /srv/the-team/repo-stage/scripts/install-runner-tooling.sh /srv/the-team/repo-stage $root $u"
  home="$("${SSH[@]}" "getent passwd $u | cut -d: -f6")"
  printf '%s' "$home" | grep -Eq '^/[A-Za-z0-9._/-]+$' || { echo "FATAL: unexpected home for $u" >&2; exit 1; }

  # 2. engine environment
  google_creds=""
  if [ -n "$VERTEX_PROJECT" ]; then
    google_creds="/etc/the-team/vertex-sa-$p.json"
    "${SSH[@]}" "sudo install -o $u -g $u -m 0400 $VERTEX_SA $google_creds"
  fi
  {
    printf 'DEEPSEEK_API_KEY=%s\nTEAM_API_URL=http://127.0.0.1:%s\nTEAM_API_TOKEN=%s\nRUNNER_ROOT=%s\n' \
      "$DS_KEY" "$TEAM_API_PORT" "$TEAM_TOKEN" "$root"
    printf 'AGENT_BUDGET_CONFIG=%s/config.json\nAGENT_BUDGET_LEDGER=%s/usage/ledger.json\nAGENT_PRICING_FILE=%s/pricing.json\n' \
      /srv/the-team/state/budgets /srv/the-team/state/budgets /srv/the-team/state/budgets
    printf 'AGENT_CODEX_MODEL=deepseek-v4-flash\n'
    if [ -n "$VERTEX_PROJECT" ]; then
      printf 'CLAUDE_CODE_USE_VERTEX=1\nANTHROPIC_VERTEX_PROJECT_ID=%s\nCLOUD_ML_REGION=%s\nGOOGLE_APPLICATION_CREDENTIALS=%s\n' \
        "$VERTEX_PROJECT" "$VERTEX_REGION" "$google_creds"
      if [ -n "$VERTEX_MODEL" ]; then printf 'ANTHROPIC_MODEL=%s\n' "$VERTEX_MODEL"; fi
    fi
  } > "$TMP/agent-$p.env"
  "${SCP[@]}" "$TMP/agent-$p.env" "$VPS_HOST:/tmp/agent-$p.env"
  # Keep the selected Claude provider, credentials and bounded tool permissions.
  # In particular, deploying Codex settings must not replace Pro with Vertex.
  "${SSH[@]}" "sudo bash -s -- '$root' '$u' '$p'" <<'REMOTE_ENV'
set -euo pipefail
root="$1"; runner_user="$2"; project="$3"
umask 077
merged="$(mktemp -d /run/team-runner-env.XXXXXX)"
trap 'rm -rf "$merged"' EXIT
python3 /srv/the-team/repo-stage/scripts/runner-claude-env.py "$root/agent.env" \
  "$merged/agent.env" --generated "/tmp/agent-$project.env"
# Readable by the runner, writable only by root.
install -m 640 -o root -g "$runner_user" "$merged/agent.env" "$root/agent.env"
rm "/tmp/agent-$project.env"
REMOTE_ENV
  "${SSH[@]}" 'sudo install -d -m 755 /srv/ai-runners/shared && sudo install -d -m 2770 -o root -g team-runners /srv/ai-runners/shared/claude-pro && sudo touch /srv/ai-runners/shared/claude-pro/request.lock && sudo chown root:team-runners /srv/ai-runners/shared/claude-pro/request.lock && sudo chmod 660 /srv/ai-runners/shared/claude-pro/request.lock'

  # 3. codex CLI config, written as the runner so root never follows a runner's links.
  # DeepSeek serves the OpenAI Responses API natively at /v1/responses, which is
  # the only wire_api codex >= 0.15x supports.
  printf 'model = "deepseek-v4-flash"\nmodel_provider = "deepseek"\napproval_policy = "never"\nsandbox_mode = "workspace-write"\n\n[model_providers.deepseek]\nname = "DeepSeek"\nbase_url = "https://api.deepseek.com/v1"\nenv_key = "DEEPSEEK_API_KEY"\nwire_api = "responses"\n' > "$TMP/codex-$p.toml"
  "${SSH[@]}" "sudo -u $u sh -c 'umask 077; mkdir -p $home/.codex && cat > $home/.codex/config.toml'" < "$TMP/codex-$p.toml"

  # 4. repo clone (add a deploy key as $home/.ssh/id_ed25519_github first)
  "${SSH[@]}" "sudo -u $u sh -c 'umask 077; mkdir -p $home/.ssh; grep -q \"^Host github.com\" $home/.ssh/config 2>/dev/null || printf \"Host github.com\n  HostName github.com\n  User git\n  IdentityFile $home/.ssh/id_ed25519_github\n  IdentitiesOnly yes\n\" >> $home/.ssh/config; chmod 600 $home/.ssh/config'"
  "${SSH[@]}" "sudo -u $u sh -c 'test -d $root/repo/.git || git clone --quiet $repo $root/repo; git -C $root/repo remote -v | head -2; git -C $root/repo log -1 --format=\"%h %s\"'"

  # 5. queue worker service
  sed -e "s/@PROJECT@/$p/g" -e "s/@USER@/$u/g" -e "s|@HOME@|$home|g" \
    "$REPO_ROOT/runners/the-team-runner.service.in" > "$TMP/runner-$p.service"
  "${SCP[@]}" "$TMP/runner-$p.service" "$VPS_HOST:/tmp/runner-$p.service"
  "${SSH[@]}" "sudo install -m 644 /tmp/runner-$p.service /etc/systemd/system/the-team-runner-$p.service && sudo rm /tmp/runner-$p.service && \
    sudo systemctl disable --now the-team-runner@$p.service 2>/dev/null; \
    sudo systemctl daemon-reload && sudo systemctl enable --now the-team-runner-$p.service && sleep 2 && systemctl is-active the-team-runner-$p.service"
done

echo "== Hermes -> runner SSH trust"
"${SSH[@]}" 'sudo docker exec hermes-control sh -c "mkdir -p /home/hermes/.ssh && chmod 700 /home/hermes/.ssh && [ -f /home/hermes/.ssh/id_ed25519_runners ] || ssh-keygen -t ed25519 -N \"\" -C hermes-control@vps -f /home/hermes/.ssh/id_ed25519_runners -q; cat /home/hermes/.ssh/id_ed25519_runners.pub"'
PUB="$("${SSH[@]}" 'sudo docker exec hermes-control cat /home/hermes/.ssh/id_ed25519_runners.pub')"
for p in $PROJECTS; do
  u="$(user_for "$p")"
  "${SSH[@]}" "sudo -u $u sh -c 'umask 077; h=\$(getent passwd $u | cut -d: -f6); mkdir -p \$h/.ssh; touch \$h/.ssh/authorized_keys; grep -qF \"$PUB\" \$h/.ssh/authorized_keys || echo \"no-agent-forwarding,no-X11-forwarding,no-port-forwarding $PUB\" >> \$h/.ssh/authorized_keys; chmod 600 \$h/.ssh/authorized_keys; wc -l \$h/.ssh/authorized_keys'"
  printf 'Host runner-%s\n  HostName %s\n  User %s\n  IdentityFile /home/hermes/.ssh/id_ed25519_runners\n  StrictHostKeyChecking accept-new\n' \
    "$p" "$RUNNER_SSH_HOSTNAME" "$u" |
    "${SSH[@]}" "sudo docker exec -i hermes-control sh -c 'f=/home/hermes/.ssh/config; block=\$(cat); grep -qx \"Host runner-$p\" \$f 2>/dev/null || printf \"%s\\n\" \"\$block\" >> \$f; chmod 600 \$f'"
done

first="$(printf '%s\n' "$PROJECTS" | head -1)"
echo "== connectivity check (Hermes -> runner-$first)"
"${SSH[@]}" "sudo docker exec -u hermes -e HOME=/opt/data hermes-control ssh -o BatchMode=yes -o ConnectTimeout=10 runner-$first 'id -un; /srv/ai-runners/$first/bin/agent-job --help >/dev/null 2>&1 && echo agent-job-ok'"

echo "== done"
