#!/usr/bin/env python3
"""Offline tests for the decision register + answer log (contract v1, surface/api §2-3).

Run: python3 surface/api/tests/test_decisions.py

Fully offline: a temp tree holds the register (decisions/<project>.json), the answer
log (state/decisions/<project>.jsonl), GATES.md and projects.yaml. Answers are recorded
only — nothing here executes a flag or clears a gate.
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
from team_api import App  # noqa: E402

REAL_LOG = team_api.log

GATES_MD = """# Human gates

| # | Gate | Why it is human | Clear it with | Status |
|---|---|---|---|---|
| G1 | Discord bot tokens | Requires your Discord account | Create apps | open |
| G2 | DeepSeek wallet top-up | Payment | top_up | closed |
"""

PROJECTS_YAML = """version: 1
projects:
  - id: harbor
    name: Harbor
    tagline: "Fixture project"
    status: active
    kind: product
    roots: []
    repo: {remote: null, default_branch: main}
    board: harbor
    bank: harbor
    profile: harbor
    runner: run-harbor
    links: []
    subprojects: []
"""

DEFAULT_GROUPS = [
    {"id": "product", "name": "Harbor product", "summary": "Product-level calls."},
    {"id": "project", "name": "Agent platform setup", "summary": "Platform setup calls."},
]


def make_item(item_id, group="product", kind="flag", answer_shape="yes_no",
              options=None, gate=None, blocking=True, domain="ops"):
    return {
        "id": item_id, "group": group, "kind": kind, "domain": domain,
        "title": f"Title for {item_id}", "question": f"Should we {item_id}?",
        "context": "Some factual context sentence.", "recommendation": None,
        "blocking": blocking, "source": "docs/x.md:1", "source_repo": "harbor",
        "doc_date": "2026-09-16", "answer_shape": answer_shape,
        "options": options if options is not None else [], "gate": gate,
    }


def default_items():
    return [
        make_item("outbound-mail-master-switch", gate="G1", blocking=True),
        make_item("pricing-model", kind="decision", answer_shape="choice",
                  options=["flat", "tiered", "usage"], gate=None, blocking=False),
        make_item("launch-date", kind="checklist", answer_shape="free_text",
                  gate="G2", blocking=None),
    ]


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def setUpModule():  # noqa: N802 - unittest hook
    team_api.log = lambda *args, **kwargs: None


def tearDownModule():  # noqa: N802 - unittest hook
    team_api.log = REAL_LOG


class DecisionsFixture:
    """A temp host tree holding the register, the answer log dir, GATES.md and the registry."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="the-team-decisions-")
        self.root = Path(self.tmp.name)
        write(self.root / "GATES.md", GATES_MD)
        write(self.root / "projects.yaml", PROJECTS_YAML)

    def write_register(self, project="harbor", items=None, groups=None,
                        as_of="2026-09-27",
                        note="Snapshot of pending owner decisions and flags. "
                             "Answers are recorded, never executed.",
                        raw_text=None, extra=None) -> Path:
        path = self.root / "decisions" / f"{project}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        if raw_text is not None:
            path.write_text(raw_text, encoding="utf-8")
            return path
        document = {
            "version": 1, "project": project, "as_of": as_of, "note": note,
            "groups": groups if groups is not None else DEFAULT_GROUPS,
            "items": items if items is not None else default_items(),
        }
        if extra:
            document.update(extra)
        path.write_text(json.dumps(document, indent=2), encoding="utf-8")
        return path

    def write_answers_raw(self, text: str, project: str = "harbor") -> Path:
        return write(self.root / "state" / "decisions" / f"{project}.jsonl", text)

    def config(self, **overrides) -> Config:
        root = str(self.root)
        values = {
            "root": root, "gates_path": str(self.root / "GATES.md"),
            "projects_path": str(self.root / "projects.yaml"),
            "runner_root": str(self.root / "ai-runners"),
            "hermes_data": str(self.root / "hermes" / "data"),
            "profiles_dir": str(self.root / "hermes" / "data" / "profiles"),
            "kanban_dir": str(self.root / "hermes" / "data" / "kanban"),
            "events_path": str(self.root / "state" / "events.jsonl"),
            "decisions_dir": str(self.root / "decisions"),
            "decisions_state_dir": str(self.root / "state" / "decisions"),
        }
        values.update(overrides)
        return Config(**values)

    def app(self, **overrides) -> App:
        return App(self.config(**overrides), Env())

    def close(self) -> None:
        self.tmp.cleanup()


