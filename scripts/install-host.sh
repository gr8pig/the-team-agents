#!/usr/bin/env bash
# install-host.sh — idempotent host preparation for the-team on Ubuntu 24.04.
#
#   scripts/install-host.sh [--restart-docker]
#
# Installs packages, installs Node 24 LTS into /usr/local when node is missing or < 20,
# creates the /srv skeleton, creates the docker networks and turns on docker log
# rotation (20m x 5). Every step checks first, so re-running is safe. Nothing is
# deleted and no service is restarted unless --restart-docker is passed.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$SCRIPT_DIR/../runners/lib/common.sh" ]; then
  # shellcheck source=../runners/lib/common.sh
  . "$SCRIPT_DIR/../runners/lib/common.sh"
else
  log() { printf '%s [install-host] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }
  warn() { log "WARN: $*"; }
  die() { log "ERROR: $*"; exit "${2:-1}"; }
  have_cmd() { command -v "$1" >/dev/null 2>&1; }
  need_cmd() { have_cmd "$1" || die "missing required command: $1"; }
fi
AGENT_LOG_TAG=install-host

RESTART_DOCKER=0
if [ "${1:-}" = "--restart-docker" ]; then RESTART_DOCKER=1; fi

AS_ROOT=""
if [ "$(id -u)" -ne 0 ]; then
  need_cmd sudo
  AS_ROOT="sudo"
fi
as_root() { if [ -n "$AS_ROOT" ]; then "$AS_ROOT" "$@"; else "$@"; fi; }
have_cmd apt-get || die "apt-get not found — install-host.sh targets Ubuntu 24.04" 2

SUMMARY=""
add_row() { SUMMARY="${SUMMARY}$(printf '%-24s %s\n' "$1" "$2")"; }

# --------------------------------------------------------------- packages
log "apt-get update"
as_root apt-get update -y >/dev/null
PACKAGES="ca-certificates curl git jq age restic sqlite3 python3-venv python3-pip tmux htop rsync unzip"
missing=""
for pkg in $PACKAGES; do
  dpkg -s "$pkg" >/dev/null 2>&1 || missing="$missing $pkg"
done
if [ -n "$missing" ]; then
  log "installing:$missing"
  # shellcheck disable=SC2086
  as_root apt-get install -y --no-install-recommends $missing
  add_row "apt packages" "installed:$missing"
else
  add_row "apt packages" "all present"
fi

# --------------------------------------------------------------- node 24
node_major=0
if have_cmd node; then
  node_major="$(node -v 2>/dev/null | sed 's/^v//' | cut -d. -f1)"
fi
case "$node_major" in '' | *[!0-9]*) node_major=0 ;; esac
if [ "$node_major" -lt 20 ]; then
  case "$(uname -m)" in
    x86_64 | amd64) node_arch=linux-x64 ;;
    aarch64 | arm64) node_arch=linux-arm64 ;;
    *) die "unsupported architecture $(uname -m) for the Node tarball" 2 ;;
  esac
  base="https://nodejs.org/dist/latest-v24.x"
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/install-host-node.XXXXXX")"
  log "installing Node 24 LTS ($node_arch) to /usr/local"
  curl -fsSL "$base/SHASUMS256.txt" -o "$tmp/SHASUMS256.txt"
  tarball="$(awk -v a="-$node_arch.tar.xz" '$2 ~ a {print $2}' "$tmp/SHASUMS256.txt" | head -n 1)"
  [ -n "$tarball" ] || die "no Node 24 tarball for $node_arch in SHASUMS256.txt" 2
  curl -fsSL "$base/$tarball" -o "$tmp/$tarball"
  (
    cd "$tmp"
    grep " $tarball\$" SHASUMS256.txt >"$tarball.sha256"
    sha256sum -c "$tarball.sha256" 2>/dev/null || shasum -a 256 -c "$tarball.sha256"
  )
  as_root mkdir -p /usr/local/lib/nodejs
  as_root tar -xJf "$tmp/$tarball" -C /usr/local/lib/nodejs
  node_dir="/usr/local/lib/nodejs/${tarball%.tar.xz}"
  for bin in node npm npx; do
    if [ -x "$node_dir/bin/$bin" ]; then as_root ln -sf "$node_dir/bin/$bin" "/usr/local/bin/$bin"; fi
  done
  add_row "node" "$("$node_dir/bin/node" -v) -> /usr/local/bin/node"
  find "$tmp" -mindepth 1 -depth -delete
  rmdir "$tmp" 2>/dev/null || true
