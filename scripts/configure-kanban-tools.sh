#!/usr/bin/env bash
# Configure only the two CLI profiles inspected in the 2026-10-13 tool audit.
# --check (default): inventory; --verify: isolated native-tool smoke;
# --apply: enable and verify; --rollback <receipt-dir>: restore saved configs.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VPS_HOST="${VPS_HOST:?set VPS_HOST, e.g. admin@203.0.113.10}"
VPS_KEY="${VPS_KEY:-$HOME/.ssh/id_ed25519_team_vps}"
HERMES_CONTAINER="${HERMES_CONTAINER:-hermes-control}"
[[ "$HERMES_CONTAINER" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]] || exit 2

case "${1:---check}" in
  --check|--verify|--apply) [ "$#" -le 1 ] || exit 2 ;;
  --rollback)
    [ "$#" -eq 2 ] || exit 2
    [[ "$2" =~ ^/opt/data/\.kanban-tools-backups/[a-zA-Z0-9_-]+$ ]] || exit 2
    ;;
  *) echo 'Usage: configure-kanban-tools.sh [--check|--verify|--apply|--rollback /opt/data/.kanban-tools-backups/<id>]' >&2; exit 2 ;;
esac

# Validated arguments only; source is sent over stdin, without staging secrets.
ssh -4 -i "$VPS_KEY" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=10 \
  "$VPS_HOST" sudo docker exec -i -w /opt/hermes "$HERMES_CONTAINER" python - "$@" \
  < "$REPO_ROOT/scripts/kanban-tools.py"
