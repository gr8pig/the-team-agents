#!/usr/bin/env python3
"""Run the Team API on this machine with fictional demo data.

    python3 demo/run_demo.py --port 8799

Standard library only. Everything is written to a temporary directory that is
removed when the process stops (Ctrl-C or SIGTERM). There is no server, no
network access and no model call:

  * Docker, Hermes, systemd, Hindsight and the wallet are answered by small
    stand-ins in this file. The API code itself is the real one from
    surface/api and is not changed.
  * Creating a task, commenting, holding, archiving and editing work against the
    temporary boards. Starting a task stays off, as on a fresh installation.
  * Office chats, meetings and peer reviews are answered by a canned reply that
    says it is a demo. No engine is installed or called.
  * The loopback listener is treated as the owner surface, so the Budgets page
    can save. A real installation only allows that through the unix socket.

All projects, tasks, runs, notes and messages are invented.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import secrets
import shutil
import signal
import sqlite3
import sys
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path

sys.dont_write_bytecode = True  # keep the repository free of __pycache__
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "surface" / "api"))

import collectors  # noqa: E402
import office_memory  # noqa: E402
import task_control  # noqa: E402
import team_api  # noqa: E402

NOW = time.time()
HOUR = 3600
CONTAINER = "hermes-control"
HINDSIGHT = "http://hindsight.invalid"
WALLET = "http://wallet.invalid/balance"
CODEX_MODEL = "deepseek-v4-flash"
RATE_CARD = "deepseek-flash-peak-2026-10-13"
DEMO_NOTE = "Demo reply. No model is connected here, so this text is canned."


def iso(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ago(hours: float) -> float:
    return NOW - hours * HOUR


def hexid(prefix: str) -> str:
    return prefix + secrets.token_hex(8)


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# --------------------------------------------------------------------- boards
# The same tables a native Hermes board has, as far as the API reads them.

BOARD_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, title TEXT, body TEXT, status TEXT, assignee TEXT,
  priority INTEGER, project TEXT, domain TEXT, branch TEXT, workspace TEXT, created_by TEXT, claim_lock TEXT,
  max_runtime_seconds INTEGER, max_retries INTEGER, result TEXT, idempotency_key TEXT, created_at INTEGER);
CREATE TABLE IF NOT EXISTS task_events(id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, kind TEXT, payload TEXT, created_at INTEGER);
CREATE TABLE IF NOT EXISTS task_runs(id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, profile TEXT, status TEXT, outcome TEXT,
  summary TEXT, error TEXT, started_at INTEGER, ended_at INTEGER, last_heartbeat_at INTEGER);
CREATE TABLE IF NOT EXISTS task_links(parent_id TEXT, child_id TEXT);
CREATE TABLE IF NOT EXISTS task_comments(id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, author TEXT, body TEXT, created_at INTEGER);
"""

# board, id, title, status, assignee, priority, domain, age in hours, objective, acceptance, note
# `note` is the blocked or hold reason, the review summary, or the result, depending on status.
TASKS = [
    ("harbor", "t_a1f3", "Schedule lease renewal notices", "running", "harbor", 2, "leasing", 30,
     "Add the nightly job that finds leases ending soon and queues a renewal notice for review.",
     ["Job is idempotent for the same day", "Notices are queued as drafts, never sent", "Unit tests cover month ends"],
     "Renewal query written; working on the month-end cases."),
    ("harbor", "t_a2c7", "Leasing validator: winter surcharge case", "blocked", "harbor", 1, "leasing", 52,
     "Cover the winter heating surcharge in the lease validator.",
     ["Validator passes the 41 existing cases", "New surcharge case added"],
     "Which renewal notice period should the validator assume, 60 or 90 days? The register has no answer yet."),
    ("harbor", "t_a3d9", "Work-order schema for inspections", "review", "harbor", 1, "maintenance", 70,
     "Extend the work-order schema so an inspection can produce several work orders.",
     ["Migration is reversible", "Existing work orders keep their ids"],
     "Schema and migration are ready. One open question about priority levels is noted in the result."),
    ("harbor", "t_a4e2", "Move the tenant ledger to the canonical model", "done", "harbor", 1, "data-model", 120,
     "Replace the legacy ledger table with the canonical ledger entity.",
     ["Row counts match before and after", "Reports read from the new entity"],
     "Migrated 3 tables. Row counts match. Reports read from the new entity."),
    ("harbor", "t_a5b8", "Accounting connector: retry on timeouts", "ready", "harbor", 1, "integrations", 20,
     "Retry read requests to the accounting connector with backoff. The connector stays read-only.",
     ["At most 3 retries", "No write calls are added"], None),
    ("harbor", "t_a6f0", "Owner report: monthly maintenance summary", "todo", "harbor", 0, "maintenance", 16,
     "Add a monthly maintenance section to the owner report.",
     ["Totals reconcile with the work-order list"], None),
    ("harbor", "t_a7c1", "Remove the old inspection import", "archived", "harbor", 0, "maintenance", 200,
     "Delete the unused spreadsheet import for inspections.", ["No references remain"], None),
    ("harbor", "t_a8d4", "Vendor directory clean-up", "scheduled", "harbor", 0, "maintenance", 44,
     "Merge duplicate vendor records.", ["A dry-run report is attached before any merge"],
     "On hold until the vendor portal decision is made."),
    ("beacon", "t_b1e5", "Sample 500 frames for the night-scene batch", "running", "beacon", 2, "labelling", 9,
     "Sample frames for the next labelling batch, stratified by camera and hour.",
     ["500 frames", "No frame from the held-out set"], "Sampler running; 320 of 500 frames selected."),
    ("beacon", "t_b2a9", "Blind review of benchmark round 7", "review", "beacon", 2, "benchmarks", 40,
     "Prepare the blind review packet for round 7 and collect the three reviews.",
     ["Reviewer identities hidden", "Scores tabulated per class"],
     "Three reviews collected. Two agree; one differs on occluded frames."),
    ("beacon", "t_b3c2", "Check the source behind the accuracy claim", "blocked", "redteam", 2, "outreach", 28,
     "Verify the accuracy figure quoted in the outreach draft.",
     ["Source is public or attached", "Claim wording matches the source"],
     "The cited benchmark is not public. Drop the claim or ask the authors for the data?"),
    ("beacon", "t_b4d7", "Prepare the grant briefing", "blocked", "investor", 1, "outreach", 60,
     "Summarise the programme for the next grant application.",
     ["Uses published figures only", "Two pages at most"],
     "Which published report should I quote for the round 6 results?"),
    ("beacon", "t_b5f1", "Tidy the partner contact list", "running", "crm", 0, "outreach", 5,
     "Bring last-touch dates and next steps up to date.", ["Every contact has one next step"],
     "14 of 22 contacts updated."),
    ("beacon", "t_b6a3", "List labs that asked about the labelling tool", "done", "prospector", 0, "outreach", 96,
     "List the research groups that asked about the labelling tool and why.", ["Each entry has a source"],
     "Three groups listed with the message each one sent."),
    ("beacon", "t_b7c8", "Held-out evaluation report for round 6", "done", "beacon", 1, "benchmarks", 150,
     "Write the round 6 report from the held-out evaluation.", ["Per-class table", "Known limits section"],
     "Report written. Limits: night scenes are under-represented."),
    ("beacon", "t_b8e0", "Check the benchmark job queue", "ready", "ops-readonly", 0, None, 3,
     "Report queue length and oldest job for the benchmark runner.", ["Numbers only, no changes"], None),
    ("ledger", "t_c1a4", "Reconcile portfolio totals with the export", "running", "ledger", 2, "portfolio", 12,
     "Compare the dashboard totals with the monthly export and list differences.",
     ["Differences listed per loan", "No rounding in the comparison"], "Totals match for 11 of 12 months."),
    ("ledger", "t_c2b6", "Cash-flow report: add a risk band column", "todo", "ledger", 1, "reporting", 30,
     "Add the risk band to the cash-flow export.", ["Column documented in the export header"], None),
    ("ledger", "t_c3d8", "Loan book ingestion: reject duplicate rows", "done", "ledger", 1, "portfolio", 110,
     "Reject duplicate loan rows during ingestion and report them.", ["Duplicates reported, not dropped silently"],
     "Duplicates are rejected and listed in the ingestion report."),
    ("kiln", "t_d1c3", "Baseline: 8-bit quantisation on the small model", "done", "kiln", 1, None, 140,
     "Measure latency and accuracy of 8-bit quantisation against the float baseline.",
     ["Three runs per setting", "Hardware and batch size recorded"],
     "1.7x faster at batch 1, accuracy within 0.4 points. Three runs each."),
    ("kiln", "t_d2e5", "Compressed cache: measure hit rate", "running", "kiln", 1, None, 7,
     "Measure the hit rate of the compressed cache on the replay trace.", ["Trace and seed recorded"],
     "Replay at 60 percent."),
    ("kiln", "t_d3f7", "Is the 4-bit speedup real?", "blocked", "kiln", 2, None, 26,
     "Repeat the 4-bit measurement with warm-up excluded.", ["Warm-up excluded", "Variance reported"],
     "The two machines disagree by 30 percent. Which one is the reference machine?"),
    ("lumen", "t_e1a2", "Triage the newest enquiry", "review", "lumen", 2, None, 6,
     "Summarise the newest enquiry and propose next steps.", ["Draft reply prepared for review"],
     "Summary and draft reply are in the office intake."),
    ("lumen", "t_e2b4", "Pricing page fails the layout checklist", "running", "lumen-web", 1, None, 10,
     "Fix the pricing table overflow on narrow screens.", ["No horizontal scroll at 360 px"],
     "Table reflow done; checking the comparison rows."),
    ("lumen", "t_e3c6", "Home page headline without unverified claims", "blocked", "lumen-marketing", 1, None, 34,
     "Propose a home page headline that makes no unverified claim.", ["Two options"],
     "Two options are ready. Which one should go live?"),
    ("lumen", "t_e4d8", "Follow up on open enquiries", "ready", "lumen-outreach", 1, None, 8,
     "Draft follow-ups for enquiries without a reply for three days.", ["Drafts only"], None),
    ("lumen", "t_e5f0", "Content model for case studies", "done", "lumen-web", 0, None, 130,
     "Add a case study content type to the CMS.", ["Fields documented"], "Content type added with six fields."),
    ("quill", "t_f1b3", "Release checklist for the spring catalogue", "running", "quill", 1, None, 14,
     "Prepare the release checklist for the spring catalogue.", ["Every asset has an owner"],
     "9 of 14 checklist items filled in."),
    ("quill", "t_f2c5", "Cover image sizes for the shop page", "todo", "quill", 0, None, 40,
     "List the missing cover sizes for the shop page.", ["List per title"], None),
    ("almanac", "t_g1d4", "Continuity check, chapters 4 to 6", "review", "almanac", 1, None, 22,
     "Check names, dates and places for continuity in chapters 4 to 6.", ["Each finding cites a line"],
     "Four findings, all in chapter 5."),
    ("almanac", "t_g2e6", "Audio check for chapter 2", "done", "almanac", 0, None, 90,
     "Listen for clicks and level jumps in the chapter 2 master.", ["Timestamps listed"], "Two clicks found and listed."),
    ("almanac", "t_g3f8", "Which chapters are ready to record?", "blocked", "almanac", 1, None, 18,
     "List the chapters that are ready to record.", ["One line per chapter"],
     "Chapter 5 has open continuity findings. Record it anyway or wait?"),
    ("orbit", "t_h1e5", "Overlay opens slowly after sleep", "running", "orbit", 2, None, 11,
     "Find why the overlay takes over a second to open after the computer wakes.", ["Timing before and after"],
     "Cause found: the window is rebuilt on wake."),
    ("orbit", "t_h2f7", "Shortcut conflicts list", "todo", "orbit", 0, None, 50,
     "List shortcuts that clash with common applications.", ["Source for each clash"], None),
    ("tidal", "t_i1f6", "Study: does the signal survive costs?", "running", "tidal-research", 2, None, 13,
     "Test whether the momentum signal survives realistic transaction costs. Research only, no orders.",
     ["Costs stated", "Out-of-sample period fixed in advance"], "In-sample done; out-of-sample running."),
    ("tidal", "t_i2a8", "Leakage review of the feature set", "review", "tidal-risk", 2, None, 36,
     "Look for look-ahead leakage in the feature set.", ["Each feature marked safe or unsafe"],
     "Two features use same-day closing data and are marked unsafe."),
    ("tidal", "t_i3b0", "Ruling on last week's proposal", "done", "tidal", 1, None, 100,
     "Rule on the mean-reversion proposal.", ["Kill criteria applied"], "Dropped: the effect disappears after costs."),
    ("tidal", "t_i4c2", "Data licence for the new price feed", "blocked", "tidal", 1, None, 46,
     "Confirm the research licence terms for the new price feed.", ["Terms quoted"],
     "The licence text allows research use only with written consent. Should I ask for it?"),
    ("anvil", "t_j1a7", "List what must be true before Anvil can start", "todo", "anvil", 1, None, 60,
     "Write the list of preconditions for starting the programme.", ["Each item has an owner"], None),
    ("anvil", "t_j2b9", "Collect comparable programmes", "triage", "anvil", 0, None, 24,
     "Collect three comparable programmes and what they needed to start.", ["Sources listed"], None),
]

