#!/usr/bin/env bash
# runners/tests/run-tests.sh — self-contained acceptance harness for the runner toolchain.
#
# Creates a temp git repo, a temp runner root and fake `claude`/`codex` binaries on
# PATH, then drives runners/agent-job end to end: schema, worktree, commit, dry-run,
# refusal paths, engine timeout, log redaction, policy.yaml enforcement and list --json.
# No network, no real engines, no git commands against the repo under test.
#
#   bash runners/tests/run-tests.sh        # KEEP_TMP=1 keeps the temp dir for inspection
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AGENT_JOB="$REPO_ROOT/runners/agent-job"
POLICY_PY="$REPO_ROOT/runners/lib/policy.py"

PYTHON="${PYTHON:-}"
if [ -z "$PYTHON" ]; then
  if command -v python3 >/dev/null 2>&1; then
    PYTHON="$(command -v python3)"
  else
    PYTHON=/opt/anaconda3/bin/python3
  fi
fi
if [ ! -x "$PYTHON" ]; then
  printf 'run-tests: no usable python3 (set PYTHON=/opt/anaconda3/bin/python3)\n' >&2
  exit 1
fi

WORK="$(mktemp -d "${TMPDIR:-/tmp}/agent-job-tests.XXXXXX")"
BIN="$WORK/bin"
mkdir -p "$BIN"
# a python3 that the scripts under test can find, without touching the host PATH
ln -sf "$PYTHON" "$BIN/python3"
export PATH="$BIN:$PATH"
export GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME="the-team-tests" GIT_AUTHOR_EMAIL="tests@the-team.local"
export GIT_COMMITTER_NAME="the-team-tests" GIT_COMMITTER_EMAIL="tests@the-team.local"

PASS=0
FAIL=0
CHECK_NO=0
ok() {
  CHECK_NO=$((CHECK_NO + 1))
  PASS=$((PASS + 1))
  printf 'ok   %2d - %s\n' "$CHECK_NO" "$1"
}
fail() {
  CHECK_NO=$((CHECK_NO + 1))
  FAIL=$((FAIL + 1))
  printf 'FAIL %2d - %s\n' "$CHECK_NO" "$1"
  if [ "$#" -gt 1 ]; then printf '          %s\n' "$2"; fi
}
expect_exit() { # expect_exit <description> <expected> <actual> [detail]
  if [ "$2" = "$3" ]; then ok "$1"; else fail "$1" "expected exit $2, got $3${4:+ ($4)}"; fi
}
expect_eq() { # expect_eq <description> <expected> <actual>
  if [ "$2" = "$3" ]; then ok "$1"; else fail "$1" "expected '$2', got '$3'"; fi
}
pj() { # pj <json-file> <python-expression over d>
  "$PYTHON" -c 'import json,sys;d=json.load(open(sys.argv[1]));print(eval(sys.argv[2]))' "$1" "$2"
}

cleanup() {
  if [ "${KEEP_TMP:-0}" = "1" ]; then
    printf 'run-tests: temp dir kept at %s\n' "$WORK"
  else
    find "$WORK" -mindepth 1 -depth -delete 2>/dev/null
    rmdir "$WORK" 2>/dev/null
  fi
}
trap cleanup EXIT

# ------------------------------------------------------------------ fixtures
mkdir -p "$WORK/repo/src" "$WORK/runner" "$WORK/schemas" "$WORK/policies"
git -C "$WORK/repo" init -q -b main 2>/dev/null || {
  git -C "$WORK/repo" init -q
  git -C "$WORK/repo" symbolic-ref HEAD refs/heads/main
}
printf 'hello\n' >"$WORK/repo/README.md"
printf "print('hi')\n" >"$WORK/repo/src/app.py"
git -C "$WORK/repo" add -A
git -C "$WORK/repo" commit -qm "initial commit"
ln -s "$WORK/repo" "$WORK/runner/repo"

cat >"$WORK/policies/policy.yaml" <<'YAML'
# test policy: routing, risk classes and concurrency limits
version: 1
routing:
  allowed_workers: [claude, codex, hermes]
