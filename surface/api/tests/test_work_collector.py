#!/usr/bin/env python3
"""Offline, fixture-driven tests for the work-item collector (Ralph loop 03).

Run: python3 surface/api/tests/test_work_collector.py

No network, no docker, no real Hermes/Hindsight: the fixture builds a temp runner tree
and a temp kanban sqlite board. The real ``schemas/`` in the repo root validate the
artefacts, so every fixture here is shaped against the committed schemas.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collectors  # noqa: E402
from collectors import Config, LIST_FILES_PATHS_CAP, LIST_SUMMARY_CAP  # noqa: E402


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def valid_task(task_id: str = "t_001", **overrides) -> dict:
    task = {
        "task_id": task_id, "project": "fake", "title": "Do the thing",
        "objective": "Build the widget", "acceptance": ["widget built"],
        "test_commands": ["make test"], "risk": "low", "worker": "codex",
    }
    task.update(overrides)
    return task


def valid_result(**overrides) -> dict:
    result = {
        "task_id": "t_001", "project": "fake", "engine": "codex", "status": "success",
        "summary": "did the thing", "branch": "agent/fake/t_001", "commit": "abc1234",
        "files_changed": ["a.py"],
        "tests": [{"command": "make test", "exit_code": 0}],
        "warnings": [], "needs_human": False,
        "started_at": "2026-09-17T10:00:00Z", "finished_at": "2026-09-17T10:01:00Z",
        "duration_s": 1.0, "log_path": "/runs/t_001/stdout.log",
        "worktree": "/runs/t_001/worktree", "pr_url": None, "memory_retained": False,
    }
    result.update(overrides)
    return result


def finding(severity: str, title: str, detail: str) -> dict:
    return {"severity": severity, "file": "a.py", "line": 1, "title": title, "detail": detail}


def valid_review(**overrides) -> dict:
    review = {
        "task_id": "t_001", "reviewed_commit": "abc1234", "reviewer": "codex",
        "verdict": "approve", "findings": [], "summary": "looks good",
        "created_at": "2026-09-17T10:02:00Z",
    }
    review.update(overrides)
    return review


class CollectorFixture:
    """A temp runner root plus a temp kanban directory."""

    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="work-collector-")
        self.root = Path(self.tmp.name)
        self.runner_root = self.root / "ai-runners"
        self.kanban_dir = self.root / "kanban"
        self.kanban_dir.mkdir(parents=True)

    def run_dir(self, project: str, task_id: str) -> Path:
        return self.runner_root / project / "runs" / task_id

    def config(self) -> Config:
        root = str(self.root)
        return Config(
            root=root, runner_root=str(self.runner_root),
            kanban_dir=str(self.kanban_dir), gates_path=str(self.root / "GATES.md"),
            projects_path=str(self.root / "projects.yaml"),
            profiles_dir=str(self.root / "profiles"),
            events_path=str(self.root / "events.jsonl"),
            hermes_data=str(self.root / "hermes" / "data"),
        )

    def make_board(self, name: str, with_body: bool) -> None:
        db = write(self.kanban_dir / f"{name}.db", "")
        columns = "id TEXT PRIMARY KEY, title TEXT, status TEXT, assignee TEXT, priority TEXT"
        if with_body:
            columns += ", body TEXT"
        conn = sqlite3.connect(str(db))
        conn.execute(f"CREATE TABLE tasks ({columns})")
        if with_body:
            conn.execute("INSERT INTO tasks VALUES ('t_001','Secret sk-abcdef123456','open','beacon','high','sk-abcdef123456 body')")
        else:
            conn.execute("INSERT INTO tasks VALUES ('t_001','Secret sk-abcdef123456','open','beacon','high')")
        conn.commit()
        conn.close()

    def close(self) -> None:
        self.tmp.cleanup()


class WorkCollectorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = CollectorFixture()
        self.addCleanup(self.fx.close)
        self.cfg = self.fx.config()

    def add_complete_run(self, task_id: str = "t_001", **result_overrides) -> Path:
        run = self.fx.run_dir("fake", task_id)
        write(run / "task.json", json.dumps(valid_task(task_id=task_id)))
        write(run / "state.json", json.dumps(
            {"task_id": task_id, "project": "fake", "state": "success", "engine": "codex"}))
        write(run / "postcheck.json", json.dumps(
            {"committed_by_agent_job": True, "base_sha": "abc1234", "head_sha": "abc1234"}))
        write(run / "result.json", json.dumps(valid_result(task_id=task_id, **result_overrides)))
        write(run / "review.json", json.dumps(valid_review(task_id=task_id)))
        write(run / "stdout.log", "engine output\n")
        write(run / "stderr.log", "")
        return run

    def test_complete_run_dir_all_slots_parsed(self):
        self.add_complete_run()
        detail = collectors.run_detail(self.cfg, "fake", "t_001")
        for name in ("brief", "state", "postcheck", "result", "review"):
            self.assertTrue(detail[name]["present"], name)
            self.assertTrue(detail[name]["parsed"], name)
            self.assertIsNone(detail[name]["error"], name)
        self.assertEqual(detail["schema_violations"], {})

    def test_no_review_yields_null_with_reason(self):
        self.add_complete_run()
        (self.fx.run_dir("fake", "t_001") / "review.json").unlink()
        detail = collectors.run_detail(self.cfg, "fake", "t_001")
        self.assertFalse(detail["review"]["present"])
        self.assertIsNone(detail["review"]["data"])
        self.assertIn("review.json", detail["review"]["error"])

    def test_reject_review_reports_verdict_and_blocking_count(self):
        self.add_complete_run()
        review = valid_review(
            verdict="reject",
            findings=[finding("blocking", "bad", "x"), finding("blocking", "worse", "y")],
        )
        write(self.fx.run_dir("fake", "t_001") / "review.json", json.dumps(review))
        detail = collectors.run_detail(self.cfg, "fake", "t_001")
        self.assertEqual(detail["review"]["data"]["verdict"], "reject")
        rows = collectors.runs(self.cfg, "fake")["runs"]
        self.assertEqual(rows[0]["review_verdict"], "reject")
        self.assertEqual(rows[0]["review_blocking_count"], 2)

    def test_malformed_result_reports_parse_error(self):
        self.add_complete_run()
        write(self.fx.run_dir("fake", "t_001") / "result.json", "{ not json")
        detail = collectors.run_detail(self.cfg, "fake", "t_001")
        self.assertTrue(detail["result"]["present"])
        self.assertFalse(detail["result"]["parsed"])
        self.assertIn("not valid JSON", detail["result"]["error"])
        # the other slots are unaffected
        self.assertTrue(detail["brief"]["parsed"])
        self.assertTrue(detail["state"]["parsed"])

    def test_missing_required_field_is_reported_not_enforced(self):
        result = valid_result()
        result.pop("pr_url")
        self.add_complete_run()
        write(self.fx.run_dir("fake", "t_001") / "result.json", json.dumps(result))
        detail = collectors.run_detail(self.cfg, "fake", "t_001")
        self.assertTrue(detail["result"]["parsed"])
        self.assertNotIn("pr_url", detail["result"]["data"])  # returned verbatim, not synthesised
        # pr_url is required and was dropped, so the violation names it
        self.assertTrue(any("pr_url" in error for error in detail["schema_violations"]["result"]))

    def test_task_scope_forbidden_paths_survive(self):
        task = valid_task()
        task["scope"] = {"allowed_paths": ["src/"], "forbidden_paths": ["secrets/"]}
        self.add_complete_run()
        write(self.fx.run_dir("fake", "t_001") / "task.json", json.dumps(task))
        detail = collectors.run_detail(self.cfg, "fake", "t_001")
        self.assertEqual(detail["brief"]["data"]["scope"]["forbidden_paths"], ["secrets/"])

    def test_summary_full_in_detail_capped_in_list(self):
        summary = "a " * 2000  # 4000 chars, not secret-shaped
        self.add_complete_run(summary=summary)
        detail = collectors.run_detail(self.cfg, "fake", "t_001")
        self.assertEqual(len(detail["result"]["data"]["summary"]), 4000)
        row = collectors.runs(self.cfg, "fake")["runs"][0]
        self.assertEqual(len(row["summary"]), LIST_SUMMARY_CAP)

    def test_list_has_human_title_and_review_evidence(self):
        run = self.add_complete_run()
        write(run / "task.json", json.dumps(valid_task(title="Fix navigation sk-abcdef123456", risk="medium")))
        write(run / "review.json", json.dumps(valid_review(reviewed_commit="def5678")))
        row = collectors.runs(self.cfg, "fake")["runs"][0]
        self.assertIn("Fix navigation", row["title"])
        self.assertNotIn("sk-abcdef123456", row["title"])
        self.assertEqual(row["risk"], "medium")
        self.assertTrue(row["review_stale"])

    def test_unreadable_brief_does_not_hide_a_run_or_invent_title(self):
        run = self.add_complete_run()
        for content in ("not JSON", "[]", json.dumps({"title": 4, "risk": "unrecognised"})):
            write(run / "task.json", content)
            row = collectors.runs(self.cfg, "fake")["runs"][0]
            self.assertIsNone(row["title"])
            self.assertIsNone(row["risk"])

    def test_files_changed_full_in_detail_capped_in_list(self):
        files = [f"src/{i}.py" for i in range(300)]
        self.add_complete_run(files_changed=files)
        detail = collectors.run_detail(self.cfg, "fake", "t_001")
        self.assertEqual(len(detail["result"]["data"]["files_changed"]), 300)
        row = collectors.runs(self.cfg, "fake")["runs"][0]
        self.assertEqual(row["files_changed"], 300)
        self.assertEqual(len(row["files_changed_paths"]), LIST_FILES_PATHS_CAP)

    def test_secret_shaped_tokens_redacted(self):
        task = valid_task(objective="the key is sk-abcdef123456 now")
        result = valid_result(summary="summary sk-abcdef123456 leak")
        review = valid_review(findings=[finding("minor", "t", "detail sk-abcdef123456 leak")])
        self.add_complete_run()
        write(self.fx.run_dir("fake", "t_001") / "task.json", json.dumps(task))
        write(self.fx.run_dir("fake", "t_001") / "result.json", json.dumps(result))
        write(self.fx.run_dir("fake", "t_001") / "review.json", json.dumps(review))
        detail = collectors.run_detail(self.cfg, "fake", "t_001")
        self.assertNotIn("sk-abcdef123456", json.dumps(detail))
        self.assertIn("[redacted]", detail["brief"]["data"]["objective"])
        self.assertIn("[redacted]", detail["result"]["data"]["summary"])
        self.assertIn("[redacted]", detail["review"]["data"]["findings"][0]["detail"])

    def test_symlinked_run_dir_out_of_root_refused(self):
        outside = self.fx.root / "outside"
        outside.mkdir()
        link = self.fx.run_dir("fake", "t_sym")
        link.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(str(outside), str(link))
        with self.assertRaises(RuntimeError):
            collectors.run_detail(self.cfg, "fake", "t_sym")

    def test_path_traversal_task_id_refused_before_fs(self):
        with self.assertRaises(RuntimeError) as ctx:
            collectors.run_detail(self.cfg, "fake", "../../etc")
        self.assertIn("invalid task id", str(ctx.exception))

    def test_oversized_result_reports_truncation(self):
        # A valid JSON document of ~2 MB (a huge summary string) is cut at the cap.
        summary = "y" * (2 * 1024 * 1024)
        result = valid_result(summary=summary)
        self.add_complete_run()
        write(self.fx.run_dir("fake", "t_001") / "result.json", json.dumps(result))
        detail = collectors.run_detail(self.cfg, "fake", "t_001")
        self.assertTrue(detail["result"]["truncated"])
        self.assertEqual(detail["result"]["byte_cap"], self.cfg.artefact_byte_cap)
        self.assertFalse(detail["result"]["parsed"])

    def test_empty_run_dir_has_no_slots(self):
        self.fx.run_dir("fake", "t_empty").mkdir(parents=True)
        detail = collectors.run_detail(self.cfg, "fake", "t_empty")
        for name in ("brief", "state", "postcheck", "result", "review"):
            self.assertFalse(detail[name]["present"], name)

    def test_postcheck_contradiction_returned_verbatim_not_reconciled(self):
        self.add_complete_run(status="success")
        postcheck = {"committed_by_agent_job": False, "base_sha": "abc1234", "head_sha": "abc1234"}
        write(self.fx.run_dir("fake", "t_001") / "postcheck.json", json.dumps(postcheck))
        detail = collectors.run_detail(self.cfg, "fake", "t_001")
        self.assertEqual(detail["postcheck"]["data"], postcheck)
        self.assertEqual(detail["result"]["data"]["status"], "success")
        self.assertNotIn("reconciled", detail)

    def test_kanban_body_column_populated_and_redacted(self):
        self.fx.make_board("withbody", with_body=True)
        data = collectors.kanban_tasks(self.cfg, "withbody")
        self.assertEqual(data["tasks"][0]["body"], "[redacted] body")

    def test_kanban_without_body_column_is_none(self):
        self.fx.make_board("nobody", with_body=False)
        data = collectors.kanban_tasks(self.cfg, "nobody")
        self.assertIsNone(data["tasks"][0]["body"])

    def test_run_index_skips_corrupt_lines(self):
        index = self.fx.runner_root / "fake" / "runs" / "index.jsonl"
        lines = [
            json.dumps({"task_id": "t_001", "state": "done"}),
            "{ not json",
            json.dumps({"task_id": "t_002", "state": "done"}),
            json.dumps({"task_id": "t_003", "state": "done"}),
        ]
        write(index, "\n".join(lines) + "\n")
        data = collectors.run_index(self.cfg, "fake", 500)
        self.assertEqual(data["count"], 3)
        self.assertEqual(data["skipped"], 1)

    def test_run_detail_for_missing_directory_is_all_present_false(self):
        detail = collectors.run_detail(self.cfg, "fake", "t_missing")
        for name in ("brief", "state", "postcheck", "result", "review"):
            self.assertFalse(detail[name]["present"], name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