COMMENTS = {
    "t_a2c7": [("harbor", "Blocked on the renewal notice period. The validator cases are ready either way."),
               ("founder", "I will answer the decision this week. Keep the surcharge case separate.")],
    "t_a3d9": [("founder", "Please keep the old work-order ids stable."),
               ("harbor", "Done. The migration keeps ids and adds a parent inspection id.")],
    "t_b3c2": [("redteam", "I could not find a public copy of the cited benchmark."),
               ("founder", "Do not send the draft until this is resolved.")],
    "t_e3c6": [("lumen-marketing", "Option A is shorter. Option B says who the product is for.")],
    "t_i2a8": [("tidal-risk", "The two unsafe features are listed in the result."),
               ("tidal", "Agreed. They stay out of the next study.")],
}


def board_path(root: Path, board: str) -> Path:
    return root / "boards" / board / "kanban.db"


def open_board(root: Path, board: str) -> sqlite3.Connection:
    path = board_path(root, board)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.executescript(BOARD_SCHEMA)
    return conn


def add_event(conn, task_id, kind, payload, at):
    conn.execute("INSERT INTO task_events(task_id,kind,payload,created_at) VALUES(?,?,?,?)",
                 (task_id, kind, json.dumps(payload), int(at)))


def seed_boards(root: Path, boards: list) -> None:
    for board in boards:
        with closing(open_board(root, board)) as conn, conn:
            for row in TASKS:
                (b, task_id, title, status, assignee, priority, domain, age, objective, acceptance, note) = row
                if b != board:
                    continue
                created = ago(age)
                brief = {"title": title, "project": board, "objective": objective, "acceptance": acceptance,
                         "test_commands": ["make test"], "risk": "medium" if priority == 2 else "low",
                         "worker": "hermes", "reviewer": "human", "max_runtime_minutes": 30,
                         "priority": ("low", "medium", "high")[priority]}
                if domain:
                    brief["domain"] = domain
                body = collectors.embed_brief(objective, brief)
                result = note if status in ("review", "done") else None
                lock = "demo-worker" if status == "running" else None
                conn.execute("INSERT INTO tasks(id,title,body,status,assignee,priority,project,domain,created_by,claim_lock,"
                             "max_runtime_seconds,max_retries,result,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             (task_id, title, body, status, assignee, priority, board, domain, "founder", lock,
                              1800, 1, result, int(created)))
                add_event(conn, task_id, "created", {"actor": "founder", "message": "Task created."}, created)
                step = max(age / 5.0, 0.05) * HOUR
                if status in ("ready", "running", "review", "done", "archived"):
                    add_event(conn, task_id, "promoted", {"actor": "founder", "message": "Marked ready."}, created + step)
                if status in ("running", "review", "done"):
                    started = created + 2 * step
                    add_event(conn, task_id, "claimed", {"actor": assignee, "message": f"{assignee} started work."}, started)
                    ended = None if status == "running" else created + 4 * step
                    conn.execute("INSERT INTO task_runs(task_id,profile,status,outcome,summary,error,started_at,ended_at,"
                                 "last_heartbeat_at) VALUES(?,?,?,?,?,?,?,?,?)",
                                 (task_id, assignee, "running" if status == "running" else "completed",
                                  None if status == "running" else status, note, "", int(started),
                                  int(ended) if ended else None, int(ended or NOW - 120)))
                    if status == "running":
                        add_event(conn, task_id, "heartbeat", {"actor": assignee, "summary": note}, NOW - 120)
                    else:
                        add_event(conn, task_id, "review", {"actor": assignee, "summary": note}, ended)
                    if status == "done":
                        add_event(conn, task_id, "completed", {"actor": "founder", "message": "Accepted."}, created + 4.5 * step)
                if status == "blocked":
                    add_event(conn, task_id, "blocked", {"actor": assignee, "reason": note}, created + 3 * step)
                if status == "scheduled":
                    add_event(conn, task_id, "scheduled", {"actor": "founder", "reason": note}, created + 3 * step)
                if status == "archived":
                    add_event(conn, task_id, "archived", {"actor": "founder", "message": "No longer needed."}, created + 4 * step)
                for index, (author, text) in enumerate(COMMENTS.get(task_id, [])):
                    at = min(NOW - 600, created + (3.2 + index * 0.3) * step)
                    conn.execute("INSERT INTO task_comments(task_id,author,body,created_at) VALUES(?,?,?,?)",
                                 (task_id, author, text, int(at)))
            if board == "harbor":
                # A draft saved from the dashboard: blocked until someone reviews the brief.
                created = ago(2)
                conn.execute("INSERT INTO tasks(id,title,body,status,assignee,priority,project,domain,created_by,"
                             "max_runtime_seconds,max_retries,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                             ("t_a9e6", "Tenant portal: preview of the renewal notice",
                              "Draft only. Show tenants a preview of the renewal notice before it is sent.",
                              "blocked", "harbor", 1, "harbor", "leasing", "team-surface", 1800, 1, int(created)))
                add_event(conn, "t_a9e6", "blocked", {"reason": "initial_status"}, created)
                conn.execute("INSERT INTO task_links(parent_id,child_id) VALUES('t_a1f3','t_a9e6')")


