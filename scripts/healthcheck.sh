#!/usr/bin/env bash
# healthcheck.sh — machine-readable platform health.
#
# Prints one JSON object per line: {"check":"...","ok":true|false,"critical":true|false,"detail":"..."}
# Exit 0 = all ok, 1 = degraded (a non-critical check failed), 2 = down (a critical check failed).
#
# Env: RUNNER_PROJECTS (default "beacon harbor"), HINDSIGHT_URL, HERMES_DASHBOARD_URL,
#      TEAM_API_SOCKET (default /srv/the-team/run/team.sock), MIN_FREE_GB (default 15).
set -uo pipefail

have_cmd() { command -v "$1" >/dev/null 2>&1; }
want_curl() { have_cmd curl; }

RUNNER_PROJECTS="${RUNNER_PROJECTS:-beacon harbor}"
RUNNER_ROOT_BASE="${RUNNER_ROOT_BASE:-/srv/ai-runners}"
export RUNNER_ROOT_BASE
HINDSIGHT_URL="${HINDSIGHT_URL:-http://127.0.0.1:8888}"
HERMES_DASHBOARD_URL="${HERMES_DASHBOARD_URL:-http://127.0.0.1:9119}"
TEAM_API_SOCKET="${TEAM_API_SOCKET:-/srv/the-team/run/team.sock}"
MIN_FREE_GB="${MIN_FREE_GB:-15}"
CRITICAL_FAILS=0
NONCRIT_FAILS=0

emit() { # emit <check> <ok:true|false> <critical:true|false> <detail>
  python3 - "$1" "$2" "$3" "$4" <<'PY'
import json, sys
print(json.dumps({
    "check": sys.argv[1], "ok": sys.argv[2] == "true",
    "critical": sys.argv[3] == "true", "detail": sys.argv[4],
}, sort_keys=True))
PY
}
record() { # record <check> <ok> <critical> <detail>
  emit "$1" "$2" "$3" "$4"
  if [ "$2" != "true" ]; then
    if [ "$3" = "true" ]; then
      CRITICAL_FAILS=$((CRITICAL_FAILS + 1))
    else
      NONCRIT_FAILS=$((NONCRIT_FAILS + 1))
    fi
  fi
}

# 1. hindsight API
if want_curl && curl -fsS -m 5 "$HINDSIGHT_URL/health" >/dev/null 2>&1; then
  record hindsight true false "$HINDSIGHT_URL/health reachable"
else
  record hindsight false false "$HINDSIGHT_URL/health not reachable (memory plane degraded)"
fi

# 2. hermes control plane container + dashboard
if ! have_cmd docker; then
  record hermes-control false false "docker CLI not available"
elif [ "$(docker inspect -f '{{.State.Running}}' hermes-control 2>/dev/null)" = "true" ]; then
  if want_curl && curl -fsS -m 5 -o /dev/null "$HERMES_DASHBOARD_URL/" 2>/dev/null; then
    record hermes-control true false "container running, dashboard $HERMES_DASHBOARD_URL up"
  else
    record hermes-control false false "container running, dashboard $HERMES_DASHBOARD_URL unreachable"
  fi
else
  record hermes-control false false "container hermes-control is not running"
fi

# 3. docker daemon
if have_cmd docker && docker info >/dev/null 2>&1; then
  record docker true true "daemon reachable, server $(docker version --format '{{.Server.Version}}' 2>/dev/null)"
else
  record docker false true "docker daemon not reachable"
fi

