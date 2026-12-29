#!/usr/bin/env bash
# Provision every project in projects.yaml on the platform: Kanban board,
# Hindsight memory bank, and Hermes profile (+ SOUL.md and memory config).
#
#   bash scripts/setup-projects.sh [--project <id>[,<id>...]] [--dry-run]
#                                  [--registry <path>] [--print-remote] [--help]
#
# Run from the Mac. Idempotent by construction:
#   * every object is looked up first and only created when missing;
#   * an existing Hindsight bank is never written to, so the four migrated banks
#     (codex, claude, opencode, beacon) keep their data;
#   * no service is restarted, no production stack and no `beacon-*` outreach
#     profile is ever touched;
#   * every remote command is batched into two calls (one scp, one ssh).
#
# Secrets: none. The script reads no key material and writes none.
set -euo pipefail

VPS_HOST="${VPS_HOST:?set VPS_HOST, e.g. admin@203.0.113.10}"
VPS_KEY="${VPS_KEY:-$HOME/.ssh/id_ed25519_team_vps}"
SSH=(ssh -4 -i "$VPS_KEY" -o IdentitiesOnly=yes -o BatchMode=yes "$VPS_HOST")
SCP=(scp -q -4 -i "$VPS_KEY" -o IdentitiesOnly=yes)
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Overridable so the script can be exercised against a fixture registry.
HINDSIGHT_URL="${HINDSIGHT_URL:-http://127.0.0.1:8888}"     # VPS loopback (or the Mac tunnel)
HERMES_CONTAINER="${HERMES_CONTAINER:-hermes-control}"
TEAM_DIR="${TEAM_DIR:-/srv/hermes/data}"                    # host side of /opt/data
CONTAINER_DATA="${CONTAINER_DATA:-/opt/data}"               # container side of TEAM_DIR
STAGE_NAME="${STAGE_NAME:-.staging-projects}"
REMOTE_STAGE_TAR="/tmp/the-team-projects-stage.tar.gz"

usage() {
  cat <<'USAGE'
usage: bash scripts/setup-projects.sh [--project <id>[,<id>...]] [--dry-run]
                                      [--registry <path>] [--print-remote] [--help]

  --project <id>[,<id>...]  provision only these registry projects (default: all)
  --dry-run                 check state, create nothing
  --registry <path>         registry file (default: $TEAM_PROJECTS_PATH or <repo>/projects.yaml)
  --print-remote            print the generated remote payload instead of running it
  -h, --help                this text

Environment: VPS_HOST, VPS_KEY, HINDSIGHT_URL, HERMES_CONTAINER, TEAM_DIR,
             CONTAINER_DATA, STAGE_NAME, TEAM_PROJECTS_PATH
Exit: 0 all projects ok · 1 at least one degraded · 2 usage/registry error
USAGE
}

WHICH=""
DRY_RUN=0
PRINT_REMOTE=0
REGISTRY=""
while [ $# -gt 0 ]; do
  case "$1" in
    --project) [ $# -ge 2 ] || { echo "missing value for --project" >&2; exit 2; }; WHICH="$WHICH ${2//,/ }"; shift 2;;
    --dry-run) DRY_RUN=1; shift;;
    --registry) [ $# -ge 2 ] || { echo "missing value for --registry" >&2; exit 2; }; REGISTRY="$2"; shift 2;;
    --print-remote) PRINT_REMOTE=1; shift;;
    -h|--help) usage; exit 0;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 2;;
  esac
done
REGISTRY="${REGISTRY:-${TEAM_PROJECTS_PATH:-$REPO_ROOT/projects.yaml}}"

for pair in "HINDSIGHT_URL=$HINDSIGHT_URL" "HERMES_CONTAINER=$HERMES_CONTAINER" \
            "TEAM_DIR=$TEAM_DIR" "CONTAINER_DATA=$CONTAINER_DATA" "STAGE_NAME=$STAGE_NAME"; do
  case "${pair#*=}" in
    *\'*|*\"*|*' '*|*$'\t'*) echo "FATAL: unsafe value in $pair" >&2; exit 2;;
  esac
done