# ----------------------------------------------------------------- stand-ins


class Standins:
    """Answers the commands and HTTP calls the API would send to Docker, Hermes,
    systemd, Hindsight and the wallet. Nothing here leaves this process."""

    def __init__(self, root: Path, profiles: list, banks: dict) -> None:
        self.root = root
        self.profiles = profiles
        self.banks = banks
        self.lock = threading.Lock()

    # -- commands
    def cmd(self, argv, timeout=None, cwd=None):
        argv = [str(part) for part in argv]
        try:
            if argv[:2] == ["docker", "ps"]:
                return 0, self._containers(), ""
            if argv[0] == "systemctl":
                return 0, "active\n", ""
            if argv[0] in ("claude", "codex") and argv[1:] == ["--version"]:
                return 0, "not installed (demo stand-in)\n", ""
            if argv[:2] == ["docker", "exec"]:
                rest = argv[2:]
                board = None
                while rest and rest[0] == "-e":
                    key, _, value = rest[1].partition("=")
                    if key == "HERMES_KANBAN_BOARD":
                        board = value
                    rest = rest[2:]
                rest = rest[1:]  # container name
                if rest[:3] == ["hermes", "gateway", "list"]:
                    return 0, self._gateways(), ""
                if rest[:1] == ["hermes"] and rest[1:2] == ["-p"] and rest[3:5] == ["tools", "list"]:
                    return 0, self._tools(rest[2]), ""
                if rest[:3] == ["hermes", "kanban", "create"]:
                    return 0, self._create(board, rest[3:]), ""
                if rest[:3] == ["hermes", "kanban", "comment"]:
                    return 0, self._comment(board, rest[3:]), ""
                if rest[:2] == ["python", "-c"]:
                    return 0, self._task_action(json.loads(rest[3])), ""
        except Exception as exc:  # noqa: BLE001 - a stand-in failure is reported like a failed command
            return 1, "", f"demo stand-in failed: {exc}"
        return 127, "", f"demo: '{argv[0]}' is not available"

    def _containers(self) -> str:
        rows = [("hermes-control", "example/hermes:demo", "Up 3 days (healthy)"),
                ("hindsight", "example/hindsight:demo", "Up 3 days (healthy)"),
                ("hindsight-db", "postgres:16", "Up 3 days (healthy)"),
                ("the-team-ui", "the-team-ui:demo", "Up 26 hours")]
        return "\n".join(json.dumps({"Names": name, "Image": image, "Status": status, "State": "running"})
                         for name, image, status in rows) + "\n"

    def _gateways(self) -> str:
        lines = []
        for name in self.profiles:
            stopped = name in ("anvil", "orbit")
            lines.append(f"  {'✗' if stopped else '✓'} {name:<20} — {'not running' if stopped else 'PID ' + str(200 + len(lines))}")
        return "\n".join(lines) + "\n"

    def _tools(self, profile: str) -> str:
        writes = profile not in ("ops-readonly", "research")
        lines = ["Built-in toolsets",
                 "  ✓ enabled   file_read       Read files in the workspace",
                 f"  {'✓ enabled ' if writes else '✗ disabled'}  file_write      Write files in the workspace",
                 f"  {'✓ enabled ' if writes else '✗ disabled'}  terminal        Run commands in the sandbox",
                 "  ✗ disabled  browser         Browse the web",
                 "Plugin toolsets",
                 "  ✓ enabled   hindsight       Recall and retain project memory",
                 "  ✓ enabled   kanban          Read and update the project board",
                 "MCP servers",
                 "  ✓ enabled   office-ideas    Suggest and discuss ideas",
                 f"  {'✓ enabled ' if profile == 'chief' else '✗ disabled'}  team-read       Read runs and queues across projects"]
        return "\n".join(lines) + "\n"

    def _create(self, board: str, args: list) -> str:
        options, title, index = {}, "", 0
        while index < len(args):
            arg = args[index]
            if arg == "--json":
                index += 1
            elif arg.startswith("--") and index + 1 < len(args):
                options[arg[2:]] = args[index + 1]
                index += 2
            else:
                title = arg
                index += 1
        with self.lock, closing(open_board(self.root, board)) as conn, conn:
            key = options.get("idempotency-key")
            if key:
                row = conn.execute("SELECT id FROM tasks WHERE idempotency_key=?", (key,)).fetchone()
                if row:
                    return json.dumps({"id": row[0]})
            task_id = "t_" + secrets.token_hex(4)
            conn.execute("INSERT INTO tasks(id,title,body,status,assignee,priority,project,branch,workspace,created_by,"
                         "max_runtime_seconds,max_retries,idempotency_key,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (task_id, title, options.get("body", ""), options.get("initial-status", "todo"),
                          options.get("assignee"), int(options.get("priority", 1)), options.get("project") or board,
                          options.get("branch"), options.get("workspace"), options.get("created-by", "demo"),
                          1800, 1, key, int(time.time())))
            add_event(conn, task_id, options.get("initial-status", "created"), {"reason": "initial_status"}, time.time())
        return json.dumps({"id": task_id})

    def _comment(self, board: str, args: list) -> str:
        author = args[args.index("--author") + 1] if "--author" in args else "founder"
        task_id, text = args[args.index("--") - 1], args[args.index("--") + 1]
        with self.lock, closing(open_board(self.root, board)) as conn, conn:
            conn.execute("INSERT INTO task_comments(task_id,author,body,created_at) VALUES(?,?,?,?)",
                         (task_id, author, text, int(time.time())))
            add_event(conn, task_id, "comment", {"actor": author, "message": text[:200]}, time.time())
        return "ok\n"

    def _task_action(self, request: dict) -> str:
        with self.lock, closing(sqlite3.connect(board_path(self.root, request["board"]), timeout=5)) as conn:
            try:
                result = task_control.apply_action(conn, request["task_id"], request["body"],
                                                   start_enabled=request["start_enabled"], profiles=request["profiles"])
            except task_control.Refused as exc:
                result = {"ok": False, "error": str(exc)}
        return json.dumps(result)

    # -- HTTP
    def http(self, url, headers=None, timeout=None):
        if url == WALLET:
            return {"is_available": True, "balance_infos": [{"currency": "USD", "total_balance": "18.42"}]}
        if url.startswith(HINDSIGHT):
            path = url[len(HINDSIGHT):]
            if path == "/health":
                return {"status": "healthy"}
            if path == "/version":
                return {"api_version": "demo"}
            if path == "/v1/default/banks":
                return {"banks": [{"bank_id": bank, "name": bank, "fact_count": facts,
                                   "last_document_at": iso(ago(1 + index * 3)), "created_at": iso(ago(24 * 40))}
                                  for index, (bank, facts) in enumerate(self.banks.items())]}
            if path.startswith("/v1/default/banks/") and path.endswith("/stats"):
                bank = path.split("/")[4]
                return {"total_documents": max(1, self.banks.get(bank, 0) // 6)}
        raise RuntimeError(f"demo: no network ({url})")


# ----------------------------------------------------------------------- runs
# project, id, title, domain, risk, engine, status, started (hours ago), duration s, files, tests,
# (input, output, cached) tokens, cost usd, summary, review

RUNS = [
    ("harbor", "t_412", "Renewal query for leases ending within the notice period", "leasing", "medium", "codex", "success",
     0.4, 412, ["src/features/leasing/renewals.py", "src/features/leasing/tests/test_renewals.py"],
     [("pytest src/features/leasing -q", 0)], (48200, 3100, 30100), 0.0093,
     "Added the renewal query and tests for month ends. The notice period is a parameter until the decision is recorded.",
     ("approve", "codex", [("nit", "src/features/leasing/renewals.py", 41, "Name the default", "Give the default notice period a named constant.")],
      "Correct and well tested. One naming nit.")),
    ("harbor", "t_411", "Inspection can create several work orders", "maintenance", "medium", "claude", "success",
     1.6, 655, ["src/features/maintenance/models.py", "src/features/maintenance/migrations/0007_inspection_parent.py",
                "src/features/maintenance/tests/test_inspections.py"],
     [("pytest src/features/maintenance -q", 0), ("make lint", 0)], (61200, 5400, 41000), 0.412,
     "Work orders now carry an optional parent inspection. The migration is reversible and keeps ids.",
     ("request_changes", "codex",
      [("major", "src/features/maintenance/migrations/0007_inspection_parent.py", 18, "Backfill is not batched",
        "The backfill updates every row in one statement. Batch it so a large table does not lock."),
       ("minor", "src/features/maintenance/models.py", 73, "Missing index", "Add an index on the parent inspection id.")],
      "The change works. Batch the backfill before merging.")),
    ("harbor", "t_410", "Accounting connector: retry reads with backoff", "integrations", "low", "codex", "failed",
     3.2, 298, ["src/features/sync/client.py"], [("pytest src/features/sync -q", 1)], (39800, 2700, 22000), 0.0087,
     "Retries were added, but one test still expects a single request. The job stopped without committing.", None),
    ("harbor", "t_409", "Canonical ledger entity and migration", "data-model", "high", "claude", "success",
     7.5, 1310, ["src/models/ledger.py", "src/models/migrations/0031_ledger.py", "src/models/tests/test_ledger.py",
                 "src/features/reports/owner_report.py"],
     [("pytest src/models -q", 0), ("pytest src/features/reports -q", 0)], (118400, 9800, 80200), 0.874,
     "The ledger now uses the canonical entity. Row counts match and the owner report reads from it.",
     ("approve", "codex", [("minor", "src/models/ledger.py", 112, "Decimal context", "Set the rounding mode explicitly.")],
      "Careful migration with a count check. Approve.")),
    ("harbor", "t_408", "Owner report: maintenance totals", "maintenance", "medium", "codex", "timeout",
     21.0, 1800, [], [], (72000, 1200, 51000), 0.0091,
     "The run reached the 30 minute limit while the report tests were still running.", None),
    ("harbor", "t_407", "Lease validator: 41 baseline cases", "leasing", "low", "codex", "success",
     28.0, 365, ["src/features/leasing/validator.py", "src/features/leasing/tests/test_validator.py"],
     [("pytest src/features/leasing -q", 0)], (44100, 2900, 26000), 0.0091,
     "All 41 baseline cases pass. The winter surcharge case is not covered yet.", None),
    ("harbor", "t_405", "Drop the legacy vendor table", "maintenance", "high", "codex", "rejected",
     50.0, 44, [], [], (9100, 600, 0), 0.0034,
     "Rejected before any change: a destructive migration needs an approved plan with a restore step.", None),
    ("beacon", "t_318", "Stratified frame sampler", "labelling", "medium", "codex", "success",
     0.9, 520, ["labelling/sampler.py", "labelling/tests/test_sampler.py"], [("pytest labelling -q", 0)],
     (52300, 3600, 33000), 0.0103,
     "The sampler stratifies by camera and hour and excludes held-out frames.",
     ("approve", "claude", [], "Sampling is reproducible from the seed. Approve.")),
    ("beacon", "t_317", "Per-class score table for round 7", "benchmarks", "medium", "claude", "success",
     2.4, 742, ["benchmarks/report.py", "benchmarks/tests/test_report.py", "benchmarks/templates/round.md"],
     [("pytest benchmarks -q", 0)], (70500, 6100, 48000), 0.463,
     "The round report now has a per-class table and a section for known limits.", None),
    ("beacon", "t_316", "Blind review packet builder", "benchmarks", "medium", "codex", "failed",
     5.8, 388, ["benchmarks/review_packet.py"], [("pytest benchmarks -q", 1)], (41000, 2500, 25000), 0.0084,
     "Reviewer names were still present in one file header, so the anonymity test failed.",
     ("reject", "claude",
      [("blocking", "benchmarks/review_packet.py", 57, "Reviewer names leak", "The packet header still prints the reviewer name.")],
      "The packet is not blind yet. Do not use it.")),
    ("beacon", "t_314", "Outreach notes index", "outreach", "low", "codex", "success",
     30.0, 240, ["docs/outreach/index.md"], [("make docs-check", 0)], (21000, 1900, 9000), 0.0061,
     "Indexed the outreach notes by group and last contact.", None),
]


def seed_runs(root: Path, config: dict) -> dict:
    """Run directories, queues and the budget ledger for the two projects that have a runner."""
    budget = collectors.runner_budget
    ledger = {"version": 1, "entries": {}}
    base = root / "runners"
    for project in ("harbor", "beacon"):
        home = base / project
        for folder in ("repo/.git", "runs", "worktrees", "bin", "queue/pending", "queue/deferred", "queue/running",
                       "queue/done", "queue/failed", "queue/blocked", "queue/decisions"):
            (home / folder).mkdir(parents=True, exist_ok=True)
        for engine in ("agent-claude", "agent-codex"):
            (home / "bin" / engine).write_text("# stand-in so the roster shows this engine as installed\n")

    def receipt(project, task_id, engine, started, status, amount=None, reason=None):
        when = datetime.datetime.fromtimestamp(started, datetime.timezone.utc)
        day, resets = budget.period(config, when)
        entry = {"status": status, "reason": reason, "max_cost_usd": 1.5, "reserved_usd": 1.5, "day": day, "resets_at": resets,
                 "enforcement": "cli_estimate" if engine == "claude" else "admission_only", "project": project,
                 "task_id": task_id, "engine": engine, "timezone": config["timezone"], "reset_hour": config["reset_hour"],
                 "updated_at": iso(started)}
        if status == "settled":
            entry.update(amount_usd=amount, cost_status="reported" if engine == "claude" else "estimated",
                         settled_day=day, exceeded=False)
        return entry

    for row in RUNS:
        (project, task_id, title, domain, risk, engine, status, hours, duration, files, tests, tokens, cost, summary, review) = row
        run = base / project / "runs" / task_id
        started, finished = ago(hours) - duration, ago(hours)
        branch, commit = f"agent/{task_id}", secrets.token_hex(4)[:7]
        committed = status == "success"
        task = {"task_id": task_id, "project": project, "title": title, "objective": summary.split(". ")[0] + ".",
                "acceptance": ["Tests pass", "Change stays inside the allowed paths"],
                "test_commands": [command for command, _ in tests] or ["make test"], "risk": risk, "worker": engine,
                "engine": engine, "reviewer": "claude" if engine == "codex" else "codex", "domain": domain,
                "max_runtime_minutes": 30, "scope": {"allowed_paths": sorted({path.rsplit("/", 1)[0] for path in files}) or ["src"]},
                "budget": {"max_cost_usd": 1.5}, "schedule": {"mode": "anytime"}}
        write_json(run / "task.json", task)
        entry = receipt(project, task_id, engine, started, "settled", cost)
        ledger["entries"][f"{project}/{task_id}"] = entry
        write_json(run / "budget.json", entry)
        fresh, out, cached = tokens
        usage = {"status": "reported", "source": "claude.result" if engine == "claude" else "codex.turn.completed",
                 "model": "sonnet" if engine == "claude" else CODEX_MODEL, "input_tokens": fresh, "output_tokens": out,
                 "cached_input_tokens": cached, "cache_creation_input_tokens": 0, "total_tokens": fresh + out}
        write_json(run / "state.json", {"state": "done" if committed else status, "engine": engine, "project": project,
                                        "task_id": task_id, "branch": branch, "exit_code": 0 if committed else 1,
                                        "started_at": iso(started), "finished_at": iso(finished), "updated_at": iso(finished)})
        write_json(run / "result.json", {
            "task_id": task_id, "project": project, "engine": engine, "status": status, "summary": summary,
            "branch": branch, "commit": commit if committed else "none", "files_changed": files,
            "tests": [{"command": command, "exit_code": code} for command, code in tests],
            "warnings": [] if committed else ["no commit was made"], "needs_human": status in ("failed", "rejected", "timeout"),
            "started_at": iso(started), "finished_at": iso(finished), "duration_s": float(duration),
            "log_path": f"runs/{task_id}/stdout.log", "worktree": f"worktrees/{task_id}", "pr_url": None,
            "memory_retained": committed, "usage": usage,
            "cost": {"status": "reported" if engine == "claude" else "estimated", "amount_usd": cost, "currency": "USD",
                     "rate_card": None if engine == "claude" else RATE_CARD},
            "budget": entry})
        write_json(run / "postcheck.json", {"committed_by_agent_job": committed, "porcelain_clean": True,
                                            "files_outside_scope": [], "checked_at": iso(finished)})
        if review:
            verdict, reviewer, findings, text = review
            write_json(run / "review.json", {
                "task_id": task_id, "reviewed_commit": commit if committed else "none", "reviewer": reviewer,
                "verdict": verdict, "summary": text, "created_at": iso(finished + 900),
                "findings": [{"severity": sev, "file": path, "line": line, "title": head, "detail": detail}
                             for sev, path, line, head, detail in findings]})
        lines = [f"[agent-job] task {task_id} project={project} engine={engine} risk={risk}",
                 f"[agent-job] worktree worktrees/{task_id} on branch {branch}",
                 f"[agent-job] budget admitted: at most $1.50 for this run",
                 f"[{engine}] reading the task brief: {title}"]
        lines += [f"[{engine}] editing {path}" for path in files]
        lines += [f"[agent-job] test: {command} -> exit {code}" for command, code in tests]
        lines += [f"[agent-job] tokens in={fresh} out={out} cached={cached} cost=${cost:.4f}",
                  f"[agent-job] committed {len(files)} files as {commit}" if committed else f"[agent-job] no commit: status {status}",
                  f"[agent-job] finished in {duration}s"]
        (run / "stdout.log").write_text("\n".join(lines) + "\n")
        (run / "stderr.log").write_text("" if committed else f"[agent-job] {summary}\n")
        if committed and hours < 3:
            (base / project / "worktrees" / task_id).mkdir(exist_ok=True)
        queue_state = "done" if committed else "failed"
        write_json(base / project / "queue" / queue_state / f"{task_id}.json", task)

    def queued(project, task_id, title, state, minutes, engine="codex", **extra):
        task = {"task_id": task_id, "project": project, "title": title, "objective": title + ".",
                "acceptance": ["Tests pass"], "test_commands": ["make test"], "risk": "low", "worker": engine,
                "engine": engine, **extra}
        path = base / project / "queue" / state / f"{task_id}.json"
        write_json(path, task)
        os.utime(path, (NOW - minutes * 60, NOW - minutes * 60))
        return task

    # One run in flight, with a growing log but no result yet.
    live = queued("harbor", "t_413", "Month-end cases for renewal notices", "running", 6)
    run = base / "harbor" / "runs" / "t_413"
    write_json(run / "task.json", {**live, "domain": "leasing", "max_runtime_minutes": 30})
    write_json(run / "state.json", {"state": "running", "engine": "codex", "project": "harbor", "task_id": "t_413",
                                    "branch": "agent/t_413", "started_at": iso(NOW - 360), "updated_at": iso(NOW - 20)})
    entry = receipt("harbor", "t_413", "codex", NOW - 360, "running")
    ledger["entries"]["harbor/t_413"] = entry
    write_json(run / "budget.json", entry)
    (run / "stdout.log").write_text("\n".join([
        "[agent-job] task t_413 project=harbor engine=codex risk=low",
        "[agent-job] worktree worktrees/t_413 on branch agent/t_413",
        "[codex] reading src/features/leasing/renewals.py",
        "[codex] adding cases for 28, 29, 30 and 31 day months",
        "[agent-job] test: pytest src/features/leasing -q -> running"]) + "\n")
    (run / "stderr.log").write_text("")
    (base / "harbor" / "worktrees" / "t_413").mkdir(exist_ok=True)

    queued("harbor", "t_414", "Owner report: split totals by building", "pending", 4)
    queued("harbor", "t_415", "Leasing: export renewal drafts as a list", "pending", 2, engine="claude")
    queued("harbor", "t_416", "Rebuild report fixtures", "deferred", 35,
           schedule={"mode": "off_peak", "priority": "low"})
    write_json(base / "harbor" / "queue" / "decisions" / "t_416.json",
               {"reason": "waiting for the off-peak window", "next_eligible_at": iso(NOW + 5 * HOUR)})
    queued("beacon", "t_320", "Label statistics per camera", "pending", 3)
    queued("beacon", "t_319", "Re-run round 5 for comparison", "blocked", 50)
    write_json(base / "beacon" / "runs" / "t_319" / "budget.json",
               {**receipt("beacon", "t_319", "codex", NOW - 3000, "blocked", reason="daily or per-run budget exhausted"),
                "max_cost_usd": 0.0, "reserved_usd": 0.0})
    return ledger


# --------------------------------------------------------------------- office

NOTES = [
    ("chief", "Harbor has three blocking decisions open. The renewal notice period blocks two tasks.", "register:harbor"),
    ("chief", "Beacon round 7 must not be published before the claim check is closed.", "task:beacon/t_b3c2"),
    ("research", "A comparison is only kept when every figure has a public source.", "note:method"),
    ("ops-readonly", "Harbor runner: one job running, two pending, one deferred to the off-peak window.", "queue:harbor"),
    ("harbor", "The accounting connector is read-only. Writes need a separate approval (gate G4).", "gate:G4"),
    ("harbor", "The lease validator passes 41 cases. The winter surcharge case is still missing.", "task:harbor/t_a2c7"),
    ("harbor", "Work orders keep their ids across the inspection migration.", "run:harbor/t_411"),
    ("beacon", "Round 7 reuses the held-out set from round 5. A refresh decision is open.", "register:beacon"),
    ("beacon", "Night scenes are under-represented in the held-out set.", "task:beacon/t_b7c8"),
    ("outreach:redteam", "Accuracy claims need a public benchmark or an attached dataset.", "task:beacon/t_b3c2"),
    ("outreach:investor", "Quote only figures from published round reports.", "task:beacon/t_b4d7"),
    ("outreach:crm", "Every contact has exactly one next step and a date.", "task:beacon/t_b5f1"),
    ("ledger", "Totals are compared without rounding; one month differs by a single loan.", "task:ledger/t_c1a4"),
    ("kiln", "Report speedups with hardware, batch size and three runs per setting.", "note:method"),
    ("kiln", "The 4-bit result differs by 30 percent between the two machines.", "task:kiln/t_d3f7"),
    ("lumen", "Replies are drafted for review. Nothing is sent without a person reading it (gate G5).", "gate:G5"),
    ("lumen-web", "The pricing table must not scroll sideways at 360 px.", "task:lumen/t_e2b4"),
    ("lumen-marketing", "Headlines state what the product does and make no unverified claim.", "task:lumen/t_e3c6"),
    ("lumen-outreach", "An enquiry without a reply for three days gets a follow-up draft.", "task:lumen/t_e4d8"),
    ("quill", "Every release asset has one owner on the checklist.", "task:quill/t_f1b3"),
    ("almanac", "Chapter 5 has four open continuity findings.", "task:almanac/t_g1d4"),
    ("orbit", "The overlay window is rebuilt on wake, which causes the delay.", "task:orbit/t_h1e5"),
    ("tidal", "A proposal is dropped when the effect disappears after costs.", "task:tidal/t_i3b0"),
    ("tidal-research", "The out-of-sample period is fixed before the study starts.", "task:tidal/t_i1f6"),
    ("tidal-risk", "Features that use same-day closing data are unsafe.", "task:tidal/t_i2a8"),
    ("anvil", "Anvil has no repository yet. The precondition list comes first.", "task:anvil/t_j1a7"),
]

FACTS = [
    ("harbor", "Tenant data never goes into task text or memory. Use internal ids in examples."),
    ("harbor", "Migrations ship with a count check before and after."),
    ("beacon", "Held-out frames are excluded from every labelling batch by the sampler."),
    ("tidal", "Research only. The floor has no access to any trading account."),
    ("lumen", "The enquiry form uses a hidden field against automated submissions."),
    ("chief", "A blocked task names the decision it waits for, so the founder can answer it directly."),
]

THREADS = {
    "chief": [("What is blocked across all projects today?",
               "Seven tasks are waiting for you. Harbor: the renewal notice period. Beacon: the accuracy claim source and the "
               "report to quote in the grant briefing. Kiln: which machine is the reference. Lumen: which headline. Almanac: "
               "whether to record chapter 5. Tidal: whether to ask for written consent on the price feed licence."),
              ("Which one unblocks the most work?",
               "The Harbor renewal notice period. It blocks the validator task and the default in the running renewal job.")],
    "harbor": [("What is left before lease renewals can ship?",
                "Three things: the notice period decision, the month-end cases (running now as t_413), and the review "
                "finding on the batched backfill in t_411."),
               ("Is the accounting connector still read-only?",
                "Yes. The retry change in t_410 only touches read requests, and it failed its test, so nothing was committed.")],
    "beacon": [("Which benchmark runs are still unreviewed?",
                "t_317, the per-class score table, has no second-model review yet. t_316 was rejected because reviewer "
                "names still appear in the packet header.")],
    "lumen": [("Triage the newest inbound request.",
               "A facilities team asks for a case study page and a contact form change. I prepared a summary, two tasks "
               "and a draft reply in the intake list. The reply is a draft; nothing has been sent.")],
    "tidal": [("What did the floor drop this week, and why?",
               "The mean-reversion proposal. The effect disappears once realistic costs are included, which is one of the "
               "kill criteria we set before the study.")],
    "outreach:redteam": [("What is waiting for my review?",
                          "One item. The outreach draft quotes an accuracy figure from a benchmark that is not public. "
                          "I suggest dropping the figure or asking the authors for the data.")],
}

MEETINGS = [
    ("meeting", "Renewal notices: what can ship without the decision?", "Decide what part of the lease renewal work can ship "
     "before the notice period is decided.", ["harbor", "ledger", "research"], "chief", 20,
     [("harbor", "contribution", "The query and the draft queue can ship. Only the default period is missing, and it is a parameter."),
      ("ledger", "contribution", "Reports do not depend on the period. No change needed on my side."),
      ("research", "dissent", "Shipping with a placeholder default risks someone treating it as decided. I would hide the job behind a flag."),
      ("chief", "synthesis", "Ship the query and the draft queue behind a flag. The founder still has to choose the notice period. "
                             "Dissent noted: research wants the flag to stay off until then, and that is what we will do.")]),
    ("consult", "Is the 4-bit speedup real?", "Kiln asks research how to settle a 30 percent disagreement between two machines.",
     ["kiln", "research"], None, 30,
     [("kiln", "contribution", "Both machines run the same build. One has a newer processor."),
      ("research", "contribution", "Pick one reference machine, exclude warm-up, and report variance. Until then, do not quote the number.")]),
    ("squad", "Enquiry: case study page and form change", "Plan the response to the newest enquiry.",
     ["lumen-web", "lumen-marketing", "lumen-outreach"], "lumen", 5,
     [("lumen-web", "contribution", "The case study content type exists. The page needs a template, about half a day."),
      ("lumen-marketing", "contribution", "I can draft the page text from the notes without any performance claim."),
      ("lumen-outreach", "contribution", "I will prepare the reply draft and a follow-up date."),
      ("lumen", "synthesis", "Two tasks: page template and page text. The reply draft is ready for the founder to read.")]),
]

RECOMMENDATIONS = [
    ("outreach:prospector", "beacon", "outreach", "Follow up with the two labs that asked for a demo",
     "Both replied last week and have no next step.", "Draft a short message offering two time slots."),
    ("harbor", "harbor", "product", "Answer the renewal notice period",
     "It blocks one task and the default in a running job.", "Open the Harbor decisions and choose one option."),
    ("beacon", "beacon", "product", "Refresh the held-out set before round 8",
     "Round 7 reused the round 5 set.", "Decide the refresh rule in the Beacon register."),
    ("lumen-marketing", "lumen", "marketing", "Use the shorter home page headline",
     "It states what the product does in eight words.", "Pick option A in the blocked task."),
    ("ops-readonly", None, "ops", "Raise the Beacon daily budget or move the comparison run",
     "One Beacon job is blocked by the daily budget.", "Change the Beacon limit on the Budgets page, or wait for the reset."),
    ("tidal-risk", "tidal", "stakeholder", "Ask for written consent on the price feed licence",
     "The licence allows research use only with consent.", "Approve sending the request; a person sends it."),
    ("quill", "quill", "ops", "Assign owners for the five open catalogue assets",
     "Five checklist rows have no owner.", "Name an owner per row."),
]

INTAKE = [
    ("Facilities manager (example enquiry)", "Case study page and a change to the contact form",
     "We would like a page describing our project and one more field on the contact form.",
     "Hello. We would like a case study page describing our project, and the contact form should ask for a building name. "
     "Could you tell us what you need from us and how long it takes?", 5,
     ("They ask for a case study page and one extra form field. Both are small. They need to send text and two images.",
      [{"title": "Case study page template", "category": "product", "rationale": "Requested in the enquiry.",
        "next_step": "Build the template from the existing content type."},
       {"title": "Add a building name field to the contact form", "category": "product",
        "rationale": "Requested in the enquiry.", "next_step": "Add the field and update the form checklist."}],
      "Thank you for your message. We can add the page and the form field. Please send the text and two images. "
      "We expect to show you a preview within a week.")),
    ("Office coordinator (example enquiry)", "Question about editor accounts",
     "Can two people edit pages at the same time?",
     "Hello. Can two people edit pages at the same time, and can one of them be limited to drafts?", 30,
     ("They ask about concurrent editing and a drafts-only role. The role question depends on an open decision.",
      [{"title": "Answer after the editor roles decision", "category": "stakeholder",
        "rationale": "The CMS roles decision is open.", "next_step": "Decide the roles, then reply."}],
      "Thank you. Two people can edit different pages at the same time. We are deciding on a drafts-only role and will confirm.")),
    ("Volunteer group (example enquiry)", "Broken link on the events page",
     "The link to the sign-up sheet does not open.",
     "Hello. The sign-up link on the events page shows an error. Could you have a look?", 1, None),
]

IDEAS = [
    ("harbor", "ledger", "harbor", "Share one money type between Harbor and Ledger",
     "Both projects define their own rounding rules for amounts.",
     "Agree on one decimal context and document it in both repositories.",
     "Totals compare exactly between the owner report and the loan dashboard.",
     "Compare one month of totals with the shared rule in a branch.", "Ledger may need a different rule for interest.",
     ["run:harbor/t_409", "task:ledger/t_c1a4"]),
    ("kiln", "beacon", "beacon", "Try the 8-bit model in the labelling pre-pass",
     "The 8-bit model is 1.7x faster with accuracy within 0.4 points.",
     "Use it only for the pre-pass that proposes boxes to human labellers.",
     "Shorter waiting time per labelling batch.", "Run one batch with both models and compare accepted proposals.",
     "The accuracy gap may be larger on night scenes.", ["task:kiln/t_d1c3"]),
    ("outreach:redteam", "beacon", "beacon", "Add a sources section to every round report",
     "Outreach drafts quote figures that are hard to trace.",
     "Each round report ends with the list of figures that may be quoted and where each comes from.",
     "Claim checks take minutes instead of days.", "Add the section to the round 7 report and time the next claim check.",
     "", ["task:beacon/t_b3c2"]),
    ("lumen-web", "quill", "quill", "Reuse the case study template for the catalogue pages",
     "The catalogue pages and case studies have the same layout needs.",
     "Share one page template between the two sites.", "One template to maintain.",
     "Build one catalogue page with the shared template.", "The image ratios differ.", ["task:lumen/t_e5f0"]),
    ("tidal-risk", "tidal-research", "tidal", "Fix the cost model before each study starts",
     "Costs were chosen after seeing results in one earlier study.",
     "Write the cost model into the study brief before any data is read.", "No tuning of costs to save a result.",
     "Apply it to the next study and review the brief.", "", ["task:tidal/t_i3b0"]),
    ("ops-readonly", "chief", "harbor", "Show the oldest pending job on the overview",
     "A job waited 40 minutes last week before anyone noticed.",
     "Add the age of the oldest pending job per project to the daily note.", "Stuck queues are seen the same day.",
     "Write the number into the coordination journal for one week.", "", ["queue:harbor"]),
]


def seed_memory(app) -> None:
    store = app.office_memory_store
    for profile, text, source in NOTES:
        store.add_working_entry(profile, text, source=source, author="demo-seed")
    for profile, text in FACTS:
        store.consolidate_memory(profile, [], text)


def seed_floor_logs(app) -> None:
    """A journal per floor for the last four days, written from the seeded tasks."""
    store = app.office_memory_store
    for floor in office_memory.FLOORS_CONFIG:
        workers = {name.split(":", 1)[-1] for name in floor["workers"]}
        rows = [row for row in TASKS if row[4] in workers and (floor.get("project") in (None, row[0]))]
        running = [row[2] for row in rows if row[3] == "running"]
        blocked = [(row[2], row[10]) for row in rows if row[3] == "blocked"]
        finished = [row[2] for row in rows if row[3] in ("done", "review")]
        name = floor["name"]
        for back in range(4):
            date = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=back)).strftime("%Y-%m-%d")
            if floor["project"] is None:
                rich = ("Coordination reviewed every floor. " + f"{sum(1 for row in TASKS if row[3] == 'blocked')} tasks wait for "
                        "the founder, and the Harbor renewal notice period blocks the most work. Research answered one "
                        "consult from Kiln about a disputed speedup. No cross-project conflict was found.")
                plain = ("The coordinator walked through the whole building and wrote down who is stuck. Most stuck helpers "
                         "are waiting for one answer from the founder. The fact checker helped Kiln decide how to measure "
                         "something fairly. Nothing else needed attention.")
                highlights = ["Blocked work listed per project", "Consult with Kiln on measurement", "No cross-project conflict"]
            else:
                parts = []
                if running:
                    parts.append("In progress: " + "; ".join(running[:3]) + ".")
                if finished and back < 3:
                    parts.append(("Ready for review or done: " if back == 0 else "Finished earlier: ") + "; ".join(finished[:2]) + ".")
                if blocked and back < 2:
                    parts.append("Waiting for the founder: " + blocked[0][1])
                if not parts:
                    parts.append("A quiet day. The backlog was sorted and nothing is blocked.")
                rich = f"{name}. " + " ".join(parts)
                plain = (f"The {name} floor worked on {len(running) or 'no'} thing{'' if len(running) == 1 else 's'} today. "
                         + ("One helper is stuck and needs an answer from the founder before it can go on. " if blocked and back < 2
                            else "Nobody is stuck. ")
                         + ("Some work is finished and waits for someone to read it." if finished else "Nothing new is finished yet."))
                highlights = ([f"Running: {title}" for title in running[:2]] + [f"Blocked: {title}" for title, _ in blocked[:1]]
                              + [f"Finished: {title}" for title in finished[:1]]) or ["Backlog sorted"]
            if back:
                rich = rich.replace("In progress", "Was in progress")
            store.record_floor_log(floor["id"], date, summary_rich=rich, summary_eli14=plain, highlights=highlights)


