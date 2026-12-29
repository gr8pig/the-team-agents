#!/usr/bin/env python3
"""Offline, fixture-driven tests for project domain attribution (Ralph loop 02).

Run: python3 surface/api/tests/test_projects_domains.py

The first fourteen tests drive the pure attribution functions with no fixture tree;
the rest exercise GET /projects and GET /projects/{id} over a temp registry, kanban
and run tree, following ``test_team_api.py``'s fake-``run_cmd`` + fake-HTTP harness.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collectors  # noqa: E402
from collectors import Config, Env  # noqa: E402
from team_api import App  # noqa: E402


def iso(hours_ago: float) -> str:
    stamp = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


DOMAINS = [
    {"id": "ontology", "name": "Ontology", "paths": ["src/app/ontology"], "labels": ["kg", "ontology"]},
    {"id": "app", "name": "App", "paths": ["src/app"], "labels": []},
    {"id": "cpp", "name": "C++", "paths": [], "labels": ["c++"]},
    {"id": "dotnet", "name": ".NET", "paths": [], "labels": [".net"]},
]


class AttributionTest(unittest.TestCase):
    def test_majority_of_seven_of_nine_fires(self):
        files = ["src/app/ontology/a.ts"] * 7 + ["src/other/b.ts"] * 2
        result = collectors.attribute_by_paths(files, DOMAINS)
        self.assertEqual((result["id"], result["source"]), ("ontology", "paths"))
        self.assertIn("7 of 9", result["evidence"])

    def test_four_four_one_is_not_a_majority(self):
        files = (["src/app/ontology/a.ts"] * 4 + ["src/app/x.ts"] * 4 + ["src/other/y.ts"] * 1)
        self.assertIsNone(collectors.attribute_by_paths(files, DOMAINS))

    def test_bare_majority_of_five_of_nine_fires(self):
        files = ["src/app/ontology/a.ts"] * 5 + ["src/other/y.ts"] * 4
        self.assertIsNotNone(collectors.attribute_by_paths(files, DOMAINS))

    def test_exactly_half_does_not_fire(self):
        files = ["src/app/ontology/a.ts"] * 4 + ["src/other/y.ts"] * 4
        self.assertIsNone(collectors.attribute_by_paths(files, DOMAINS))

    def test_segment_boundary_prevents_legacy_match(self):
        self.assertIsNone(collectors.attribute_by_paths(["src/app/ontology-legacy/x.ts"],
                                                        [{"id": "ontology", "paths": ["src/app/ontology"]}]))

    def test_leading_dot_and_slash_normalise(self):
        files = ["./src/app/ontology/a.ts", "/src/app/ontology/b.ts"]
        result = collectors.attribute_by_paths(files, DOMAINS)
        self.assertEqual((result["id"], result["source"]), ("ontology", "paths"))

    def test_longer_prefix_wins(self):
        result = collectors.attribute_by_paths(["src/app/ontology/x.ts"], DOMAINS)
        self.assertEqual(result["id"], "ontology")

    def test_equal_length_competing_prefixes_are_ambiguous(self):
        domains = [{"id": "a", "paths": ["src"]}, {"id": "b", "paths": ["src"]}]
        self.assertIsNone(collectors.attribute_by_paths(["src/x.ts"], domains))
        # a majority plus an ambiguous file still reports the ambiguity in evidence
        domains = [
            {"id": "ontology", "paths": ["src/app/ontology"]},
            {"id": "a", "paths": ["src/lib"]},
            {"id": "b", "paths": ["src/lib"]},
        ]
        files = ["src/app/ontology/a.ts"] * 5 + ["src/lib/x.ts"] + ["src/other/y.ts"] * 3
        result = collectors.attribute_by_paths(files, domains)
        self.assertEqual(result["id"], "ontology")
        self.assertIn("ambiguous", result["evidence"])

    def test_empty_files_changed_is_unassigned(self):
        self.assertIsNone(collectors.attribute_by_paths([], DOMAINS))

    def test_label_rule_fires_on_whole_word(self):
        result = collectors.attribute_by_labels("Fix KG ingest", DOMAINS)
        self.assertEqual((result["id"], result["source"]), ("ontology", "labels"))

    def test_label_rule_does_not_fire_on_substring(self):
        self.assertIsNone(collectors.attribute_by_labels("Fix background job", DOMAINS))

    def test_special_char_labels_are_regex_escaped(self):
        self.assertEqual(collectors.attribute_by_labels("Fix the c++ backend", DOMAINS)["id"], "cpp")
        self.assertEqual(collectors.attribute_by_labels("Fix the .net backend", DOMAINS)["id"], "dotnet")

    def test_declared_domain_wins_over_paths(self):
        item = {"domain": "ontology", "title": "x", "files_changed_list": ["src/app/x.ts"]}
        result = collectors.attribute(item, DOMAINS)
        self.assertEqual((result["id"], result["source"]), ("ontology", "declared"))

    def test_declared_unknown_id_is_unassigned_and_never_invented(self):
        item = {"domain": "ghost", "title": "x", "files_changed_list": ["src/app/ontology/a.ts"]}
        self.assertIsNone(collectors.attribute(item, DOMAINS))


REGISTRY_WITH_DOMAINS = """version: 1
updated: 2026-09-17
projects:
  - id: harbor
    name: Harbor
    tagline: "t"
    status: active
    kind: product
    roots: []
    repo: {remote: null, default_branch: main}
    board: harbor
    bank: harbor
    profile: harbor
    runner: null
    links: []
    subprojects: []
    domains:
      -
        id: ontology
        name: Ontology
        summary: "Entity model."
        paths: [src/app/ontology]
        labels: [kg, ontology]
      -
        id: twin
        name: Twin
        summary: "Management twin."
        paths: [src/app/twin]
        labels: [twin]
  - id: anvil
    name: Anvil
    tagline: "planned"
    status: planned
    kind: research-programme
    roots: []
    repo: {remote: null, default_branch: null}
    board: anvil
    bank: anvil
    profile: anvil
    runner: null
    links: []
    subprojects: []