TMP="$(mktemp -d "${TMPDIR:-/tmp}/setup-projects.XXXXXX")"
trap 'rm -r "$TMP" 2>/dev/null || true' EXIT

# progress goes to stderr when the payload is being printed (so it stays runnable)
info() { if [ "$PRINT_REMOTE" = 1 ]; then printf '%s\n' "$@" >&2; else printf '%s\n' "$@"; fi; }

info "== registry"
info "   $REGISTRY"
# Fixed, simple layout: a top-level `projects:` sequence of mappings, with the few
# nested shapes the registry actually uses (roots list, repo inline map, subprojects list).
if ! python3 - "$REGISTRY" "$TMP/projects.tsv" "$WHICH" > "$TMP/parse.out" <<'PY'
import re, sys

path, out_path, which = sys.argv[1], sys.argv[2], sys.argv[3].split()

try:
    text = open(path, encoding="utf-8").read()
except OSError as exc:
    sys.exit("FATAL: registry unreadable: %s" % exc)

def unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value

projects, cur, mode = [], None, None
for raw in text.splitlines():
    line = raw.rstrip()
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        continue
    m = re.match(r"^\s*-\s*id:\s*(.+?)\s*$", line)
    if m:
        cur = {"id": unquote(m.group(1)), "roots": [], "subprojects": [], "repo": {}}
        projects.append(cur)
        mode = None
        continue
    if cur is None:
        continue
    m = re.match(r"^\s{4}([a-z_]+):\s*(.*)$", line)
    if m:
        key, rest = m.group(1), m.group(2).strip()
        mode = key if rest == "" else None
        if key == "repo":
            for f in ("remote", "default_branch"):
                r = re.search(r"\b%s:\s*(\"[^\"]*\"|'[^']*'|[^,}]+)" % f, rest)
                cur["repo"][f] = unquote(r.group(1)) if r else ""
        elif key in ("roots", "subprojects"):
            inner = rest[1:-1] if rest.startswith("[") and rest.endswith("]") else rest
            items = [unquote(x) for x in inner.split(",") if x.strip()] if inner.strip() else []
            if items:
                cur[key] = items
        elif rest.startswith("["):
            cur[key] = [unquote(x) for x in rest.strip("[]").split(",") if x.strip()]
        else:
            cur[key] = unquote(rest)
        continue
    m = re.match(r"^\s{6,}-\s*(.+?)\s*$", line)
    if m and mode in ("roots", "subprojects"):
        cur[mode].append(unquote(m.group(1)))

if not projects:
    sys.exit("FATAL: no projects found in %s" % path)

rows, seen = [], set()
for p in projects:
    pid = p.get("id", "")
    if not re.match(r"^[a-z0-9][a-z0-9-]*$", pid):
        sys.exit("FATAL: invalid project id %r" % pid)
    if pid in seen:
        sys.exit("FATAL: duplicate project id %r" % pid)
    seen.add(pid)
    if which and pid not in which:
        continue
    for field in ("board", "bank", "profile"):
        if not p.get(field):
            sys.exit("FATAL: project %s has no %s" % (pid, field))
    if p["profile"].startswith("beacon-"):
        sys.exit("FATAL: project %s maps to the live outreach profile %s" % (pid, p["profile"]))
    tagline = p.get("tagline", "") or p.get("name", pid)
    tagline = tagline.replace("\\", "").replace('"', "'").replace("$", "").replace("`", "")
    rows.append("\t".join([
        pid, p.get("status", ""), p.get("kind", ""), p["board"], p["bank"], p["profile"],
        tagline.strip(), p.get("parent", ""), ",".join(p.get("roots", [])),
    ]))

if not rows:
    sys.exit("FATAL: no projects matched: %s" % (which or "all"))

open(out_path, "w", encoding="utf-8").write("\n".join(rows) + "\n")
print("   %d project(s) selected" % len(rows))
PY
then
  exit 2
fi
parse_msg="$(cat "$TMP/parse.out" 2>/dev/null || true)"
[ -z "$parse_msg" ] || info "$parse_msg"