class DecisionsConfigTest(unittest.TestCase):
    """collectors.Config: the two new fields, their env overrides and defaults."""

    def test_env_overrides(self):
        cfg = Config.from_env({"TEAM_DECISIONS_DIR": "/tmp/x/decisions",
                                "TEAM_DECISIONS_STATE_DIR": "/tmp/x/state/decisions"})
        self.assertEqual(cfg.decisions_dir, "/tmp/x/decisions")
        self.assertEqual(cfg.decisions_state_dir, "/tmp/x/state/decisions")

    def test_decisions_dir_falls_back_like_gates_path(self):
        # <root>/decisions does not exist under a bogus root, so it must fall back to
        # <repo>/decisions exactly the way gates_path falls back to <repo>/GATES.md.
        cfg = Config(root="/no-such-root-xyz-decisions-test")
        self.assertTrue(cfg.decisions_dir.endswith("/decisions"))
        self.assertNotIn("/no-such-root-xyz-decisions-test", cfg.decisions_dir)

    def test_decisions_state_dir_default_has_no_fallback(self):
        cfg = Config(root="/no-such-root-xyz-decisions-test")
        self.assertEqual(cfg.decisions_state_dir, "/no-such-root-xyz-decisions-test/state/decisions")

    def test_print_config_includes_both_paths(self):
        fixture = DecisionsFixture()
        self.addCleanup(fixture.close)
        cfg = fixture.config()
        self.assertIn("decisions_dir", cfg.__dict__)
        self.assertIn("decisions_state_dir", cfg.__dict__)


