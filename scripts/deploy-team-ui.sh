#!/usr/bin/env bash
# Build and run the dashboard (surface/ui) on the VPS.
#
#   TEAM_UI_USER=you TEAM_UI_PASSWORD_HASH='<hash>' bash scripts/deploy-team-ui.sh
#
# Run from your own machine. Idempotent. The image is built on the server, so no
# local Docker or Node is needed. The Team API must already be deployed
# (scripts/deploy-team-api.sh): the container reaches it through the unix socket
# in /srv/the-team/run.
#
#   VPS_HOST               required, e.g. admin@203.0.113.10
#   VPS_KEY                SSH key (default ~/.ssh/id_ed25519_team_vps)
#   TEAM_UI_USER           basic-auth user name
#   TEAM_UI_PASSWORD_HASH  bcrypt hash from `caddy hash-password`, for example
#                          `docker run --rm -it caddy:2-alpine caddy hash-password`
#   TEAM_UI_BIND           host address and port to publish (default 127.0.0.1:8080)
#
# Both TEAM_UI_* values may be left unset on a later run: the ones already stored
# in /etc/the-team/team-ui.env (root only) are kept.
#
# The staged copy of the Caddyfile gets one extra rule: a write (POST, PUT, PATCH,
# DELETE) to /api/team/* is refused unless the browser marks it same-origin, so
# another website cannot use a logged-in browser to send writes.
#
# The container speaks plain HTTP on TEAM_UI_BIND. Put your own TLS terminator in
# front of it, or reach it with `ssh -L 8080:127.0.0.1:8080 <host>`.
set -euo pipefail

VPS_HOST="${VPS_HOST:?set VPS_HOST, e.g. admin@203.0.113.10}"
VPS_KEY="${VPS_KEY:-$HOME/.ssh/id_ed25519_team_vps}"
SSH=(ssh -4 -i "$VPS_KEY" -o IdentitiesOnly=yes -o BatchMode=yes "$VPS_HOST")
SCP=(scp -q -4 -i "$VPS_KEY" -o IdentitiesOnly=yes)
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UI_DIR="$REPO_ROOT/surface/ui"
TEAM_UI_BIND="${TEAM_UI_BIND:-127.0.0.1:8080}"
TEAM_UI_USER="${TEAM_UI_USER:-}"
TEAM_UI_PASSWORD_HASH="${TEAM_UI_PASSWORD_HASH:-}"

[ -f "$UI_DIR/Dockerfile" ] && [ -f "$UI_DIR/Caddyfile" ] || { echo "FATAL: $UI_DIR has no Dockerfile and Caddyfile" >&2; exit 1; }
printf '%s' "$TEAM_UI_BIND" | grep -Eq '^[0-9.]+:[0-9]{2,5}$' || { echo "FATAL: TEAM_UI_BIND must look like 127.0.0.1:8080" >&2; exit 2; }
if [ -n "$TEAM_UI_USER" ] || [ -n "$TEAM_UI_PASSWORD_HASH" ]; then
  printf '%s' "$TEAM_UI_USER" | grep -Eq '^[A-Za-z0-9._-]{1,64}$' || { echo "FATAL: TEAM_UI_USER must be 1-64 letters, digits, dot, dash or underscore" >&2; exit 2; }
  case "$TEAM_UI_PASSWORD_HASH" in
    '$2'*) ;;
    *) echo "FATAL: TEAM_UI_PASSWORD_HASH must be a bcrypt hash from 'caddy hash-password', not a password" >&2; exit 2;;
  esac
fi

TMP="$(mktemp -d "${TMPDIR:-/tmp}/team-ui.XXXXXX")"
trap 'rm -r "$TMP" 2>/dev/null || true' EXIT
umask 077

echo "== staging surface/ui"
mkdir "$TMP/ui"
COPYFILE_DISABLE=1 LC_ALL=C tar --no-xattrs -C "$UI_DIR" --exclude ./node_modules --exclude ./dist \
  --exclude '.env*' --exclude '._*' -cf - . | tar -C "$TMP/ui" -xf -
