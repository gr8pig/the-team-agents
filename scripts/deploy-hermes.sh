#!/usr/bin/env bash
# Deploy the Hermes control plane container + profiles to the VPS (plan §9-§13).
#
#   bash scripts/deploy-hermes.sh [--skip-profiles] [--recreate]
#
# The DeepSeek key comes from DEEPSEEK_API_KEY or, on macOS, the Keychain
# (KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT). It is never echoed.
set -euo pipefail

VPS_HOST="${VPS_HOST:?set VPS_HOST, e.g. admin@203.0.113.10}"
VPS_KEY="${VPS_KEY:-$HOME/.ssh/id_ed25519_team_vps}"
SSH=(ssh -4 -i "$VPS_KEY" -o IdentitiesOnly=yes -o BatchMode=yes "$VPS_HOST")
SCP=(scp -q -4 -i "$VPS_KEY" -o IdentitiesOnly=yes)
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

KEYCHAIN_SERVICE="${KEYCHAIN_SERVICE:-Codex DeepSeek API Key}"
KEYCHAIN_ACCOUNT="${KEYCHAIN_ACCOUNT:-${USER:-}}"

# Every directory under profiles/ that has a SOUL.md is a profile. Its memory bank is
# the first one its SOUL.md names ("Hindsight bank: `x`" or "Hindsight recall-only
# across `x` ..."); a profile that names none uses its own name.
PROFILES=""
for soul in "$REPO_ROOT"/profiles/*/SOUL.md; do
  [ -f "$soul" ] || continue
  name="$(basename "$(dirname "$soul")")"
  printf '%s' "$name" | grep -Eq '^[a-z0-9][a-z0-9-]{0,31}$' || { echo "FATAL: unexpected profile name: $name" >&2; exit 2; }
  PROFILES="$PROFILES $name"
done
PROFILES="${PROFILES# }"
[ -n "$PROFILES" ] || { echo "FATAL: no profiles/*/SOUL.md found" >&2; exit 2; }
bank_for() {
  local bank
  bank="$(sed -nE 's/.*Hindsight (bank:?|recall-only across)[* ]*`?([A-Za-z0-9._-]+)`?.*/\2/p' "$REPO_ROOT/profiles/$1/SOUL.md" | head -1)"
  printf '%s\n' "${bank:-$1}"
}

SKIP_PROFILES=0; RECREATE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --skip-profiles) SKIP_PROFILES=1; shift;;
    --recreate) RECREATE=1; shift;;
    *) echo "unknown arg: $1" >&2; exit 2;;
  esac
done

echo "== reading the DeepSeek key"
DS_KEY="${DEEPSEEK_API_KEY:-}"
if [ -z "$DS_KEY" ] && command -v security >/dev/null 2>&1; then
  DS_KEY="$(security find-generic-password -a "$KEYCHAIN_ACCOUNT" -s "$KEYCHAIN_SERVICE" -w 2>/dev/null || true)"
