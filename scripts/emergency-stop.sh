#!/usr/bin/env bash
# emergency-stop.sh [--dry-run] — stop agent execution, leave production untouched.
#
# Stops: agent-job/agent-claude/agent-codex processes owned by run-* users, runner queue
# services when present, and (if the CLI is available) Hermes cron for the control-plane
# profiles. Deliberately does NOT touch production containers, the Hermes gateways,
# docker.sock, or any data.
set -uo pipefail

have_cmd() { command -v "$1" >/dev/null 2>&1; }
log() { printf '%s [emergency-stop] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }

DRY_RUN=0
if [ "${1:-}" = "--dry-run" ]; then DRY_RUN=1; fi
if [ "$(id -u)" -ne 0 ] && have_cmd sudo; then SUDO="sudo"; else SUDO=""; fi
as_root() { if [ -n "$SUDO" ]; then "$SUDO" "$@"; else "$@"; fi; }
act() { # act <description> <command...>
  local what="$1"
  shift
  if [ "$DRY_RUN" -eq 1 ]; then
    log "would $what: $*"
  else
    log "$what: $*"
    "$@" || true
  fi
}

PROFILES="${HERMES_CONTROL_PROFILES:-chief beacon harbor anvil research ops-readonly}"
AGENT_PATTERN='agent-(job|claude|codex)'
STOPPED=""
SKIPPED=""

# --------------------------------------------------------- 1. runner processes
users="${RUNNER_USERS:-}"
if [ -z "$users" ] && have_cmd getent; then
  users="$(getent passwd | awk -F: '$1 ~ /^run-/ {print $1}' | tr '\n' ' ')"
fi
if [ -n "$users" ]; then
  for user in $users; do
    if pgrep -u "$user" -f "$AGENT_PATTERN" >/dev/null 2>&1; then
      act "TERM agent processes for $user" as_root pkill -TERM -u "$user" -f "$AGENT_PATTERN"
      STOPPED="$STOPPED $user"
    else
      SKIPPED="$SKIPPED $user(no agent processes)"
    fi
  done
  if [ "$DRY_RUN" -eq 0 ]; then
    sleep 3
    for user in $STOPPED; do
      if pgrep -u "$user" -f "$AGENT_PATTERN" >/dev/null 2>&1; then
        act "KILL stubborn agent processes for $user" as_root pkill -KILL -u "$user" -f "$AGENT_PATTERN"
      fi
    done
  fi
else
  SKIPPED="$SKIPPED no run-* users found"
fi

# ------------------------------------------------------------ 2. queue services
# One queue worker per project (the-team-runner-<project>.service) plus the office worker.
# They restart on failure, so stop the units, not only their processes.
if have_cmd systemctl; then
  for svc in $(systemctl list-units --type=service --all --plain --no-legend \
      'the-team-runner-*.service' 'the-team-office-worker.service' 2>/dev/null | awk '{print $1}'); do
    act "stop $svc" as_root systemctl stop "$svc"
    STOPPED="$STOPPED $svc"
  done
fi

# ------------------------------------------------------- 3. Hermes control cron
if have_cmd hermes && hermes cron --help >/dev/null 2>&1; then
  for profile in $PROFILES; do
    act "pause Hermes cron for profile $profile" hermes cron pause --profile "$profile"
  done
else
  SKIPPED="$SKIPPED hermes CLI cron pause unavailable"
fi

# ----------------------------------------------------------------------- report
if [ "$DRY_RUN" -eq 1 ]; then mode="dry-run"; else mode="executed"; fi
cat >&2 <<EOF

emergency-stop summary ($mode)
  stopped agent execution:$STOPPED
  skipped:$SKIPPED
  deliberately NOT touched:
    - your product and production containers
    - the Hermes container and its gateways
    - /var/run/docker.sock, /srv data volumes, database data
  resume with: systemctl start the-team-runner-<project>.service; hermes cron resume --profile <profile>
EOF
exit 0
