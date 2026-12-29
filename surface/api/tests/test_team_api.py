#!/usr/bin/env python3
"""Offline, fixture-driven unit tests for the-team-api.

Run: python3 surface/api/tests/test_team_api.py

No network, no docker, no real Hermes/Hindsight: the fixture builds a temp directory tree
(fake runs, fake kanban sqlite DB, fake GATES.md, fake /proc files) and injects a fake
``collectors.run_cmd`` plus a fake HTTP fetcher through ``collectors.Env``.
"""
from __future__ import annotations

import contextlib
import http.client
import io
import json
import socket
import sqlite3
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collectors  # noqa: E402
import team_api  # noqa: E402
from collectors import Config, Env  # noqa: E402
from team_api import App  # noqa: E402

TOKEN = "test-token-not-a-real-secret"
WALLET_KEY = "sk-test-not-a-real-key"
LOG_LINES = 500
REAL_LOG = team_api.log

GATES_MD = """# Human gates — the only things that need the founder

Everything else in this repo is expected to be automatable.

| # | Gate | Why it is human | Clear it with | Status |
|---|---|---|---|---|
| G1 | Discord bot tokens | Requires your Discord account | Create apps + copy tokens into `/srv/hermes/.env` | open |
| G2 | DeepSeek wallet top-up | Payment | `platform.deepseek.com/top_up` | closed |

Notes: G1 is not required for the platform to work.
"""

# Fixture registry: exercises the schema cases the real projects.yaml uses (flow mappings,
# flow sequences, quoted scalars, inline comments, null, a sub-project and a sibling).
PROJECTS_YAML = """version: 1
updated: 2026-09-17
projects:
  - id: fake
    name: Fake Project
    tagline: "Fixture project, quoted so the parser has to strip quotes"
    status: active
    kind: product
    roots: [/tmp/fake, "/tmp/fake two"]
    repo: {remote: "git@github.com:your-org/fake.git", default_branch: main}
    board: fake
    bank: codex
    profile: fake
    runner: run-fake
    ops_surface: true          # inline comments must be stripped
    links: [{name: Review deck, url: /review, note: fixture link}]
    subprojects: [fake-sub, fake-sib]
  - id: fake-sub
    name: Fake Sub
    tagline: "Sub-project of Fake Project"
    status: active
    kind: subproject
    parent: fake
    roots: []
    repo: {remote: null, default_branch: null}
    board: fake-sub
    bank: fake
    profile: fake-sub
    runner: null
    links: []
    subprojects: []
  - id: fake-sib
    name: Fake Sibling
    tagline: "Second sub-project of Fake Project"
    status: planned
    kind: subproject
    parent: fake
    roots: [/tmp/fake-sib]
    repo: {remote: null, default_branch: null}
    board: fake
    bank: beacon
    profile: fake-sib
    runner: null
    links: []
    subprojects: []
"""

REAL_PROJECTS = Path(__file__).resolve().parents[3] / "projects.yaml"
REGISTRY_KEYS = {"id", "name", "tagline", "status", "kind", "parent", "subprojects", "board",
                 "bank", "profile", "runner", "roots", "repo", "links", "ops_surface", "domains"}
ROLLUP_KEYS = {"open_tasks", "running_tasks", "runs_recent", "runs_failed", "bank_facts",
               "degraded_sources"}
REAL_PROJECT_IDS = ["harbor", "beacon", "ledger", "kiln", "lumen",
                    "quill", "almanac", "orbit", "tidal", "anvil"]


def setUpModule():  # noqa: N802 - unittest hook
    """Quiet the service logger; its own test checks the format."""
    team_api.log = lambda *args, **kwargs: None


def tearDownModule():  # noqa: N802 - unittest hook
    team_api.log = REAL_LOG