"""

REGISTRY_NO_DOMAINS = """version: 1
updated: 2026-09-17
projects:
  - id: p1
    name: P1
    tagline: "t"
    status: active
    kind: product
    roots: []
    repo: {remote: null, default_branch: main}
    board: p1
    bank: p1
    profile: p1
    runner: null
    links: []
    subprojects: []
"""


class FakeEnv:
    def __init__(self) -> None:
        self.calls: list = []
        self.http_calls: list = []

    def cmd(self, argv, timeout=collectors.DOCKER_TIMEOUT, cwd=None):
        self.calls.append(list(argv))
        if argv[:2] == ["docker", "ps"]:
            return 0, "", ""
        if argv[0] in ("claude", "codex"):
            return 0, f"{argv[0]} 1.2.3\n", ""
        return 1, "", f"unexpected command: {argv}"

    def http(self, url, headers=None, timeout=collectors.HTTP_TIMEOUT):
        self.http_calls.append(url)
        if url.endswith("/v1/default/banks"):
            return {"banks": [{"bank_id": "harbor", "fact_count": 10},
                              {"bank_id": "anvil", "fact_count": 0}]}
        if url.endswith("/health"):
            return {"status": "healthy"}
        if url.endswith("/version"):
            return {"api_version": "0.10.0"}
        if url.endswith("/stats"):
            return {"total_documents": 5}
        raise RuntimeError(f"unexpected url: {url}")

    def env(self) -> Env:
        return Env(cmd=self.cmd, http=self.http)


class Fixture:
    def __init__(self, registry: str, with_domain_column: bool = True):
        self.tmp = tempfile.TemporaryDirectory(prefix="projects-domains-")
        self.root = Path(self.tmp.name)
        self.fake = FakeEnv()
        self.registry = registry
        self._build(with_domain_column)

    def _build(self, with_domain_column: bool) -> None:
        root = self.root
        write(root / "projects.yaml", self.registry)
        write(root / "GATES.md", "# Human gates\n\n| # | Gate |\n|---|---|\n")
        kanban = root / "hermes" / "data" / "kanban"
        db = write(kanban / "harbor.db", "")
        columns = ("id TEXT, title TEXT, status TEXT, assignee TEXT, priority TEXT, "
                   "branch TEXT, project TEXT, created_at TEXT, updated_at TEXT")
        if with_domain_column:
            columns += ", domain TEXT"
        conn = sqlite3.connect(str(db))
        conn.execute(f"CREATE TABLE tasks ({columns})")
        rows = [
            ("t_001", "Fix kg ingest", "running", "harbor", "high", None, "harbor",
             "2026-09-17T10:00:00Z", "2026-09-17T10:05:00Z", None),
            ("t_002", "Ship the twin", "open", "harbor", "low", None, "harbor",
             "2026-09-17T09:00:00Z", "2026-09-17T09:30:00Z", "twin"),
            ("t_003", "background job", "open", "harbor", "low", None, "harbor",
             "2026-09-17T08:00:00Z", "2026-09-17T08:30:00Z", None),
        ]
        placeholders = ",".join("?" * (10 if with_domain_column else 9))
        for row in rows:
            if with_domain_column:
                conn.execute(f"INSERT INTO tasks VALUES ({placeholders})", row)
            else:
                conn.execute(f"INSERT INTO tasks VALUES ({placeholders})", row[:-1])
        conn.commit()
        conn.close()
        runner = root / "ai-runners" / "harbor" / "runs"
        write(runner / "r_001" / "result.json", json.dumps({
            "task_id": "r_001", "project": "harbor", "status": "done", "engine": "claude",
            "files_changed": ["src/app/ontology/a.ts", "src/app/ontology/b.ts"],
            "started_at": iso(2), "finished_at": iso(1), "summary": "ontology work"}))
        write(runner / "r_001" / "state.json", json.dumps({
            "task_id": "r_001", "project": "harbor", "state": "done"}))
        write(runner / "r_002" / "result.json", json.dumps({
            "task_id": "r_002", "project": "harbor", "status": "failed", "engine": "claude",
            "files_changed": ["src/app/twin/x.ts"], "started_at": iso(1), "finished_at": iso(0.5),
            "summary": "twin work"}))
        write(runner / "r_002" / "state.json", json.dumps({
            "task_id": "r_002", "project": "harbor", "state": "failed"}))
        profiles = root / "hermes" / "data" / "profiles"
        write(profiles / "harbor" / "SOUL.md", "# Harbor\n")
        write(profiles / "anvil" / "SOUL.md", "# Anvil\n")
        write(root / "state" / "events.jsonl", "")

    def config(self) -> Config:
        root = str(self.root)
        return Config(
            root=root, gates_path=str(self.root / "GATES.md"),
            projects_path=str(self.root / "projects.yaml"),
            runner_root=str(self.root / "ai-runners"),
            hermes_data=str(self.root / "hermes" / "data"),
            profiles_dir=str(self.root / "hermes" / "data" / "profiles"),
            kanban_dir=str(self.root / "hermes" / "data" / "kanban"),
            events_path=str(self.root / "state" / "events.jsonl"),
            proc_loadavg=str(self.root / "proc" / "loadavg"),
            proc_meminfo=str(self.root / "proc" / "meminfo"),
            disk_path=root, hindsight_url="http://127.0.0.1:8888",
            unix_path=str(self.root / "team.sock"), port=0, token="t",
            deepseek_api_key="sk-test",
        )

    def app(self) -> App:
        return App(self.config(), self.fake.env())

    def close(self) -> None:
        self.tmp.cleanup()


class EndpointTest(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = Fixture(REGISTRY_WITH_DOMAINS)
        self.addCleanup(self.fixture.close)
        self.app = self.fixture.app()

    def test_projects_with_domain_less_registry(self):
        fixture = Fixture(REGISTRY_NO_DOMAINS)
        self.addCleanup(fixture.close)
        status, payload = fixture.app().dispatch("GET", "/projects", {}, None)
        self.assertEqual(status, 200)
        for row in payload["projects"]:
            self.assertEqual(row["domains"], [])

    def test_project_detail_domain_counts_and_unassigned(self):
        status, payload = self.app.dispatch("GET", "/projects/harbor", {}, None)
        self.assertEqual(status, 200)
        domains = {domain["id"]: domain for domain in payload["domains"]}
        self.assertEqual((domains["ontology"]["open_tasks"], domains["ontology"]["running_tasks"]),
                         (1, 1))
        self.assertEqual((domains["ontology"]["runs_recent"], domains["ontology"]["runs_failed"]),
                         (1, 0))
        self.assertEqual((domains["twin"]["open_tasks"], domains["twin"]["running_tasks"]), (1, 0))
        self.assertEqual((domains["twin"]["runs_recent"], domains["twin"]["runs_failed"]), (1, 1))
        self.assertEqual(payload["unassigned"], {"tasks": 1, "runs": 0})
        task_ids = {task["id"]: task for task in payload["tasks"]}
        self.assertEqual(task_ids["t_001"]["domain"]["source"], "labels")
        self.assertEqual(task_ids["t_002"]["domain"]["source"], "declared")
        self.assertIsNone(task_ids["t_003"]["domain"])
        run_ids = {run["task_id"]: run for run in payload["runs"]}
        self.assertEqual(run_ids["r_001"]["domain"]["id"], "ontology")
        self.assertEqual(run_ids["r_002"]["domain"]["id"], "twin")

    def test_run_collector_failure_nulls_only_domain_run_counts(self):
        original = collectors.runs

        def failing(*args, **kwargs):
            raise RuntimeError("runs down")

        collectors.runs = failing
        try:
            status, payload = self.app.dispatch("GET", "/projects", {}, None)
        finally:
            collectors.runs = original
        self.assertEqual(status, 200)
        self.assertIn("runs", payload["degraded_sources"])
        domains = {domain["id"]: domain for domain in payload["projects"][0]["domains"]}
        self.assertIsNone(domains["ontology"]["runs_recent"])
        self.assertIsNone(domains["ontology"]["runs_failed"])
        self.assertEqual(domains["ontology"]["open_tasks"], 1)

    def test_registry_unavailable_keeps_existing_behaviour(self):
        cfg = self.fixture.config()
        cfg.projects_path = str(self.fixture.root / "nope.yaml")
        app = App(cfg, self.fixture.fake.env())
        status, payload = app.dispatch("GET", "/projects", {}, None)
        self.assertEqual((status, payload["ok"], payload["degraded"]), (200, False, True))
        self.assertEqual(payload["error"], "registry unavailable")

    def test_project_without_domains_returns_empty_list(self):
        status, payload = self.app.dispatch("GET", "/projects/anvil", {}, None)
        self.assertEqual(status, 200)
        self.assertEqual(payload["domains"], [])
        self.assertEqual(payload["unassigned"], {"tasks": 0, "runs": 0})

    def test_unknown_project_still_404(self):
        status, payload = self.app.dispatch("GET", "/projects/unknown-id", {}, None)
        self.assertEqual((status, payload), (404, {"ok": False, "error": "unknown project"}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
