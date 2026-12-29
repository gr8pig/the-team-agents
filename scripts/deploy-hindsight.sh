#!/usr/bin/env bash
# Deploy the Hindsight memory plane to the VPS (plan §2I).
# Run from your own machine. The DeepSeek key comes from DEEPSEEK_API_KEY or, on
# macOS, the Keychain (KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT). Secrets are never
# written to stdout, the repo, or the shell history.
#
#   bash scripts/deploy-hindsight.sh [--rotate-db-password]
#
# Effects:
#   /srv/hindsight/{docker-compose.yml,.env} on the VPS, then `docker compose up -d`
#   and a /health probe. Idempotent; --rotate-db-password regenerates the DB password.
set -euo pipefail

VPS_HOST="${VPS_HOST:?set VPS_HOST, e.g. admin@203.0.113.10}"
VPS_KEY="${VPS_KEY:-$HOME/.ssh/id_ed25519_team_vps}"
SSH=(ssh -4 -i "$VPS_KEY" -o IdentitiesOnly=yes -o BatchMode=yes "$VPS_HOST")
SCP=(scp -q -4 -i "$VPS_KEY" -o IdentitiesOnly=yes)
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

KEYCHAIN_SERVICE="${KEYCHAIN_SERVICE:-Codex DeepSeek API Key}"
KEYCHAIN_ACCOUNT="${KEYCHAIN_ACCOUNT:-${USER:-}}"

echo "== reading the DeepSeek key"
DS_KEY="${DEEPSEEK_API_KEY:-}"
if [ -z "$DS_KEY" ] && command -v security >/dev/null 2>&1; then
  DS_KEY="$(security find-generic-password -a "$KEYCHAIN_ACCOUNT" -s "$KEYCHAIN_SERVICE" -w 2>/dev/null || true)"
fi
if [ -z "$DS_KEY" ]; then echo "FATAL: set DEEPSEEK_API_KEY (or store it in the macOS Keychain)" >&2; exit 1; fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/hindsight-deploy.XXXXXX")"
trap 'rm -r "$TMP_DIR" 2>/dev/null || true' EXIT

DB_PASSWORD=""
if [ "${1:-}" = "--rotate-db-password" ]; then
  DB_PASSWORD="$(openssl rand -hex 32)"
else
  # Reuse the existing VPS password when present so restarts are no-ops.
  DB_PASSWORD="$("${SSH[@]}" 'sudo grep -m1 ^HINDSIGHT_DB_PASSWORD= /srv/hindsight/.env 2>/dev/null | cut -d= -f2-' || true)"
  [ -n "$DB_PASSWORD" ] || DB_PASSWORD="$(openssl rand -hex 32)"
fi

umask 077
{
  printf 'HINDSIGHT_DB_PASSWORD=%s\n' "$DB_PASSWORD"
  printf 'HINDSIGHT_API_LLM_API_KEY=%s\n' "$DS_KEY"
} > "$TMP_DIR/.env"

cp "$REPO_ROOT/docker/hindsight/docker-compose.yml" "$TMP_DIR/docker-compose.yml"

echo "== staging files on the VPS"
"${SSH[@]}" 'sudo install -d -m 700 /srv/hindsight /srv/hindsight/postgres /srv/hindsight/exports /srv/hindsight/backups /srv/hindsight/migration'
"${SCP[@]}" "$TMP_DIR/.env" "$VPS_HOST:/tmp/hindsight.env"
"${SCP[@]}" "$TMP_DIR/docker-compose.yml" "$VPS_HOST:/tmp/hindsight-compose.yml"
"${SSH[@]}" 'sudo install -m 600 -o root -g root /tmp/hindsight.env /srv/hindsight/.env && \
  sudo install -m 644 -o root -g root /tmp/hindsight-compose.yml /srv/hindsight/docker-compose.yml && \
  rm /tmp/hindsight.env /tmp/hindsight-compose.yml'

echo "== starting the stack"
"${SSH[@]}" 'sudo docker compose --project-directory /srv/hindsight -f /srv/hindsight/docker-compose.yml up -d 2>&1 | tail -8'

echo "== waiting for health"
for _ in $(seq 1 30); do
  if "${SSH[@]}" 'curl -fsS -m 5 http://127.0.0.1:8888/health' >/dev/null 2>&1; then
    "${SSH[@]}" 'curl -fsS -m 5 http://127.0.0.1:8888/health; echo; curl -fsS -m 5 http://127.0.0.1:8888/version'
    exit 0
  fi
  sleep 5
done
echo "FATAL: hindsight did not become healthy in 150s" >&2
"${SSH[@]}" 'sudo docker compose --project-directory /srv/hindsight -f /srv/hindsight/docker-compose.yml logs --tail=40 hindsight' >&2
exit 1