risk_classes:
  low: trivial, docs-only
  medium: single-service change
  high: production-affecting change
concurrency:
  max_concurrent_jobs_per_project: 2
prohibitions:
  - never force-push to main
  - no direct production writes
YAML
"$PYTHON" "$POLICY_PY" dump-schema task --out "$WORK/schemas/task.schema.json" >/dev/null
"$PYTHON" "$POLICY_PY" dump-schema result --out "$WORK/schemas/result.schema.json" >/dev/null

export RUNNER_ROOT="$WORK/runner"
export AGENT_SCHEMA_DIR="$WORK/schemas"
export AGENT_POLICY_FILE="$WORK/policies/policy.yaml"
export FAKE_ENGINE_LOG="$WORK/engine-calls.log"

make_task() { # make_task <out> <task_id> <worker> <extra-json>
  "$PYTHON" - "$1" "$2" "$3" "$4" <<'PY'
import json, sys
out, task_id, worker, extra = sys.argv[1], sys.argv[2], sys.argv[3], json.loads(sys.argv[4])
task = {
    "task_id": task_id, "project": "beacon", "title": "Build the thing",
    "objective": "Add one small file to src/ and prove it with the test command.",
    "acceptance": ["the feature exists", "the test command exits 0"],
    "test_commands": ["true"], "risk": "low", "worker": worker,
    "scope": {"allowed_paths": ["src"], "forbidden_paths": ["docker", "policies"]},
    "max_runtime_minutes": 5, "production_access": False,
    "memory": {"bank_id": "beacon", "recall": True, "retain_mode": "curated_task_summary"},
}
task.update(extra)
json.dump(task, open(out, "w"), indent=2)
PY
}

TASK_OK="$WORK/task-t_001.json"
make_task "$TASK_OK" t_001 claude '{}'
TASK_BAD="$WORK/task-bad.json"
"$PYTHON" - "$TASK_OK" "$TASK_BAD" <<'PY'
import json, sys
task = json.load(open(sys.argv[1]))
task.pop("acceptance")
json.dump(task, open(sys.argv[2], "w"), indent=2)
PY
TASK_PROD="$WORK/task-t_005.json"
make_task "$TASK_PROD" t_005 claude '{"production_access": true}'
TASK_TIMEOUT="$WORK/task-t_002.json"
make_task "$TASK_TIMEOUT" t_002 codex '{"max_runtime_minutes": 1}'
TASK_LEAK="$WORK/task-t_003.json"
make_task "$TASK_LEAK" t_003 claude '{}'
TASK_DRY="$WORK/task-t_004.json"
make_task "$TASK_DRY" t_004 claude '{}'
TASK_OVERLAP="$WORK/task-t_007.json"
make_task "$TASK_OVERLAP" t_007 claude '{"scope": {"allowed_paths": ["src/api"], "forbidden_paths": ["src"]}}'
TASK_DANGER="$WORK/task-t_008.json"
make_task "$TASK_DANGER" t_008 claude '{"scope": {"allowed_paths": ["auth"], "forbidden_paths": []}}'

# -------------------------------------------------------------- fake engines
cat >"$BIN/claude" <<'FAKE'
#!/usr/bin/env bash
set -uo pipefail
printf 'claude %s\n' "$*" >>"${FAKE_ENGINE_LOG:-/dev/null}"
case "${FAKE_ENGINE_MODE:-ok}" in
  hang) echo "fake claude: pretending to work forever"; sleep 600; exit 0 ;;
  fail)
    echo '{"type":"result","subtype":"error_max_turns","is_error":true,"result":"gave up after 40 turns"}'
    exit 1
    ;;
  leak)
    echo "DEEPSEEK_API_KEY=sk-abc123"
    echo "OPENAI_API_KEY=sk-def456" >&2
    ;;
