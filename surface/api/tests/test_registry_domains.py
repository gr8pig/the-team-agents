#!/usr/bin/env python3
"""Offline, fixture-driven tests for the registry domain schema (Ralph loop 01).

Run: python3 surface/api/tests/test_registry_domains.py

No network, no VPS, no PyYAML: these drive the stdlib YAML subset reader in
``surface/api/collectors.py`` plus the small JSON Schema 2020-12 checker, and they
read the real ``projects.yaml`` for the one case that must never break in a real edit.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collectors  # noqa: E402
from collectors import Config  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
REAL_PROJECTS = REPO / "projects.yaml"
SCHEMA_PATH = REPO / "schemas" / "registry.schema.json"
GEN = REPO / "scripts" / "gen-project-nav.py"

HEADER = "version: 1\nupdated: 2026-09-17\nprojects:\n"

GENERATOR_FIXTURE = """version: 1
updated: 2026-09-19
projects:
  - id: beacon
    name: Beacon
    tagline: fixture
    status: active
    kind: research-programme
    roots: []
    repo: {remote: null, default_branch: main}
    board: beacon
    bank: beacon
    profile: beacon
    runner: run-beacon
    ops_surface: true
    subprojects: []
    domains:
      - {id: outreach, name: Outreach}
      - {id: crm, name: CRM, summary: "Customer records"}
  - id: anvil
    name: Anvil
    tagline: fixture
    status: planned
    kind: research-programme
    roots: []
    repo: {remote: null, default_branch: null}
    board: anvil
    bank: anvil
    profile: anvil
    runner: null
    subprojects: []
