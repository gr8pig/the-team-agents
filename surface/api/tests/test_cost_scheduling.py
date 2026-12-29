"""Task persistence and schedule visibility with deterministic, offline replies."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collectors
from test_brief_contract import BriefFixture, contract_body
import test_office_ideas as ideas_tests


class CostSchedulingTest(unittest.TestCase):
    def setUp(self):
        self.fx = BriefFixture()
        self.addCleanup(self.fx.close)
        self.app = self.fx.app()

    def test_schedule_is_preserved_in_durable_brief_and_dispatch_contract(self):
        schedule = {"mode": "off_peak", "priority": "low", "not_before": "2026-10-16T00:00:00Z", "depends_on": ["t_002"]}
        body = contract_body(schedule=schedule)
        status, response = self.app.create_task(body)
        self.assertEqual(status, 200, response)
        argv = self.fx.kanban.calls[-1]["argv"]
        _, brief = collectors.brief_from_body(argv[argv.index("--body") + 1])
        self.assertEqual(brief["schedule"], schedule)
        self.assertEqual(collectors.compose_task_contract(brief, "t_001")["schedule"], schedule)
        self.assertTrue(response["is_draft"])
        self.assertIn("approval and runner dispatch", response["acknowledgement"])
        self.assertEqual(response["schedule"], schedule)

    def test_invalid_or_unsupported_schedule_never_creates_a_card(self):
        for changes in ({"schedule": {"mode": "cheap-ish"}},
                        {"schedule": {"mode": "anytime", "not_before": "tomorrow"}},
                        {"schedule": {"mode": "off_peak"}, "worker": "claude"},
                        {"schedule": {"mode": "off_peak"}, "engine": "claude"},
                        {"schedule": None}):
            with self.subTest(changes=changes):
                self.assertEqual(self.app.create_task(contract_body(**changes))[0], 400)
        self.assertEqual(self.fx.kanban.calls, [])

    def test_unstructured_schedule_cannot_be_silently_dropped(self):
        self.assertEqual(self.app.create_task(contract_body(contract=False, schedule={"mode": "off_peak"}))[0], 400)

    def test_board_start_cannot_bypass_runner_scheduling_even_when_enabled(self):
        self.app.cfg.task_start_enabled = True
        body = collectors.embed_brief("", contract_body(schedule={"mode": "off_peak"}))
        detail = {"task": {"id": "t_001", "revision": 1, "controls_supported": True, "body": body}}
        with patch.object(self.app, "task_detail", return_value=(200, detail)):
            status, receipt = self.app.task_action("fake", "t_001", {"action": "start", "confirmed": True, "revision": 1})
        self.assertEqual(status, 409)
        self.assertIn("runner dispatch", receipt["error"])
        self.assertEqual(self.fx.kanban.calls, [])

    def test_deferred_queue_shows_reason_and_eligibility_without_stale_pending(self):
        queue = self.fx.root / "ai-runners/fake/queue"
        (queue / "deferred").mkdir(parents=True)
        (queue / "decisions").mkdir()
        name = "t_001.json"
        (queue / "deferred" / name).write_text(json.dumps({"task_id": "t_001", "worker": "codex", "schedule": {"mode": "off_peak"}}))
        (queue / "decisions" / name).write_text(json.dumps({"reason": "Waiting for an eligible execution window.", "next_eligible_at": "2026-10-15T10:00:00Z"}))
        snapshot = collectors._queue_snapshot(queue)
        self.assertEqual(snapshot["deferred"], 1)
        self.assertEqual(snapshot["pending"], 0)
        self.assertIsNone(snapshot["oldest_pending_age_s"])
        self.assertEqual(snapshot["items"][0]["next_eligible_at"], "2026-10-15T10:00:00Z")
        self.assertIn("Waiting", snapshot["items"][0]["reason"])

    def test_peer_review_timer_holds_before_claiming_or_calling_a_model(self):
        worker = ideas_tests.worker
        admission = worker.review_admission("deepseek-v4-flash", now=collectors.runner_scheduling.timestamp("2026-10-15T02:00:00Z"))
        self.assertEqual(admission["state"], "deferred")
        self.assertEqual(admission["next_eligible_at"], "2026-10-15T04:00:00Z")
        with patch.object(worker, "review_admission", return_value=admission), \
             patch.dict("os.environ", {"TEAM_IDEA_REVIEWS_ENABLED": "true"}), \
             patch.object(sys, "argv", ["office-idea-review", "--once", "--env-file", "/missing"]), \
             patch.object(worker, "run_review") as run, patch.object(worker, "IdeaStore") as store:
            worker.main()
        run.assert_not_called()
        store.assert_not_called()

    def test_budget_hold_never_uses_a_stale_ready_schedule_reason(self):
        root = self.fx.root / "ai-runners/fake"
        task = root / "queue/blocked/t_001.json"
        task.parent.mkdir(parents=True)
        task.write_text(json.dumps({"task_id": "t_001", "worker": "codex"}))
        decision = root / "queue/decisions/t_001.json"
        decision.parent.mkdir()
        decision.write_text(json.dumps({"reason": "Task is eligible for runner admission."}))
        budget = root / "runs/t_001/budget.json"
        budget.parent.mkdir(parents=True)
        budget.write_text(json.dumps({"reason": "daily or per-run budget exhausted"}))
        row = collectors._queue_snapshot(root / "queue")["items"][0]
        self.assertEqual(row["reason"], "daily or per-run budget exhausted")
        status = collectors.runner_scheduling.status(root, "fake", "t_001")
        self.assertEqual(status["reason"], row["reason"])


if __name__ == "__main__":
    unittest.main()