esac
printf 'fake claude change for %s\n' "${AGENT_TASK_ID:-t_unknown}" >"claude-output-${AGENT_TASK_ID:-t_unknown}.txt"
cat <<'JSON'
{"type":"result","subtype":"success","is_error":false,"num_turns":2,"duration_ms":12,"result":"implemented the task\nfiles changed: claude-output-t_001.txt\nTESTS_JSON: [{\"command\": \"true\", \"exit_code\": 0}]"}
JSON
FAKE
cat >"$BIN/codex" <<'FAKE'
#!/usr/bin/env bash
set -uo pipefail
printf 'codex %s\n' "$*" >>"${FAKE_ENGINE_LOG:-/dev/null}"
if [ "${FAKE_ENGINE_MODE:-ok}" = "hang" ]; then
  echo "fake codex: pretending to work forever"
  sleep 600
  exit 0
fi
wt=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --cd) wt="${2:-}"; shift 2 ;;
    *) shift ;;
  esac
done
[ -n "$wt" ] || wt="$PWD"
printf 'fake codex change for %s\n' "${AGENT_TASK_ID:-t_unknown}" >"$wt/codex-output-${AGENT_TASK_ID:-t_unknown}.txt"
cat <<'JSON'
{"type":"item.completed","item":{"type":"agent_message","text":"codex implemented the task"}}
{"type":"item.completed","item":{"type":"agent_message","text":"TESTS_JSON: [{\"command\": \"true\", \"exit_code\": 0}]"}}
JSON
FAKE
chmod +x "$BIN/claude" "$BIN/codex"

WT_T1="$WORK/runner/worktrees/t_001"
RUN_T1="$WORK/runner/runs/t_001"

# ------------------------------------------------------------------- check 1
"$AGENT_JOB" run --dry-run --engine claude --project beacon --task-file "$TASK_OK" >"$WORK/validate-ok.json" 2>"$WORK/validate-ok.err"
expect_exit "schema validation accepts the reference task" 0 "$?"
"$AGENT_JOB" run --dry-run --engine claude --project beacon --task-file "$TASK_BAD" >"$WORK/validate-bad.json" 2>"$WORK/validate-bad.err"
expect_exit "schema validation rejects a task missing 'acceptance'" 2 "$?"
if grep -q "acceptance" "$WORK/validate-bad.err"; then
  ok "schema error names the missing property"
else
  fail "schema error names the missing property" "$(head -c 200 "$WORK/validate-bad.err")"
fi

# ------------------------------------------------------------------- check 2
FAKE_ENGINE_MODE=ok "$AGENT_JOB" run --engine claude --project beacon --task-file "$TASK_OK" \
  >"$WORK/run-t1.json" 2>"$WORK/run-t1.err"
expect_exit "agent-job run exits 0 with the fake engine" 0 "$?"
if [ -d "$WT_T1" ]; then ok "worktree created at \$RUNNER_ROOT/worktrees/t_001"; else fail "worktree created at \$RUNNER_ROOT/worktrees/t_001" "$(cat "$WORK/run-t1.err")"; fi
branch="$(git -C "$WT_T1" rev-parse --abbrev-ref HEAD 2>/dev/null)"
case "$branch" in
  agent/beacon/t_001-*) ok "worktree is on branch $branch" ;;
  *) fail "worktree branch matches agent/beacon/t_001-*" "got '$branch'" ;;
esac
RESULT_T1="$RUN_T1/result.json"
"$PYTHON" "$POLICY_PY" validate-result "$RESULT_T1" >/dev/null 2>&1
expect_exit "result.json validates against the result schema" 0 "$?"
expect_eq "result.json reports success" "success" "$(pj "$RESULT_T1" "d['status']")"
expect_eq "state.json is done" "done" "$(pj "$RUN_T1/state.json" "d['state']")"
if pj "$RESULT_T1" "'claude-output-t_001.txt' in d['files_changed']" | grep -q True; then
  ok "files_changed lists the file the engine wrote"
else
  fail "files_changed lists the file the engine wrote" "$(pj "$RESULT_T1" "d['files_changed']")"
fi
expect_eq "engine test results are mapped into result.json" "[{'command': 'true', 'exit_code': 0}]" "$(pj "$RESULT_T1" "d['tests']")"
commit_msg="$(git -C "$WT_T1" log -1 --pretty=%s 2>/dev/null)"
case "$commit_msg" in
  "agent(beacon): t_001 "*) ok "engine changes were committed: '$commit_msg'" ;;
  *) fail "engine changes were committed on the agent branch" "last commit: '$commit_msg'" ;;