def seed_chat(app) -> None:
    store = app.chat_store
    with closing(sqlite3.connect(app.cfg.chat_db, timeout=5)) as conn, conn:
        def message(profile, sender, text, at, reply_to=None, meta=None):
            msg_id = hexid("msg-")
            conn.execute("INSERT INTO thread_messages(id,profile,sender,text,reply_to,meta_json,created_at) VALUES(?,?,?,?,?,?,?)",
                         (msg_id, profile, sender, text, reply_to, json.dumps(meta or {}), iso(at)))
            return msg_id

        def turn(kind, profile, ref, at, status="completed", text="", error="", requested_by="founder", priority=20):
            conn.execute("INSERT INTO office_turns(id,kind,profile,ref_id,prompt_context_json,status,priority,result_text,"
                         "error,requested_by,created_at,started_at,finished_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (hexid("turn-"), kind, profile, ref, "{}", status, priority, text, error, requested_by,
                          iso(at), iso(at + 5), iso(at + 45)))

        for index, (profile, pairs) in enumerate(THREADS.items()):
            for step, (question, answer) in enumerate(pairs):
                at = ago(26 - index * 4 - step * 0.2)
                asked = message(profile, "founder", question, at)
                message(profile, profile, answer, at + 45, reply_to=asked)
                turn("chat", profile, profile, at, text=answer)
        message("ops-readonly", "ops-readonly",
                "Morning check. Harbor runner: one job running, two pending, one deferred to the off-peak window. "
                "Beacon runner: one job blocked by the daily budget. Nothing else is stuck.", ago(3), meta={"origin": "proactive"})
        turn("proactive", "ops-readonly", "ops-readonly", ago(3), requested_by="timer")
        message("harbor", "harbor", "Finished the work-order schema task. The result is ready for your review on the board.",
                ago(2.5), meta={"origin": "task_execution", "board": "harbor", "task_id": "t_a3d9",
                                "title": "Work-order schema for inspections"})
        asked = message("kiln", "founder", "Which experiment should run next?", ago(5))
        turn("chat", "kiln", "kiln", ago(5), status="failed",
             error="The Claude sign-in for this account reached its usage limit. Try again after the reset.")
        del asked

        meeting_ids = {}
        for kind, title, topic, participants, synth, hours, entries in MEETINGS:
            meeting_id = hexid("mtg-")
            meeting_ids[title] = meeting_id
            at = ago(hours)
            conn.execute("INSERT INTO office_meetings(id,kind,title,topic,participants_json,synthesize_by,status,created_by,"
                         "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                         (meeting_id, kind, title, topic, json.dumps(participants), synth, "completed", "founder",
                          iso(at), iso(at + 60 * (len(entries) + 1))))
            rows = [("founder", "brief", topic)] + entries
            for step, (speaker, role, text) in enumerate(rows):
                conn.execute("INSERT INTO office_meeting_entries(id,meeting_id,speaker,role,text,dissent,meta_json,created_at) "
                             "VALUES(?,?,?,?,?,?,?,?)",
                             (hexid("entry-"), meeting_id, speaker, role, text, 1 if role == "dissent" else 0, "{}",
                              iso(at + 60 * step)))
                if step:
                    turn(kind, speaker, meeting_id, at + 60 * step, text=text, priority=30 + step)

    for profile, project, category, title, rationale, next_step in RECOMMENDATIONS:
        store.add_recommendation(profile=profile, project=project, category=category, title=title,
                                 rationale=rationale, next_step=next_step, source_ref="demo-seed")
    done = store.add_recommendation(profile="almanac", project="almanac", category="product",
                                    title="Record chapter 2 pick-ups this week",
                                    rationale="Two clicks were found in the master.", next_step="Book one studio hour.")
    store.update_recommendation(done["id"], "accepted")
    skipped = store.add_recommendation(profile="orbit", project="orbit", category="product",
                                       title="Add a second overlay shortcut", rationale="Some keyboards lack the default key.",
                                       next_step="Pick a fallback shortcut.")
    store.update_recommendation(skipped["id"], "dismissed")

    squad = meeting_ids["Enquiry: case study page and form change"]
    for index, (sender, subject, snippet, body, hours, triage) in enumerate(INTAKE):
        item = store.ingest_intake(source="demo", external_id=f"demo-enquiry-{index + 1}", thread_id=f"demo-thread-{index + 1}",
                                   project="lumen", assigned_profile="lumen", sender=sender, recipients="Lumen enquiries",
                                   subject=subject, received_at=iso(ago(hours)), snippet=snippet, body_excerpt=body,
                                   auto_queue_triage=False)
        if triage:
            summary, actions, reply = triage
            store.update_intake_triage(item["id"], triage_summary=summary, recommended_actions=actions, draft_reply=reply)
        if index == 0:
            with closing(sqlite3.connect(app.cfg.chat_db, timeout=5)) as conn, conn:
                conn.execute("UPDATE office_intake SET squad_meeting_id=? WHERE id=?", (squad, item["id"]))


