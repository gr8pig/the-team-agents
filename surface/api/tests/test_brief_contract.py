#!/usr/bin/env python3
"""Offline tests for the brief composer write path (Ralph loop 08).

Run: python3 surface/api/tests/test_brief_contract.py

Covers: the priority vocabulary, the task.schema.json `domain` field, and the
POST /tasks contract path — validation before write, argv-array safety, refusal
surfacing, and the storage round trip through the kanban body.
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
from collectors import Config, Env, compose_task_contract, validate_task_contract  # noqa: E402
from team_api import App, validate_task_body  # noqa: E402


PROJECTS_YAML = """version: 1
updated: 2026-09-19
projects:
  - id: fake
    name: Fake Project
    status: active
    kind: product
    board: fake
    bank: fake
    profile: fake
    runner: run-fake
    domains:
      -
        id: ontology
        name: Ontology
      -
        id: twin
        name: Twin
  - id: nodom
    name: No Domains
    status: active
    kind: product
    board: nodom
    bank: nodom
    profile: nodom
    runner: null
    domains: []
"""


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class KanbanEnv:
    """Fake `docker exec hermes kanban create` that records argv and returns a task id."""

    def __init__(self, task_id: str = "t_900", rc: int = 0, stdout: str = "", stderr: str = ""):
        self.calls: list = []
        self.task_id = task_id
        self.rc = rc
        self.stdout = stdout
        self.stderr = stderr

    def cmd(self, argv, timeout=collectors.POST_TIMEOUT, cwd=None):
        argv = list(argv)
        self.calls.append({"argv": argv, "timeout": timeout})
        if argv[:3] == ["docker", "exec", "-e"]:
            stdout = self.stdout or (json.dumps({"ok": True, "task_id": self.task_id}) if self.rc == 0 else "")
            return self.rc, stdout, self.stderr
        return 1, "", f"unexpected command: {argv}"

    def env(self) -> Env:
        return Env(cmd=self.cmd)


class BriefFixture:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="brief-contract-")
        self.root = Path(self.tmp.name)
        write(self.root / "projects.yaml", PROJECTS_YAML)
        write(self.root / "GATES.md", "# gates\n")
        self.kanban = KanbanEnv()

    def config(self) -> Config:
        root = str(self.root)
        return Config(
            root=root, runner_root=str(self.root / "ai-runners"),
            kanban_dir=str(self.root / "kanban"), gates_path=str(self.root / "GATES.md"),
            projects_path=str(self.root / "projects.yaml"),
            profiles_dir=str(self.root / "profiles"),
            events_path=str(self.root / "events.jsonl"),
            hermes_data=str(self.root / "hermes" / "data"),
            policy_path=str(self.root / "policies" / "policy.yaml"),
        )

    def app(self, **overrides) -> App:
        return App(self.config(), self.kanban.env())

    def close(self) -> None:
        self.tmp.cleanup()


def base_body(**overrides) -> dict:
    body = {"board": "fake", "title": "Ship the fixture", "body": "Do the thing",
            "assignee": "beacon", "priority": "medium", "project": "fake"}
    body.update(overrides)
    return body


def contract_body(**overrides) -> dict:
    body = base_body(
        contract=True,
        objective="Build the widget",
        acceptance=["widget built", "test passes"],
        test_commands=["make test"],
        risk="medium",
        worker="codex",
        reviewer="claude",
        domain="ontology",
    )
    body.update(overrides)
    return body


class BriefContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = BriefFixture()
        self.addCleanup(self.fx.close)
        self.app = self.fx.app()

    def call(self, body):
        return self.app.dispatch("POST", "/tasks", {}, body)

    def body_arg(self):
        argv = self.fx.kanban.calls[-1]["argv"]
        return argv[argv.index("--body") + 1]

    # 1 — today's body (no contract) behaves exactly as before
    def test_legacy_body_argv_unchanged(self):
        status, payload = self.call(base_body(branch="agent/beacon/t_900-x"))
        self.assertEqual(status, 200)
        self.assertEqual(payload["task_id"], "t_900")
        argv = self.fx.kanban.calls[0]["argv"]
        self.assertEqual(argv[:5], ["docker", "exec", "-e",
                                    "HERMES_KANBAN_BOARD=fake", "hermes-control"])
        self.assertEqual(argv[5:14], ["hermes", "kanban", "create", "--json", "--initial-status", "blocked", "--created-by", "team-surface", "--body"])
        self.assertEqual(argv[argv.index("--body") + 1], "Do the thing")
        self.assertEqual(argv[argv.index("--priority") + 1], "1")
        self.assertEqual(argv[-1], "Ship the fixture")
        self.assertIn("--branch", argv)

    # 2 — full valid contract accepted and validated against task.schema.json
    def test_full_valid_contract_accepted(self):
        status, payload = self.call(contract_body())
        self.assertEqual(status, 200)
        self.assertEqual(payload["task_id"], "t_900")
        body = self.body_arg()
        self.assertIn("objective", body)
        self.assertIn("acceptance", body)
        contract = compose_task_contract(contract_body(), "t_042")
        self.assertEqual(validate_task_contract(contract), [])

    # 3 — contract without objective is rejected naming objective
    def test_contract_requires_objective(self):
        status, payload = self.call(contract_body(objective=""))
        self.assertEqual(status, 400)
        self.assertIn("objective", payload["error"])

    # 4 — empty acceptance is rejected naming acceptance
    def test_contract_requires_nonempty_acceptance(self):
        status, payload = self.call(contract_body(acceptance=[]))
        self.assertEqual(status, 400)
        self.assertIn("acceptance", payload["error"])

    # 5 — unknown risk names the accepted values
    def test_unknown_risk_is_loud(self):
        status, payload = self.call(contract_body(risk="urgent"))
        self.assertEqual(status, 400)
        self.assertIn("low, medium, high", payload["error"])

    # 6 — priority "normal" is a 400, not a silent default
    def test_priority_normal_is_loud(self):
        status, payload = self.call(base_body(priority="normal"))
        self.assertEqual(status, 400)
        self.assertIn("low, medium, high", payload["error"])
        self.assertEqual(self.fx.kanban.calls, [])

    # 7 — absent priority defaults to medium ("1"), asserted explicitly
    def test_priority_absent_defaults_to_medium(self):
        status, _ = self.call(base_body())
        self.assertEqual(status, 200)
        argv = self.fx.kanban.calls[0]["argv"]
        self.assertEqual(argv[argv.index("--priority") + 1], "1")

    # 8/9 — absolute path and a `..` segment are rejected
    def test_absolute_scope_path_rejected(self):
        status, payload = self.call(contract_body(scope={"allowed_paths": ["/etc"]}))
        self.assertEqual(status, 400)
        self.assertIn("allowed_paths", payload["error"])

    def test_dotdot_scope_path_rejected(self):
        status, payload = self.call(contract_body(scope={"allowed_paths": ["src/../../etc"]}))
        self.assertEqual(status, 400)
        self.assertIn("..", payload["error"])

    # 10 — forbidden prefixing allowed is a contradiction
    def test_forbidden_prefix_of_allowed_rejected(self):
        status, payload = self.call(contract_body(scope={
            "allowed_paths": ["src/app"], "forbidden_paths": ["src"]}))
        self.assertEqual(status, 400)
        self.assertIn("forbidden_paths", payload["error"])

    # 11 — risk high + worker hermes is refused citing policy
    def test_high_risk_hermes_refused(self):
        status, payload = self.call(contract_body(risk="high", worker="hermes", reviewer="claude"))
        self.assertEqual(status, 400)
        self.assertIn("policy", payload["error"])

    # 12/13 — unknown / undeclared domains are refused
    def test_unknown_domain_refused(self):
        status, payload = self.call(contract_body(domain="nope"))
        self.assertEqual(status, 400)
        self.assertIn("nope", payload["error"])

    def test_domain_on_project_without_domains_refused(self):
        body = contract_body(board="nodom", project="nodom", domain="ontology")
        status, payload = self.call(body)
        self.assertEqual(status, 400)
        self.assertIn("ontology", payload["error"])

    # 14 — 21 acceptance criteria hit the bound
    def test_acceptance_bound(self):
        status, payload = self.call(contract_body(acceptance=["criterion"] * 21))
        self.assertEqual(status, 400)
        self.assertIn("20", payload["error"])

    # 15 — 4001-char objective hits the bound
    def test_objective_bound(self):
        status, payload = self.call(contract_body(objective="x" * 4001))
        self.assertEqual(status, 400)
        self.assertIn("4000", payload["error"])

    # 16 — a shell-shaped objective is one literal argv element, no shell
    def test_objective_shell_fragment_stays_one_argument(self):
        status, _ = self.call(contract_body(objective='build; rm -rf /'))
        self.assertEqual(status, 200)
        argv = self.fx.kanban.calls[0]["argv"]
        self.assertIsInstance(argv, list)
        self.assertEqual(argv.count("--body"), 1)
        body = self.body_arg()
        self.assertIn("rm -rf", body)
        self.assertNotIn("rm", argv[:argv.index("--body")])

    # 17 — a non-zero kanban create surfaces the refusal verbatim, never retried
    def test_kanban_create_failure_surfaces_refusal(self):
        self.fx.kanban.rc = 1
        self.fx.kanban.stderr = "kanban: permission denied"
        status, payload = self.call(contract_body())
        self.assertEqual(status, 502)
        self.assertIn("permission denied", payload["error"])
        self.assertEqual(len(self.fx.kanban.calls), 1)

    # 18 — exit 0 without a task id raises, no fake success
    def test_zero_exit_without_task_id_raises(self):
        self.fx.kanban.rc = 0
        self.fx.kanban.stdout = "{}"
        status, payload = self.call(contract_body())
        self.assertEqual(status, 502)
        self.assertIn("no task id", payload["error"])

    # 19 — pre-existing task.json shapes still validate after the domain addition
    def test_existing_task_shapes_still_validate(self):
        reference = {
            "task_id": "t_001", "project": "beacon", "title": "Build the thing",
            "objective": "Add one small file", "acceptance": ["the feature exists"],
            "test_commands": ["true"], "risk": "low", "worker": "claude",
            "scope": {"allowed_paths": ["src"], "forbidden_paths": ["docker"]},
            "max_runtime_minutes": 5, "production_access": False,
            "memory": {"bank_id": "beacon", "recall": True, "retain_mode": "curated_task_summary"},
        }
        minimal = {"task_id": "t_002", "project": "fake", "title": "x",
                   "objective": "y", "acceptance": ["z"], "test_commands": [],
                   "risk": "low", "worker": "codex"}
        with_domain = dict(minimal, domain="ontology")
        for task in (reference, minimal, with_domain):
            self.assertEqual(validate_task_contract(task), [], task)

    # 20 — round trip: compose -> POST -> read back via the body reader
    def test_contract_round_trips_through_body(self):
        body = contract_body(acceptance=["widget built", "test passes"],
                             test_commands=["make test"])
        status, payload = self.call(body)
        self.assertEqual(status, 200)
        stored = self.body_arg()
        prose, brief = collectors.brief_from_body(stored)
        self.assertIsNotNone(brief)
        self.assertEqual(brief["objective"], "Build the widget")
        self.assertEqual(brief["acceptance"], ["widget built", "test passes"])
        self.assertEqual(brief["test_commands"], ["make test"])
        self.assertEqual(brief["risk"], "medium")
        self.assertEqual(brief["domain"], "ontology")


if __name__ == "__main__":
    unittest.main(verbosity=2)