esac
if [ -f "$RUN_T1/postcheck.json" ] && [ -s "$RUN_T1/postcheck.json" ]; then
  ok "post-check evidence (porcelain/HEAD/diffstat) recorded"
else
  fail "post-check evidence (porcelain/HEAD/diffstat) recorded"
fi

# ------------------------------------------------------------------- check 3
"$AGENT_JOB" run --engine claude --project beacon --task-file "$TASK_OK" \
  >"$WORK/run-t1b.json" 2>"$WORK/run-t1b.err"
expect_exit "second run of the same task is refused (worktree exists)" 2 "$?"
if grep -q "already exists" "$WORK/run-t1b.err"; then
  ok "refusal reason mentions the existing worktree"
else
  fail "refusal reason mentions the existing worktree" "$(head -c 200 "$WORK/run-t1b.err")"
fi

# ------------------------------------------------------------------- check 4
FAKE_ENGINE_MODE=ok "$AGENT_JOB" run --engine claude --project beacon --task-file "$TASK_PROD" \
  >"$WORK/run-t5.json" 2>"$WORK/run-t5.err"
expect_exit "production_access: true is refused" 2 "$?"
if grep -q "production_access" "$WORK/run-t5.err"; then
  ok "refusal names production_access"
else
  fail "refusal names production_access" "$(head -c 200 "$WORK/run-t5.err")"
fi

# ------------------------------------------------------------------- check 5
FAKE_ENGINE_MODE=ok "$AGENT_JOB" run --engine claude --project beacon --task-file "$TASK_DRY" --dry-run \
  >"$WORK/run-dry.json" 2>"$WORK/run-dry.err"
expect_exit "--dry-run exits 0" 0 "$?"
expect_eq "--dry-run reports dry_run=true" "True" "$(pj "$WORK/run-dry.json" "d['dry_run']")"
if [ ! -e "$WORK/runner/worktrees/t_004" ]; then
  ok "--dry-run created no worktree"
else
  fail "--dry-run created no worktree"
fi
if [ ! -e "$WORK/runner/runs/t_004" ]; then
  ok "--dry-run wrote no run directory"
else
  fail "--dry-run wrote no run directory"
fi
if grep -q "t_004" "$FAKE_ENGINE_LOG" 2>/dev/null; then
  fail "--dry-run invoked no engine" "$(grep t_004 "$FAKE_ENGINE_LOG" | head -1)"
else
  ok "--dry-run invoked no engine"
fi

# ------------------------------------------------------------------- check 6
start_ts="$(date +%s)"
FAKE_ENGINE_MODE=hang AGENT_TIMEOUT_SECONDS=3 "$AGENT_JOB" run --engine codex --project beacon \
  --task-file "$TASK_TIMEOUT" >"$WORK/run-t2.json" 2>"$WORK/run-t2.err"
rc_timeout=$?
elapsed=$(( $(date +%s) - start_ts ))
expect_exit "hung engine is killed by the timeout path" 124 "$rc_timeout"
expect_eq "timed-out run records state=timeout" "timeout" "$(pj "$WORK/runner/runs/t_002/state.json" "d['state']")"
if [ "$elapsed" -lt 30 ]; then
  ok "timeout fired on schedule (${elapsed}s, engine asked for 600s)"
else
  fail "timeout fired on schedule" "elapsed ${elapsed}s"
fi

# ------------------------------------------------------------------- check 7
FAKE_ENGINE_MODE=leak "$AGENT_JOB" run --engine claude --project beacon --task-file "$TASK_LEAK" \
  >"$WORK/run-t3.json" 2>"$WORK/run-t3.err"
expect_exit "run with a leaking engine still completes" 0 "$?"
if grep -rq "sk-abc123" "$WORK/runner/runs/t_003" 2>/dev/null || grep -rq "sk-def456" "$WORK/runner/runs/t_003" 2>/dev/null; then
  fail "engine-echoed secrets never reach *.log" "$(grep -rh 'sk-' "$WORK/runner/runs/t_003" | head -2)"
