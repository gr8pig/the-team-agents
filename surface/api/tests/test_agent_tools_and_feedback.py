"""Offline integration checks for profile capabilities and task feedback."""
from __future__ import annotations

from contextlib import closing
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collectors
from team_api import App


INVENTORY = """Built-in toolsets (cli):
  ✓ enabled  web  🔍 Web Search & Scraping
  ✓ enabled  browser  🌐 Browser Automation
  ✗ disabled  kanban  📌 Kanban
Plugin toolsets (cli):
  ✗ disabled  a2a  🔌 A2A
MCP tools (cli):
  ✓ enabled  github:create_issue  Create issue
"""


class AgentToolsAndFeedbackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "profiles" / "harbor").mkdir(parents=True)
        for board in ("alpha", "beta"):
            path = self.root / "boards" / board / "kanban.db"
            path.parent.mkdir(parents=True)
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.executescript("""
                    CREATE TABLE tasks (id TEXT, title TEXT, body TEXT, status TEXT,
                        assignee TEXT, branch_name TEXT, project_id TEXT, result TEXT);
                    CREATE TABLE task_comments (id INTEGER PRIMARY KEY, task_id TEXT,
                        author TEXT, body TEXT, created_at INTEGER);
                    CREATE TABLE task_events (task_id TEXT, created_at TEXT);
                """)
                conn.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?)", (
                    "t_fixture", board + " task", "Original instructions", "blocked",
                    "harbor", "codex/fixture", "harbor", "Result for " + board))
                conn.execute("INSERT INTO task_comments VALUES (1,?,?,?,?)", (
                    "t_fixture", "harbor", "Question for " + board, "2026-10-13T12:00:00Z"))
                conn.execute("INSERT INTO task_events VALUES (?,?)", (
                    "t_fixture", "2026-10-13T12:10:00Z"))
        self.calls = []
        self.rc = 0
        self.output = INVENTORY
        self.cfg = collectors.Config(root=str(self.root), profiles_dir=str(self.root / "profiles"),
                                     kanban_dir=str(self.root / "boards"), token="fixture-token")
        self.app = App(self.cfg, collectors.Env(cmd=self.command))

    def tearDown(self):
        self.tmp.cleanup()

    def command(self, argv, timeout=5, cwd=None):
        self.calls.append((argv, timeout))
        if self.rc:
            return self.rc, "", "refused sk-secretfixture"
        if "tools" in argv:
            return 0, self.output, ""
        board = argv[3].split("=", 1)[1]
        with closing(sqlite3.connect(self.root / "boards" / board / "kanban.db")) as conn, conn:
            conn.execute("INSERT INTO task_comments(task_id,author,body,created_at) VALUES (?,?,?,?)",
                         (argv[-3], "founder", argv[-1], collectors.now_iso()))
        return 0, "Comment added", ""

    def request(self, method, path, body=None, query=None):
        return self.app.dispatch(method, path, query or {}, body)

    def test_native_task_fields_and_board_isolation(self):
        status, data = self.request("GET", "/tasks/alpha/t_fixture")
        self.assertEqual(status, 200)
        self.assertEqual(data["task"]["branch"], "codex/fixture")
        self.assertEqual(data["task"]["project"], "harbor")
        self.assertEqual(data["task"]["updated_at"], "2026-10-13T12:10:00Z")
        self.assertEqual(data["comments"][0]["text"], "Question for alpha")
        self.assertEqual(data["result"], "Result for alpha")
        self.assertTrue(data["comments_supported"])
        self.assertEqual(self.calls, [])

    def test_feedback_roundtrip_uses_one_argv_call(self):
        text = '--flag $(touch /tmp/never) `echo nothing`\nSecond line'
        status, data = self.request("POST", "/tasks/alpha/t_fixture/comments", {"text": text})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(len(self.calls), 1)
        argv, timeout = self.calls[0]
        self.assertEqual(argv, ["docker", "exec", "-e", "HERMES_KANBAN_BOARD=alpha",
                               "hermes-control", "hermes", "kanban", "comment", "--author",
                               "founder", "t_fixture", "--", text])
        self.assertEqual(timeout, collectors.POST_TIMEOUT)
        _, detail = self.request("GET", "/tasks/alpha/t_fixture")
        self.assertEqual(detail["comments"][-1]["text"], text)
        self.assertEqual(detail["comments"][-1]["author"], "founder")
        _, other = self.request("GET", "/tasks/beta/t_fixture")
        self.assertEqual(len(other["comments"]), 1)

    def test_native_unix_timestamps_are_iso_text_for_browser_dates(self):
        with closing(sqlite3.connect(self.root / "boards/alpha/kanban.db")) as conn, conn:
            conn.execute("ALTER TABLE tasks ADD COLUMN created_at INTEGER")
            conn.execute("ALTER TABLE tasks ADD COLUMN priority INTEGER")
            conn.execute("UPDATE tasks SET priority=0")
            conn.execute("UPDATE tasks SET created_at=1789672186")
            conn.execute("UPDATE task_events SET created_at=1789672378")
            conn.execute("UPDATE task_comments SET created_at=1789672214")
        _, data = self.request("GET", "/tasks/alpha/t_fixture")
        self.assertEqual(data["task"]["created_at"], "2026-09-17T19:09:46Z")
        self.assertEqual(data["task"]["priority"], "low")
        self.assertEqual(data["task"]["updated_at"], "2026-09-17T19:12:58Z")
        self.assertEqual(data["task"]["last_event"], "2026-09-17T19:12:58Z")
        self.assertEqual(data["comments"][0]["created_at"], "2026-09-17T19:10:14Z")
        self.assertEqual(collectors._kanban_time("1789672186"), "2026-09-17T19:09:46Z")
        self.assertIsNone(collectors._kanban_time(float('inf')))

    def test_bad_feedback_never_writes(self):
        for body in (None, {}, {"text": ""}, {"text": " "}, {"text": 42},
                     {"text": "x" * 4001}, {"text": "a\x00b"}, {"text": "ok", "author": "chief"}):
            status, _ = self.request("POST", "/tasks/alpha/t_fixture/comments", body)
            self.assertEqual(status, 400, body)
        self.assertEqual(self.calls, [])

    def test_unknown_task_and_board_refuse_before_cli(self):
        for path in ("/tasks/missing/t_fixture", "/tasks/alpha/t_missing"):
            self.assertEqual(self.request("GET", path)[0], 404)
            self.assertEqual(self.request("POST", path + "/comments", {"text": "hello"})[0], 404)
        self.assertEqual(self.calls, [])

    def test_refusal_is_redacted_and_not_retried(self):
        self.rc = 1
        status, data = self.request("POST", "/tasks/alpha/t_fixture/comments", {"text": "Keep this draft"})
        self.assertEqual(status, 502)
        self.assertIn("refused [redacted]", data["error"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.request("GET", "/tasks/alpha/t_fixture")[1]["comments"]), 1)

    def test_read_content_is_redacted(self):
        with closing(sqlite3.connect(self.root / "boards/alpha/kanban.db")) as conn, conn:
            conn.execute("UPDATE task_comments SET body='Bearer fixturesecret123'")
            conn.execute("UPDATE tasks SET result='sk-secretfixture'")
        _, data = self.request("GET", "/tasks/alpha/t_fixture")
        self.assertEqual(data["comments"][0]["text"], "[redacted]")
        self.assertEqual(data["result"], "[redacted]")

    def test_comment_limit_keeps_recent_comments_in_order(self):
        with closing(sqlite3.connect(self.root / "boards/alpha/kanban.db")) as conn, conn:
            conn.executemany("INSERT INTO task_comments(task_id,author,body) VALUES (?,?,?)",
                             [("t_fixture", "founder", str(n)) for n in range(105)])
        _, data = self.request("GET", "/tasks/alpha/t_fixture")
        self.assertTrue(data["comments_truncated"])
        self.assertEqual(len(data["comments"]), 100)
        self.assertEqual(data["comments"][0]["text"], "5")
        self.assertEqual(data["comments"][-1]["text"], "104")

    def test_legacy_board_feedback_is_explicitly_unavailable(self):
        with closing(sqlite3.connect(self.root / "boards/alpha/kanban.db")) as conn, conn:
            conn.execute("DROP TABLE task_comments")
        _, data = self.request("GET", "/tasks/alpha/t_fixture")
        self.assertFalse(data["comments_supported"])
        self.assertEqual(self.request("POST", "/tasks/alpha/t_fixture/comments", {"text": "hi"})[0], 409)
        self.assertEqual(self.calls, [])

    def test_capability_inventory_reports_config_not_runtime(self):
        status, data = self.request("GET", "/capabilities", query={"profile": "harbor"})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertFalse(data["runtime_verified"])
        self.assertFalse(data["degraded"])
        by_id = {tool["id"]: tool for tool in data["tools"]}
        self.assertTrue(by_id["browser"]["enabled"])
        self.assertFalse(by_id["kanban"]["enabled"])
        self.assertEqual(by_id["kanban"]["label"], "Kanban")
        self.assertEqual(by_id["a2a"]["group"], "plugin")
        self.assertEqual(by_id["github:create_issue"]["group"], "mcp")
        self.assertEqual(self.calls[0][0], ["docker", "exec", "hermes-control", "hermes",
                                          "-p", "harbor", "tools", "list"])
        self.request("GET", "/capabilities", query={"profile": "harbor"})
        self.assertEqual(len(self.calls), 1)

    def test_bad_or_unknown_profile_never_invokes_cli(self):
        self.assertEqual(self.request("GET", "/capabilities")[0], 400)
        self.assertEqual(self.request("GET", "/capabilities", query={"profile": "../bad"})[0], 400)
        self.assertEqual(self.request("GET", "/capabilities", query={"profile": "unknown"})[0], 404)
        self.assertEqual(self.calls, [])

    def test_inventory_failure_and_unrecognised_output_are_not_empty_successes(self):
        self.output = "A new CLI format"
        _, data = self.request("GET", "/capabilities", query={"profile": "harbor"})
        self.assertFalse(data["ok"])
        self.assertTrue(data["degraded"])
        self.output = INVENTORY
        self.request("GET", "/capabilities", query={"profile": "harbor"})
        self.app._cache["capabilities:harbor"]["at"] = 0
        self.rc = 1
        _, data = self.request("GET", "/capabilities", query={"profile": "harbor"})
        self.assertTrue(data["stale"])
        self.assertTrue(data["degraded"])
        self.assertEqual(len(data["tools"]), 5)
        self.assertIn("[redacted]", data["error"])

    def test_write_and_read_verbs_stay_separate(self):
        self.assertEqual(self.request("POST", "/tasks/alpha/t_fixture", {"text": "hello"})[0], 405)
        self.assertEqual(self.request("GET", "/tasks/alpha/t_fixture/comments")[0], 405)
        self.assertFalse(self.app.authorized("tcp", {}))
        self.assertTrue(self.app.authorized("tcp", {"Authorization": "Bearer fixture-token"}))
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