# ---------------------------------------------------------------------------
# local staging: SOUL.md + hindsight/config.json per project
# ---------------------------------------------------------------------------
STAGE_ROOT="$TMP/stage"
mkdir -p "$STAGE_ROOT"
missing_soul=""
while IFS=$'\t' read -r pid status kind board bank profile tagline parent roots; do
  [ -n "$pid" ] || continue
  if [ ! -f "$REPO_ROOT/profiles/$pid/SOUL.md" ]; then
    missing_soul="$missing_soul $pid"
    continue
  fi
  mkdir -p "$STAGE_ROOT/$pid"
  cp "$REPO_ROOT/profiles/$pid/SOUL.md" "$STAGE_ROOT/$pid/SOUL.md"
  printf '{"mode":"local_external","api_url":"http://hindsight:8888","bank_id":"%s","recall_budget":"mid","timeout":120}\n' \
    "$bank" > "$STAGE_ROOT/$pid/hindsight.json"
done < "$TMP/projects.tsv"
[ -z "$missing_soul" ] || info "   WARN: no profiles/<id>/SOUL.md for:$missing_soul (profile is provisioned without a SOUL)"

if [ "$PRINT_REMOTE" = 0 ] && [ "$DRY_RUN" = 0 ] && [ -n "$(ls -A "$STAGE_ROOT" 2>/dev/null)" ]; then
  COPYFILE_DISABLE=1 LC_ALL=C tar --no-xattrs -czf "$TMP/stage.tar.gz" -C "$STAGE_ROOT" .
fi

# ---------------------------------------------------------------------------
# remote payload (single ssh call for every project)
# ---------------------------------------------------------------------------
cat > "$TMP/remote.sh" <<'REMOTE'
#!/usr/bin/env bash
# Generated by scripts/setup-projects.sh --print-remote — executed over ssh (`bash -s`).
# Creates, per registry project: kanban board, Hindsight bank, Hermes profile
# (+ SOUL.md, hindsight/config.json). Never restarts a service, never writes to an
# existing bank, never touches a `beacon-*` profile.
set -uo pipefail

DRY_RUN="${DRY_RUN:-0}"
HINDSIGHT_URL="${HINDSIGHT_URL:-http://127.0.0.1:8888}"
HERMES_CONTAINER="${HERMES_CONTAINER:-hermes-control}"
TEAM_DIR="${TEAM_DIR:-/srv/hermes/data}"
CONTAINER_DATA="${CONTAINER_DATA:-/opt/data}"
STAGE_NAME="${STAGE_NAME:-.staging-projects}"
STAGE_HOST="$TEAM_DIR/$STAGE_NAME"
STAGE_CONT="$CONTAINER_DATA/$STAGE_NAME"
WORK="$(mktemp -d /tmp/setup-projects.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
MIGRATED="codex claude opencode beacon"
failures=0

# --- helpers ---------------------------------------------------------------
hx() { sudo -n docker exec "$HERMES_CONTAINER" "$@"; }
# keep the tagline readable in the board description, drop shell-hostile characters
sq() { printf '%s' "$1" | tr -d '"$`\\' | tr '\n\t' '  ' | sed 's/  */ /g; s/^ //; s/ $//'; }
in_list() { case " $1 " in *" $2 "*) return 0;; *) return 1;; esac; }

board_exists() {
  hx hermes kanban boards list 2>/dev/null | grep -qE "(^|[^A-Za-z0-9_-])$1([^A-Za-z0-9_-]|$)"
}
profile_exists() {
  hx hermes profile list 2>/dev/null | grep -qE "^[[:space:]]*$1([[:space:]]|$)"
}
bank_list() { curl -fsS -m 20 "$HINDSIGHT_URL/v1/default/banks"; }
bank_exists() {
  bank_list 2>/dev/null \
    | python3 -c 'import json,sys
try:
    d=json.load(sys.stdin)
except Exception:
    sys.exit(1)
print("\n".join(str(b.get("bank_id","")) for b in d.get("banks",[])))' 2>/dev/null \
    | grep -qx -- "$1"
}