"""


def entry(project_id: str, extra: str = "") -> str:
    return (
        f"  - id: {project_id}\n"
        f"    name: {project_id}\n"
        '    tagline: "t"\n'
        "    status: active\n"
        "    kind: product\n"
        "    roots: []\n"
        "    repo: {remote: null, default_branch: main}\n"
        f"    board: {project_id}\n"
        f"    bank: {project_id}\n"
        f"    profile: {project_id}\n"
        "    runner: null\n"
        "    links: []\n"
        "    subprojects: []\n"
        + extra
    )


class RegistryDomainsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="registry-domains-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def registry(self, yaml_text: str, name: str = "projects.yaml") -> list:
        path = self.root / name
        path.write_text(yaml_text, encoding="utf-8")
        return collectors.projects_registry(Config(projects_path=str(path)))

    def test_no_domains_yields_empty_list(self):
        rows = self.registry(HEADER + entry("p1") + entry("p2"))
        self.assertEqual([row["id"] for row in rows], ["p1", "p2"])
        self.assertTrue(all(row["domains"] == [] for row in rows))

    def test_two_domains_all_keys_normalized_in_order(self):
        domains = (
            "    domains:\n"
            "      - id: first\n"
            "        name: First\n"
            '        summary: "First summary"\n'
            "        paths: [a/b, c]\n"
            "        labels: [l1, l2]\n"
            "        links: [{name: L, url: /l, note: n}]\n"
            "      - id: second\n"
            "        name: Second\n"
        )
        parsed = self.registry(HEADER + entry("p1", domains))[0]["domains"]
        self.assertEqual([domain["id"] for domain in parsed], ["first", "second"])
        self.assertEqual(set(parsed[0]), {"id", "name", "summary", "paths", "labels", "links"})
        self.assertEqual(parsed[0]["summary"], "First summary")
        self.assertEqual(parsed[0]["paths"], ["a/b", "c"])
        self.assertEqual(parsed[0]["labels"], ["l1", "l2"])
        self.assertEqual(parsed[0]["links"], [{"name": "L", "url": "/l", "note": "n"}])
        self.assertEqual(set(parsed[1]), {"id", "name", "summary", "paths", "labels", "links"})
        self.assertIsNone(parsed[1]["summary"])
        self.assertEqual(parsed[1]["paths"], [])

    def test_domain_id_name_only_normalizes_absent_keys(self):
        domains = "    domains:\n      - id: only\n        name: Only\n"
        domain = self.registry(HEADER + entry("p1", domains))[0]["domains"][0]
        self.assertIsNone(domain["summary"])
        self.assertEqual(domain["paths"], [])
        self.assertEqual(domain["labels"], [])
        self.assertEqual(domain["links"], [])

    def test_bad_domain_id_raises_naming_project_and_id(self):
        domains = "    domains:\n      - id: Ontology\n        name: Ontology\n"
        with self.assertRaises(RuntimeError) as caught:
            self.registry(HEADER + entry("p1", domains))
        self.assertIn("p1", str(caught.exception))
        self.assertIn("Ontology", str(caught.exception))

    def test_too_short_domain_id_raises(self):
        domains = "    domains:\n      - id: x\n        name: X\n"
        with self.assertRaises(RuntimeError):
            self.registry(HEADER + entry("p1", domains))

    def test_duplicate_domain_id_within_project_raises(self):
        domains = (
            "    domains:\n"
            "      - id: docs\n        name: Docs\n"
            "      - id: docs\n        name: Docs again\n"
        )
        with self.assertRaises(RuntimeError) as caught:
            self.registry(HEADER + entry("p1", domains))
        self.assertIn("duplicate", str(caught.exception))
        self.assertIn("docs", str(caught.exception))

    def test_same_domain_id_across_projects_is_fine(self):
        shared = "    domains:\n      - id: docs\n        name: Docs\n"
        rows = self.registry(HEADER + entry("p1", shared) + entry("p2", shared))
        self.assertEqual([row["domains"][0]["id"] for row in rows], ["docs", "docs"])

    def test_domains_as_scalar_raises(self):
        with self.assertRaises(RuntimeError) as caught:
            self.registry(HEADER + entry("p1", "    domains: nope\n"))
        self.assertIn("p1", str(caught.exception))
        self.assertIn("list", str(caught.exception))

    def test_non_string_path_raises(self):
        domains = "    domains:\n      - id: p\n        name: P\n        paths: [1, 2]\n"
        with self.assertRaises(RuntimeError):
            self.registry(HEADER + entry("p1", domains))

    def test_real_registry_validates_and_domain_ids_unique(self):
        document = collectors.parse_registry_yaml(REAL_PROJECTS.read_text(encoding="utf-8"))
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(collectors.validate_registry_document(document, schema), [])
        for project in document["projects"]:
            ids = [domain["id"] for domain in (project.get("domains") or [])]
            self.assertEqual(len(ids), len(set(ids)), f"duplicate domain id in {project.get('id')}")

    def test_twelve_domains_parse(self):
        items = "".join(f"      - id: dom{i}\n        name: Dom{i}\n" for i in range(12))
        domains = self.registry(HEADER + entry("p1", "    domains:\n" + items))[0]["domains"]
        self.assertEqual(len(domains), 12)

    def test_schema_file_shape(self):
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertIn("$id", schema)
        self.assertIn("$schema", schema)
        self.assertIn("title", schema)


def _load_generator():
    spec = importlib.util.spec_from_file_location("gen_project_nav", str(GEN))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class TestGenProjectNav(unittest.TestCase):
    """Folded from surface/api/tests/test_nav_generator.py (loop 05) plus loop 11's
    profiles assertion. These cover the generator, not the registry schema."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gen-project-nav-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.registry = self.base / "projects.yaml"
        self.registry.write_text(GENERATOR_FIXTURE, encoding="utf-8")
        self.env = dict(os.environ)
        self.env["TEAM_PROJECTS_PATH"] = str(self.registry)
        self.env["UI_SRC"] = str(self.base)

    def _run(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(GEN), *args],
            cwd=REPO,
            env=self.env,
            capture_output=True,
            text=True,
        )

    def test_regeneration_is_byte_identical(self) -> None:
        first = self._run("--stdout")
        second = self._run("--stdout")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, second.stdout)

    def test_check_passes_on_fresh_output_and_fails_after_edit(self) -> None:
        write = self._run()
        self.assertEqual(write.returncode, 0, write.stderr)
        target = self.base / "src" / "registry.generated.ts"
        self.assertTrue(target.is_file())

        clean = self._run("--check")
        self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)

        edited = target.read_text(encoding="utf-8").replace("Beacon", "Beacxn", 1)
        target.write_text(edited, encoding="utf-8")
        drift = self._run("--check")
        self.assertNotEqual(drift.returncode, 0)

    def test_profiles_include_every_directory_with_non_empty_role(self) -> None:
        gen = _load_generator()
        cfg = collectors.Config.from_env()
        cfg.projects_path = str(REAL_PROJECTS)
        cfg.profiles_dir = str(REPO / "profiles")
        rows = collectors.projects_registry(cfg)
        profiles = gen._profile_objects(cfg, rows)
        self.assertEqual(len(profiles), 18, [p["name"] for p in profiles])
        for profile in profiles:
            self.assertTrue(profile["name"], profile)
            self.assertTrue(profile["role"], f"empty role for {profile['name']}")
            self.assertTrue(profile["note"], f"empty note for {profile['name']}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
