#!/usr/bin/env python3
"""Offline, fixture-driven tests for the /work API (Ralph loop 04, DISJOINT branch).

Run: python3 surface/api/tests/test_work_api.py

The live join-key measurement (docs/surface/join-key-measurement.md) returned DISJOINT, so
/work ships two honest lists — the loop-03 run list and the per-run detail — with no kanban
join, no fuzzy matching, and a top-level ``join.status == "disjoint"`` note on both.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collectors  # noqa: E402
import team_api  # noqa: E402
from collectors import Config, Env  # noqa: E402
from team_api import App, JOIN_NOTE, WORK_LIMIT_MAX  # noqa: E402


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


PROJECTS_YAML = """version: 1
projects:
  - id: fake
    name: Fake Project
    status: active
    kind: product
    board: fake
    runner: run-fake
    roots: []
  - id: other
    name: Other Project
    status: active
    kind: product
    board: other
    runner: run-other
    roots: []
"""


def result(task_id: str, project: str, status: str, n_files: int = 1) -> dict:
    return {
        "task_id": task_id, "project": project, "engine": "codex", "status": status,
        "summary": "did the thing", "branch": f"agent/{project}/{task_id}",
        "commit": "abc1234", "files_changed": [f"src/{i}.py" for i in range(n_files)],
        "tests": [{"command": "make test", "exit_code": 0}], "warnings": [],
        "needs_human": False, "started_at": "2026-09-17T10:00:00Z",
        "finished_at": "2026-09-17T10:01:00Z", "duration_s": 1.0,
        "log_path": f"/runs/{task_id}/stdout.log", "worktree": f"/runs/{task_id}/worktree",
        "pr_url": None, "memory_retained": False,
    }


def state(task_id: str, project: str) -> dict:
    return {"task_id": task_id, "project": project, "state": "done", "engine": "codex",
            "exit_code": 0, "started_at": "2026-09-17T10:00:00Z",
            "finished_at": "2026-09-17T10:01:00Z"}


class WorkApiFixture:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="work-api-")
        self.root = Path(self.tmp.name)
        self.runner_root = self.root / "ai-runners"
        write(self.root / "projects.yaml", PROJECTS_YAML)
        write(self.root / "GATES.md", "# gates\n")

    def add_run(self, project: str, task_id: str, status: str = "success",
                full: bool = False, n_files: int = 1) -> Path:
        run = self.runner_root / project / "runs" / task_id
        write(run / "result.json", json.dumps(result(task_id, project, status, n_files)))
        write(run / "state.json", json.dumps(state(task_id, project)))
        if full:
            write(run / "task.json", json.dumps({
                "task_id": task_id, "project": project, "title": "Do the thing",
                "objective": "Build the widget", "acceptance": ["widget built"],
                "test_commands": ["make test"], "risk": "low", "worker": "codex",
            }))
            write(run / "postcheck.json", json.dumps(
                {"committed_by_agent_job": True, "base_sha": "abc1234", "head_sha": "abc1234"}))
            write(run / "review.json", json.dumps({
                "task_id": task_id, "reviewed_commit": "abc1234", "reviewer": "codex",
                "verdict": "approve", "findings": [], "summary": "good",
                "created_at": "2026-09-17T10:02:00Z",
            }))
        return run

    def config(self) -> Config:
        root = str(self.root)
        return Config(
            root=root, runner_root=str(self.runner_root),
            kanban_dir=str(self.root / "kanban"), gates_path=str(self.root / "GATES.md"),
            projects_path=str(self.root / "projects.yaml"),
            profiles_dir=str(self.root / "profiles"),
            events_path=str(self.root / "events.jsonl"),
            hermes_data=str(self.root / "hermes" / "data"),
        )

    def app(self) -> App:
        return App(self.config(), Env())

    def close(self) -> None:
        self.tmp.cleanup()


class WorkApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = WorkApiFixture()
        self.addCleanup(self.fx.close)
        self.app = self.fx.app()

    def call(self, method: str, path: str, query: dict = None):
        return self.app.dispatch(method, path, query or {}, None)

    def test_work_returns_run_list_with_disjoint_join(self):
        self.fx.add_run("fake", "t_001")
        self.fx.add_run("fake", "t_002")
        status, payload = self.call("GET", "/work")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["join"], {"status": "disjoint", "note": JOIN_NOTE})
        self.assertEqual(sorted(row["task_id"] for row in payload["items"]), ["t_001", "t_002"])
        for row in payload["items"]:
            self.assertNotIn("card", row)
            self.assertNotIn("kind", row)
            self.assertNotIn("consistency", row)

    def test_work_filters_by_project_and_status(self):
        self.fx.add_run("fake", "t_001", status="success")
        self.fx.add_run("fake", "t_002", status="failed")
        self.fx.add_run("other", "t_003", status="success")
        status, payload = self.call("GET", "/work", {"project": "fake", "status": "success"})
        self.assertEqual(status, 200)
        self.assertEqual([row["task_id"] for row in payload["items"]], ["t_001"])
        self.assertEqual(payload["total"], 1)

    def test_work_limit_clamped_to_cap(self):
        for i in range(3):
            self.fx.add_run("fake", f"t_{i:03d}")
        status, payload = self.call("GET", "/work", {"project": "fake", "limit": "500"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["limit"], WORK_LIMIT_MAX)
        self.assertEqual(payload["cap"], WORK_LIMIT_MAX)
        self.assertEqual(payload["total"], 3)
        self.assertEqual(len(payload["items"]), 3)

    def test_work_project_path_traversal_is_empty_not_a_read(self):
        status, payload = self.call("GET", "/work", {"project": "../etc"})
        self.assertEqual(status, 200)
        self.assertFalse(payload["ok"])
        self.assertNotIn("items", payload)

    def test_work_item_returns_run_detail_with_disjoint_join(self):
        self.fx.add_run("fake", "t_001", full=True)
        status, payload = self.call("GET", "/work/fake/t_001")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["join"], {"status": "disjoint", "note": JOIN_NOTE})
        for name in ("brief", "state", "postcheck", "result", "review"):
            self.assertTrue(payload[name]["present"], name)
        self.assertNotIn("card", payload)

    def test_unknown_project_is_404(self):
        status, payload = self.call("GET", "/work/nope/t_001")
        self.assertEqual((status, payload), (404, {"ok": False, "error": "unknown project"}))

    def test_unknown_task_id_is_404(self):
        self.fx.add_run("other", "t_001")
        status, payload = self.call("GET", "/work/other/t_999")
        self.assertEqual(status, 404)
        self.assertFalse(payload["ok"])

    def test_path_traversal_task_id_is_refused_by_the_route(self):
        # A %2F-encoded traversal never reaches the collector: the route regex only accepts
        # two segments after /work, so `..%2F..%2Fetc` (and its decoded form) is a 404.
        status, payload = self.call("GET", "/work/fake/..%2F..%2Fetc")
        self.assertEqual(status, 404)
        self.assertFalse(payload["ok"])

    def test_three_prefixes_resolve_identically(self):
        self.fx.add_run("fake", "t_001", full=True)
        bodies = []
        for path in ("/api/work/fake/t_001", "/api/v1/work/fake/t_001", "/api/team/work/fake/t_001"):
            status, payload = self.call("GET", path)
            self.assertEqual(status, 200, path)
            bodies.append({key: payload.get(key) for key in ("task_id", "join")})
        self.assertEqual(bodies[0], bodies[1])
        self.assertEqual(bodies[1], bodies[2])

    def test_work_200_items_under_byte_budget(self):
        for i in range(200):
            self.fx.add_run("fake", f"t_{i:03d}", status="success", n_files=1)
        status, payload = self.call("GET", "/work", {"project": "fake", "limit": "200"})
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["items"]), 200)
        size = len(json.dumps(payload).encode("utf-8"))
        self.assertLess(size, 256 * 1024)


if __name__ == "__main__":
    unittest.main(verbosity=2)