def seed_ideas(app) -> None:
    directory = app.idea_directory()
    agents = {agent["id"] for agent in directory["agents"]}
    projects = {project["id"] for project in directory["projects"]}
    store = app.idea_store
    made = []
    for author, recipient, project, title, observation, proposal, benefit, experiment, doubts, sources in IDEAS:
        made.append(store.create({"author": author, "recipient": recipient, "project": project, "title": title,
                                  "observation": observation, "proposal": proposal, "benefit": benefit,
                                  "experiment": experiment, "uncertainties": doubts, "evidence": sources}, agents, projects))

    def act(idea, **body):
        return store.action(idea["id"], {"revision": idea["revision"], **body}, agents,
                            app._idea_experiment_task, app._idea_lesson)

    # 0: answered, accepted, turned into a draft task and closed with a recorded outcome.
    idea = act(made[0], actor="ledger", action="respond", stance="support",
               text="Agreed for amounts. Interest needs more digits, so keep that separate.", evidence=["task:ledger/t_c1a4"])
    idea = act(idea, actor="founder", action="decide", state="accepted", text="Try it on one month of totals.")
    idea = act(idea, actor="founder", action="create_task")
    act(idea, actor="founder", action="outcome", state="verified",
        text="One month of totals matched exactly with the shared rule.", evidence=["run:harbor/t_409"])
    # 1: the recipient challenged it; waiting for a decision.
    act(made[1], actor="beacon", action="respond", stance="challenge",
        text="Night scenes are the hard case. Compare on a night batch first.", evidence=["task:beacon/t_b7c8"])
    # 2: accepted, the experiment draft exists.
    idea = act(made[2], actor="beacon", action="respond", stance="support", text="This would have saved the current claim check.", evidence=[])
    idea = act(idea, actor="founder", action="decide", state="accepted", text="Start with the round 7 report.")
    act(idea, actor="founder", action="create_task")
    # 3: discussed, then rejected.
    idea = act(made[3], actor="quill", action="comment", text="The catalogue needs a different image ratio.")
    act(idea, actor="founder", action="decide", state="rejected", text="Keep the two templates apart for now.")
    # 4: deferred. 5: new, nobody has answered yet.
    act(made[4], actor="founder", action="decide", state="deferred", text="Good rule. Revisit when the next study is planned.")