else
  ok "engine-echoed secrets never reach *.log"
fi
if grep -q 'API_KEY=\*\*\*' "$WORK/runner/runs/t_003/stdout.log" 2>/dev/null; then
  ok "redaction is visible in the captured stdout"
else
  fail "redaction is visible in the captured stdout" "$(head -c 200 "$WORK/runner/runs/t_003/stdout.log")"
fi

# ------------------------------------------------------------------- check 8
"$AGENT_JOB" list --project beacon --json >"$WORK/list.json" 2>"$WORK/list.err"
expect_exit "agent-job list --json exits 0" 0 "$?"
if "$PYTHON" - "$WORK/list.json" <<'PY'
import json, sys
rows = json.load(open(sys.argv[1]))
ids = sorted(r["task_id"] for r in rows)
assert isinstance(rows, list), rows
assert ids == ["t_001", "t_002", "t_003"], ids
for row in rows:
    assert row.get("project") == "beacon" and row.get("state") and row.get("branch"), row
assert all(r["task_id"] != "t_004" for r in rows), "dry-run must not be indexed"
PY
then
  ok "list --json emits one valid entry per run (dry-run excluded)"
else
  fail "list --json emits one valid entry per run (dry-run excluded)" "$(head -c 300 "$WORK/list.json")"
fi
state_json="$("$AGENT_JOB" status --project beacon --task t_002 --json)"
if [ "$(printf '%s' "$state_json" | "$PYTHON" -c 'import json,sys;print(json.load(sys.stdin)["state"])')" = "timeout" ]; then
  ok "status --json prints the stored state"
else
  fail "status --json prints the stored state" "$state_json"
fi

# ------------------------------------------------------------------- check 9
cat >"$WORK/policies/strict.yaml" <<'YAML'
routing:
  allowed_workers: [claude]
concurrency:
  max_concurrent_jobs_per_project: 1
YAML
AGENT_POLICY_FILE="$WORK/policies/strict.yaml" "$AGENT_JOB" run --dry-run --engine codex --project beacon \
  --task-file "$TASK_TIMEOUT" >"$WORK/validate-strict-bad.json" 2>"$WORK/validate-strict-bad.err"
expect_exit "policy.yaml allowed_workers is enforced (codex refused)" 2 "$?"
AGENT_POLICY_FILE="$WORK/policies/strict.yaml" "$AGENT_JOB" run --dry-run --engine claude --project beacon \
  --task-file "$TASK_OK" >"$WORK/validate-strict-ok.json" 2>"$WORK/validate-strict-ok.err"
expect_exit "same policy allows the allowed worker" 0 "$?"
if grep -q "allowed_workers" "$WORK/validate-strict-bad.err" || grep -q "not allowed by policy" "$WORK/validate-strict-bad.err"; then
  ok "policy refusal explains the routing rule"
else
  fail "policy refusal explains the routing rule" "$(head -c 300 "$WORK/validate-strict-bad.err")"
fi

# ------------------------------------------------------------------- check 10
FAKE_ENGINE_MODE=ok "$AGENT_JOB" run --engine claude --project beacon --task-file "$TASK_OVERLAP" \
  >"$WORK/run-t7.json" 2>"$WORK/run-t7.err"
expect_exit "allowed_paths overlapping forbidden_paths is refused" 2 "$?"
if grep -q "overlaps forbidden" "$WORK/run-t7.err"; then
  ok "refusal names the overlapping paths"
else
  fail "refusal names the overlapping paths" "$(head -c 300 "$WORK/run-t7.err")"
fi

# ------------------------------------------------------------------- check 11
cat >"$WORK/policies/dangerous.yaml" <<'YAML'
routing:
  allowed_workers: [claude, codex]
dangerous_paths:
  - auth
  - migrations
YAML
AGENT_POLICY_FILE="$WORK/policies/dangerous.yaml" "$AGENT_JOB" run --dry-run --engine claude \
  --project beacon --task-file "$TASK_DANGER" >"$WORK/run-t8.json" 2>"$WORK/run-t8.err"
