"""Offline calendar, durable queue and direct-run admission checks. No paid calls."""
import datetime as dt
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runners/lib"))
import policy
import scheduling as scheduler

MODEL = "deepseek-v4-flash"


def moment(value):
    return scheduler.timestamp(value)


def task(task_id="t_001", **changes):
    return {"task_id": task_id, "project": "beacon", "title": "Check recorded work",
            "objective": "Prepare a sourced report", "acceptance": ["Report is sourced"],
            "test_commands": [], "risk": "low", "worker": "codex", "production_access": False, **changes}


def claim_process(root, calendar, output):
    output.put(str(scheduler.claim(root, "beacon", model=MODEL, pricing=calendar,
                                   now=moment("2026-10-15T12:00:00Z"))))


class CalendarTest(unittest.TestCase):
    def check(self, at, **changes):
        return scheduler.decide(task(schedule={"mode": "off_peak"}, **changes), model=MODEL,
                                pricing=ROOT / "policies/scheduling.json", now=moment(at))

    def test_exact_utc_boundaries_and_weekends(self):
        cases = [
            ("2026-10-15T01:00:00Z", "deferred", "2026-10-15T04:00:00Z"),
            ("2026-10-15T03:59:59Z", "deferred", "2026-10-15T04:00:00Z"),
            ("2026-10-15T04:00:00Z", "ready", None),
            ("2026-10-15T06:00:00Z", "deferred", "2026-10-15T10:00:00Z"),
            ("2026-10-15T10:00:00Z", "ready", None),
            ("2026-10-17T02:00:00Z", "ready", None),
            ("2026-10-18T08:00:00Z", "ready", None),
        ]
        for at, state, eligible in cases:
            with self.subTest(at=at):
                result = self.check(at)
                self.assertEqual((result["state"], result["next_eligible_at"]), (state, eligible))

    def test_whole_runtime_and_startup_buffer_must_fit(self):
        result = self.check("2026-10-15T05:30:00Z")
        self.assertEqual(result["next_eligible_at"], "2026-10-15T10:00:00Z")
        # A four-hour task cannot fit into the two-hour gap at 04:00.
        result = self.check("2026-10-15T02:00:00Z", max_runtime_minutes=240)
        self.assertEqual(result["next_eligible_at"], "2026-10-15T10:00:00Z")

    def test_midnight_crossing_into_monday(self):
        result = self.check("2026-10-18T23:30:00Z", max_runtime_minutes=120)
        self.assertEqual(result["next_eligible_at"], "2026-10-19T10:00:00Z")

    def test_local_dst_does_not_change_provider_windows(self):
        # Both are 02:00 UTC, despite the local offset changing in October.
        for at in ("2026-10-15T04:00:00+02:00", "2026-10-26T03:00:00+01:00"):
            self.assertEqual(self.check(at)["state"], "deferred")

    def test_legacy_and_explicit_anytime_ignore_price_calendar(self):
        for contract in (task(), task(schedule={"mode": "anytime"})):
            result = scheduler.decide(contract, now=moment("2030-01-01T02:00:00Z"), pricing="/missing")
            self.assertEqual(result["state"], "ready")

    def test_wrong_model_engine_or_stale_calendar_holds_paid_work(self):
        for model, engine, now in (("claude-sonnet", "codex", "2026-10-15T12:00:00Z"),
                                  (MODEL, "claude", "2026-10-15T12:00:00Z"),
                                  (None, "codex", "2026-10-15T12:00:00Z"),
                                  (MODEL, "codex", "2026-11-15T12:00:00Z")):
            result = scheduler.decide(task(schedule={"mode": "off_peak"}), model=model, engine=engine,
                                      pricing=ROOT / "policies/scheduling.json", now=moment(now))
            self.assertEqual(result["state"], "blocked")

    def test_not_before_respects_timezone_and_expiry(self):
        contract = task(schedule={"mode": "off_peak", "not_before": "2026-10-16T03:30:00+02:00"})
        result = scheduler.decide(contract, model=MODEL, now=moment("2026-10-15T12:00:00Z"))
        self.assertEqual(result["next_eligible_at"], "2026-10-16T04:00:00Z")
        contract["schedule"]["not_before"] = "2027-01-01T12:00:00Z"
        self.assertEqual(scheduler.decide(contract, model=MODEL, now=moment("2026-10-15T12:00:00Z"))["state"], "blocked")

    def test_bad_schedules_rejected_before_storage(self):
        for schedule in ({"mode": "whenever"}, {"mode": "anytime", "not_before": "2026-10-15T12:00:00"},
                         {"mode": "anytime", "depends_on": ["../../secret"]},
                         {"mode": "anytime", "depends_on": ["t_001"]},
                         {"mode": "anytime", "depends_on": ["t_002", "t_002"]},
                         {"mode": "anytime", "override_budget": True}):
            with self.subTest(schedule=schedule), self.assertRaises(ValueError):
                scheduler.validate_schedule(schedule, "t_001")

    def test_embedded_and_repo_schema_accept_schedule(self):
        contract = task(schedule={"mode": "off_peak", "priority": "low", "depends_on": ["t_002"]})
        for schema in (policy.TASK_SCHEMA, json.loads((ROOT / "schemas/task.schema.json").read_text())):
            self.assertEqual(policy.validate(contract, schema), [])


class QueueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.calendar = ROOT / "policies/scheduling.json"

    def save(self, contract, state="pending"):
        path = self.root / "queue" / state / f"{contract['task_id']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(contract))
        return path

    def claim(self, at="2026-10-15T12:00:00Z", **kwargs):
        return scheduler.claim(self.root, "beacon", model=MODEL, pricing=self.calendar, now=moment(at), **kwargs)

    def test_deferred_task_survives_restart_then_runs_when_cheap(self):
        self.save(task(schedule={"mode": "off_peak"}))
        self.assertIsNone(self.claim("2026-10-15T02:00:00Z"))
        path = self.root / "queue/deferred/t_001.json"
        self.assertTrue(path.exists())
        # Exercise a fresh process, not an in-memory scheduler state.
        code = "import sys;sys.path.insert(0,sys.argv[1]);import scheduling;print(scheduling.claim(sys.argv[2],'beacon',model=sys.argv[3],pricing=sys.argv[4],now=scheduling.timestamp('2026-10-15T12:00:00Z')))"
        result = subprocess.run([sys.executable, "-c", code, str(ROOT / "runners/lib"), str(self.root), MODEL, str(self.calendar)], capture_output=True, text=True, check=True)
        self.assertEqual(Path(result.stdout.strip()).parent.name, "running")
        self.assertFalse(path.exists())

    def test_deferred_task_does_not_starve_immediate_work(self):
        self.save(task(schedule={"mode": "off_peak", "priority": "high"}))
        self.save(task("t_002", schedule={"mode": "anytime", "priority": "low"}))
        self.assertEqual(self.claim("2026-10-15T02:00:00Z").name, "t_002.json")

    def test_priority_then_fifo(self):
        low = self.save(task("t_001", schedule={"mode": "anytime", "priority": "low"}))
        high = self.save(task("t_002", schedule={"mode": "anytime", "priority": "high"}))
        os.utime(low, (1, 1))
        os.utime(high, (2, 2))
        self.assertEqual(self.claim().name, high.name)
        self.assertEqual(self.claim().name, low.name)

    def test_dependency_requires_successful_result_for_same_project(self):
        self.save(task(schedule={"mode": "anytime", "depends_on": ["t_002"]}))
        self.assertIsNone(self.claim())
        result = self.root / "runs/t_002/result.json"
        result.parent.mkdir(parents=True)
        for receipt in ({"task_id": "t_002", "project": "beacon", "status": "failed"},
                        {"task_id": "t_002", "project": "other", "status": "success"}):
            result.write_text(json.dumps(receipt))
            self.assertIsNone(self.claim())
        result.write_text(json.dumps({"task_id": "t_002", "project": "beacon", "status": "success"}))
        self.assertIsNotNone(self.claim())

    def test_completed_and_interrupted_work_is_not_replayed(self):
        self.save(task())
        result = self.root / "runs/t_001/result.json"
        result.parent.mkdir(parents=True)
        result.write_text('{"status":"failed"}')
        self.assertIsNone(self.claim())
        self.save(task("t_002"), "running")
        self.assertIsNone(self.claim())

    def test_bad_task_does_not_hide_good_task(self):
        self.save(task("t_001", project="wrong"))
        self.save(task("t_002"))
        self.assertEqual(self.claim().name, "t_002.json")
        self.assertTrue((self.root / "queue/failed/t_001.json").exists())

    def test_budget_blocked_retries_only_when_requested(self):
        self.save(task(), "blocked")
        self.assertIsNone(self.claim())
        self.assertIsNotNone(self.claim(retry_blocked=True))

    def test_enqueue_default_is_durable_and_idempotent(self):
        source = self.root / "source.json"
        source.write_text(json.dumps(task()))
        receipt = scheduler.enqueue(source, self.root, "beacon", model=MODEL, pricing=self.calendar, now=moment("2026-10-15T02:00:00Z"))
        self.assertTrue(receipt["stored"])
        self.assertEqual(receipt["decision"]["next_eligible_at"], "2026-10-15T04:00:00Z")
        self.assertEqual(json.loads((self.root / "queue/pending/t_001.json").read_text())["schedule"]["mode"], "off_peak")
        again = scheduler.enqueue(source, self.root, "beacon", model=MODEL)
        self.assertTrue(again["duplicate"])
        source.write_text(json.dumps(task(objective="Changed work")))
        with self.assertRaisesRegex(ValueError, "different contract"):
            scheduler.enqueue(source, self.root, "beacon", model=MODEL)

    def test_two_processes_cannot_claim_same_task(self):
        self.save(task())
        ctx = multiprocessing.get_context("spawn")
        output = ctx.Queue()
        workers = [ctx.Process(target=claim_process, args=(str(self.root), str(self.calendar), output)) for _ in range(2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(10)
            self.assertEqual(worker.exitcode, 0)
        results = [output.get(timeout=2) for _ in workers]
        self.assertEqual(results.count("None"), 1)

    def test_unchanged_wait_does_not_rewrite_decision(self):
        self.save(task(schedule={"mode": "off_peak"}))
        self.claim("2026-10-15T02:00:00Z")
        receipt = self.root / "queue/decisions/t_001.json"
        modified = receipt.stat().st_mtime_ns
        self.claim("2026-10-15T02:01:00Z")
        self.assertEqual(receipt.stat().st_mtime_ns, modified)

    def test_direct_agent_job_waits_before_budget_or_checkout(self):
        source = self.root / "source.json"
        source.write_text(json.dumps(task(schedule={"mode": "anytime", "not_before": "2099-01-01T00:00:00Z"})))
        env = {**os.environ, "RUNNER_ROOT": str(self.root), "AGENT_SCHEMA_DIR": str(ROOT / "schemas"),
               "AGENT_POLICY_FILE": str(ROOT / "policies/policy.yaml"), "AGENT_ENV_FILE": str(self.root / "no-env")}
        result = subprocess.run(["bash", str(ROOT / "runners/agent-job"), "run", "--project", "beacon", "--engine", "codex", "--task-file", str(source)], env=env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 4, result.stderr)
        self.assertEqual(json.loads(result.stdout)["state"], "deferred")
        self.assertFalse((self.root / "state/budget-ledger.json").exists())
        self.assertFalse((self.root / "worktrees").exists())

    def test_agent_job_enqueue_and_status_reply_without_a_model(self):
        source = self.root / "source.json"
        source.write_text(json.dumps(task(schedule={"mode": "anytime", "not_before": "2099-01-01T00:00:00Z"})))
        env = {**os.environ, "RUNNER_ROOT": str(self.root), "AGENT_ENV_FILE": str(self.root / "no-env")}
        command = ["bash", str(ROOT / "runners/agent-job")]
        enqueue = subprocess.run([*command, "enqueue", "--project", "beacon", "--task-file", str(source)], env=env, text=True, capture_output=True, check=True)
        receipt = json.loads(enqueue.stdout)
        self.assertTrue(receipt["stored"])
        status = subprocess.run([*command, "status", "--project", "beacon", "--task", "t_001"], env=env, text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(status.stdout)["next_eligible_at"], "2099-01-01T00:00:00Z")
        self.assertFalse((self.root / "worktrees").exists())
        self.assertFalse((self.root / "runs").exists())


if __name__ == "__main__":
    unittest.main()