def seed_events(root: Path) -> None:
    rows = [
        (70, "info", "run finished: harbor/t_405 rejected (destructive change without an approved plan)", "agent-job"),
        (50, "info", "decision register loaded for harbor (8 items)", "team-api"),
        (30, "info", "run finished: beacon/t_314 success", "agent-job"),
        (28, "info", "run finished: harbor/t_407 success", "agent-job"),
        (26, "info", "office chat: chief answered the founder", "office-worker"),
        (21, "warn", "run finished: harbor/t_408 timeout after 1800 s", "agent-job"),
        (20, "info", "meeting completed: Renewal notices: what can ship without the decision?", "office-worker"),
        (9, "info", "task claimed: beacon/t_b1e5 by beacon", "hermes"),
        (7.5, "info", "run finished: harbor/t_409 success, review approve", "agent-job"),
        (5.8, "warn", "run finished: beacon/t_316 failed, review reject (1 blocking finding)", "agent-job"),
        (5, "warn", "office chat: kiln could not reply (usage limit reached)", "office-worker"),
        (3.2, "warn", "run finished: harbor/t_410 failed (1 test failed)", "agent-job"),
        (3, "info", "morning check written by ops-readonly", "office-worker"),
        (2.4, "info", "run finished: beacon/t_317 success, no review yet", "agent-job"),
        (1.6, "info", "run finished: harbor/t_411 success, review request_changes", "agent-job"),
        (0.9, "info", "run finished: beacon/t_318 success, review approve", "agent-job"),
        (0.85, "warn", "budget: beacon/t_319 blocked, daily budget exhausted", "agent-job"),
        (0.6, "info", "queue: harbor/t_416 deferred to the off-peak window", "queue-worker"),
        (0.4, "info", "run finished: harbor/t_412 success, review approve", "agent-job"),
        (0.1, "info", "run started: harbor/t_413", "queue-worker"),
    ]
    path = root / "state" / "events.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for hours, level, msg, actor in rows:
            handle.write(json.dumps({"ts": iso(ago(hours)), "level": level, "msg": msg, "actor": actor,
                                     "type": "demo.seed"}, sort_keys=True) + "\n")