else
  add_row "node" "$(node -v) (ok, >= 20)"
fi

# --------------------------------------------------------------- directories
for dir in /srv/hindsight /srv/hermes /srv/ai-runners /srv/the-team/state /srv/the-team/logs; do
  as_root mkdir -p "$dir"
  as_root chmod 755 "$dir"
done
add_row "directories" "/srv/{hindsight,hermes,ai-runners,the-team}"

# --------------------------------------------------------------- docker bits
if ! have_cmd docker; then
  add_row "docker networks" "skipped (docker not installed)"
elif ! docker info >/dev/null 2>&1; then
  add_row "docker networks" "skipped (daemon not reachable)"
else
  nets=""
  for net in ai-memory the-team; do
    if docker network inspect "$net" >/dev/null 2>&1; then
      nets="$nets $net(exists)"
    elif as_root docker network create "$net" >/dev/null; then
      nets="$nets $net(created)"
    else
      nets="$nets $net(FAILED)"
    fi
  done
  add_row "docker networks" "$nets"
fi

DAEMON_JSON=/etc/docker/daemon.json
rotation_set=0
if [ -f "$DAEMON_JSON" ]; then
  if python3 -c 'import json,sys
try:
    data = json.load(open(sys.argv[1]))
except Exception:
    sys.exit(1)
opts = data.get("log-opts") or {}
sys.exit(0 if str(opts.get("max-size", "")) and str(opts.get("max-file", "")) else 1)' "$DAEMON_JSON" 2>/dev/null; then
    rotation_set=1
  fi
fi
if [ "$rotation_set" -eq 1 ]; then
  add_row "docker log rotation" "already configured"
else
  if [ -f "$DAEMON_JSON" ]; then
    as_root cp -n "$DAEMON_JSON" "$DAEMON_JSON.bak.$(date -u +%Y%m%dT%H%M%SZ)"
  fi
  as_root python3 - "$DAEMON_JSON" <<'PY'
import json, os, sys
path = sys.argv[1]
data = {}
if os.path.isfile(path):
    try:
        data = json.load(open(path))
    except Exception:
        data = {}
data.setdefault("log-driver", "json-file")
opts = data.setdefault("log-opts", {})
opts["max-size"] = "20m"
opts["max-file"] = "5"
with open(path + ".tmp", "w") as fh:
    json.dump(data, fh, indent=2, sort_keys=True)
os.replace(path + ".tmp", path)
PY
  add_row "docker log rotation" "max-size=20m max-file=5 written"
  if [ "$RESTART_DOCKER" -eq 1 ] && have_cmd systemctl; then
    log "restarting docker to apply log rotation"
    as_root systemctl restart docker
    add_row "docker restart" "restarted"
  else
    add_row "docker restart" "not restarted (sudo systemctl restart docker)"
  fi
fi

# --------------------------------------------------------------- summary
printf '\n%-24s %s\n' "STEP" "RESULT"
printf '%s' "$SUMMARY"
printf '\nnext steps:\n'
printf '  1. fill /srv/hindsight/.env and /srv/hermes/.env from the .example files\n'
printf '  2. scripts/create-runner.sh <project> <repo-url> for each runner account\n'
printf '  3. docker compose -f docker/hindsight/docker-compose.yml up -d\n'
log "install-host complete"
