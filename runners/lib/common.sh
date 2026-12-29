#!/usr/bin/env bash
# lib/common.sh — shared helpers for the runner toolchain (sourced, never executed).
# Targets bash 5 on Ubuntu 24.04 but stays valid on bash 3.2 (macOS dev boxes):
# no associative arrays, no ${var,,}, no mapfile, no `local -n`.

set -euo pipefail

iso_now() { date -u +"%Y-%m-%dT%H:%M:%SZ"; }
log() { printf '%s [%s] %s\n' "$(iso_now)" "${AGENT_LOG_TAG:-agent}" "$*" >&2; }
warn() { log "WARN: $*"; }
die() {
  local code="${2:-1}"
  log "ERROR: $*"
  exit "$code"
}
have_cmd() { command -v "$1" >/dev/null 2>&1; }
need_cmd() { have_cmd "$1" || die "missing required command: $1" "${2:-1}"; }

# ---------------------------------------------------------------- redaction
# Anything matching a key/token shape is scrubbed before it can reach a log
# file or a terminal. Used on engine stdout/stderr and on our own log lines.
_redact_stream() {
  sed -E \
    -e 's/[A-Za-z0-9_]*API_KEY[[:space:]]*[=:][[:space:]]*[^[:space:]]*/API_KEY=***/g' \
    -e 's/[Aa]uthorization:[[:space:]]*[Bb]earer[[:space:]]+[^[:space:]]+/Authorization: Bearer ***/g' \
    -e 's/[Bb]earer[[:space:]]+[A-Za-z0-9._~+\/-]{8,}/Bearer ***/g' \
    -e 's/sk-[A-Za-z0-9_-]{4,}/sk-***/g' \
    -e 's/ghp_[A-Za-z0-9]{10,}/ghp_***/g' \
    -e 's/[0-9a-fA-F]{32,}/[redacted-hex]/g' \
    -e 's/[A-Za-z0-9+\/]{40,}={0,2}/[redacted-b64]/g' \
    -e 's/age1[a-z0-9]{20,}/age1***/g'
}
redact() {
  if [ "$#" -gt 0 ]; then printf '%s\n' "$*" | _redact_stream; else _redact_stream; fi
}
redact_file() {
  local f="$1"
  [ -f "$f" ] || return 0
  _redact_stream <"$f" >"$f.$$.tmp"
  mv -f "$f.$$.tmp" "$f"
}

# ---------------------------------------------------------------- small utils
slugify() {
  printf '%s' "$1" |
    tr 'A-Z' 'a-z' |
    tr -c 'a-z0-9' '-' |
    tr -s '-' |
    sed -e 's/^-//' |
    cut -c1-40 |
    sed -e 's/-$//'
}

# atomic_write <path>  (content on stdin)
atomic_write() {
  local dest="$1" tmp="$1.$$.tmp"
  mkdir -p "$(dirname "$dest")"
  cat >"$tmp"
  mv -f "$tmp" "$dest"
}

# load_env_file <file> — source an env file with export semantics; never echoed.
load_env_file() {
  local f="$1"
  if [ -z "$f" ] || [ ! -f "$f" ]; then return 0; fi
  set -a
  # shellcheck disable=SC1090
  . "$f"
  set +a
}

json_get() { # json_get <file> <dotted.path> [default]
  python3 - "$1" "$2" "${3:-}" <<'PY'
import json, sys
path, default = sys.argv[2], sys.argv[3]
try:
    with open(sys.argv[1]) as fh:
        cur = json.load(fh)
except Exception:
    print(default); sys.exit(0)
for part in path.split("."):
    if isinstance(cur, dict) and part in cur:
        cur = cur[part]
    else:
        print(default); sys.exit(0)
if isinstance(cur, bool):
    print("true" if cur else "false")
elif isinstance(cur, (dict, list)):
    print(json.dumps(cur))
elif cur is None:
    print(default)
else:
    print(cur)
PY
}

# run_with_timeout <seconds> <command...> — exit 124 when the deadline fires.
# GNU timeout/gtimeout is used when present (Ubuntu); the fallback runs the
# command in its own process group and signals the whole group, so an engine
# wrapper cannot leave orphaned children behind on a dev machine.
run_with_timeout() {
  local secs="$1"
  shift
  if have_cmd timeout; then
    timeout --signal=TERM --kill-after=5 "$secs" "$@"
    return $?
  fi
  if have_cmd gtimeout; then
    gtimeout --signal=TERM --kill-after=5 "$secs" "$@"
    return $?
  fi
  local marker pid watcher rc=0
  marker="$(mktemp "${TMPDIR:-/tmp}/agent-timeout.XXXXXX")"
  case "$-" in *m*) set +m ;; esac
  set -m
  "$@" &
  pid=$!
  set +m
  (
    i=0
    while [ "$i" -lt "$secs" ]; do
      kill -0 "$pid" 2>/dev/null || exit 0
      sleep 1
      i=$((i + 1))
    done
    printf 'timeout\n' >"$marker"
    kill -TERM "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
    sleep 5
    kill -KILL "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null || true
  ) &
  watcher=$!
  wait "$pid" || rc=$?
  kill -TERM "$watcher" 2>/dev/null || true
  wait "$watcher" 2>/dev/null || true
  if [ -s "$marker" ]; then
    rm -f "$marker"
    return 124
  fi
  rm -f "$marker"
  return "$rc"
}