def iso(hours_ago: float) -> str:
    stamp = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class FakeEnv:
    """Stands in for ``collectors.run_cmd`` and ``collectors.http_get_json``."""

    def __init__(self, wallet_ok: bool = True, gateway_ok: bool = True, docker_ok: bool = True):
        self.calls: list = []
        self.http_calls: list = []
        self.wallet_headers: list = []
        self.wallet_ok, self.gateway_ok, self.docker_ok = wallet_ok, gateway_ok, docker_ok

    def cmd(self, argv, timeout=collectors.DOCKER_TIMEOUT, cwd=None):
        argv = list(argv)
        self.calls.append({"argv": argv, "timeout": timeout})
        if argv[:2] == ["docker", "ps"]:
            if not self.docker_ok:
                return 1, "", "Cannot connect to the Docker daemon"
            rows = [
                {"Names": "hermes-control", "Image": "nousresearch/hermes-agent:v2026.9.14",
                 "Status": "Up 2 hours (healthy)", "State": "running"},
                {"Names": "hindsight", "Image": "ghcr.io/vectorize-io/hindsight:0.10.0",
                 "Status": "Up 2 hours", "State": "running"},
            ]
            return 0, "".join(json.dumps(row) + "\n" for row in rows), ""
        if argv[:2] == ["docker", "exec"] and "hermes-control" in argv:
            if "gateway" in argv:
                if not self.gateway_ok:
                    return 1, "", "hermes: gateway list unavailable"
                return 0, json.dumps([{"name": "chief", "status": "running"},
                                      {"name": "beacon", "status": "stopped"}]), ""
            if "kanban" in argv:
                return 0, json.dumps({"ok": True, "task_id": "t_900"}) + "\n", ""
        if argv[0] in ("claude", "codex"):
            return 0, f"{argv[0]} 1.2.3 (fake)\n", ""
        return 1, "", f"unexpected command: {argv}"

    def http(self, url, headers=None, timeout=collectors.HTTP_TIMEOUT):
        self.http_calls.append(url)
        if "user/balance" in url:
            self.wallet_headers.append(headers or {})
            if not self.wallet_ok:
                raise RuntimeError("wallet: HTTP 503 Service Unavailable")
            return {"is_available": True,
                    "balance_infos": [{"currency": "USD", "total_balance": "9.89"}]}
        if url.endswith("/health"):
            return {"status": "healthy", "database": "connected"}
        if url.endswith("/version"):
            return {"api_version": "0.10.0"}
        if url.endswith("/v1/default/banks"):
            return {"banks": [{"bank_id": "codex", "fact_count": 16870, "last_document_at": iso(1)},
                              {"bank_id": "beacon", "fact_count": 2, "last_document_at": iso(100)}]}
        if url.endswith("/stats"):
            return {"total_documents": 337}
        raise RuntimeError(f"unexpected url: {url}")

    def env(self) -> Env:
        return Env(cmd=self.cmd, http=self.http)


class Fixture:
    """A temp host tree that looks enough like the VPS for every collector."""

    def __init__(self, gateway_ok: bool = True, docker_ok: bool = True):
        self.tmp = tempfile.TemporaryDirectory(prefix="the-team-api-")
        self.root = Path(self.tmp.name)
        self.fake = FakeEnv(gateway_ok=gateway_ok, docker_ok=docker_ok)
        self._build()

    def _build(self) -> None:
        root = self.root
        write(root / "GATES.md", GATES_MD)
        write(root / "projects.yaml", PROJECTS_YAML)
        write(root / "proc" / "loadavg", "0.10 0.20 0.30 1/200 4242\n")
        write(root / "proc" / "meminfo",
              "MemTotal: 16384000 kB\nMemFree: 1000000 kB\nMemAvailable: 8000000 kB\n")
        write(root / "state" / "events.jsonl", "".join(
            json.dumps({"ts": iso(i), "kind": "wave", "msg": f"event {i}"}) + "\n" for i in range(3)))

        runner = root / "ai-runners" / "fake"
        write(runner / "bin" / "agent-claude", "#!/bin/sh\n")
        write(runner / "bin" / "agent-codex", "#!/bin/sh\n")
        (runner / "repo" / ".git").mkdir(parents=True)
        run_dir = runner / "runs" / "t_001"
        write(run_dir / "state.json", json.dumps({
            "task_id": "t_001", "project": "fake", "state": "failed", "engine": "claude",
            "branch": "agent/fake/t_001-fixture", "worktree": str(runner / "worktrees" / "t_001"),
            "started_at": iso(2), "finished_at": iso(1.5), "exit_code": 1, "updated_at": iso(1.5)}))
        write(run_dir / "result.json", json.dumps({
            "task_id": "t_001", "project": "fake", "engine": "claude", "status": "failed",
            "summary": "fixture failure", "branch": "agent/fake/t_001-fixture", "commit": "deadbeef",
            "files_changed": ["src/a.py"], "tests": [], "warnings": [], "needs_human": True,
            "started_at": iso(2), "finished_at": iso(1.5), "duration_s": 12.5,
            "log_path": str(run_dir / "stdout.log"),
            "worktree": str(runner / "worktrees" / "t_001"), "pr_url": None, "memory_retained": False}))
        write(run_dir / "stdout.log", "".join(f"line {n}\n" for n in range(1, LOG_LINES + 1)))
        write(run_dir / "stderr.log", "boom\n")

        conn = sqlite3.connect(str(write(root / "hermes" / "data" / "kanban" / "fake.db", "")))
        conn.executescript("""
            CREATE TABLE tasks (
              id TEXT PRIMARY KEY, title TEXT, status TEXT, assignee TEXT, priority TEXT,
              branch TEXT, project TEXT, created_at TEXT, updated_at TEXT, body TEXT);
            CREATE TABLE events (id INTEGER PRIMARY KEY, task_id TEXT, kind TEXT, created_at TEXT);
            INSERT INTO tasks VALUES ('t_001','Fixture task one','running','beacon','high',
              'agent/beacon/t_001-fixture','beacon','2026-09-17T10:00:00Z','2026-09-17T10:05:00Z','body one');
            INSERT INTO tasks VALUES ('t_002','Fixture task two','blocked','harbor','low',
              NULL,'harbor','2026-09-17T09:00:00Z','2026-09-17T09:30:00Z','body two');
            INSERT INTO events VALUES (1,'t_001','status','2026-09-17T10:04:00Z');
            INSERT INTO events VALUES (2,'t_001','note','2026-09-17T10:05:00Z');
        """)
        conn.commit()
        conn.close()

        profiles = root / "hermes" / "data" / "profiles"
        write(profiles / "chief" / "profile.json", json.dumps(
            {"description": "Portfolio coordinator", "bank": "codex", "gateway": "running"}))
        write(profiles / "beacon" / "SOUL.md",
              "# Beacon profile\n\nOwns the Beacon platform end to end.\n\n"
              "- **Hindsight bank: `beacon`** (verbatim mapping).\n")
        write(profiles / "ops-readonly" / "SOUL.md",
              "# Ops Observability Agent (read-only)\n\nYou read and report drift.\n\n"
              "- **Hindsight recall-only across `codex` and `beacon`** (verbatim mapping).\n")

    def config(self, **overrides) -> Config:
        root = str(self.root)
        values = {
            "root": root, "gates_path": str(self.root / "GATES.md"),
            "runner_root": str(self.root / "ai-runners"),
            "hermes_data": str(self.root / "hermes" / "data"),
            "profiles_dir": str(self.root / "hermes" / "data" / "profiles"),
            "kanban_dir": str(self.root / "hermes" / "data" / "kanban"),
            "events_path": str(self.root / "state" / "events.jsonl"),
            "proc_loadavg": str(self.root / "proc" / "loadavg"),
            "proc_meminfo": str(self.root / "proc" / "meminfo"),
            "disk_path": root, "hindsight_url": "http://127.0.0.1:8888",
            "unix_path": str(self.root / "team.sock"), "port": 0, "token": TOKEN,
            "deepseek_api_key": WALLET_KEY,
        }
        values.update(overrides)
        return Config(**values)

    def app(self, **overrides) -> App:
        return App(self.config(**overrides), self.fake.env())

    def close(self) -> None:
        self.tmp.cleanup()