expect_exit "policy dangerous_paths is enforced for allowed_paths" 2 "$?"
if grep -q "dangerous_paths" "$WORK/run-t8.err"; then
  ok "refusal names the dangerous path"
else
  fail "refusal names the dangerous path" "$(head -c 300 "$WORK/run-t8.err")"
fi

# ------------------------------------------------------------------- check 12
if [ -f "$REPO_ROOT/schemas/task.schema.json" ]; then
  "$PYTHON" "$POLICY_PY" validate-task "$TASK_OK" --project beacon --schema-dir "$REPO_ROOT/schemas" \
    >/dev/null 2>"$WORK/repo-task-schema.err"
  expect_exit "reference task validates against the repo schemas/task.schema.json" 0 "$?"
  "$PYTHON" "$POLICY_PY" validate-result "$RESULT_T1" --schema-dir "$REPO_ROOT/schemas" \
    >/dev/null 2>"$WORK/repo-result-schema.err"
  expect_exit "produced result.json validates against the repo schemas/result.schema.json" 0 "$?"
  "$PYTHON" "$POLICY_PY" policy-check "$TASK_OK" --policy "$REPO_ROOT/policies/policy.yaml" \
    >/dev/null 2>"$WORK/repo-policy.err"
  expect_exit "reference task passes policies/policy.yaml (repo policy)" 0 "$?"
else
  printf 'info: repo schemas/ not present yet — skipping the cross-lane schema integration checks\n'
fi

# ------------------------------------------------------------------- check 13
TASK_FAIL="$WORK/task-t_010.json"
make_task "$TASK_FAIL" t_010 claude '{}'
FAKE_ENGINE_MODE=fail "$AGENT_JOB" run --engine claude --project beacon --task-file "$TASK_FAIL" \
  >"$WORK/run-t10.json" 2>"$WORK/run-t10.err"
expect_exit "failing engine yields exit 1" 1 "$?"
expect_eq "failing engine records state=failed" "failed" "$(pj "$WORK/runner/runs/t_010/state.json" "d['state']")"
expect_eq "failing engine records result status=failed" "failed" "$(pj "$WORK/runner/runs/t_010/result.json" "d['status']")"
expect_eq "failing engine asks for a human" "True" "$(pj "$WORK/runner/runs/t_010/result.json" "d['needs_human']")"

# ------------------------------------------------------------------- check 14
git init -q --bare "$WORK/origin.git"
git -C "$WORK/repo" remote add origin "$WORK/origin.git"
git -C "$WORK/repo" push -q origin main
git -C "$WORK/repo" remote set-head origin -a >/dev/null 2>&1
main_sha_before="$(git -C "$WORK/origin.git" rev-parse main)"
TASK_PUSH="$WORK/task-t_009.json"
make_task "$TASK_PUSH" t_009 claude '{}'
FAKE_ENGINE_MODE=ok "$AGENT_JOB" run --engine claude --project beacon --task-file "$TASK_PUSH" --push \
  >"$WORK/run-t9.json" 2>"$WORK/run-t9.err"
expect_exit "run --push exits 0 against a local origin" 0 "$?"
if git -C "$WORK/origin.git" show-ref --verify --quiet "refs/heads/agent/beacon/t_009-build-the-thing"; then
  ok "agent branch was pushed to origin"
else
  fail "agent branch was pushed to origin" "$(tail -3 "$WORK/run-t9.err")"
fi
expect_eq "push never moves origin/main" "$main_sha_before" "$(git -C "$WORK/origin.git" rev-parse main)"

# -------------------------------------------------------------------- summary
printf '\n%s\n' "------------------------------ runner toolchain tests ------------------------------"
printf 'checks: %d   passed: %d   failed: %d\n' "$CHECK_NO" "$PASS" "$FAIL"
if [ "$FAIL" -eq 0 ]; then
  printf 'result: PASS — runner toolchain acceptance gate is green\n'
  exit 0
fi
printf 'result: FAIL — see the lines above\n'
printf 'temp dir kept for debugging: %s\n' "$WORK"
KEEP_TMP=1
exit 1