# Create a bank if missing. Order: POST /v1/default/banks (spec), then
# PUT /v1/default/banks/<bank> (0.10.0 route), then an empty template manifest
# import (POST /v1/default/banks/<bank>/import) which also creates the bank.
create_bank() {
  local bank="$1" code
  code="$(curl -s -m 30 -o "$WORK/bank.out" -w '%{http_code}' -X POST "$HINDSIGHT_URL/v1/default/banks" \
    -H 'content-type: application/json' \
    -d "{\"bank_id\":\"$bank\",\"name\":\"$bank\"}" 2>/dev/null)" || code=000
  case "$code" in 200|201) return 0;; esac
  code="$(curl -s -m 30 -o "$WORK/bank.out" -w '%{http_code}' -X PUT "$HINDSIGHT_URL/v1/default/banks/$bank" \
    -H 'content-type: application/json' -d "{\"name\":\"$bank\"}" 2>/dev/null)" || code=000
  case "$code" in 200|201) return 0;; esac
  code="$(curl -s -m 30 -o "$WORK/bank.out" -w '%{http_code}' -X POST "$HINDSIGHT_URL/v1/default/banks/$bank/import" \
    -H 'content-type: application/json' -d '{"version":"1"}' 2>/dev/null)" || code=000
  case "$code" in 200|201) return 0;; esac
  return 1
}

# --- preflight -------------------------------------------------------------
if ! hx hermes --version >/dev/null 2>&1; then
  echo "PREFLIGHT	degraded	hermes CLI unreachable in container $HERMES_CONTAINER"
  PREFLIGHT=0
else
  echo "PREFLIGHT	ok	$(hx hermes --version 2>/dev/null | tail -1)"
  PREFLIGHT=1
fi
if bank_list >/dev/null 2>&1; then
  echo "MEMORY	ok	$HINDSIGHT_URL (banks: $(bank_list | python3 -c 'import json,sys;d=json.load(sys.stdin);print(len(d.get("banks",[])))' 2>/dev/null || echo '?'))"
  MEMORY=1
else
  echo "MEMORY	degraded	$HINDSIGHT_URL unreachable"
  MEMORY=0
fi
# stage the SOUL.md files pushed by the Mac (absent on a --print-remote run)
if [ -f /tmp/the-team-projects-stage.tar.gz ]; then
  sudo -n install -d -m 755 "$STAGE_HOST" \
    && sudo -n tar -xzf /tmp/the-team-projects-stage.tar.gz -C "$STAGE_HOST" \
    && sudo -n rm -f /tmp/the-team-projects-stage.tar.gz \
    && echo "STAGE	ok	$STAGE_HOST"
fi