class UnixHTTPConnection(http.client.HTTPConnection):
    """Minimal HTTP client over a unix socket, so the socket transport is really exercised."""

    def __init__(self, socket_path: str):
        super().__init__("localhost")
        self.socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(5)
        sock.connect(self.socket_path)
        self.sock = sock


def http_call(make_connection, method: str, path: str, body=None, token: str = "", raw: bytes = None):
    conn = make_connection()
    headers, payload = {}, None
    if body is not None:
        payload = json.dumps(body).encode()
    if raw is not None:
        payload = raw
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    conn.request(method, path, body=payload, headers=headers)
    response = conn.getresponse()
    data = response.read()
    conn.close()
    try:
        parsed = json.loads(data) if data else {}
    except json.JSONDecodeError:
        parsed = {"raw": data.decode("utf-8", "replace")}
    return response.status, parsed


def scrub_health(body: dict) -> dict:
    """Drop the volatile parts (timestamps, per-probe durations) before comparing payloads."""
    body = dict(body)
    body.pop("ts", None)
    body["checks"] = {name: {key: value for key, value in check.items() if key != "ms"}
                      for name, check in body.get("checks", {}).items()}
    return body


def settle(body: dict) -> dict:
    """Drop the request timestamp before comparing two otherwise identical payloads."""
    body = dict(body)
    body.pop("ts", None)
    return body


class ApiTestCase(unittest.TestCase):
    """Shared fixture: dispatch in-process, or serve for real over both transports."""

    gateway_ok = True
    docker_ok = True

    def setUp(self) -> None:
        self.fixture = Fixture(gateway_ok=self.gateway_ok, docker_ok=self.docker_ok)
        self.addCleanup(self.fixture.close)
        self.app = self.fixture.app()
        self.socket_path = str(self.fixture.root / "team.sock")

    def call(self, method: str, path: str, body=None, query: dict = None, app: App = None):
        return (app or self.app).dispatch(method, path, query or {}, body)

    @contextlib.contextmanager
    def servers(self):
        """Both transports live, sharing one App instance (the shared-router proof)."""
        cfg = self.fixture.config(unix_path=self.socket_path)
        app = self.fixture.app()
        tcp, unix = team_api.build_tcp(cfg, app), team_api.build_unix(cfg, app)
        for server in (tcp, unix):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield tcp, unix, app
        finally:
            for server in (tcp, unix):
                server.shutdown()
                server.server_close()

    def tcp(self, tcp):
        return lambda: http.client.HTTPConnection("127.0.0.1", tcp.server_address[1], timeout=5)

    def unix(self):
        return lambda: UnixHTTPConnection(self.socket_path)


class TestHealth(ApiTestCase):
    def test_health_ok_with_all_fake_checks(self):
        """Requirement 1."""
        status, payload = self.call("GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["status"], "ok")
        for name, check in payload["checks"].items():
            self.assertTrue(check["ok"], f"check {name} failed: {check}")
            self.assertIn("ms", check)
        self.assertEqual(payload["checks"]["docker"]["containers"], 2)
        self.assertEqual(payload["checks"]["hindsight"]["status"], "healthy")
        self.assertEqual(payload["checks"]["kanban"]["boards"], 1)
        self.assertEqual(payload["checks"]["gates"]["rows"], 2)
        self.assertEqual(payload["checks"]["gates"]["open"], 1)
        self.assertTrue(any(call["argv"][:2] == ["docker", "ps"] for call in self.fixture.fake.calls))

    def test_health_degraded_when_a_probe_fails(self):
        self.fixture.fake.docker_ok = False
        status, payload = self.call("GET", "/health", app=self.fixture.app())
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "degraded")
        self.assertFalse(payload["checks"]["docker"]["ok"])