python3 -I - "$TMP/ui/Caddyfile" <<'PY'
import sys
from pathlib import Path

path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
anchor = "\thandle_path /api/team/* {\n"
rule = ("\t\t@foreignWrite {\n\t\t\tmethod POST PUT PATCH DELETE\n"
        "\t\t\tnot header Sec-Fetch-Site same-origin\n\t\t}\n\t\trespond @foreignWrite 403\n")
if "@foreignWrite" not in text:
    if anchor not in text:
        sys.exit("FATAL: Caddyfile has no 'handle_path /api/team/*' block to protect")
    path.write_text(text.replace(anchor, anchor + rule, 1), encoding="utf-8")
PY
COPYFILE_DISABLE=1 LC_ALL=C tar --no-xattrs -C "$TMP/ui" -czf "$TMP/ui.tar.gz" .
"${SCP[@]}" "$TMP/ui.tar.gz" "$VPS_HOST:/tmp/team-ui.tar.gz"
if [ -n "$TEAM_UI_USER" ]; then
  printf 'TEAM_UI_USER=%s\nTEAM_UI_PASSWORD_HASH=%s\n' "$TEAM_UI_USER" "$TEAM_UI_PASSWORD_HASH" > "$TMP/team-ui.env"
  "${SCP[@]}" "$TMP/team-ui.env" "$VPS_HOST:/tmp/team-ui.env"
fi

echo "== building and starting the container"
"${SSH[@]}" "sudo bash -s -- '$TEAM_UI_BIND'" <<'REMOTE'
set -euo pipefail
bind="$1"
umask 077
[ -d /etc/the-team ] || install -d -m 0750 -o root -g root /etc/the-team
if [ -f /tmp/team-ui.env ]; then
  install -m 0600 -o root -g root /tmp/team-ui.env /etc/the-team/team-ui.env
  rm /tmp/team-ui.env
fi
[ -s /etc/the-team/team-ui.env ] || { echo "FATAL: set TEAM_UI_USER and TEAM_UI_PASSWORD_HASH for the first deployment" >&2; exit 1; }
[ -d /srv/the-team/run ] || { echo "FATAL: /srv/the-team/run is missing; deploy the Team API first" >&2; exit 1; }
stage="$(mktemp -d /srv/the-team/ui-src.XXXXXX)"
trap 'rm -rf "$stage"' EXIT
tar --no-same-owner -C "$stage" -xzf /tmp/team-ui.tar.gz
rm /tmp/team-ui.tar.gz
docker build -q -t the-team-ui "$stage"
docker rm -f the-team-ui >/dev/null 2>&1 || true
docker run -d --name the-team-ui --restart unless-stopped -p "$bind:8080" \
  -v /srv/the-team/run:/run/team --env-file /etc/the-team/team-ui.env the-team-ui >/dev/null
REMOTE

echo "== checking"
"${SSH[@]}" "sudo bash -s -- '$TEAM_UI_BIND'" <<'REMOTE'
set -euo pipefail
bind="$1"
health=000
for _ in $(seq 1 20); do
  health="$(curl -s -o /dev/null -w '%{http_code}' "http://$bind/healthz" 2>/dev/null || true)"
  [ "$health" = 200 ] && break
  sleep 2
done
page="$(curl -s -o /dev/null -w '%{http_code}' "http://$bind/" 2>/dev/null || true)"
api="$(curl -s -o /dev/null -w '%{http_code}' "http://$bind/api/team/health" 2>/dev/null || true)"
echo "healthz: $health (want 200)"
echo "page without a password: $page (want 401)"
echo "API without a password: $api (want 401)"
docker ps --filter name=the-team-ui --format '{{.Names}}: {{.Status}}'
[ "$health" = 200 ] && [ "$page" = 401 ] && [ "$api" = 401 ] || { echo "FATAL: the dashboard did not come up as expected; see: sudo docker logs the-team-ui" >&2; exit 1; }
REMOTE

echo "== done: the dashboard listens on $TEAM_UI_BIND on the server"