fi
[ -n "$DS_KEY" ] || { echo "FATAL: set DEEPSEEK_API_KEY (or store it in the macOS Keychain)" >&2; exit 1; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/hermes-deploy.XXXXXX")"
trap 'rm -r "$TMP" 2>/dev/null || true' EXIT

# Persist dashboard credentials across runs (generated once).
EXISTING_ENV="$("${SSH[@]}" 'sudo cat /srv/hermes/.env 2>/dev/null' || true)"
dash_user="$(printf '%s\n' "$EXISTING_ENV" | sed -n 's/^HERMES_DASHBOARD_USER=//p' | head -1)"
dash_pass="$(printf '%s\n' "$EXISTING_ENV" | sed -n 's/^HERMES_DASHBOARD_PASSWORD=//p' | head -1)"
dash_secret="$(printf '%s\n' "$EXISTING_ENV" | sed -n 's/^HERMES_DASHBOARD_SECRET=//p' | head -1)"
[ -n "$dash_user" ] || dash_user="founder"
[ -n "$dash_pass" ] || dash_pass="$(openssl rand -base64 24)"
[ -n "$dash_secret" ] || dash_secret="$(openssl rand -hex 32)"

umask 077
cat > "$TMP/.env" <<EOF
HERMES_DASHBOARD_USER=$dash_user
HERMES_DASHBOARD_PASSWORD=$dash_pass
HERMES_DASHBOARD_SECRET=$dash_secret
DEEPSEEK_API_KEY=$DS_KEY
OPENAI_API_KEY=
ANTHROPIC_API_KEY=
DISCORD_BOT_TOKEN=
EOF
cp "$REPO_ROOT/docker/hermes/docker-compose.yml" "$TMP/docker-compose.yml"

echo "== staging to /srv/hermes"
"${SSH[@]}" 'sudo install -d -m 700 /srv/hermes/data'
"${SCP[@]}" "$TMP/.env" "$VPS_HOST:/tmp/hermes.env"
"${SCP[@]}" "$TMP/docker-compose.yml" "$VPS_HOST:/tmp/hermes-compose.yml"
"${SSH[@]}" 'sudo install -m 600 -o root -g root /tmp/hermes.env /srv/hermes/.env && \
  sudo install -m 644 -o root -g root /tmp/hermes-compose.yml /srv/hermes/docker-compose.yml && \
  sudo rm /tmp/hermes.env /tmp/hermes-compose.yml'

echo "== starting hermes-control"
if [ "$RECREATE" = 1 ]; then
  "${SSH[@]}" 'sudo docker compose --project-directory /srv/hermes -f /srv/hermes/docker-compose.yml up -d --force-recreate 2>&1 | tail -5'
else
  "${SSH[@]}" 'sudo docker compose --project-directory /srv/hermes -f /srv/hermes/docker-compose.yml up -d 2>&1 | tail -5'
fi

echo "== waiting for the container"
for _ in $(seq 1 30); do
  state="$("${SSH[@]}" 'sudo docker inspect -f "{{.State.Status}}" hermes-control 2>/dev/null' || echo missing)"
  [ "$state" = "running" ] && break
  sleep 4
done
"${SSH[@]}" 'sudo docker exec hermes-control hermes --version 2>&1 | head -2'

echo "== copy profile SOULs into the data volume"
"${SSH[@]}" 'sudo install -d -m 755 /srv/hermes/data/.staging'
for p in $PROFILES; do
  "${SCP[@]}" "$REPO_ROOT/profiles/$p/SOUL.md" "$VPS_HOST:/tmp/soul-$p.md"
  printf '{"mode":"local_external","api_url":"http://hindsight:8888","bank_id":"%s","recall_budget":"mid","timeout":120}\n' "$(bank_for "$p")" > "$TMP/hindsight-$p.json"
  "${SCP[@]}" "$TMP/hindsight-$p.json" "$VPS_HOST:/tmp/hindsight-$p.json"
done
"${SSH[@]}" "for p in $PROFILES; do sudo install -m 644 /tmp/soul-\$p.md /srv/hermes/data/.staging/SOUL-\$p.md; sudo install -m 644 /tmp/hindsight-\$p.json /srv/hermes/data/.staging/hindsight-\$p.json; sudo rm /tmp/soul-\$p.md /tmp/hindsight-\$p.json; done; sudo ls /srv/hermes/data/.staging"

if [ "$SKIP_PROFILES" = 0 ]; then
  echo "== creating profiles"
  for p in $PROFILES; do
    exists="$("${SSH[@]}" "sudo docker exec hermes-control hermes profile list 2>/dev/null | grep -c '^ *$p\b' || true")"
    if [ "${exists:-0}" = "0" ]; then
      "${SSH[@]}" "sudo docker exec hermes-control hermes profile create $p --no-alias 2>&1 | tail -3"
    else
      echo "   $p: exists"
    fi
  done

  echo "== installing SOULs + memory config per profile"
  for p in $PROFILES; do
    bank="$(bank_for "$p")"
    "${SSH[@]}" "sudo docker exec hermes-control mkdir -p /opt/data/profiles/$p/hindsight && \
      sudo docker exec hermes-control cp /opt/data/.staging/SOUL-$p.md /opt/data/profiles/$p/SOUL.md && \
      sudo docker exec hermes-control cp /opt/data/.staging/hindsight-$p.json /opt/data/profiles/$p/hindsight/config.json"
    "${SSH[@]}" "sudo docker exec hermes-control hermes -p $p config set memory.provider hindsight 2>&1 | tail -2"
    echo "   $p -> bank $bank"
  done
fi

echo "== gateway status"
"${SSH[@]}" 'sudo docker exec hermes-control hermes gateway list 2>&1 | head -20'

echo "== done"