class TestOverview(ApiTestCase):
    def test_overview_counts_and_wallet_degradation(self):
        """Requirement 2: a failing wallet collector degrades, it never 500s."""
        self.fixture.fake.wallet_ok = False
        status, payload = self.call("GET", "/overview")
        self.assertEqual(status, 200)
        self.assertTrue(payload["degraded"])
        self.assertIn("wallet", payload["degraded_sources"])
        self.assertFalse(payload["wallet"]["ok"])
        self.assertIn("503", payload["wallet"]["error"])
        self.assertTrue(payload["docker"]["ok"])
        self.assertTrue(payload["hindsight"]["ok"])
        self.assertEqual(payload["host"]["load1"], 0.1)
        self.assertEqual(payload["host"]["mem_total_bytes"], 16384000 * 1024)
        self.assertGreater(payload["host"]["disk_total_bytes"], 0)
        self.assertEqual(payload["hindsight"]["facts_total"], 16872)
        self.assertEqual(payload["hindsight"]["banks"], 2)
        self.assertEqual(payload["counts"], {
            "profiles": 3, "tasks_open": 2, "tasks_running": 1, "tasks_blocked": 1,
            "runs_failed_24h": 1, "gates_open": 1})

    def test_overview_serves_stale_cache_and_hides_the_key(self):
        status, payload = self.call("GET", "/overview")
        self.assertFalse(payload["degraded"])
        wallet = payload["wallet"]["deepseek"]
        self.assertEqual((wallet["balance"], wallet["currency"], wallet["available"]), (9.89, "USD", True))
        self.assertNotIn(WALLET_KEY, json.dumps(payload))
        self.assertEqual(self.fixture.fake.wallet_headers[0]["Authorization"], f"Bearer {WALLET_KEY}")
        with self.app._lock:  # age the wallet entry past its 300 s TTL (test-only)
            self.app._cache["wallet"]["at"] -= 301
        self.fixture.fake.wallet_ok = False
        before = len([url for url in self.fixture.fake.http_calls if "user/balance" in url])
        status, payload = self.call("GET", "/overview")
        self.assertEqual(status, 200)
        self.assertTrue(payload["wallet"]["ok"])
        self.assertTrue(payload["wallet"]["stale"])
        self.assertEqual(payload["wallet"]["deepseek"]["balance"], 9.89)
        after = len([url for url in self.fixture.fake.http_calls if "user/balance" in url])
        self.assertEqual(after - before, 1, "the failed refresh must be attempted exactly once")
        self.assertIn("wallet", payload["degraded_sources"])


class TestTeam(ApiTestCase):
    def test_roster(self):
        status, payload = self.call("GET", "/team")
        self.assertEqual(status, 200)
        profiles = {row["name"]: row for row in payload["profiles"]}
        self.assertEqual(set(profiles), {"chief", "beacon", "ops-readonly"})
        self.assertEqual(profiles["chief"]["bank"], "codex")
        self.assertTrue(profiles["chief"]["gateway_running"])
        self.assertFalse(profiles["beacon"]["gateway_running"])
        self.assertEqual(profiles["beacon"]["bank"], "beacon")
        self.assertIn("Beacon platform", profiles["beacon"]["description"])
        self.assertEqual(profiles["ops-readonly"]["bank"], "codex+beacon")
        self.assertEqual(payload["runners"][0]["user"], "run-fake")
        self.assertTrue(payload["runners"][0]["repo_present"])
        self.assertTrue(payload["runners"][0]["engine_claude"])
        self.assertEqual(payload["engines"]["claude_version"], "claude 1.2.3 (fake)")

    def test_roster_degrades_when_gateway_list_fails(self):
        fixture = Fixture(gateway_ok=False)
        self.addCleanup(fixture.close)
        payload = fixture.app().dispatch("GET", "/team", {}, None)[1]
        self.assertTrue(payload["degraded"])
        self.assertIn("team", payload["degraded_sources"])
        self.assertIsNone(payload["profiles"][0]["gateway_running"])