# --- project table ---------------------------------------------------------
provision() {
  local id="$1" status="$2" kind="$3" board="$4" bank="$5" profile="$6" tagline="$7"
  local b_state="" k_state="" p_state="" note="" cmds="" out="" changed=0

  if [ "$PREFLIGHT" = 0 ]; then
    printf 'RESULT\t%s\t%s\t%s\t%s\tdegraded\tboard=- bank=- profile=-\t-\tpreflight failed: hermes CLI unreachable\n' \
      "$id" "$board" "$bank" "$profile"
    failures=$((failures + 1)); return 0
  fi

  # ---- 1. kanban board
  if board_exists "$board"; then
    b_state=exists
  elif [ "$DRY_RUN" = 1 ]; then
    b_state=missing; cmds="$cmds would:hermes kanban boards create $board"
  else
    out="$(hx hermes kanban boards create "$board" --description "$(sq "$tagline")" 2>&1)"
    if board_exists "$board"; then
      b_state=created
      cmds="$cmds hermes kanban boards create $board --description \"$(sq "$tagline")\""
    elif printf '%s' "$out" | grep -qi 'exist'; then
      b_state=exists
    else
      b_state=degraded; note="$note board:$(printf '%s' "$out" | tail -1)"
    fi
  fi

  # ---- 2. hindsight bank
  if [ "$MEMORY" = 0 ]; then
    k_state=degraded; note="$note bank:hindsight unreachable"
  elif bank_exists "$bank"; then
    k_state=exists
    in_list "$MIGRATED" "$bank" && note="$note bank:$bank is a migrated bank (left untouched)"
  elif [ "$DRY_RUN" = 1 ]; then
    k_state=missing; cmds="$cmds would:create bank $bank"
  else
    if create_bank "$bank" && bank_exists "$bank"; then
      k_state=created
      cmds="$cmds create bank $bank (POST/PUT /v1/default/banks)"
    else
      k_state=degraded; note="$note bank:$(head -c 160 "$WORK/bank.out" 2>/dev/null | tr '\n' ' ')"
    fi
  fi

  # ---- 3. hermes profile
  if [ "$DRY_RUN" = 1 ] && ! profile_exists "$profile"; then
    p_state=missing; cmds="$cmds would:hermes profile create $profile --no-alias would:hermes -p $profile config set model.default deepseek-flash"
  else
    if profile_exists "$profile"; then
      p_state=exists
    else
      out="$(hx hermes profile create "$profile" --no-alias 2>&1)"
      if profile_exists "$profile"; then
        p_state=created; cmds="$cmds hermes profile create $profile --no-alias"
      else
        p_state=degraded; note="$note profile:$(printf '%s' "$out" | tail -1)"
      fi
    fi

    if [ "$p_state" != degraded ]; then
      changed=0
      for kv in "model.default=deepseek-flash" "model.provider=deepseek" "memory.provider=hindsight"; do
        key="${kv%%=*}"; want="${kv#*=}"
        if ! hx hermes -p "$profile" config get "$key" 2>/dev/null | grep -qi -- "$want"; then
          changed=1
          [ "$DRY_RUN" = 1 ] && { cmds="$cmds would:hermes -p $profile config set $key $want"; continue; }
          if hx hermes -p "$profile" config set "$key" "$want" >/dev/null 2>&1; then
            cmds="$cmds hermes -p $profile config set $key $want"
          else
            note="$note profile:FAILED config set $key"
          fi
        fi
      done

      # SOUL.md + hindsight/config.json (only rewritten when the content differs)
      # /srv/hermes/data is 0700 root — stat it with sudo, not as the login user.
      if sudo -n test -f "$STAGE_HOST/$id/SOUL.md"; then
        if ! hx sh -c "cmp -s '$STAGE_CONT/$id/SOUL.md' '$CONTAINER_DATA/profiles/$profile/SOUL.md'" 2>/dev/null; then
          changed=1
          if [ "$DRY_RUN" = 1 ]; then
            cmds="$cmds would:install SOUL.md"
          else
            hx mkdir -p "$CONTAINER_DATA/profiles/$profile/hindsight" >/dev/null 2>&1
            hx cp "$STAGE_CONT/$id/SOUL.md" "$CONTAINER_DATA/profiles/$profile/SOUL.md" >/dev/null 2>&1 \
              && cmds="$cmds install SOUL.md" \
              || note="$note profile:FAILED SOUL.md install"
          fi
        fi
        if ! hx sh -c "cmp -s '$STAGE_CONT/$id/hindsight.json' '$CONTAINER_DATA/profiles/$profile/hindsight/config.json'" 2>/dev/null; then
          changed=1
          if [ "$DRY_RUN" = 1 ]; then
            cmds="$cmds would:install hindsight/config.json"
          else
            hx mkdir -p "$CONTAINER_DATA/profiles/$profile/hindsight" >/dev/null 2>&1
            hx cp "$STAGE_CONT/$id/hindsight.json" "$CONTAINER_DATA/profiles/$profile/hindsight/config.json" >/dev/null 2>&1 \
              && cmds="$cmds install hindsight/config.json (bank $bank)" \
              || note="$note profile:FAILED hindsight/config.json install"
          fi
        fi
      elif [ "$p_state" = created ]; then
        note="$note profile:created without SOUL.md (not staged)"
      fi
      [ "$changed" = 1 ] && [ "$p_state" = exists ] && p_state=updated
    fi
  fi

  state=ok
  for s in "$b_state" "$k_state" "$p_state"; do
    case "$s" in
      degraded) state=degraded;;
      missing) [ "$DRY_RUN" = 1 ] || state=degraded;;
    esac
  done
  case "$note" in *FAILED*) state=degraded;; esac
  [ "$state" = ok ] || failures=$((failures + 1))
  [ -n "$cmds" ] || cmds="-"
  [ -n "$note" ] || note="-"
  printf 'RESULT\t%s\t%s\t%s\t%s\t%s\tboard=%s bank=%s profile=%s\t%s\t%s\n' \
    "$id" "$board" "$bank" "$profile" "$state" "$b_state" "$k_state" "$p_state" \
    "$(printf '%s' "$cmds" | sed 's/^[[:space:]]*//')" "$(printf '%s' "$note" | sed 's/^[[:space:]]*//')"
  return 0
}

