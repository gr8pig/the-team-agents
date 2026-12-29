#!/usr/bin/env bash
# Timer entrypoint: run the platform healthcheck and append one compact event
# line to the platform event log (only non-ok results, to keep the log useful).
#
#   /usr/local/bin/the-team-healthcheck
set -uo pipefail

EVENTS="${TEAM_EVENTS_PATH:-/srv/the-team/state/events.jsonl}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p "$(dirname "$EVENTS")"

export RUNNER_PROJECTS="${RUNNER_PROJECTS:-beacon harbor}"
export HINDSIGHT_URL="${HINDSIGHT_URL:-http://127.0.0.1:8888}"
export HERMES_DASHBOARD_URL="${HERMES_DASHBOARD_URL:-http://127.0.0.1:9119}"
export TEAM_API_SOCKET="${TEAM_API_SOCKET:-/srv/the-team/run/team.sock}"
export MIN_FREE_GB="${MIN_FREE_GB:-15}"

HC="$HERE/the-team-healthcheck.sh"
[ -x "$HC" ] || HC="$HERE/../scripts/healthcheck.sh"
out="$("$HC" 2>/dev/null)"
rc=$?

bad="$(printf '%s\n' "$out" | grep -c '"ok": *false' || true)"
ts="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
if [ "$bad" = "0" ] && [ "$rc" = "0" ]; then
  printf '{"ts":"%s","type":"health","status":"ok"}\n' "$ts" >> "$EVENTS"
else
  printf '%s\n' "$out" | grep '"ok": *false' | while IFS= read -r line; do
    check="$(printf '%s' "$line" | sed -n 's/.*"check": *"\([^"]*\)".*/\1/p')"
    detail="$(printf '%s' "$line" | sed -n 's/.*"detail": *"\([^"]*\)".*/\1/p' | cut -c1-200)"
    printf '{"ts":"%s","type":"health","status":"%s","check":"%s","detail":"%s"}\n' \
      "$ts" "$([ "$rc" = 2 ] && echo down || echo degraded)" "$check" "$detail" >> "$EVENTS"
  done
fi

# Keep the event log bounded (tail 5 000 lines).
if [ "$(wc -l < "$EVENTS" 2>/dev/null || echo 0)" -gt 5000 ]; then
  tail -n 5000 "$EVENTS" > "$EVENTS.tmp" && mv "$EVENTS.tmp" "$EVENTS"
fi

printf '%s\n' "$out"
exit "$rc"