class TestTasks(ApiTestCase):
    def test_board_rows_from_the_sqlite_fixture(self):
        """Requirement 3, over the real socket with the Caddy path shape."""
        with self.servers():
            status, served = http_call(self.unix(), "GET", "/api/team/tasks?board=fake")
        direct = self.call("GET", "/tasks", query={"board": "fake"})[1]
        self.assertEqual(status, 200)
        self.assertEqual([row["id"] for row in served["tasks"]], ["t_002", "t_001"])
        served.pop("ts"), direct.pop("ts")
        self.assertEqual(served, direct)
        rows = {row["id"]: row for row in served["tasks"]}
        self.assertEqual(rows["t_001"], {
            "board": "fake", "id": "t_001", "title": "Fixture task one", "status": "running",
            "assignee": "beacon", "priority": "high", "branch": "agent/beacon/t_001-fixture",
            "project": "beacon", "body": "body one", "created_at": "2026-09-17T10:00:00Z",
            "updated_at": "2026-09-17T10:05:00Z", "last_event": "2026-09-17T10:05:00Z",
            "activity": None, "latest_run": None, "blocked_reason": None, "is_draft": False,
            "revision": None, "controls_supported": False})
        self.assertIsNone(rows["t_002"]["branch"])
        self.assertIsNone(rows["t_002"]["last_event"])
        self.assertEqual(rows["t_002"]["status"], "blocked")

    def test_all_boards_and_unknown_board(self):
        status, payload = self.call("GET", "/tasks")
        self.assertEqual(status, 200)
        # `boards` is the list of board *names*; every row carries its own board id.
        self.assertEqual(payload["boards"], ["fake"])
        self.assertEqual(len(payload["tasks"]), 2)
        self.assertEqual({row["board"] for row in payload["tasks"]}, {"fake"})
        self.assertEqual(payload["board_errors"], [])
        self.assertFalse(payload["degraded"])
        status, payload = self.call("GET", "/tasks", query={"board": "nope"})
        self.assertEqual(status, 200)
        self.assertFalse(payload["ok"])
        self.assertIn("no kanban database", payload["error"])

    def test_create_task_validation_and_single_cli_call(self):
        """Requirement 4."""
        for body in ({}, {"board": "beacon"}, {"board": "beacon", "title": "x", "body": "y"},
                     {"board": "beacon", "title": "x", "body": "y", "assignee": "beacon",
                      "priority": "urgent"},
                     {"board": "bad board", "title": "x", "body": "y", "assignee": "beacon"},
                     "not-an-object"):
            status, payload = self.call("POST", "/tasks", body)
            self.assertEqual(status, 400, f"{body!r} should be rejected")
            self.assertFalse(payload["ok"])
        self.assertEqual(self.fixture.fake.calls, [])
        body = {"board": "beacon", "title": "Ship the fixture", "body": "Do the thing",
                "assignee": "beacon", "priority": "medium", "branch": "agent/beacon/t_900-x",
                "project": "beacon"}
        status, payload = self.call("POST", "/tasks", body)
        self.assertEqual(status, 200)
        self.assertEqual(payload["task_id"], "t_900")
        self.assertEqual(len(self.fixture.fake.calls), 1)
        call = self.fixture.fake.calls[0]
        # `hermes kanban create` has no --board flag: the board is pinned with HERMES_KANBAN_BOARD.
        self.assertEqual(call["argv"][:5], ["docker", "exec", "-e",
                                            "HERMES_KANBAN_BOARD=beacon", "hermes-control"])
        self.assertEqual(call["argv"][5:14], ["hermes", "kanban", "create", "--json", "--initial-status", "blocked", "--created-by", "team-surface", "--body"])
        self.assertEqual(call["argv"][-1], "Ship the fixture")  # the title is positional
        self.assertIn("--assignee", call["argv"])
        self.assertEqual(call["timeout"], collectors.POST_TIMEOUT)


