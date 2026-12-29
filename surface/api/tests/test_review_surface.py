#!/usr/bin/env python3
"""Offline tests for the review verdict surface + coverage measurement (Ralph loop 10).

Run: python3 surface/api/tests/test_review_surface.py

Report, never judge: these tests prove verdicts and findings are read verbatim, stale
reviews are flagged, a missing review is a measured gap, and the coverage number counts
real run directories with a stated denominator.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collectors  # noqa: E402
from collectors import Config  # noqa: E402
from team_api import App  # noqa: E402


PROJECTS_YAML = "version: 1\nprojects: []\n"


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def recent_iso(days_ago: float = 1.0) -> str:
    stamp = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")


def finding(severity: str, title: str = "finding", detail: str = "detail",
            file: str = "a.py", line=None) -> dict:
    return {"severity": severity, "file": file, "line": line, "title": title, "detail": detail}


def review(task_id: str, verdict: str = "approve", findings=None, reviewed_commit: str = "abc1234",
           reviewer: str = "claude") -> dict:
    return {
        "task_id": task_id, "reviewed_commit": reviewed_commit, "reviewer": reviewer,
        "verdict": verdict, "findings": findings if findings is not None else [],
        "summary": "looks good", "created_at": recent_iso(),
    }


def result(task_id: str, project: str, commit: str = "abc1234") -> dict:
    return {
        "task_id": task_id, "project": project, "engine": "codex", "status": "success",
        "summary": "done", "branch": "agent/x", "commit": commit,
        "files_changed": ["a.py"], "tests": [], "warnings": [], "needs_human": False,
        "started_at": recent_iso(), "finished_at": recent_iso(), "duration_s": 1.0,
        "log_path": "", "worktree": "", "pr_url": None, "memory_retained": False,
    }


def task(task_id: str, project: str, risk: str) -> dict:
    return {
        "task_id": task_id, "project": project, "title": "Do", "objective": "Build",
        "acceptance": ["a"], "test_commands": [], "risk": risk, "worker": "codex",
    }


def state(task_id: str, project: str) -> dict:
    return {"task_id": task_id, "project": project, "state": "done", "engine": "codex",
            "started_at": recent_iso()}


class ReviewFixture:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="review-surface-")
        self.root = Path(self.tmp.name)
        self.runner_root = self.root / "ai-runners"
        write(self.root / "projects.yaml", PROJECTS_YAML)
        write(self.root / "GATES.md", "# gates\n")

    def run_dir(self, project: str, task_id: str) -> Path:
        return self.runner_root / project / "runs" / task_id

    def add_run(self, project: str, task_id: str, risk: str = "medium",
                verdict: str = "approve", findings=None, reviewed_commit: str = "abc1234",
                result_commit: str = "abc1234", with_review: bool = True,
                with_result: bool = True, with_task: bool = True) -> Path:
        run = self.run_dir(project, task_id)
        write(run / "state.json", json.dumps(state(task_id, project)))
        if with_task:
            write(run / "task.json", json.dumps(task(task_id, project, risk)))
        if with_result:
            write(run / "result.json", json.dumps(result(task_id, project, result_commit)))
        if with_review:
            write(run / "review.json", json.dumps(review(
                task_id, verdict=verdict, findings=findings, reviewed_commit=reviewed_commit)))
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
        return App(self.config(), collectors.Env())

    def close(self) -> None:
        self.tmp.cleanup()


class ReviewSurfaceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = ReviewFixture()
        self.addCleanup(self.fx.close)
        self.app = self.fx.app()

    def call(self, query: dict | None = None):
        return self.app.dispatch("GET", "/reviews", query or {}, None)

    # 1 — three verdicts, severity counts exact
    def test_three_reviews_all_verdicts(self):
        self.fx.add_run("fake", "t_001", verdict="approve",
                        findings=[finding("major", "a"), finding("minor", "b")])
        self.fx.add_run("fake", "t_002", verdict="request_changes",
                        findings=[finding("blocking", "c"), finding("blocking", "d")])
        self.fx.add_run("fake", "t_003", verdict="reject", findings=[])
        status, payload = self.call()
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["items"]), 3)
        rows = {row["task_id"]: row for row in payload["items"]}
        self.assertEqual(rows["t_001"]["verdict"], "approve")
        self.assertEqual((rows["t_001"]["major"], rows["t_001"]["minor"]), (1, 1))
        self.assertEqual(rows["t_002"]["blocking"], 2)
        self.assertEqual(rows["t_003"]["verdict"], "reject")

    # 2/3 — stale detection
    def test_stale_review(self):
        self.fx.add_run("fake", "t_001", reviewed_commit="1111111", result_commit="2222222")
        row = self.call()[1]["items"][0]
        self.assertTrue(row["stale"])

    def test_fresh_review(self):
        self.fx.add_run("fake", "t_001", reviewed_commit="abc1234", result_commit="abc1234")
        row = self.call()[1]["items"][0]
        self.assertFalse(row["stale"])

    # 4 — result.json missing => result_commit null, stale null (not false)
    def test_missing_result_stale_is_null(self):
        self.fx.add_run("fake", "t_001", with_result=False)
        row = self.call()[1]["items"][0]
        self.assertIsNone(row["result_commit"])
        self.assertIsNone(row["stale"])

    # 5 — grouped counts across all four severities
    def test_grouped_severity_counts(self):
        self.fx.add_run("fake", "t_001", findings=[
            finding("blocking"), finding("blocking"),
            finding("major"), finding("minor"), finding("nit"),
        ])
        row = self.call()[1]["items"][0]
        self.assertEqual((row["blocking"], row["major"], row["minor"], row["nit"]),
                         (2, 1, 1, 1))

    # 6 — empty findings with approve is valid, blocking 0
    def test_empty_findings_approve(self):
        self.fx.add_run("fake", "t_001", verdict="approve", findings=[])
        row = self.call()[1]["items"][0]
        self.assertEqual(row["blocking"], 0)
        self.assertEqual(row["verdict"], "approve")

    # 7 — a schema-violating review is returned with the problem named
    def test_schema_violation_named(self):
        run = self.fx.add_run("fake", "t_001")
        write(run / "review.json", json.dumps(review("t_001", verdict="maybe")))
        row = self.call()[1]["items"][0]
        self.assertIn("schema_violations", row)
        self.assertTrue(any("verdict" in v for v in row["schema_violations"]))

    # 8 — medium-risk run with no review is a measured gap
    def test_medium_without_review_is_missing(self):
        self.fx.add_run("fake", "t_001", risk="medium", with_review=False)
        coverage = self.call()[1]["coverage"]
        self.assertEqual(coverage["runs_missing_review"], 1)
        self.assertEqual(coverage["runs_requiring_review"], 1)
        self.assertEqual(coverage["runs_with_review"], 0)

    # 9 — low-risk run with no review is not a missing review
    def test_low_without_review_not_missing(self):
        self.fx.add_run("fake", "t_001", risk="low", with_review=False)
        coverage = self.call()[1]["coverage"]
        self.assertEqual(coverage["runs_missing_review"], 0)
        self.assertEqual(coverage["runs_requiring_review"], 0)

    # 10 — a run with no task.json is risk_unknown, excluded from the ratio
    def test_no_task_json_is_risk_unknown(self):
        self.fx.add_run("fake", "t_001", with_task=False)
        coverage = self.call()[1]["coverage"]
        self.assertEqual(coverage["risk_unknown"], 1)
        self.assertEqual(coverage["runs_requiring_review"], 0)

    # 11 — all runs lacking task.json => undefined ratio with an explanatory note
    def test_all_unknown_risk_undefined_ratio(self):
        self.fx.add_run("fake", "t_001", with_task=False)
        self.fx.add_run("fake", "t_002", with_task=False)
        coverage = self.call()[1]["coverage"]
        self.assertEqual(coverage["runs_requiring_review"], 0)
        self.assertIsNone(coverage["ratio"])
        self.assertIn("unknown", coverage["note"])

    # 12 — ?verdict=reject filters
    def test_verdict_filter(self):
        self.fx.add_run("fake", "t_001", verdict="approve")
        self.fx.add_run("fake", "t_002", verdict="reject")
        rows = self.call({"verdict": "reject"})[1]["items"]
        self.assertEqual([row["task_id"] for row in rows], ["t_002"])

    # 13 — ?severity=blocking keeps only rows with a blocking finding
    def test_severity_filter(self):
        self.fx.add_run("fake", "t_001", verdict="approve", findings=[finding("blocking")])
        self.fx.add_run("fake", "t_002", verdict="approve", findings=[finding("minor")])
        rows = self.call({"severity": "blocking"})[1]["items"]
        self.assertEqual([row["task_id"] for row in rows], ["t_001"])

    # 14 — limit=500 is clamped to 200
    def test_limit_clamped(self):
        status, payload = self.call({"limit": "500"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["limit"], 200)
        self.assertEqual(payload["cap"], 200)

    # 15 — finding detail with a secret-shaped token is redacted
    def test_finding_detail_redacted(self):
        run = self.fx.add_run("fake", "t_001")
        write(run / "review.json", json.dumps(review(
            "t_001", findings=[finding("minor", "leak", "token sk-abcdef123456 here")])))
        detail = collectors.run_detail(self.fx.config(), "fake", "t_001")
        self.assertNotIn("sk-abcdef123456", json.dumps(detail["review"]["data"]))
        self.assertIn("[redacted]", detail["review"]["data"]["findings"][0]["detail"])

    # 16 — a finding with line:null is preserved as null (renders as file alone)
    def test_line_null_preserved(self):
        run = self.fx.add_run("fake", "t_001")
        write(run / "review.json", json.dumps(review(
            "t_001", findings=[finding("minor", "no line", "detail", line=None)])))
        detail = collectors.run_detail(self.fx.config(), "fake", "t_001")
        self.assertIsNone(detail["review"]["data"]["findings"][0]["line"])

    # 17 — 200 reviews stay under the byte budget
    def test_200_reviews_under_byte_budget(self):
        for i in range(200):
            self.fx.add_run("fake", f"t_{i:03d}", verdict="approve")
        status, payload = self.call({"limit": "200"})
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["items"]), 200)
        self.assertLess(len(json.dumps(payload).encode("utf-8")), 192 * 1024)


if __name__ == "__main__":
    unittest.main(verbosity=2)
