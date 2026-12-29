#!/usr/bin/env python3
"""Offline tests for runner-queue visibility (Ralph loop 09, read-only half).

Run: python3 surface/api/tests/test_queue_visibility.py

No write path exists here: these tests prove the collector reads queue directories,
caps the item list, fails soft, and names the concurrency limit from policy.yaml.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collectors  # noqa: E402
import team_api  # noqa: E402
from collectors import Config, Env  # noqa: E402
from team_api import App  # noqa: E402


POLICY_YAML = """version: 1
risk_classes:
  low:
    concurrency_limit: 2
  medium:
    concurrency_limit: 2
  high:
    concurrency_limit: 1
concurrency:
  max_concurrent_jobs_per_project: 2
"""


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class RunnerEnv:
    def __init__(self, service_state: str = "active", service_rc: int = 0,
                 systemctl_available: bool = True):
        self.service_state = service_state
        self.service_rc = service_rc
        self.systemctl_available = systemctl_available
        self.calls: list = []

    def cmd(self, argv, timeout=collectors.DOCKER_TIMEOUT, cwd=None):
        argv = list(argv)
        self.calls.append(argv)
        if argv[:2] == ["systemctl", "is-active"]:
            if not self.systemctl_available:
                raise RuntimeError("systemctl: command not found")
            return self.service_rc, self.service_state, ""
        if argv[:2] == ["docker", "exec"] and "gateway" in argv:
            return 0, "[]", ""
        if argv[0] in ("claude", "codex"):
            return 0, f"{argv[0]} 1.2.3\n", ""
        return 1, "", f"unexpected command: {argv}"

    def env(self) -> Env:
        return Env(cmd=self.cmd)


class QueueFixture:
    def __init__(self, service_state: str = "active", service_rc: int = 0,
                 systemctl_available: bool = True):
        self.tmp = tempfile.TemporaryDirectory(prefix="queue-visibility-")
        self.root = Path(self.tmp.name)
        self.runner_root = self.root / "ai-runners"
        write(self.root / "policies" / "policy.yaml", POLICY_YAML)
        write(self.root / "projects.yaml", "version: 1\nprojects: []\n")
        write(self.root / "GATES.md", "# gates\n")
        self.env_obj = RunnerEnv(service_state, service_rc, systemctl_available)

    def home(self, project: str = "fake") -> Path:
        return self.runner_root / project

    def queue_dir(self, project: str = "fake") -> Path:
        return self.home(project) / "queue"

    def add_queue_item(self, project: str, state: str, name: str,
                       payload: dict | None = None, mtime: float | None = None) -> Path:
        path = write(self.queue_dir(project) / state / name,
                     json.dumps(payload if payload is not None else {"task_id": name[:-5]}))
        if mtime is not None:
            os.utime(str(path), (mtime, mtime))
        return path

    def config(self, **overrides) -> Config:
        root = str(self.root)
        values = {
            "root": root, "runner_root": str(self.runner_root),
            "kanban_dir": str(self.root / "kanban"), "gates_path": str(self.root / "GATES.md"),
            "projects_path": str(self.root / "projects.yaml"),
            "profiles_dir": str(self.root / "profiles"),
            "events_path": str(self.root / "events.jsonl"),
            "hermes_data": str(self.root / "hermes" / "data"),
            "policy_path": str(self.root / "policies" / "policy.yaml"),
        }
        values.update(overrides)
        return Config(**values)

    def app(self) -> App:
        return App(self.config(), self.env_obj.env())

    def close(self) -> None:
        self.tmp.cleanup()


class QueueVisibilityTest(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = QueueFixture()
        self.addCleanup(self.fx.close)

    def runners(self):
        return collectors.runners(self.fx.config(), self.fx.env_obj.env())

    # 1 — counts exact and items newest first
    def test_queue_counts_and_newest_first(self):
        base = 1_700_000_000.0
        self.fx.add_queue_item("fake", "pending", "t_001.json", {"task_id": "t_001", "engine": "codex"}, base)
        self.fx.add_queue_item("fake", "pending", "t_002.json", {"task_id": "t_002", "worker": "claude"}, base + 10)
        self.fx.add_queue_item("fake", "running", "t_003.json", {"task_id": "t_003"}, base + 20)
        for i in range(3):
            self.fx.add_queue_item("fake", "failed", f"t_f{i}.json", {"task_id": f"t_f{i}"}, base + 30 + i)
        rows = self.runners()["runners"]
        queue = rows[0]["queue"]
        self.assertEqual(queue["pending"], 2)
        self.assertEqual(queue["running"], 1)
        self.assertEqual(queue["failed"], 3)
        pending = [i for i in queue["items"] if i["state"] == "pending"]
        self.assertEqual([i["task_id"] for i in pending], ["t_002", "t_001"])
        self.assertEqual(pending[0]["engine"], "claude")

    # 2 — 40 pending capped at 25 items with the total beside it
    def test_pending_items_capped(self):
        for i in range(40):
            self.fx.add_queue_item("fake", "pending", f"t_{i:03d}.json")
        queue = self.runners()["runners"][0]["queue"]
        self.assertEqual(queue["pending"], 40)
        self.assertEqual(len([i for i in queue["items"] if i["state"] == "pending"]), 25)

    # 3 — empty queue dirs are all zeros
    def test_empty_queue_dirs_all_zero(self):
        for state in collectors.QUEUE_STATES:
            self.fx.queue_dir("fake").joinpath(state).mkdir(parents=True, exist_ok=True)
        queue = self.runners()["runners"][0]["queue"]
        for state in collectors.QUEUE_STATES:
            self.assertEqual(queue[state], 0)
        self.assertEqual(queue["items"], [])
        self.assertIsNone(queue["oldest_pending_age_s"])

    # 4 — missing queue dir degrades queue, runner row intact
    def test_missing_queue_degrades(self):
        self.fx.home("fake").mkdir(parents=True, exist_ok=True)
        row = self.runners()["runners"][0]
        self.assertIsNone(row["queue"])
        self.assertEqual(row["project"], "fake")
        self.assertEqual(row["service"], "the-team-runner-fake")

    # 5 — unreadable queue item is counted, listed with task_id null + reason
    def test_unreadable_queue_item(self):
        item = self.fx.add_queue_item("fake", "pending", "t_001.json", {"task_id": "t_001"})
        item.chmod(0o000)
        try:
            queue = self.runners()["runners"][0]["queue"]
        finally:
            item.chmod(0o600)
        self.assertEqual(queue["pending"], 1)
        listed = [i for i in queue["items"] if i["state"] == "pending"][0]
        self.assertIsNone(listed["task_id"])
        self.assertIn("unreadable", listed["reason"])

    # 6 — non-JSON item is counted, not parsed, does not abort
    def test_non_json_queue_item(self):
        write(self.fx.queue_dir("fake") / "pending" / "t_bad.json", "not json")
        queue = self.runners()["runners"][0]["queue"]
        self.assertEqual(queue["pending"], 1)
        listed = [i for i in queue["items"] if i["state"] == "pending"][0]
        self.assertEqual(listed["task_id"], "t_bad")
        self.assertIsNone(listed["engine"])
        self.assertEqual(listed["reason"], "not JSON")

    # 7 — oldest_pending_age_s from mtime, threshold matches healthcheck.sh
    def test_oldest_pending_age_and_threshold(self):
        now = time.time()
        self.fx.add_queue_item("fake", "pending", "t_001.json", {}, now - 940)
        self.fx.add_queue_item("fake", "pending", "t_002.json", {}, now - 10)
        queue = self.runners()["runners"][0]["queue"]
        self.assertGreaterEqual(queue["oldest_pending_age_s"], 940)
        self.assertLess(queue["oldest_pending_age_s"], 941)
        self.assertEqual(collectors.QUEUE_STALE_S, 600)

    # 8 — inactive worker with pending items raises the alert flag
    def test_inactive_worker_with_pending_alerts(self):
        self.fx.env_obj.service_state = "inactive"
        self.fx.env_obj.service_rc = 3
        self.fx.add_queue_item("fake", "pending", "t_001.json")
        row = self.runners()["runners"][0]
        self.assertEqual(row["service_state"], "inactive")
        self.assertTrue(row["queue_alert"])

    # 9 — unavailable systemctl is "unknown", never "active"
    def test_systemctl_unavailable_is_unknown(self):
        self.fx.env_obj.systemctl_available = False
        self.fx.home("fake").mkdir(parents=True, exist_ok=True)
        row = self.runners()["runners"][0]
        self.assertEqual(row["service_state"], "unknown")

    # 10 — concurrency from policy.yaml names its source
    def test_concurrency_from_policy(self):
        self.fx.home("fake").mkdir(parents=True, exist_ok=True)
        row = self.runners()["runners"][0]
        self.assertEqual(row["concurrency"]["limit"], 2)
        self.assertIn("risk_classes.medium", row["concurrency"]["source"])

    # 11 — unreadable policy degrades concurrency, rest intact
    def test_unreadable_policy_degrades_concurrency(self):
        self.fx.home("fake").mkdir(parents=True, exist_ok=True)
        for state in collectors.QUEUE_STATES:
            self.fx.queue_dir("fake").joinpath(state).mkdir(parents=True, exist_ok=True)
        self.fx.root.joinpath("policies").joinpath("policy.yaml").unlink()
        row = self.runners()["runners"][0]
        self.assertIsNone(row["concurrency"])
        self.assertIsNotNone(row["queue"])
        self.assertEqual(row["project"], "fake")

    # 12 — a hostile filename is refused, never read
    def test_hostile_queue_filename_refused(self):
        self.assertIsNone(collectors._queue_task_id("../../etc/passwd.json"))
        item = collectors._queue_item(Path("/etc/passwd"), "pending")
        self.assertIsNone(item["task_id"])
        self.assertIn("refused", item["reason"])

    # 13 — /team roster carries queue without a second request
    def test_team_roster_carries_queue(self):
        self.fx.add_queue_item("fake", "pending", "t_001.json")
        status, payload = self.fx.app().dispatch("GET", "/team", {}, None)
        self.assertEqual(status, 200)
        self.assertIn("queue", payload["runners"][0])
        self.assertEqual(payload["runners"][0]["queue"]["pending"], 1)

    # 14 — 9 projects x 25 items stays under the byte budget
    def test_nine_projects_under_byte_budget(self):
        for p in range(9):
            for i in range(25):
                self.fx.add_queue_item(f"proj{p}", "pending", f"t_{p}_{i}.json",
                                       {"task_id": f"t_{p}_{i}", "engine": "codex"})
        status, payload = self.fx.app().dispatch("GET", "/team", {}, None)
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["runners"]), 9)
        size = len(json.dumps(payload).encode("utf-8"))
        self.assertLess(size, 128 * 1024)


if __name__ == "__main__":
    unittest.main(verbosity=2)