class TestRuns(ApiTestCase):
    def test_run_rows(self):
        status, payload = self.call("GET", "/runs", query={"project": "fake"})
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["runs"]), 1)
        run = payload["runs"][0]
        self.assertEqual((run["task_id"], run["status"], run["engine"], run["exit_code"]),
                         ("t_001", "failed", "claude", 1))
        self.assertEqual(run["commit"], "deadbeef")
        self.assertAlmostEqual(run["duration_s"], 12.5)
        self.assertTrue(run["needs_human"])

    def test_log_tail_is_bounded_and_validated(self):
        """Requirement 5."""
        status, payload = self.call("GET", "/runs/fake/t_001/log",
                                    query={"stream": "stdout", "tail": "25"})
        self.assertEqual(status, 200)
        self.assertEqual((payload["tail"], payload["lines_returned"], len(payload["lines"])), (25, 25, 25))
        self.assertEqual(payload["lines"][0], f"line {LOG_LINES - 24}")
        self.assertEqual(payload["lines"][-1], f"line {LOG_LINES}")
        self.assertFalse(payload["truncated"])
        status, payload = self.call("GET", "/runs/fake/t_001/log")
        self.assertEqual((status, payload["tail"], payload["lines_returned"]), (200, 200, 200))
        for query, expected in (({"tail": "abc"}, 400), ({"stream": "banana"}, 400)):
            self.assertEqual(self.call("GET", "/runs/fake/t_001/log", query=query)[0], expected)
        self.assertEqual(self.call("GET", "/runs/fake/t_missing/log")[0], 404)
        self.assertEqual(self.call("GET", "/runs/fake/..%2F..%2Fetc/log")[0], 404)
        write(self.fixture.root / "ai-runners" / "fake" / "runs" / "t_002" / "stderr.log",
              "x" * (64 * 1024) + "\nlast\n")
        write(self.fixture.root / "ai-runners" / "fake" / "runs" / "t_002" / "state.json",
              json.dumps({"task_id": "t_002", "project": "fake", "state": "done"}))
        status, payload = self.call("GET", "/runs/fake/t_002/log",
                                    query={"stream": "stderr", "tail": "5"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["truncated"])
        self.assertGreater(payload["size_bytes"], 64 * 1024)
        self.assertEqual(payload["lines"][-1], "last")


class TestMemoryGatesEvents(ApiTestCase):
    def test_memory_banks(self):
        status, payload = self.call("GET", "/memory")
        self.assertEqual(status, 200)
        self.assertEqual((payload["version"], payload["status"]), ("0.10.0", "healthy"))
        banks = {row["bank_id"]: row for row in payload["banks"]}
        self.assertEqual(banks["codex"]["fact_count"], 16870)
        self.assertEqual(banks["codex"]["document_count"], 337)
        self.assertEqual(banks["beacon"]["fact_count"], 2)

    def test_memory_failure_is_fail_soft(self):
        def failing_http(*args, **kwargs):
            raise RuntimeError("hindsight down")

        self.fixture.fake.http = failing_http
        app = App(self.fixture.config(), self.fixture.fake.env())
        status, payload = self.call("GET", "/memory", app=app)
        self.assertEqual(status, 200)
        self.assertFalse(payload["ok"])
        self.assertIn("hindsight down", payload["error"])

    def test_gates_rows(self):
        """Requirement 6."""
        status, payload = self.call("GET", "/gates")
        self.assertEqual(status, 200)
        self.assertEqual(payload["gates"], [
            {"id": "G1", "gate": "Discord bot tokens", "why": "Requires your Discord account",
             "clear_with": "Create apps + copy tokens into `/srv/hermes/.env`", "status": "open"},
            {"id": "G2", "gate": "DeepSeek wallet top-up", "why": "Payment",
             "clear_with": "`platform.deepseek.com/top_up`", "status": "closed"},
        ])
        self.assertEqual(payload["open"], 1)

    def test_events_tail(self):
        status, payload = self.call("GET", "/events", query={"limit": "2"})
        self.assertEqual((status, payload["count"]), (200, 2))
        self.assertEqual([row["msg"] for row in payload["events"]], ["event 1", "event 2"])
        self.assertEqual(self.call("GET", "/events", query={"limit": "abc"})[0], 400)


class TestRouting(ApiTestCase):
    def test_unknown_path_and_prefixes(self):
        """Requirement 7 (404 half)."""
        for path in ("/nope", "/tasks/extra", "/api/v1/does-not-exist"):
            status, payload = self.call("GET", path)
            self.assertEqual((status, payload["error"]), (404, "not found"), path)
        for path in ("/health", "/api/v1/health", "/api/team/health"):
            status, payload = self.call("GET", path)
            self.assertEqual((status, payload["status"]), (200, "ok"), path)

    def test_both_transports_share_one_router(self):
        """Requirement 7 (shared-router half): same App, same handlers, same body."""
        self.assertIs(team_api.UnixHandler.do_GET, team_api.TCPHandler.do_GET)
        self.assertIs(team_api.UnixHandler.do_POST, team_api.TCPHandler.do_POST)
        with self.servers() as (tcp, _, app):
            self.assertIs(tcp.app, app)
            tcp_status, tcp_body = http_call(self.tcp(tcp), "GET", "/health", token=TOKEN)
            unix_status, unix_body = http_call(self.unix(), "GET", "/api/team/health")
        self.assertEqual((tcp_status, unix_status), (200, 200))
        self.assertEqual(scrub_health(tcp_body), scrub_health(unix_body))
        self.assertEqual(tcp_body["status"], "ok")

    def test_tcp_needs_the_token_and_unix_does_not(self):
        with self.servers() as (tcp, _, _):
            self.assertEqual(http_call(self.tcp(tcp), "GET", "/overview")[0], 401)
            self.assertEqual(http_call(self.tcp(tcp), "GET", "/overview", token="wrong")[0], 401)
            self.assertEqual(http_call(self.tcp(tcp), "GET", "/overview", token=TOKEN)[0], 200)
            self.assertEqual(http_call(self.unix(), "GET", "/overview")[0], 200)
            status, payload = http_call(self.tcp(tcp), "POST", "/tasks",
                                        body={"board": "beacon"}, token=TOKEN)
            self.assertEqual((status, payload["error"]), (400, "title is required"))
            status, payload = http_call(self.unix(), "POST", "/tasks", raw=b"{not json")
            self.assertEqual((status, payload["error"]), (400, "body must be valid JSON"))


class TestProjects(ApiTestCase):
    """Lane L4a: the projects registry, GET /projects and GET /projects/{id}."""

    def test_registry_parses_the_real_projects_yaml(self):
        """The canonical repo-root registry must parse with the stdlib reader alone."""
        document = collectors.parse_registry_yaml(REAL_PROJECTS.read_text(encoding="utf-8"))
        self.assertEqual(document["version"], 1)
        self.assertEqual(document["updated"], "2026-12-29")
        rows = collectors.projects_registry(self.fixture.config(projects_path=str(REAL_PROJECTS)))
        self.assertEqual([row["id"] for row in rows], REAL_PROJECT_IDS)
        for row in rows:
            self.assertEqual(set(row), REGISTRY_KEYS)
            self.assertEqual(set(row["repo"]), {"remote", "default_branch"})
        by_id = {row["id"]: row for row in rows}
        harbor = by_id["harbor"]
        self.assertEqual(harbor["name"], "Harbor")
        self.assertEqual((harbor["status"], harbor["kind"], harbor["parent"]), ("active", "product", None))
        self.assertEqual(harbor["roots"], ["~/code/harbor"])
        self.assertEqual(harbor["repo"], {"remote": "git@github.com:your-org/harbor.git",
                                          "default_branch": "main"})
        self.assertEqual((harbor["board"], harbor["bank"], harbor["profile"], harbor["runner"]),
                         ("harbor", "harbor", "harbor", "run-harbor"))
        self.assertFalse(harbor["ops_surface"])
        self.assertEqual(harbor["links"], [])
        self.assertEqual(by_id["quill"]["subprojects"], ["almanac"])
        almanac = by_id["almanac"]
        self.assertEqual((almanac["parent"], almanac["kind"]), ("quill", "subproject"))
        self.assertEqual(almanac["repo"], {"remote": None, "default_branch": None})
        anvil = by_id["anvil"]
        self.assertEqual((anvil["status"], anvil["roots"], anvil["runner"], anvil["links"]),
                         ("planned", [], None, []))

    def test_registry_path_env_and_defaults(self):
        from_env = Config.from_env({"TEAM_ROOT": "/srv/the-team",
                                    "TEAM_PROJECTS_PATH": "/etc/the-team/projects.yaml"})
        self.assertEqual(from_env.projects_path, "/etc/the-team/projects.yaml")
        self.assertEqual(self.fixture.config().projects_path, str(self.fixture.root / "projects.yaml"))
        self.assertEqual(Config(root="/no-such-root").projects_path, str(REAL_PROJECTS))

    def test_projects_index_shape_and_rollups(self):
        status, payload = self.call("GET", "/projects")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["degraded"])
        self.assertEqual(payload["degraded_sources"], [])
        self.assertEqual([row["id"] for row in payload["projects"]],
                         ["fake", "fake-sub", "fake-sib"])
        for row in payload["projects"]:
            self.assertEqual(set(row), REGISTRY_KEYS | ROLLUP_KEYS)
        fake = payload["projects"][0]
        self.assertEqual(fake["name"], "Fake Project")
        self.assertEqual((fake["open_tasks"], fake["running_tasks"]), (2, 1))
        self.assertEqual((fake["runs_recent"], fake["runs_failed"]), (1, 1))
        self.assertEqual(fake["bank_facts"], 16870)
        self.assertEqual(fake["degraded_sources"], [])
        self.assertTrue(fake["ops_surface"])
        sub = payload["projects"][1]
        self.assertEqual((sub["parent"], sub["board"], sub["bank"]), ("fake", "fake-sub", "fake"))
        self.assertEqual((sub["open_tasks"], sub["running_tasks"], sub["runs_recent"],
                          sub["runs_failed"]), (0, 0, 0, 0))
        self.assertIsNone(sub["bank_facts"])            # bank not created in Hindsight yet
        self.assertEqual(sub["degraded_sources"], [])   # a missing bank is not a source failure
        self.assertEqual(payload["projects"][2]["bank_facts"], 2)
        self.assertIn("/projects", self.call("GET", "/")[1]["endpoints"])
        # a run row is filed under its own project field and the runner directory it sits in
        self.assertEqual(team_api._run_project_ids(
            {"project": "fake", "run_dir": "/srv/ai-runners/fake/runs/t_001"}), {"fake"})
        self.assertEqual(team_api._run_project_ids(
            {"project": "harbor", "run_dir": "/srv/ai-runners/fake/runs/t_001"}),
            {"harbor", "fake"})
        with self.servers():
            status, served = http_call(self.unix(), "GET", "/api/team/projects")
        direct = self.call("GET", "/projects")[1]
        self.assertEqual(status, 200)
        self.assertEqual(settle(served), settle(direct))

    def test_projects_from_the_real_registry_through_the_api(self):
        app = App(self.fixture.config(projects_path=str(REAL_PROJECTS)), self.fixture.fake.env())
        status, payload = app.dispatch("GET", "/projects", {}, None)
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["degraded"])
        self.assertEqual([row["id"] for row in payload["projects"]], REAL_PROJECT_IDS)
        rows = {row["id"]: row for row in payload["projects"]}
        self.assertEqual(rows["beacon"]["bank_facts"], 2)   # the fixture Hindsight bank
        self.assertEqual(rows["beacon"]["open_tasks"], 0)   # no beacon board in the fixture
        self.assertFalse(rows["beacon"]["ops_surface"])
        self.assertIsNone(rows["anvil"]["bank_facts"])
        self.assertEqual(rows["anvil"]["degraded_sources"], [])
        status, detail = app.dispatch("GET", "/projects/almanac", {}, None)
        self.assertEqual(status, 200)
        self.assertEqual([row["id"] for row in detail["parents"]], ["quill"])
        self.assertEqual(detail["siblings"], [])
        self.assertEqual((detail["tasks"], detail["runs"]), ([], []))

    def test_project_detail_and_unknown_id(self):
        status, payload = self.call("GET", "/projects/fake")
        self.assertEqual(status, 200)
        self.assertEqual((payload["ok"], payload["id"], payload["degraded"]), (True, "fake", False))
        self.assertEqual([task["id"] for task in payload["tasks"]], ["t_002", "t_001"])
        self.assertEqual([run["task_id"] for run in payload["runs"]], ["t_001"])
        self.assertEqual(payload["runs"][0]["status"], "failed")
        self.assertNotIn("parents", payload)
        self.assertNotIn("siblings", payload)
        status, sibling = self.call("GET", "/projects/fake-sib")
        self.assertEqual(status, 200)
        self.assertEqual([row["id"] for row in sibling["parents"]], ["fake"])
        self.assertEqual(sibling["parents"][0]["name"], "Fake Project")
        self.assertEqual([row["id"] for row in sibling["siblings"]], ["fake-sub"])
        self.assertEqual([task["id"] for task in sibling["tasks"]], ["t_002", "t_001"])
        # a sub-project with no board gets an empty task list, not an error
        self.assertEqual(self.call("GET", "/projects/fake-sub")[1]["tasks"], [])
        for path in ("/projects/nope", "/projects/Fake", "/projects/beacon"):
            status, payload = self.call("GET", path)
            self.assertEqual((status, payload), (404, {"ok": False, "error": "unknown project"}), path)
        self.assertEqual(self.call("GET", "/projects/../etc")[0], 404)
        self.assertEqual(self.call("GET", "/projects/fake/extra"),
                         (404, {"ok": False, "error": "not found", "path": "/projects/fake/extra"}))

    def test_registry_unavailable_degrades_without_breaking_the_api(self):
        missing = App(self.fixture.config(projects_path=str(self.fixture.root / "nope.yaml")),
                      self.fixture.fake.env())
        for path in ("/projects", "/projects/fake"):
            status, payload = missing.dispatch("GET", path, {}, None)
            self.assertEqual(status, 200)
            self.assertEqual((payload["ok"], payload["error"], payload["degraded"]),
                             (False, "registry unavailable", True))
        self.assertEqual(missing.dispatch("GET", "/projects", {}, None)[1]["projects"], [])
        broken = write(self.fixture.root / "broken.yaml", "version: 1\nprojects: {oops\n")
        app = App(self.fixture.config(projects_path=str(broken)), self.fixture.fake.env())
        status, payload = app.dispatch("GET", "/projects", {}, None)
        self.assertEqual((status, payload["ok"], payload["error"], payload["degraded"]),
                         (200, False, "registry unavailable", True))
        self.assertEqual(app.dispatch("GET", "/health", {}, None)[1]["status"], "ok")
        self.assertEqual(app.dispatch("GET", "/tasks", {}, None)[1]["boards"], ["fake"])

    def test_one_rollup_failure_nulls_only_its_own_fields(self):
        cases = (("tasks", "tasks", "tasks", {"open_tasks", "running_tasks"}),
                 ("runs", "runs", "runs", {"runs_recent", "runs_failed"}),
                 ("memory", "hindsight_banks", "hindsight", {"bank_facts"}))
        for label, attribute, source, fields in cases:
            with self.subTest(rollup=label):
                fixture = Fixture()
                self.addCleanup(fixture.close)
                original = getattr(collectors, attribute)

                def failing(*args, _label=label, **kwargs):
                    raise RuntimeError(f"{_label} collector down")

                setattr(collectors, attribute, failing)
                try:
                    status, payload = fixture.app().dispatch("GET", "/projects", {}, None)
                finally:
                    setattr(collectors, attribute, original)
                self.assertEqual(status, 200)
                self.assertTrue(payload["degraded"])
                self.assertEqual(payload["degraded_sources"], [source])
                row = payload["projects"][0]
                for field in fields:
                    self.assertIsNone(row[field], field)
                self.assertEqual(row["degraded_sources"], [source])
                for field in ROLLUP_KEYS - fields - {"degraded_sources"}:
                    self.assertIsNotNone(row[field], field)
                self.assertEqual(row["id"], "fake")


class TestLogging(unittest.TestCase):
    """The log contract: one JSON object per line, secrets redacted."""

    def test_log_line_shape_and_redaction(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            REAL_LOG("info", "request", dur_ms=3.5, path="/health")
            REAL_LOG("error", "wallet failed", error="Authorization: Bearer sk-abcdef123456")
        lines = [json.loads(line) for line in buffer.getvalue().strip().splitlines()]
        self.assertEqual(set(lines[0]), {"ts", "level", "msg", "dur_ms", "path"})
        self.assertEqual(lines[0]["dur_ms"], 3.5)
        self.assertNotIn("sk-abcdef123456", buffer.getvalue())
        self.assertIn("[redacted]", lines[1]["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