def seed_decision_answers(root: Path) -> None:
    rows = [("late-fee-rule", 40, "no", None, "Keep late fees manual until reminders have run for a month."),
            ("vendor-portal", 30, "yes", None, "Behind a flag, off by default."),
            ("work-order-priority", 12, None, "Urgent / high / normal / low", "Four levels match what the vendors already use.")]
    path = root / "state" / "decisions" / "harbor.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for item_id, hours, choice, option, note in rows:
            handle.write(json.dumps({"answer_id": "a_" + secrets.token_hex(6), "ts": iso(ago(hours)), "project": "harbor",
                                     "item_id": item_id, "choice": choice, "option": option, "note": note,
                                     "transport": "unix"}, sort_keys=True) + "\n")


# ----------------------------------------------------------------------- app


class DemoApp(team_api.App):
    """The real router. The only difference: the loopback listener counts as the owner surface."""

    def dispatch(self, method, path, query, body, transport="unix", principal="founder"):
        return super().dispatch(method, path, query, body, "unix", principal)


def canned_reply(turn: dict) -> dict:
    context = turn.get("prompt_context") or {}
    kind = turn["kind"]
    if kind == "chat":
        text = (f"{DEMO_NOTE} On a real installation {turn['profile']} would answer your message here, using its role "
                "description, its notes and the project board.")
        return {"text": text}
    if kind in ("consult", "meeting", "squad"):
        if context.get("is_synthesis"):
            return {"text": f"{DEMO_NOTE} The last speaker would summarise the meeting here and list any dissent."}
        return {"text": f"{DEMO_NOTE} {turn['profile']} would give its view on the topic here."}
    if kind == "intake_triage":
        return {"text": f"{DEMO_NOTE} The enquiry would be summarised here.",
                "intake_update": {"summary": f"{DEMO_NOTE} A summary of the enquiry would appear here.", "actions": [],
                                  "draft_reply": ""}}
    return {"text": f"{DEMO_NOTE} A short briefing from {turn['profile']} would appear here."}