# 4. runner homes
#    Project -> user mapping: runner users are run-<short> (harbor -> run-harbor).
runner_user_for() {
  case "$1" in
    harbor) echo run-harbor;;
    *) echo "run-$1";;
  esac
}
for project in $RUNNER_PROJECTS; do
  home="$RUNNER_ROOT_BASE/$project"
  ruser="$(runner_user_for "$project")"
  if [ -d "$home" ] && id -u "$ruser" >/dev/null 2>&1; then
    record "runner-$project" true true "$home present, user $ruser exists"
  elif [ -d "$home" ]; then
    record "runner-$project" false false "$home present but user $ruser is missing"
  else
    record "runner-$project" false true "$home missing (create with scripts/create-runner.sh)"
  fi
  # A crashed queue worker must not stay invisible: check the unit and the backlog.
  service="the-team-runner-$project"
  if command -v systemctl >/dev/null 2>&1; then
    if systemctl is-active --quiet "$service" 2>/dev/null; then
      record "runner-service-$project" true false "$service active"
    else
      state="$(systemctl is-active "$service" 2>/dev/null || true)"
      record "runner-service-$project" false true "$service is ${state:-unknown} (jobs will not run)"
    fi
  fi
  pending="$(ls -1 "$home/queue/pending" 2>/dev/null | wc -l | tr -d ' ')"
  if [ "${pending:-0}" -gt 0 ]; then
    oldest="$(ls -1t "$home/queue/pending" 2>/dev/null | head -1)"
    stale_min=$(( ( $(date +%s) - $(stat -c %Y "${home}/queue/pending/${oldest}" 2>/dev/null || echo "$(date +%s)") ) / 60 ))
    if [ "$stale_min" -ge 10 ]; then
      record "runner-queue-$project" false true "$pending queued, oldest ${stale_min}m — worker stalled?"
    else
      record "runner-queue-$project" true false "$pending queued (oldest ${stale_min}m)"
    fi
  fi
done

# 5. disk space on /
free_kb="$(df -Pk / | awk 'NR==2 {print $4}')"
free_gb=$(( ${free_kb:-0} / 1048576 ))
if [ "$free_gb" -ge "$MIN_FREE_GB" ]; then
  record disk true true "${free_gb}GB free on /"
else
  record disk false true "${free_gb}GB free on / (below ${MIN_FREE_GB}GB)"
fi

# 6. runs stuck past their own max_runtime
stale="$(python3 - <<'PY'
import datetime, glob, json, os
now = datetime.datetime.now(datetime.timezone.utc)
stale = []
base = os.environ.get("RUNNER_ROOT_BASE", "/srv/ai-runners")
for state_file in glob.glob(os.path.join(base, "*", "runs", "*", "state.json")):
    try:
        state = json.load(open(state_file))
    except Exception:
        continue
    if state.get("state") not in ("queued", "running"):
        continue
    minutes = 45
    try:
        task = json.load(open(os.path.join(os.path.dirname(state_file), "task.json")))
        minutes = int(task.get("max_runtime_minutes") or 45)
    except Exception:
        pass
    stamp = state.get("started_at") or state.get("updated_at") or ""
    try:
        started = datetime.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=datetime.timezone.utc)
    except Exception:
        continue
    age_min = (now - started).total_seconds() / 60.0
    if age_min > minutes:
        stale.append("%s running %dm > %dm" % (state.get("task_id"), age_min, minutes))
print("; ".join(stale))
PY
)"
if [ -z "$stale" ]; then
  record runs true false "no run is past its max_runtime"
else
  record runs false false "stale runs: $stale"
fi

# 7. the-team-api socket (only when the surface exists)
if [ -S "$TEAM_API_SOCKET" ]; then
  if python3 - "$TEAM_API_SOCKET" <<'PY'
import socket, sys
sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
sock.settimeout(3)
try:
    sock.connect(sys.argv[1])
except Exception:
    raise SystemExit(1)
finally:
    sock.close()
PY
  then
    record team-api true false "$TEAM_API_SOCKET accepts connections"
  else
    record team-api false false "$TEAM_API_SOCKET exists but refuses connections"
  fi
else
  record team-api false false "no team-api socket yet (surface not deployed)"
fi

# ------------------------------------------------------------------- summary
if [ "$CRITICAL_FAILS" -gt 0 ]; then
  status=down
  code=2
elif [ "$NONCRIT_FAILS" -gt 0 ]; then
  status=degraded
  code=1
else
  status=ok
  code=0
fi
python3 - "$status" "$CRITICAL_FAILS" "$NONCRIT_FAILS" "$code" <<'PY'
import json, sys
print(json.dumps({
    "check": "summary", "status": sys.argv[1], "critical_failures": int(sys.argv[2]),
    "degraded_checks": int(sys.argv[3]), "ok": sys.argv[1] == "ok",
    "critical": False, "detail": "exit %s" % sys.argv[4],
}, sort_keys=True))
PY
exit "$code"
