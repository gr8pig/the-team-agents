"""Offline unit tests for office chat, peer consults, meetings, inbound intake and scoped MCP."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
API_DIR = ROOT / "surface" / "api"
sys.path.insert(0, str(API_DIR))

import collectors  # noqa: E402
import office_chat  # noqa: E402
import team_api  # noqa: E402


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


worker_mod = _load_script("office-claude-worker")
mcp_mod = _load_script("office-tools-mcp")


class TestOfficeClaudeSystem(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.claude_dir = self.base / "claude-pro"
        self.claude_dir.mkdir(parents=True)
        self.cfg = collectors.Config(
            root=str(self.base),
            projects_path=str(ROOT / "projects.yaml"),
            profiles_source_dir=str(ROOT / "profiles"),
            profiles_dir=str(ROOT / "profiles"),
            chat_db=str(self.base / "state" / "office" / "office_chat.sqlite3"),
            ideas_db=str(self.base / "state" / "ideas" / "ideas.sqlite3"),
            claude_state_dir=str(self.claude_dir),
            office_daily_turns=10,
        )
        self.app = team_api.App(self.cfg)
        self.store = self.app.chat_store

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_personas_cover_the_whole_roster(self) -> None:
        code, res = self.app.dispatch("GET", "/office/personas", {}, None)
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        workers = res["workers"]
        self.assertEqual(len(workers), 25)
        for pid in ("lumen", "lumen-web", "lumen-marketing", "lumen-outreach", "outreach:prospector", "outreach:outreach"):
            self.assertIn(pid, workers)
        self.assertTrue(workers["lumen"]["has_soul"])
        self.assertTrue(workers["lumen"]["has_skills_doc"])
        self.assertIn("squad-lead", workers["lumen"]["focus_tags"])
        self.assertEqual(res["squads"]["lumen"]["lead"], "lumen")

    def test_chat_thread_lifecycle_and_recommendations(self) -> None:
        code, res = self.app.dispatch("POST", "/office/threads/lumen", {}, {"text": "What should we tell the client today?"})
        self.assertEqual(code, 202)
        self.assertTrue(res["ok"])

        # Duplicate concurrent turn is rejected with 409
        code2, _ = self.app.dispatch("POST", "/office/threads/lumen", {}, {"text": "Second msg"})
        self.assertEqual(code2, 409)

        def fake_runner(prompt, **kwargs):
            self.assertIn("Lumen Delivery Lead", prompt)
            reply = (
                "Here is my recommendation.\n\n"
                '```json\n{"recommendations":[{"category":"stakeholder","title":"Send launch milestones","rationale":"Keeps launch aligned","next_step":"Approve draft reply"}]}\n```'
            )
            return 0, json.dumps({"result": reply, "model": "claude-sonnet-4", "num_turns": 2}), ""

        out = worker_mod.process_one_turn(
            self.store,
            profiles_dir=ROOT / "profiles",
            mcp_script=ROOT / "scripts" / "office-tools-mcp.py",
            guard_script=ROOT / "runners" / "lib" / "claude_subscription.py",
            api_url="http://127.0.0.1:8788",
            token_file="",
            runner_fn=fake_runner,
        )
        self.assertEqual(out["status"], "completed")

        code, thread = self.app.dispatch("GET", "/office/threads/lumen", {}, None)
        self.assertEqual(code, 200)
        self.assertEqual(len(thread["messages"]), 2)
        self.assertEqual(thread["messages"][1]["from"], "lumen")
        self.assertNotIn("```json", thread["messages"][1]["text"])

        code, recs = self.app.dispatch("GET", "/office/recommendations", {"project": "lumen"}, None)
        self.assertEqual(code, 200)
        self.assertEqual(len(recs["recommendations"]), 1)
        self.assertEqual(recs["recommendations"][0]["title"], "Send launch milestones")

    def test_peer_consult_and_boardroom_meeting(self) -> None:
        code, created = self.app.dispatch(
            "POST",
            "/office/meetings",
            {},
            {"kind": "meeting", "participants": ["lumen", "quill"], "topic": "Sharpen the home page headline", "synthesize_by": "chief"},
        )
        self.assertEqual(code, 202)
        mtg_id = created["meeting_id"]
        self.assertEqual(len(created["turn_ids"]), 3)  # 2 participants + chief synthesis

        replies = [
            "Focus the headline on what the reader can do.",
            "Dissent: lead with the story first, then the proof.",
            "Synthesis: combine a clear promise with one proof point.",
        ]
        for expected in replies:
            out = worker_mod.process_one_turn(
                self.store,
                profiles_dir=ROOT / "profiles",
                mcp_script=ROOT / "scripts" / "office-tools-mcp.py",
                guard_script=ROOT / "runners" / "lib" / "claude_subscription.py",
                api_url="http://127.0.0.1:8788",
                token_file="",
                runner_fn=lambda _p, text=expected, **_kw: (0, json.dumps({"result": text}), ""),
            )
            self.assertEqual(out["status"], "completed")

        code, detail = self.app.dispatch("GET", f"/office/meetings/{mtg_id}", {}, None)
        self.assertEqual(code, 200)
        mtg = detail["meeting"]
        self.assertEqual(mtg["status"], "completed")
        self.assertEqual(len(mtg["entries"]), 4)  # brief + 2 contributions + synthesis
        self.assertTrue(mtg["entries"][2]["dissent"])
        self.assertEqual(mtg["entries"][3]["role"], "synthesis")

    def test_intake_api_idempotency_triage_and_squad(self) -> None:
        item = {"external_id": "msg-1", "thread_id": "t1", "project": "lumen", "sender": "client@example.com",
                "subject": "Website copy feedback", "body_excerpt": "Please update the contact page copy."}
        code, first = self.app.dispatch("POST", "/office/intake", {}, item)
        self.assertEqual(code, 201)
        code, again = self.app.dispatch("POST", "/office/intake", {}, item)
        self.assertEqual(code, 200)
        self.assertEqual(again["id"], first["id"])

        triage_json = json.dumps({
            "summary": "The client asked for contact page copy updates.",
            "draft_reply": "Thanks for the notes. We will update the copy this week.",
            "actions": [{"title": "Update the contact page copy", "category": "stakeholder", "rationale": "Requested", "next_step": "Edit the page"}],
        })
        out = worker_mod.process_one_turn(
            self.store,
            profiles_dir=ROOT / "profiles",
            mcp_script=ROOT / "scripts" / "office-tools-mcp.py",
            guard_script=ROOT / "runners" / "lib" / "claude_subscription.py",
            api_url="http://127.0.0.1:8788",
            token_file="",
            runner_fn=lambda _p, **_kw: (0, json.dumps({"result": f"Triaged.\n```json\n{triage_json}\n```"}), ""),
        )
        self.assertEqual(out["status"], "completed")
        triaged = self.store.list_intake(project="lumen")["items"][0]
        self.assertEqual(triaged["status"], "triaged")
        self.assertIn("Thanks for the notes", triaged["draft_reply"])
        self.assertEqual(len(triaged["recommended_actions"]), 1)
        # A project with a squad in the roster mobilizes it automatically.
        self.assertTrue(triaged["squad_meeting_id"])
        squad = self.store.get_meeting(triaged["squad_meeting_id"])["meeting"]
        self.assertEqual(squad["kind"], "squad")
        self.assertEqual(squad["participants"], ["lumen-web", "lumen-marketing", "lumen-outreach"])
        self.assertEqual(squad["synthesize_by"], "lumen")

    def test_intake_needs_a_project_and_has_no_squad_without_one_in_the_roster(self) -> None:
        item = {"external_id": "msg-2", "sender": "client@example.com", "subject": "Hello"}
        code, res = self.app.dispatch("POST", "/office/intake", {}, item)
        self.assertEqual(code, 400)
        self.assertFalse(res["ok"])
        code, res = self.app.dispatch("POST", "/office/intake", {}, {**item, "project": "harbor"})
        self.assertEqual(code, 201)
        mob = self.store.mobilize_intake_squad(res["id"])
        meeting = self.store.get_meeting(mob["meeting_id"])["meeting"]
        self.assertEqual(meeting["participants"], ["harbor", "chief"])

    def test_claude_hold_stops_worker_fail_closed(self) -> None:
        self.store.post_founder_message("chief", "Status?")
        (self.claude_dir / "hold.json").write_text(json.dumps({"reason": "subscription_limit"}))
        out = worker_mod.process_one_turn(
            self.store,
            profiles_dir=ROOT / "profiles",
            mcp_script=ROOT / "scripts" / "office-tools-mcp.py",
            guard_script=ROOT / "runners" / "lib" / "claude_subscription.py",
            api_url="http://127.0.0.1:8788",
            token_file="",
            runner_fn=lambda *_a, **_kw: self.fail("should never invoke claude while held"),
        )
        self.assertEqual(out["status"], "held")

    def test_mcp_project_and_depth_boundaries(self) -> None:
        fake_repo = self.base / "repo-harbor"
        fake_repo.mkdir()
        (fake_repo / "README.md").write_text("hello prop")
        (fake_repo / ".env").write_text("SECRET=123")
        old_env = dict(os.environ)
        try:
            os.environ["OFFICE_MCP_PROFILE"] = "harbor"
            os.environ["OFFICE_MCP_PROJECT"] = "harbor"
            os.environ["OFFICE_MCP_REPOS_JSON"] = json.dumps({"harbor": str(fake_repo), "beacon": str(fake_repo)})
            os.environ["OFFICE_MCP_DEPTH"] = "1"
            # Cross-project blocked
            r1 = mcp_mod.call_tool("git_inspect", {"project": "beacon", "action": "read_file", "path": "README.md"})
            self.assertFalse(r1["ok"])
            # Secret file blocked
            r2 = mcp_mod.call_tool("git_inspect", {"project": "harbor", "action": "read_file", "path": ".env"})
            self.assertFalse(r2["ok"])
            # Own non-secret file allowed
            r3 = mcp_mod.call_tool("git_inspect", {"project": "harbor", "action": "read_file", "path": "README.md"})
            self.assertTrue(r3["ok"])
            self.assertIn("hello prop", r3["content"])
            # Depth-1 peer consult blocked
            r4 = mcp_mod.call_tool("consult_colleague", {"colleague": "chief", "topic": "loop"})
            self.assertFalse(r4["ok"])
            # Unauthorized/unconfigured GitHub repo returns clean error without invoking gh
            os.environ["OFFICE_MCP_GH_REPOS_JSON"] = json.dumps({})
            r5 = mcp_mod.call_tool("github_inspect", {"project": "harbor", "action": "prs"})
            self.assertFalse(r5["ok"])
            self.assertIn("no GitHub repository configured", r5["error"])
            # Missing repo returns clean error without invoking git
            os.environ["OFFICE_MCP_REPOS_JSON"] = json.dumps({})
            r6 = mcp_mod.call_tool("git_inspect", {"project": "harbor", "action": "status"})
            self.assertFalse(r6["ok"])
            self.assertIn("no local repository mirror configured", r6["error"])
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def test_mcp_tool_specs_and_worker_diagnostics(self) -> None:
        specs = {s["name"]: s for s in mcp_mod.tool_specs()}
        draft_props = specs["create_task_draft"]["inputSchema"]["properties"]
        for field in ("objective", "acceptance", "risk", "title", "body"):
            self.assertIn(field, draft_props)
        self.assertIn("get_intake", specs)
        for name in worker_mod.ALLOWED_MCP_TOOLS.split(","):
            self.assertIn(name.rsplit("__", 1)[1], specs)
        git_actions = specs["git_inspect"]["inputSchema"]["properties"]["action"]["enum"]
        self.assertIn("show", git_actions)
        self.assertIn("branches", git_actions)
        self.assertIsNotNone(team_api.ASSIGNEE_RE.fullmatch("outreach:prospector"))
        self.assertIn("outreach:prospector", self.app._known_profiles())

        # Worker preserves Claude JSON subtype/errors when text is empty
        self.store.post_founder_message("lumen-web", "Check site")
        out = worker_mod.process_one_turn(
            self.store,
            profiles_dir=ROOT / "profiles",
            mcp_script=ROOT / "scripts" / "office-tools-mcp.py",
            guard_script=ROOT / "runners" / "lib" / "claude_subscription.py",
            api_url="http://127.0.0.1:8788",
            token_file="",
            runner_fn=lambda _p, **_kw: (0, json.dumps({"subtype": "error_max_turns", "num_turns": 16, "is_error": True, "result": ""}), ""),
        )
        self.assertEqual(out["status"], "failed")
        self.assertIn("error_max_turns", out["error"])

    def test_floor_cycle_prompt_uses_the_roster_configuration(self) -> None:
        personas = office_chat.load_personas(str(ROOT / "profiles"))
        floor = personas["floors"]["tidal"]
        self.assertEqual(floor["lead"], "tidal")
        created = self.store.create_meeting(
            kind="meeting", title="Tidal cycle", topic="One question", participants=floor["cycle_order"],
            synthesize_by=floor["lead"], extra_context={"desk_cycle": "plan", "project": "tidal"},
            valid_profiles=set(personas["workers"]),
        )
        prompts: list[str] = []

        def fake_runner(prompt, **_kw):
            prompts.append(prompt)
            return 0, json.dumps({"result": "Seat contribution."}), ""

        for _ in created["turn_ids"]:
            worker_mod.process_one_turn(
                self.store, profiles_dir=ROOT / "profiles", mcp_script=ROOT / "scripts" / "office-tools-mcp.py",
                guard_script=ROOT / "runners" / "lib" / "claude_subscription.py", api_url="", token_file="",
                runner_fn=fake_runner,
            )
        self.assertIn(floor["seat_briefs"]["tidal-research"], prompts[0])
        self.assertIn(floor["mission"], prompts[0])
        self.assertIn("ADOPT, DROP or CARRY", prompts[-1])


if __name__ == "__main__":
    unittest.main()