while IFS=$'\t' read -r id status kind board bank profile tagline parent roots; do
  [ -n "${id:-}" ] || continue
  provision "$id" "$status" "$kind" "$board" "$bank" "$profile" "$tagline"
done <<'PROJECTS'
__PROJECTS__
PROJECTS

echo "DONE	failures=$failures"
exit 0
REMOTE

# splice the registry table into the remote payload (quoted heredoc keeps it literal)
python3 - "$TMP/remote.sh" "$TMP/projects.tsv" <<'PY'
import sys
script_path, tsv_path = sys.argv[1], sys.argv[2]
with open(script_path, encoding="utf-8") as fh:
    script = fh.read()
with open(tsv_path, encoding="utf-8") as fh:
    table = fh.read().rstrip("\n")
if "__PROJECTS__" not in script:
    sys.exit("FATAL: remote payload placeholder missing")
with open(script_path, "w", encoding="utf-8") as fh:
    fh.write(script.replace("__PROJECTS__", table))
PY

if [ "$PRINT_REMOTE" = 1 ]; then
  cat "$TMP/remote.sh"
  exit 0
fi

echo "== preflight"
"${SSH[@]}" 'hostname; sudo -n true && echo sudo-ok' >/dev/null || { echo "FATAL: cannot reach $VPS_HOST" >&2; exit 1; }
echo "   $VPS_HOST reachable"

if [ -f "$TMP/stage.tar.gz" ]; then
  echo "== staging SOUL.md files"
  "${SCP[@]}" "$TMP/stage.tar.gz" "$VPS_HOST:$REMOTE_STAGE_TAR"
fi

if [ "$DRY_RUN" = 1 ]; then echo "== checking state (dry-run: nothing is created)"; else echo "== provisioning (one ssh session)"; fi
STATUS=0
"${SSH[@]}" "DRY_RUN=$DRY_RUN HINDSIGHT_URL='$HINDSIGHT_URL' HERMES_CONTAINER='$HERMES_CONTAINER' TEAM_DIR='$TEAM_DIR' CONTAINER_DATA='$CONTAINER_DATA' STAGE_NAME='$STAGE_NAME' bash -s" \
  < "$TMP/remote.sh" | tee "$TMP/remote.out" || STATUS=$?

# ---------------------------------------------------------------------------
# summary table
# ---------------------------------------------------------------------------
printf '\n%-16s %-16s %-16s %-16s %-8s %s\n' PROJECT BOARD BANK PROFILE STATE "DETAIL / COMMAND USED"
printf '%-16s %-16s %-16s %-16s %-8s %s\n' ---------------- ---------------- ---------------- ---------------- -------- ----------------------
while IFS=$'\t' read -r tag a b c d e f g h; do
  [ "$tag" = "RESULT" ] || continue
  printf '%-16s %-16s %-16s %-16s %-8s %s\n' "$a" "$b" "$c" "$d" "$e" "$f"
  [ "$g" = "-" ] || printf '%-16s %-16s %-16s %-16s %-8s %s\n' "" "" "" "" "" "$g"
  [ "$h" = "-" ] || printf '%-16s %-16s %-16s %-16s %-8s %s\n' "" "" "" "" "" "note: $h"
done < "$TMP/remote.out"

results="$(grep -c '^RESULT' "$TMP/remote.out" || true)"
bad="$(grep '^RESULT' "$TMP/remote.out" | awk -F'\t' '$6!="ok"' | wc -l | tr -d ' ' || true)"
bad="${bad:-0}"
echo
echo "== $results project(s) processed, $bad degraded"
if [ "$STATUS" != 0 ] || [ "$bad" != 0 ] || [ "$results" = 0 ]; then
  echo "== RESULT: FAILED"
  exit 1
fi
echo "== RESULT: ok"
exit 0