class DecisionsCollectorTest(unittest.TestCase):
    """collectors.decision_register / decision_answers / record_decision_answer directly."""

    def setUp(self):
        self.fx = DecisionsFixture()
        self.addCleanup(self.fx.close)

    def test_register_missing_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            collectors.decision_register(self.fx.config(), "harbor")

    def test_register_happy_path(self):
        self.fx.write_register()
        document = collectors.decision_register(self.fx.config(), "harbor")
        self.assertEqual(document["project"], "harbor")
        self.assertEqual(len(document["items"]), 3)

    def test_register_invalid_json_raises_runtime_error(self):
        self.fx.write_register(raw_text="{not valid json")
        with self.assertRaises(RuntimeError):
            collectors.decision_register(self.fx.config(), "harbor")

    def test_register_wrong_project_field_raises(self):
        self.fx.write_register(project="harbor", extra={"project": "other"})
        with self.assertRaises(RuntimeError):
            collectors.decision_register(self.fx.config(), "harbor")

    def test_register_missing_groups_raises(self):
        raw = json.dumps({"version": 1, "project": "harbor", "items": default_items()})
        self.fx.write_register(raw_text=raw)
        with self.assertRaises(RuntimeError):
            collectors.decision_register(self.fx.config(), "harbor")

    def test_register_duplicate_item_id_raises(self):
        items = default_items()
        items.append(dict(items[0]))
        self.fx.write_register(items=items)
        with self.assertRaises(RuntimeError):
            collectors.decision_register(self.fx.config(), "harbor")

    def test_register_unknown_group_raises(self):
        items = default_items()
        items[0]["group"] = "no-such-group"
        self.fx.write_register(items=items)
        with self.assertRaises(RuntimeError):
            collectors.decision_register(self.fx.config(), "harbor")

    def test_register_bad_kind_raises(self):
        items = default_items()
        items[0]["kind"] = "wish"
        self.fx.write_register(items=items)
        with self.assertRaises(RuntimeError):
            collectors.decision_register(self.fx.config(), "harbor")

    def test_register_choice_without_options_raises(self):
        items = [make_item("x", kind="decision", answer_shape="choice", options=[])]
        self.fx.write_register(items=items)
        with self.assertRaises(RuntimeError):
            collectors.decision_register(self.fx.config(), "harbor")

    def test_register_non_choice_with_options_raises(self):
        items = [make_item("x", answer_shape="yes_no", options=["a"])]
        self.fx.write_register(items=items)
        with self.assertRaises(RuntimeError):
            collectors.decision_register(self.fx.config(), "harbor")

    def test_answers_no_file_present_false(self):
        data = collectors.decision_answers(self.fx.config(), "harbor")
        self.assertEqual(data, {"path": data["path"], "present": False, "latest": {},
                                "counts": {}, "skipped_lines": 0})

    def test_answers_latest_wins_and_skips_corrupt_lines(self):
        self.fx.write_answers_raw(
            json.dumps({"item_id": "pricing-model", "choice": "yes", "ts": "1"}) + "\n"
            + "not-json-at-all\n"
            + json.dumps({"item_id": "pricing-model", "choice": "no", "ts": "2"}) + "\n"
            + json.dumps({"choice": "yes"}) + "\n"  # missing item_id
        )
        data = collectors.decision_answers(self.fx.config(), "harbor")
        self.assertEqual(data["skipped_lines"], 2)
        self.assertEqual(data["latest"]["pricing-model"]["choice"], "no")
        self.assertEqual(data["counts"]["pricing-model"], 2)

    def test_record_decision_answer_appends_and_creates_dir_mode(self):
        cfg = self.fx.config()
        record = {"answer_id": "a_abc123", "ts": "2026-09-27T00:00:00Z", "project": "harbor",
                  "item_id": "pricing-model", "choice": "yes", "option": None, "note": "",
                  "transport": "unix"}
        result = collectors.record_decision_answer(cfg, "harbor", record)
        self.assertIsNone(result["event_error"])
        state_dir = Path(cfg.decisions_state_dir)
        self.assertTrue(state_dir.is_dir())
        self.assertEqual(state_dir.stat().st_mode & 0o777, 0o750)
        lines = (state_dir / "harbor.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["choice"], "yes")
        events = Path(cfg.events_path).read_text().splitlines()
        self.assertEqual(len(events), 1)
        event = json.loads(events[0])
        self.assertEqual(event["type"], "decision.answered")
        self.assertNotIn("note", event)
        self.assertNotIn("option", event)

    def test_record_decision_answer_event_write_failure_does_not_raise(self):
        cfg = self.fx.config()
        # events_path points at a directory, so os.open(..., O_WRONLY) raises IsADirectoryError
        (Path(cfg.events_path)).mkdir(parents=True)
        record = {"answer_id": "a_def456", "ts": "2026-09-27T00:00:00Z", "project": "harbor",
                  "item_id": "pricing-model", "choice": "yes", "option": None, "note": "",
                  "transport": "unix"}
        result = collectors.record_decision_answer(cfg, "harbor", record)
        self.assertIsNotNone(result["event_error"])
        lines = (Path(cfg.decisions_state_dir) / "harbor.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 1)


class DecisionsApiTest(unittest.TestCase):
    """GET /decisions/{project} and POST /decisions/{project}/{item_id} via App.dispatch."""

    def setUp(self):
        self.fx = DecisionsFixture()
        self.addCleanup(self.fx.close)
        self.fx.write_register()
        self.app = self.fx.app()

    def call(self, method, path, body=None, query=None, app=None, transport="unix"):
        return (app or self.app).dispatch(method, path, query or {}, body, transport)

    # ---- GET

    def test_get_happy_path_counts_and_gate_overlay(self):
        status, payload = self.call("GET", "/decisions/harbor")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["project"], "harbor")
        self.assertEqual(payload["as_of"], "2026-09-27")
        self.assertFalse(payload["degraded"])
        self.assertEqual(payload["degraded_sources"], [])
        self.assertEqual(payload["skipped_lines"], 0)
        self.assertEqual(len(payload["groups"]), 2)
        self.assertEqual(len(payload["items"]), 3)
        by_id = {item["id"]: item for item in payload["items"]}
        self.assertEqual(by_id["outbound-mail-master-switch"]["gate_status"], "open")
        self.assertEqual(by_id["launch-date"]["gate_status"], "closed")
        self.assertIsNone(by_id["pricing-model"]["gate_status"])
        for item in payload["items"]:
            self.assertIsNone(item["answer"])
            self.assertEqual(item["answers_count"], 0)
        self.assertEqual(payload["counts"], {"total": 3, "blocking": 1, "answered": 0, "unanswered": 3})

    def test_get_unknown_project_404(self):
        status, payload = self.call("GET", "/decisions/no-such-project")
        self.assertEqual((status, payload), (404, {"ok": False, "error": "unknown project"}))

    def test_get_no_register_404(self):
        # "harbor" is a known project but has no register file written for it.
        fx = DecisionsFixture()
        self.addCleanup(fx.close)
        status, payload = fx.app().dispatch("GET", "/decisions/harbor", {}, None)
        self.assertEqual((status, payload), (404, {"ok": False, "error": "no decision register"}))

    def test_get_malformed_register_degraded(self):
        self.fx.write_register(raw_text="{not valid json")
        status, payload = self.call("GET", "/decisions/harbor")
        self.assertEqual((status, payload),
                         (200, {"ok": False, "error": "register unreadable", "degraded": True}))

    def test_get_gates_missing_gate_status_null_and_degraded(self):
        app = self.fx.app(gates_path=str(self.fx.root / "no-such-GATES.md"))
        status, payload = self.call("GET", "/decisions/harbor", app=app)
        self.assertEqual(status, 200)
        self.assertTrue(payload["degraded"])
        self.assertEqual(payload["degraded_sources"], ["gates"])
        for item in payload["items"]:
            self.assertIsNone(item["gate_status"])

    def test_get_corrupt_jsonl_line_skipped(self):
        self.fx.write_answers_raw(
            json.dumps({"item_id": "pricing-model", "answer_id": "a_1", "ts": "t",
                        "choice": "yes", "option": None, "note": ""}) + "\n"
            + "garbage-line-not-json\n"
        )
        status, payload = self.call("GET", "/decisions/harbor")
        self.assertEqual(status, 200)
        self.assertEqual(payload["skipped_lines"], 1)
        by_id = {item["id"]: item for item in payload["items"]}
        self.assertEqual(by_id["pricing-model"]["answer"]["choice"], "yes")

    def test_get_prefixed_paths(self):
        direct = self.call("GET", "/decisions/harbor")[1]
        direct.pop("ts")
        for prefix in ("/api/team", "/api/v1"):
            status, payload = self.call("GET", f"{prefix}/decisions/harbor")
            self.assertEqual(status, 200)
            payload.pop("ts")
            self.assertEqual(payload, direct)

    def test_get_to_item_route_is_405(self):
        status, payload = self.call("GET", "/decisions/harbor/pricing-model")
        self.assertEqual((status, payload), (405, {"ok": False, "error": "method not allowed"}))

    # ---- POST

    def test_post_each_choice(self):
        for choice in ("yes", "no", "rethink", "upgrade"):
            with self.subTest(choice=choice):
                status, payload = self.call(
                    "POST", "/decisions/harbor/outbound-mail-master-switch", {"choice": choice})
                self.assertEqual(status, 200)
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["answer"]["choice"], choice)

    def test_post_option_valid_and_invalid(self):
        status, payload = self.call(
            "POST", "/decisions/harbor/pricing-model", {"option": "flat"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["answer"]["option"], "flat")
        status, payload = self.call(
            "POST", "/decisions/harbor/pricing-model", {"option": "not-an-option"})
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])

    def test_post_note_too_long_refused(self):
        status, payload = self.call(
            "POST", "/decisions/harbor/launch-date", {"note": "x" * 2001})
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])

    def test_post_note_at_max_length_ok(self):
        status, payload = self.call(
            "POST", "/decisions/harbor/launch-date", {"note": "x" * 2000})
        self.assertEqual(status, 200)

    def test_post_note_is_stripped(self):
        status, payload = self.call(
            "POST", "/decisions/harbor/launch-date", {"note": "  hello there  "})
        self.assertEqual(status, 200)
        self.assertEqual(payload["answer"]["note"], "hello there")

    def test_post_note_allows_newline_and_tab(self):
        status, payload = self.call(
            "POST", "/decisions/harbor/launch-date", {"note": "line1\nline2\ttabbed"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["answer"]["note"], "line1\nline2\ttabbed")

    def test_post_note_control_chars_refused(self):
        status, payload = self.call(
            "POST", "/decisions/harbor/launch-date", {"note": "hello\x07world"})
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])

    def test_post_unknown_keys_refused(self):
        status, payload = self.call(
            "POST", "/decisions/harbor/outbound-mail-master-switch",
            {"choice": "yes", "bogus": 1})
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])

    def test_post_empty_answer_refused(self):
        for body in ({}, {"choice": None, "option": None, "note": ""}, {"note": "   "}):
            with self.subTest(body=body):
                status, payload = self.call(
                    "POST", "/decisions/harbor/outbound-mail-master-switch", body)
                self.assertEqual(status, 400, body)
                self.assertFalse(payload["ok"])

    def test_post_unknown_item_404(self):
        status, payload = self.call(
            "POST", "/decisions/harbor/no-such-item", {"choice": "yes"})
        self.assertEqual((status, payload), (404, {"ok": False, "error": "unknown item"}))

    def test_post_unknown_project_404(self):
        status, payload = self.call(
            "POST", "/decisions/no-such-project/x", {"choice": "yes"})
        self.assertEqual((status, payload), (404, {"ok": False, "error": "unknown project"}))

    def test_post_bad_body_type_400(self):
        status, payload = self.call(
            "POST", "/decisions/harbor/outbound-mail-master-switch", "not-an-object")
        self.assertEqual(status, 400)

    def test_post_choice_must_be_valid_enum(self):
        status, payload = self.call(
            "POST", "/decisions/harbor/outbound-mail-master-switch", {"choice": "maybe"})
        self.assertEqual(status, 400)

    def test_post_to_get_route_is_405(self):
        status, payload = self.call("POST", "/decisions/harbor", {"choice": "yes"})
        self.assertEqual((status, payload), (405, {"ok": False, "error": "method not allowed"}))

    def test_post_latest_answer_wins_and_answers_count(self):
        self.call("POST", "/decisions/harbor/pricing-model", {"option": "flat"})
        status, payload = self.call(
            "POST", "/decisions/harbor/pricing-model", {"option": "tiered"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["answers_count"], 2)
        get_status, get_payload = self.call("GET", "/decisions/harbor")
        by_id = {item["id"]: item for item in get_payload["items"]}
        self.assertEqual(by_id["pricing-model"]["answer"]["option"], "tiered")
        self.assertEqual(by_id["pricing-model"]["answers_count"], 2)

    def test_post_records_event_without_note(self):
        self.call("POST", "/decisions/harbor/launch-date", {"note": "a secret-ish note"})
        events = Path(self.app.cfg.events_path).read_text().splitlines()
        self.assertEqual(len(events), 1)
        event = json.loads(events[-1])
        self.assertEqual(event["type"], "decision.answered")
        self.assertEqual(event["project"], "harbor")
        self.assertEqual(event["item_id"], "launch-date")
        self.assertNotIn("note", event)
        self.assertNotIn("a secret-ish note", json.dumps(event))

    def test_post_events_write_failure_does_not_fail_the_post(self):
        # Make events_path a directory so the audit write raises, but the answer itself
        # must still succeed (fail-soft: a write failure on the *event* is not the
        # request's failure).
        events_path = Path(self.app.cfg.events_path)
        events_path.mkdir(parents=True)
        status, payload = self.call(
            "POST", "/decisions/harbor/outbound-mail-master-switch", {"choice": "yes"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        state_file = Path(self.app.cfg.decisions_state_dir) / "harbor.jsonl"
        self.assertEqual(len(state_file.read_text().splitlines()), 1)

    def test_post_prefixed_path_works(self):
        status, payload = self.call(
            "POST", "/api/team/decisions/harbor/outbound-mail-master-switch", {"choice": "no"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["answer"]["choice"], "no")

    def test_post_transport_recorded(self):
        for transport in ("unix", "tcp"):
            with self.subTest(transport=transport):
                fx = DecisionsFixture()
                self.addCleanup(fx.close)
                fx.write_register()
                app = fx.app()
                status, payload = app.dispatch(
                    "POST", "/decisions/harbor/outbound-mail-master-switch",
                    {}, {"choice": "yes"}, transport)
                self.assertEqual(status, 200)
                line = json.loads(
                    (Path(app.cfg.decisions_state_dir) / "harbor.jsonl")
                    .read_text().splitlines()[0])
                self.assertEqual(line["transport"], transport)


if __name__ == "__main__":
    unittest.main(verbosity=2)