def answer_queued_work(app, stop: threading.Event) -> None:
    """Complete queued office turns and peer reviews with a canned reply, so nothing waits forever."""
    while not stop.wait(1.0):
        try:
            turn = app.chat_store.claim_next_turn()
            if turn:
                stop.wait(1.0)
                reply = canned_reply(turn)
                app.chat_store.complete_turn(turn["id"], text=reply["text"], meta={"origin": "demo"},
                                             intake_update=reply.get("intake_update"))
            review = app.idea_store.claim_review()
            if review:
                app.idea_store.finish_review(review["id"], model="none (demo)", usage=0, response={
                    "stance": "question", "text": f"{DEMO_NOTE} The recipient's review of this idea would appear here.",
                    "evidence": []})
        except Exception as exc:  # noqa: BLE001 - the demo keeps serving if a canned reply fails
            team_api.log("warn", "demo responder failed", error=str(exc))


def build(root: Path, port: int):
    registry = collectors.parse_registry_yaml((REPO / "projects.yaml").read_text(encoding="utf-8"))["projects"]
    boards = [row["board"] for row in registry if row.get("board")]
    (root / "proc").mkdir(parents=True)
    (root / "proc" / "loadavg").write_text("0.42 0.38 0.31 1/412 20417\n")
    (root / "proc" / "meminfo").write_text("MemTotal:       16303412 kB\nMemFree:         1201344 kB\n"
                                           "MemAvailable:    9820160 kB\nBuffers:          402112 kB\nCached:          7012440 kB\n")
    (root / "claude").mkdir()
    budget_config = {"enabled": True, "currency": "USD", "timezone": "UTC", "reset_hour": 0, "daily_usd": 6,
                     "per_run_usd": 1.5, "project_daily_usd": 3, "projects": {"beacon": {"daily_usd": 0.5}}}
    write_json(root / "state" / "budgets" / "config.json", budget_config)

    cfg = collectors.Config(
        root=str(root), gates_path=str(REPO / "GATES.md"), projects_path=str(REPO / "projects.yaml"),
        policy_path=str(REPO / "policies" / "policy.yaml"), runner_root=str(root / "runners"),
        hermes_data=str(root / "hermes"), profiles_dir=str(REPO / "profiles"), kanban_dir=str(root / "boards"),
        hindsight_url=HINDSIGHT, decisions_dir=str(REPO / "decisions"), proc_loadavg=str(root / "proc" / "loadavg"),
        proc_meminfo=str(root / "proc" / "meminfo"), disk_path=str(root), host="127.0.0.1", port=port,
        unix_path=str(root / "run" / "team.sock"), token="", hermes_container=CONTAINER, wallet_url=WALLET,
        deepseek_api_key="demo-placeholder", claude_state_dir=str(root / "claude"), office_daily_turns=500,
        profiles_source_dir=str(REPO / "profiles"),
    )
    seed_boards(root, boards)
    write_json(root / "state" / "budgets" / "usage" / "ledger.json", seed_runs(root, budget_config))
    seed_events(root)
    seed_decision_answers(root)

    profiles = [row["name"] for row in collectors._profile_rows(cfg)]
    bank_ids = sorted({row["bank"] for row in registry if row.get("bank")} | {"portfolio", "research"})
    banks = {bank: 40 + (index * 37) % 190 for index, bank in enumerate(bank_ids)}
    standins = Standins(root, profiles, banks)
    app = DemoApp(cfg, collectors.Env(cmd=standins.cmd, http=standins.http))
    seed_memory(app)
    seed_floor_logs(app)
    seed_chat(app)
    seed_ideas(app)
    return cfg, app


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the Team API on 127.0.0.1 with fictional demo data.")
    parser.add_argument("--port", type=int, default=8799)
    args = parser.parse_args()
    root = Path(tempfile.mkdtemp(prefix="the-team-demo-"))
    stop = threading.Event()

    def interrupted(signum, _frame):
        raise SystemExit(128 + signum)  # also covers a signal that arrives while the data is being written

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, interrupted)
    try:
        cfg, app = build(root, args.port)
        threading.Thread(target=answer_queued_work, args=(app, stop), daemon=True).start()
        print(f"demo data in {root} (removed on exit); API on http://127.0.0.1:{args.port}", file=sys.stderr, flush=True)
        return team_api.serve(cfg, app, tcp=True, unix=False)  # installs its own SIGTERM/SIGINT handlers
    except OSError as exc:
        print(f"could not start the demo API on port {args.port}: {exc}", file=sys.stderr)
        return 1
    finally:
        stop.set()
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
