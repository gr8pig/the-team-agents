#!/usr/bin/env python3
"""the-team-api — control-plane read model + task creation for the Team surface.

Serves JSON over two transports from one router:

  * unix socket /run/team/team.sock (mode 0660, group team-ui) for the dashboard container,
    which Caddy proxies at /api/team/*;
  * 127.0.0.1:8788 for host-local clients, with bearer token TEAM_API_TOKEN.

Python 3.12, standard library only. Everything is read-only except POST /tasks, which
shells out to the Hermes container CLI with an argv array, and POST
/decisions/{project}/{item_id}, which appends one line to a decision answer log —
recorded, never executed, and POST /tasks/{board}/{id}/comments, which records task feedback.
"""
from __future__ import annotations

import argparse
import datetime
import grp
import hmac
import json
import os
import re
import secrets
import signal
import stat
import sys
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import ThreadingMixIn, UnixStreamServer
from typing import Any, Optional
from urllib.parse import parse_qs, unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

import collectors  # noqa: E402  (path bootstrap above)
import office_memory  # noqa: E402
import office_ideas  # noqa: E402
import office_chat  # noqa: E402
import office_recall  # noqa: E402
from collectors import Config, Env, redact  # noqa: E402

VERSION = "1.0.0"
ENV_FILE = "/etc/the-team/team-api.env"
MAX_BODY_BYTES = 64 * 1024
BARE_PREFIXES = ("/api/v1", "/api/team", "/api")
SIMPLE_ROUTES = {
    "/": "index", "/index": "index", "/version": "index", "/health": "health",
    "/overview": "overview", "/team": "team", "/queue": "queue", "/memory": "memory", "/gates": "gates",
}
LOG_ROUTE = re.compile(r"^/runs/([A-Za-z0-9][A-Za-z0-9._-]{0,63})/([A-Za-z0-9][A-Za-z0-9._-]{0,63})/log$")
PROJECT_ROUTE = re.compile(r"^/projects/([A-Za-z0-9][A-Za-z0-9._-]{0,63})$")
WORK_ITEM_ROUTE = re.compile(r"^/work/([A-Za-z0-9][A-Za-z0-9._-]{0,63})/([A-Za-z0-9][A-Za-z0-9._-]{0,63})$")
DECISIONS_ROUTE = re.compile(r"^/decisions/([a-z0-9][a-z0-9-]{1,31})$")
DECISION_ITEM_ROUTE = re.compile(r"^/decisions/([a-z0-9][a-z0-9-]{1,31})/([a-z0-9][a-z0-9._-]{0,79})$")
TASK_ROUTE = re.compile(r"^/tasks/([A-Za-z0-9][A-Za-z0-9._-]{0,63})/([A-Za-z0-9][A-Za-z0-9_-]{0,63})(/comments|/actions|/complete)?$")
OFFICE_FLOOR_LOG_ROUTE = re.compile(r"^/office/floors/([A-Za-z0-9][A-Za-z0-9._-]{0,63})/log$")
OFFICE_THREAD_ROUTE = re.compile(r"^/office/threads/([a-z0-9][a-z0-9:_-]{1,48})(?:/turns/(turn-[a-f0-9]{16}))?$")
OFFICE_MEETING_ROUTE = re.compile(r"^/office/meetings/(mtg-[a-f0-9]{16})$")
OFFICE_INTAKE_TRIAGE_ROUTE = re.compile(r"^/office/intake/(intake-[a-f0-9]{16})/(triage|mobilize)$")
OFFICE_REC_ITEM_ROUTE = re.compile(r"^/office/recommendations/(rec-[a-f0-9]{16})$")
DECISION_CHOICES = ("yes", "no", "rethink", "upgrade")
DECISION_NOTE_MAX = 2000
BOARD_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
ASSIGNEE_RE = re.compile(r"^[A-Za-z0-9._@:-]{1,64}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,120}$")
WORKSPACE_RE = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
PROJECT_RE = collectors.PROJECT_RE
RUNNING_STATES = {"running", "in_progress", "active", "started", "queued"}
BLOCKED_STATES = {"blocked", "waiting", "on_hold", "paused", "budget_blocked"}
DONE_STATES = {"done", "closed", "archived", "cancelled", "canceled", "rejected"}
FAILED_STATES = {"failed", "timeout", "rejected"}
RUN_WINDOW_S = 24 * 3600  # runs_recent / runs_failed use the same window as /overview's runs_failed_24h
PROJECT_RUN_LIMIT = 20    # GET /projects/{id} returns the most recent runs for that project
WORK_LIMIT_DEFAULT = 100
WORK_LIMIT_MAX = 200
JOIN_NOTE = ("kanban task id space (t_<hex>) and run-directory task_id space (t_<digits>) "
             "are disjoint; no run carries a board card")
_DECISION_LOCK = threading.Lock()  # serialises decision-answer writes across all requests


def log(level: str, msg: str, **extra: Any) -> None:
    """One JSON object per line on stdout — the only log format this service emits."""
    record = {"ts": collectors.now_iso(), "level": level, "msg": msg, "dur_ms": extra.pop("dur_ms", 0)}
    record.update({k: redact(v) if isinstance(v, str) else v for k, v in extra.items()})
    print(json.dumps(record, sort_keys=True, default=str), flush=True)


def normalize_path(path: str) -> str:
    """Accept /health, /api/v1/health and /api/team/health identically."""
    path = path or "/"
    for prefix in BARE_PREFIXES:
        if path == prefix:
            return "/"
        if path.startswith(prefix + "/"):
            return path[len(prefix):] or "/"
    return path


def _epoch(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed.timestamp()


def _run_project_ids(row: dict) -> set:
    """Every id a run row can be filed under: its own `project` field and its runs/ path."""
    ids = set()
    project = str(row.get("project") or "").strip()
    if project:
        ids.add(project)
    parts = Path(str(row.get("run_dir") or "")).parts
    if len(parts) >= 3:  # <runner_root>/<project>/runs/<task>
        ids.add(parts[-3])
    return ids


class App:
    """Transport-independent router + cache. Both HTTP handlers share one instance."""

    def __init__(self, cfg: Optional[Config] = None, env: Optional[Env] = None) -> None:
        self.cfg = cfg or Config.from_env()
        self.env = env or Env()
        self.started_at = time.time()
        self.requests = 0
        self._cache: dict = {}
        self._lock = threading.Lock()
        self._task_action_lock = threading.Lock()
        self.idea_store = office_ideas.IdeaStore(self.cfg.ideas_db)
        self.office_memory_store = office_memory.OfficeMemoryStore(
            self.cfg.memory_working_dir, self.cfg.memory_floors_dir
        )
        self.chat_store = office_chat.OfficeChatStore(
            self.cfg.chat_db,
            claude_state_dir=self.cfg.claude_state_dir,
            daily_turn_cap=self.cfg.office_daily_turns,
            profiles_dir=self.cfg.profiles_source_dir,
        )

    # --------------------------------------------------------------------- cache

    def _cached(self, key: str, ttl: float, fn):
        """Return (value|None, stale, error); serve the last good value when fn() fails."""
        now = time.time()
        with self._lock:
            entry = self._cache.get(key)
            if entry and now - entry["at"] < ttl:
                return entry["value"], False, None
        try:
            value = fn()
        except Exception as exc:  # noqa: BLE001 - fail-soft is the contract
            error = redact(exc) or exc.__class__.__name__
            with self._lock:
                stale_entry = self._cache.get(key)
            return (stale_entry["value"], True, error) if stale_entry else (None, False, error)
        with self._lock:
            self._cache[key] = {"at": now, "value": value}
        return value, False, None

    def section(self, key: str, ttl: float, fn) -> dict:
        value, stale, error = self._cached(key, ttl, fn)
        if value is None:
            return {"ok": False, "error": error}
        payload = dict(value) if isinstance(value, dict) else {"value": value}
        payload["ok"] = True
        if stale:
            payload.update({"stale": True, "error": error})
        return payload

    # ---------------------------------------------------------------------- auth

    def authorized(self, transport: str, headers: dict) -> bool:
        if transport == "unix" or not self.cfg.token:
            return True
        auth = headers.get("Authorization") or headers.get("authorization") or ""
        supplied = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        supplied = supplied or (headers.get("X-Team-Token") or "").strip()
        return bool(supplied) and hmac.compare_digest(supplied, self.cfg.token)

    # ------------------------------------------------------------------ sections

    def team_section(self) -> dict:
        def build() -> dict:
            data = collectors.team(self.cfg, self.env)
            data.update(collectors.runners(self.cfg, self.env))
            return data

        return self.section("team", 10.0, build)

    def counts(self) -> tuple:
        """Aggregate counters for /overview; reports which sources failed."""
        out = dict.fromkeys(
            ("profiles", "tasks_open", "tasks_running", "tasks_blocked", "runs_failed_24h", "gates_open")
        )
        # Its own cache key: "team" holds the fuller /team payload (profiles plus runners).
        teams = self._cached("team:profiles", 10.0, lambda: collectors.team(self.cfg, self.env))
        if teams[0] is None:
            failed = ["team"]
        else:
            failed = []
            out["profiles"] = len(teams[0].get("profiles") or [])
        tasks = self._cached("tasks", 10.0, lambda: collectors.tasks(self.cfg))[0]
        if tasks is None:
            failed.append("tasks")
        else:
            statuses = [str(row.get("status") or "").strip().lower() for row in tasks.get("tasks") or []]
            out["tasks_open"] = sum(1 for s in statuses if s not in DONE_STATES)
            out["tasks_running"] = sum(1 for s in statuses if s in RUNNING_STATES)
            out["tasks_blocked"] = sum(1 for s in statuses if s in BLOCKED_STATES)
        run_rows = self._cached("runs", 10.0, lambda: collectors.runs(self.cfg))[0]
        if run_rows is None:
            failed.append("runs")
        else:
            cutoff = time.time() - 24 * 3600
            out["runs_failed_24h"] = sum(
                1 for row in run_rows.get("runs") or []
                if str(row.get("status") or row.get("state") or "").lower() in FAILED_STATES
                and (_epoch(row.get("finished_at") or row.get("updated_at") or row.get("started_at")) or 0)
                >= cutoff
            )
        gate_rows = self._cached("gates", 60.0, lambda: collectors.gates(self.cfg))[0]
        if gate_rows is None:
            failed.append("gates")
        else:
            out["gates_open"] = gate_rows.get("open")
        return out, failed

    def health(self) -> dict:
        checks: dict = {}

        def gates_probe() -> dict:
            data = collectors.gates(self.cfg)
            return {"rows": len(data["gates"]), "open": data["open"]}

        def kanban_probe() -> dict:
            boards = collectors._kanban_boards(self.cfg)
            return {"boards": _require(len(boards), f"no boards in {self.cfg.kanban_dir}"),
                    "board_ids": boards}

        def runs_probe() -> dict:
            projects = [entry.name for entry in _dirs(self.cfg.runner_root)]
            return {"projects": len(projects), "names": projects}

        probes = {
            "api": lambda: {"version": VERSION, "uptime_s": round(time.time() - self.started_at, 1)},
            "docker": lambda: {"containers": collectors.docker_containers(self.cfg, self.env)["count"]},
            "hindsight": lambda: _pick_keys(
                collectors.hindsight(self.cfg, self.env), ("status", "banks")
            ),
            "kanban": kanban_probe,
            "runs_root": runs_probe,
            "gates": gates_probe,
            "socket": lambda: {"path": self.cfg.unix_path,
                               "present": Path(self.cfg.unix_path).exists()},
        }
        for name, probe in probes.items():
            started = time.perf_counter()
            try:
                checks[name] = {"ok": True, **probe()}
            except Exception as exc:  # noqa: BLE001 - a probe failure is data, not an error
                checks[name] = {"ok": False, "error": redact(exc) or exc.__class__.__name__}
            checks[name]["ms"] = round((time.perf_counter() - started) * 1000, 1)
        status = "ok" if all(check["ok"] for check in checks.values()) else "degraded"
        return {"ok": status == "ok", "status": status, "checks": checks, "ts": collectors.now_iso()}

    def overview(self) -> dict:
        try:
            host = {"ok": True, **collectors.host_stats(self.cfg)}
        except Exception as exc:  # noqa: BLE001
            host = {"ok": False, "error": redact(exc) or exc.__class__.__name__}
        sections = {
            "docker": self.section("docker", 10.0,
                                   lambda: collectors.docker_containers(self.cfg, self.env)),
            "wallet": self.section("wallet", 300.0, lambda: collectors.wallet(self.cfg, self.env)),
            "hindsight": self.section("hindsight", 10.0, lambda: collectors.hindsight(self.cfg, self.env)),
        }
        counters, failed = self.counts()
        degraded = [name for name, payload in sections.items() if not payload.get("ok") or payload.get("stale")]
        if not host.get("ok"):
            degraded.append("host")
        degraded.extend(failed)
        return {
            "ok": True, "degraded": bool(degraded), "degraded_sources": sorted(set(degraded)),
            "host": host, "counts": counters, "ts": collectors.now_iso(),
            **{name: payload for name, payload in sections.items()},
        }

    def team(self) -> dict:
        section = self.team_section()
        if not section.get("ok"):
            return {"ok": True, "degraded": True, "degraded_sources": ["team"], "error": section.get("error"),
                    "profiles": [], "runners": [], "engines": {}}
        section["degraded"] = bool(section.get("gateway_error"))
        section["degraded_sources"] = ["team"] if section["degraded"] else []
        return section

    def queue(self) -> dict:
        """GET /queue — the read-only execution-path picture for every project."""
        section = self.team_section()
        if not section.get("ok"):
            return {"ok": False, "error": section.get("error"), "projects": []}
        projects = [
            {key: row.get(key) for key in
             ("project", "service", "service_state", "queue", "queue_alert", "concurrency", "worktrees")}
            for row in (section.get("runners") or [])
        ]
        return {"ok": True, "projects": projects, "ts": collectors.now_iso()}

    def tasks(self, board: Optional[str] = None) -> dict:
        try:
            data = collectors.tasks(self.cfg, board)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": redact(exc) or exc.__class__.__name__}
        errors = data.get("board_errors") or []
        return {"ok": True, **data, "degraded": bool(errors),
                "degraded_sources": [row["board"] for row in errors], "ts": collectors.now_iso()}

    def create_task(self, body: Any) -> tuple:
        declared = self._declared_domains(body.get("project")) if isinstance(body, dict) else []
        error = validate_task_body(body, declared)
        if error:
            return 400, {"ok": False, "error": error}
        try:
            payload = collectors.create_task(self.cfg, self.env, body)
        except Exception as exc:  # noqa: BLE001
            return 502, {"ok": False, "error": redact(exc) or exc.__class__.__name__}
        with self._lock:
            self._cache.pop("tasks", None)
        return 200, {**payload, "ts": collectors.now_iso()}

    def capabilities(self, profile: Optional[str]) -> tuple:
        if not isinstance(profile, str) or not ASSIGNEE_RE.fullmatch(profile):
            return 400, {"ok": False, "error": "a valid profile is required"}
        if profile not in {row["name"] for row in collectors._profile_rows(self.cfg)}:
            return 404, {"ok": False, "error": "unknown profile"}
        data = self.section(f"capabilities:{profile}", 60.0,
                            lambda: collectors.capabilities(self.cfg, self.env, profile))
        return 200, {**data, "degraded": not data.get("ok") or data.get("stale", False)}

    def task_detail(self, board: str, task_id: str) -> tuple:
        try:
            data = collectors.task_detail(self.cfg, board, task_id)
        except FileNotFoundError as exc:
            return 404, {"ok": False, "error": redact(exc)}
        except Exception as exc:  # noqa: BLE001
            return 502, {"ok": False, "error": redact(exc)}
        return 200, {"ok": True, **data, "ts": collectors.now_iso()}

    def comment_task(self, board: str, task_id: str, body: Any) -> tuple:
        if not isinstance(body, dict) or set(body) != {"text"}:
            return 400, {"ok": False, "error": "provide a text field only"}
        text = body.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 4000 or "\x00" in text:
            return 400, {"ok": False, "error": "feedback must be 1–4000 characters without NUL bytes"}
        status, detail = self.task_detail(board, task_id)
        if status != 200:
            return status, detail
        if not detail.get("comments_supported"):
            return 409, {"ok": False, "error": "this board does not support task feedback"}
        try:
            payload = collectors.comment_task(self.cfg, self.env, board, task_id, text.strip())
        except Exception as exc:  # noqa: BLE001
            return 502, {"ok": False, "error": redact(exc)}
        with self._lock:
            self._cache.pop("tasks", None)
        log("info", "task feedback recorded", board=board, task_id=task_id, actor="founder")
        return 200, {**payload, "ts": collectors.now_iso()}

    def task_action(self, board: str, task_id: str, body: Any) -> tuple:
        if not isinstance(body, dict) or body.get("action") not in ("edit", "start", "hold", "archive"):
            return 400, {"ok": False, "error": "choose edit, start, hold or archive"}
        action = body["action"]
        allowed = {"action", "revision"} | {"edit": {"fields"}, "start": {"confirmed"}, "hold": {"reason"}, "archive": set()}[action]
        if set(body) - allowed or type(body.get("revision")) is not int or body["revision"] < 0:
            return 400, {"ok": False, "error": "provide the current task revision and only the action's supported fields"}
        with self._task_action_lock:
            return self._apply_task_action(board, task_id, body)

    def _apply_task_action(self, board: str, task_id: str, body: dict) -> tuple:
        status, detail = self.task_detail(board, task_id)
        if status != 200:
            return status, detail
        task = detail["task"]
        if not task.get("controls_supported"):
            return 409, {"ok": False, "error": "task controls require a native Hermes board"}
        if body["revision"] != task["revision"]:
            return 409, {"ok": False, "error": "Task changed since you opened it. Refresh before trying again."}
        profiles = self._known_profiles()
        action = body["action"]
        request = dict(body)
        if action == "edit":
            fields = body.get("fields")
            if not isinstance(fields, dict) or not fields or set(fields) - {"title", "assignee", "priority", "objective", "acceptance"}:
                return 400, {"ok": False, "error": "edit title, assignee, priority, objective or acceptance"}
            for key in ("title", "assignee", "objective"):
                if key in fields and (not isinstance(fields[key], str) or not fields[key].strip() or "\x00" in fields[key]):
                    return 400, {"ok": False, "error": f"{key} must be non-empty text without NUL bytes"}
            if len(fields.get("title", "")) > 200 or len(fields.get("objective", "")) > 12000:
                return 400, {"ok": False, "error": "title or objective is too long"}
            if "assignee" in fields and fields["assignee"] not in profiles:
                return 400, {"ok": False, "error": "choose a known agent profile"}
            if "priority" in fields and fields["priority"] not in collectors.PRIORITY_MAP:
                return 400, {"ok": False, "error": "priority must be low, medium or high"}
            request["fields"] = {key: value.strip() if isinstance(value, str) else value for key, value in fields.items() if key not in ("objective", "acceptance")}
            if "priority" in fields:
                request["fields"]["priority"] = int(collectors.PRIORITY_MAP[fields["priority"]])
            prose, brief = collectors.brief_from_body(task.get("body"))
            if "objective" in fields or "acceptance" in fields:
                if not brief:
                    return 409, {"ok": False, "error": "This older task has no structured brief. Add instructions in feedback or create a follow-up."}
                brief.update({key: fields[key] for key in ("objective", "acceptance") if key in fields})
            if brief:
                brief.update({key: fields[key] for key in ("title", "priority") if key in fields})
                if "priority" in fields and isinstance(brief.get("schedule"), dict):
                    brief["schedule"] = {**brief["schedule"], "priority": fields["priority"]}
                candidate = {**brief, "contract": True, "title": fields.get("title", task.get("title")), "project": task.get("project") or brief.get("project")}
                error = _validate_contract(candidate, self._declared_domains(candidate.get("project")))
                if error:
                    return 400, {"ok": False, "error": error}
                request["fields"]["body"] = collectors.embed_brief(prose, brief)
        elif action == "hold":
            reason = body.get("reason")
            if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000 or "\x00" in reason:
                return 400, {"ok": False, "error": "record a hold reason (1–1000 characters)"}
            request["reason"] = reason.strip()
        elif action == "start":
            if not self.cfg.task_start_enabled:
                return 403, {"ok": False, "error": "Starting tasks from the board awaits owner activation (G8). Drafts and feedback remain available."}
            if body.get("confirmed") is not True:
                return 400, {"ok": False, "error": "confirm starting this task"}
            _, brief = collectors.brief_from_body(task.get("body"))
            if not brief:
                return 409, {"ok": False, "error": "a concrete structured brief is required before starting"}
            schedule = brief.get("schedule") or {}
            if schedule.get("mode") == "off_peak" or schedule.get("not_before") or schedule.get("depends_on"):
                return 409, {"ok": False, "error": "This task requires runner dispatch so Python can enforce its execution window and dependencies. The brief remains saved; direct board start cannot enforce this schedule."}
            candidate = {**brief, "title": task.get("title"), "project": task.get("project") or brief.get("project"), "contract": True}
            error = _validate_contract(candidate, self._declared_domains(candidate.get("project")))
            if error:
                return 400, {"ok": False, "error": error}
            if brief.get("risk") not in ("low", "medium"):
                return 403, {"ok": False, "error": "High-risk work needs a separately approved plan."}
            if task.get("assignee") not in profiles:
                return 400, {"ok": False, "error": "choose a known agent profile before starting"}
            snapshot = collectors.tasks(self.cfg)
            if snapshot.get("board_errors"):
                return 409, {"ok": False, "error": "Cannot check agent capacity while a board is unavailable."}
            active = [row for row in snapshot["tasks"] if row["status"] in ("ready", "running")]
            if len(active) >= 4 or sum(row.get("assignee") == task.get("assignee") for row in active) >= 2:
                return 409, {"ok": False, "error": "Agent capacity is full. Wait for current work to finish."}
            request.update(
                validated_body=task.get("body"),
                risk=brief["risk"],
                worker=brief.get("worker") or "hermes",
                runtime_seconds=int(brief.get("max_runtime_minutes") or 30) * 60,
            )
        try:
            receipt = collectors.task_action(self.cfg, self.env, board, task_id, request, profiles)
        except Exception as exc:  # noqa: BLE001
            return 502, {"ok": False, "error": redact(exc)}
        if receipt.get("ok") is not True:
            return 409, {"ok": False, "error": redact(receipt.get("error"))}
        with self._lock:
            self._cache.pop("tasks", None)
        office_turn = None
        if action == "start":
            _, brief = collectors.brief_from_body(task.get("body"))
            if isinstance(brief, dict) and brief.get("worker") == "claude":
                try:
                    office_turn = self.chat_store.enqueue_task_execution(
                        board=board,
                        task_id=task_id,
                        profile=str(task.get("assignee") or "chief"),
                        title=str(task.get("title") or task_id),
                        project=task.get("project") or brief.get("project") or board,
                        brief=brief,
                        body=str(task.get("body") or ""),
                        requested_by="founder",
                    )
                except Exception as exc:  # noqa: BLE001
                    log("warn", "failed to enqueue office task execution", board=board, task_id=task_id, error=redact(exc))
        log("info", "task action recorded", board=board, task_id=task_id, action=action, actor="founder")
        out = {**receipt, "ts": collectors.now_iso()}
        if office_turn and office_turn.get("turn_id"):
            out["office_turn_id"] = office_turn["turn_id"]
        return 200, out

    def complete_task(self, board: str, task_id: str, body: Any) -> tuple:
        if not isinstance(body, dict):
            return 400, {"ok": False, "error": "JSON object body required"}
        status, detail = self.task_detail(board, task_id)
        if status != 200:
            return status, detail
        task = detail["task"]
        is_fail = bool(body.get("failed"))
        req = {
            "action": "fail" if is_fail else "complete",
            "revision": task["revision"],
            "result": str(body.get("result") or "")[:8000],
            "summary": str(body.get("summary") or "")[:500],
            "error": str(body.get("error") or "")[:500],
            "actor": str(body.get("actor") or "office-worker")[:60],
        }
        profiles = self._known_profiles()
        try:
            receipt = collectors.task_action(self.cfg, self.env, board, task_id, req, profiles)
        except Exception as exc:  # noqa: BLE001
            return 502, {"ok": False, "error": redact(exc)}
        if receipt.get("ok") is not True:
            return 409, {"ok": False, "error": redact(receipt.get("error"))}
        with self._lock:
            self._cache.pop("tasks", None)
        log("info", "task moved to review by office worker", board=board, task_id=task_id, actor=req["actor"])
        return 200, {**receipt, "ts": collectors.now_iso()}

    def _known_profiles(self) -> list:
        names = [row["name"] for row in collectors._profile_rows(self.cfg)]
        seen = set(names)
        try:
            personas = office_chat.load_personas(self.cfg.profiles_source_dir)
            for wid in (personas.get("workers") or {}).keys():
                if wid not in seen:
                    names.append(wid)
                    seen.add(wid)
        except Exception:  # noqa: BLE001
            pass
        return names

    def _declared_domains(self, project: Optional[str]) -> list:
        """The declared domain ids for a registry project (empty when unknown/absent)."""
        if not project:
            return []
        try:
            rows = self._registry_rows()
        except Exception:  # noqa: BLE001 - a missing registry must not wall task creation
            return []
        for row in rows:
            if row.get("id") == project:
                return [domain.get("id") for domain in (row.get("domains") or []) if domain.get("id")]
        return []

    def runs(self, project: Optional[str]) -> dict:
        try:
            data = collectors.runs(self.cfg, project)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": redact(exc) or exc.__class__.__name__}
        return {"ok": True, **data, "degraded": False, "ts": collectors.now_iso()}

    def budgets(self, project: Optional[str]) -> dict:
        try:
            return {"ok": True, **collectors.budgets(self.cfg, project)}
        except Exception as exc:
            return {"ok": False, "degraded": True, "error": redact(exc)}

    def save_budgets(self, body: Any, transport: str) -> tuple:
        # Runner bearer credentials are sufficient to read, never to raise limits.
        if transport != "unix":
            return 403, {"ok": False, "error": "budget controls require the owner surface"}
        try:
            collectors.runner_budget.validate_config(body)
        except Exception as exc:
            return 400, {"ok": False, "error": redact(exc)}
        try:
            return 200, {"ok": True, **collectors.save_budgets(self.cfg, body)}
        except Exception as exc:
            return 503, {"ok": False, "error": redact(exc)}

    def usage(self, project: Optional[str]) -> dict:
        try:
            return {"ok": True, **collectors.usage_summary(self.cfg, project)}
        except Exception as exc:
            return {"ok": False, "degraded": True, "error": redact(exc)}

    def run_log(self, project: str, task_id: str, query: dict) -> tuple:
        try:
            tail = int(query.get("tail") or 200)
        except ValueError:
            return 400, {"ok": False, "error": "tail must be an integer"}
        try:
            payload = collectors.run_log(
                self.cfg, project, task_id, (query.get("stream") or "stdout").strip().lower(), tail
            )
        except FileNotFoundError:
            return 404, {"ok": False, "error": f"no log for {project}/{task_id} ({query.get('stream')})"}
        except Exception as exc:  # noqa: BLE001
            return 400, {"ok": False, "error": redact(exc) or exc.__class__.__name__}
        return 200, {**payload, "ok": True}

    def work(self, query: dict) -> dict:
        """GET /work — the run list from loop 03's list shape, no kanban join (DISJOINT)."""
        project = query.get("project")
        status = (query.get("status") or "").strip().lower()
        try:
            limit = int(query.get("limit") or WORK_LIMIT_DEFAULT)
        except (TypeError, ValueError):
            limit = WORK_LIMIT_DEFAULT
        limit = max(1, min(limit, WORK_LIMIT_MAX))
        try:
            data = collectors.runs(self.cfg, project)
        except Exception as exc:  # noqa: BLE001 - invalid project / unreadable root is an empty list
            return {"ok": False, "error": redact(exc) or exc.__class__.__name__}
        items = data.get("runs") or []
        if status:
            items = [row for row in items
                     if str(row.get("status") or row.get("state") or "").strip().lower() == status]
        total = len(items)
        return {"ok": True,
                "join": {"status": "disjoint", "note": JOIN_NOTE},
                "project": project, "status": status or None, "items": items[:limit],
                "total": total, "limit": limit, "cap": WORK_LIMIT_MAX,
                "degraded": False, "ts": collectors.now_iso()}

    def work_item(self, project: str, task_id: str) -> tuple:
        """GET /work/{project}/{task_id} — loop 03's run_detail plus the disjoint join note."""
        if not collectors.PROJECT_RE.match(project or ""):
            return 400, {"ok": False, "error": f"invalid project id: {project!r}"}
        if not collectors.TASK_ID_RE.match(task_id or ""):
            return 400, {"ok": False, "error": f"invalid task id: {task_id!r}"}
        try:
            known = {row["id"] for row in self._registry_rows()}
        except Exception:  # noqa: BLE001 - a missing registry degrades, not a 404 wall
            known = None
        if known is not None and project not in known:
            return 404, {"ok": False, "error": "unknown project"}
        root = Path(self.cfg.runner_root).resolve()
        run_dir = (Path(self.cfg.runner_root) / project / "runs" / task_id).resolve()
        if run_dir != root and root not in run_dir.parents:
            return 400, {"ok": False, "error": "run directory escapes runner_root"}
        if not run_dir.is_dir():
            return 404, {"ok": False, "error": f"unknown task_id for project {project}"}
        try:
            detail = collectors.run_detail(self.cfg, project, task_id)
        except Exception as exc:  # noqa: BLE001
            return 400, {"ok": False, "error": redact(exc) or exc.__class__.__name__}
        return 200, {"ok": True, "join": {"status": "disjoint", "note": JOIN_NOTE}, **detail}

    def reviews(self, query: dict) -> dict:
        """GET /reviews — verdict rows plus the measured review-coverage number."""
        project = (query.get("project") or "").strip() or None
        verdict = (query.get("verdict") or "").strip() or None
        severity = (query.get("severity") or "").strip() or None
        try:
            limit = int(query.get("limit") or 50)
        except (TypeError, ValueError):
            limit = 50
        try:
            data = collectors.reviews(self.cfg, project, verdict, severity, limit)
        except Exception as exc:  # noqa: BLE001 - invalid project / unreadable root is empty
            return {"ok": False, "error": redact(exc) or exc.__class__.__name__}
        return {"ok": True, **data, "degraded": False, "ts": collectors.now_iso()}

    def memory(self) -> dict:
        return self.section("memory", 10.0, lambda: collectors.hindsight_banks(self.cfg, self.env))

    def gates(self) -> dict:
        return self.section("gates", 60.0, lambda: collectors.gates(self.cfg))

    def events(self, limit: int) -> dict:
        try:
            payload = collectors.events(self.cfg, limit)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": redact(exc) or exc.__class__.__name__}
        return {**payload, "ok": True, "ts": collectors.now_iso()}

    # ------------------------------------------------------------------ decisions

    def _decision_register_or_error(self, project: str):
        """(register, None) on success, else (None, (status, payload)) to return as-is.

        Unknown project uses the same registry lookup as /projects/{id} and /work/{..}:
        a missing/unreadable projects.yaml degrades (``known = None``) rather than
        walling the route, exactly like ``work_item`` above.
        """
        try:
            known = {row["id"] for row in self._registry_rows()}
        except Exception:  # noqa: BLE001 - a missing registry must not wall this route
            known = None
        if known is not None and project not in known:
            return None, (404, {"ok": False, "error": "unknown project"})
        try:
            register = collectors.decision_register(self.cfg, project)
        except FileNotFoundError:
            return None, (404, {"ok": False, "error": "no decision register"})
        except Exception as exc:  # noqa: BLE001 - malformed register degrades, never 500s
            log("warn", "decision register unreadable", project=project,
                error=redact(exc) or exc.__class__.__name__)
            return None, (200, {"ok": False, "error": "register unreadable", "degraded": True})
        return register, None

    def decisions(self, project: str) -> tuple:
        """GET /decisions/{project} — the register plus live gate/answer overlays."""
        register, error = self._decision_register_or_error(project)
        if error:
            return error
        answers = collectors.decision_answers(self.cfg, project)
        gates_payload = self._cached("gates", 60.0, lambda: collectors.gates(self.cfg))[0]
        degraded_sources = []
        if gates_payload is None:
            degraded_sources.append("gates")
            gate_by_id = {}
        else:
            gate_by_id = {row.get("id"): row.get("status") for row in gates_payload.get("gates") or []}
        items = []
        total = blocking = answered = 0
        for item in register["items"]:
            row = dict(item)
            gate_id = item.get("gate")
            row["gate_status"] = gate_by_id.get(gate_id) if gate_id else None
            latest = answers["latest"].get(item["id"])
            row["answer"] = ({"answer_id": latest.get("answer_id"), "ts": latest.get("ts"),
                              "choice": latest.get("choice"), "option": latest.get("option"),
                              "note": latest.get("note")} if latest else None)
            row["answers_count"] = answers["counts"].get(item["id"], 0)
            items.append(row)
            total += 1
            if item.get("blocking") is True:
                blocking += 1
            if row["answer"] is not None:
                answered += 1
        return 200, {
            "ok": True, "project": project, "as_of": register.get("as_of"), "note": register.get("note"),
            "groups": register.get("groups"), "items": items,
            "counts": {"total": total, "blocking": blocking, "answered": answered,
                      "unanswered": total - answered},
            "skipped_lines": answers.get("skipped_lines", 0),
            "degraded": bool(degraded_sources), "degraded_sources": degraded_sources,
            "ts": collectors.now_iso(),
        }

    def _validate_decision_answer(self, item: dict, body: Any) -> Optional[str]:
        if not isinstance(body, dict):
            return "body must be a JSON object"
        unknown = set(body) - {"choice", "option", "note"}
        if unknown:
            return f"unknown field(s): {', '.join(sorted(unknown))}"
        choice = body.get("choice")
        if choice is not None and choice not in DECISION_CHOICES:
            return "choice must be one of yes, no, rethink, upgrade, or null"
        option = body.get("option")
        if option is not None and (not isinstance(option, str) or option not in (item.get("options") or [])):
            return "option must be null or exactly one of this item's options"
        note = body.get("note")
        if note is not None and not isinstance(note, str):
            return "note must be a string"
        note = (note or "").strip()
        if len(note) > DECISION_NOTE_MAX:
            return f"note must be at most {DECISION_NOTE_MAX} characters"
        if any(unicodedata.category(ch) == "Cc" and ch not in "\n\t" for ch in note):
            return "note contains control characters other than newline/tab"
        if choice is None and option is None and not note:
            return "at least one of choice, option or a non-empty note is required"
        return None

    def answer_decision(self, project: str, item_id: str, body: Any, transport: str) -> tuple:
        """POST /decisions/{project}/{item_id} — the second (and only other) write."""
        register, error = self._decision_register_or_error(project)
        if error:
            return error
        item = next((entry for entry in register["items"] if entry["id"] == item_id), None)
        if item is None:
            return 404, {"ok": False, "error": "unknown item"}
        error = self._validate_decision_answer(item, body)
        if error:
            return 400, {"ok": False, "error": error}
        note = (body.get("note") or "").strip()
        record = {
            "answer_id": f"a_{secrets.token_hex(6)}", "ts": collectors.now_iso(), "project": project,
            "item_id": item_id, "choice": body.get("choice"), "option": body.get("option"),
            "note": note, "transport": transport,
        }
        with _DECISION_LOCK:
            try:
                result = collectors.record_decision_answer(self.cfg, project, record)
            except Exception as exc:  # noqa: BLE001 - a write failure must not crash the router
                log("error", "could not record decision answer", project=project, item_id=item_id,
                    error=redact(exc) or exc.__class__.__name__)
                return 500, {"ok": False, "error": "could not record answer"}
        if result.get("event_error"):
            log("warn", "decision answered but the audit event write failed", project=project,
                item_id=item_id, answer_id=record["answer_id"], error=result["event_error"])
        answers_count = collectors.decision_answers(self.cfg, project)["counts"].get(item_id, 0)
        return 200, {
            "ok": True, "project": project, "item_id": item_id,
            "answer": {"answer_id": record["answer_id"], "ts": record["ts"], "choice": record["choice"],
                      "option": record["option"], "note": record["note"]},
            "answers_count": answers_count, "ts": collectors.now_iso(),
        }

    # ------------------------------------------------------------------- projects

    def _registry_rows(self) -> list:
        """Parsed projects.yaml rows; the TTL cache puts an edit live within 30 s."""
        value, _, error = self._cached("projects_registry", 30.0,
                                       lambda: collectors.projects_registry(self.cfg))
        if value is None:
            raise RuntimeError(error or "registry unavailable")
        return value

    def _rollups(self) -> tuple:
        """(tasks, runs, banks) payloads — the same cache keys /tasks, /runs, /memory use.

        A None entry means that source failed; the caller nulls only that source's fields.
        """
        tasks = self._cached("tasks", 10.0, lambda: collectors.tasks(self.cfg))[0]
        runs = self._cached("runs", 10.0, lambda: collectors.runs(self.cfg))[0]
        banks = self._cached("memory", 10.0,
                             lambda: collectors.hindsight_banks(self.cfg, self.env))[0]
        return tasks, runs, banks

    def _domain_rows(self, entry: dict, task_rows: list, run_rows: list,
                     tasks_ok: bool, runs_ok: bool, cutoff: float) -> list:
        """Enrich each registry domain with the same-window rollups as the project row.

        Attribution uses the fixed precedence in ``collectors.attribute``; a degraded
        source nulls only that source's domain fields (never the registry facts).
        """
        domains = entry.get("domains") or []
        if not domains:
            return []
        board = str(entry.get("board") or "")
        board_tasks = [row for row in task_rows if str(row.get("board") or "") == board]
        recent_runs = [row for row in run_rows
                       if entry["id"] in _run_project_ids(row)
                       and (_epoch(row.get("started_at") or row.get("updated_at")
                                     or row.get("finished_at")) or 0) >= cutoff]
        out = []
        for domain in domains:
            enriched = dict(domain)
            if not tasks_ok:
                enriched["open_tasks"] = None
                enriched["running_tasks"] = None
            else:
                open_tasks = running_tasks = 0
                for task in board_tasks:
                    attribution = collectors.attribute(task, domains)
                    if attribution and attribution["id"] == domain["id"]:
                        state = str(task.get("status") or "").strip().lower()
                        if state not in DONE_STATES:
                            open_tasks += 1
                        if state in RUNNING_STATES:
                            running_tasks += 1
                enriched["open_tasks"] = open_tasks
                enriched["running_tasks"] = running_tasks
            if not runs_ok:
                enriched["runs_recent"] = None
                enriched["runs_failed"] = None
            else:
                runs_recent = runs_failed = 0
                for run in recent_runs:
                    attribution = collectors.attribute(run, domains)
                    if attribution and attribution["id"] == domain["id"]:
                        runs_recent += 1
                        if str(run.get("status") or run.get("state") or "").lower() in FAILED_STATES:
                            runs_failed += 1
                enriched["runs_recent"] = runs_recent
                enriched["runs_failed"] = runs_failed
            out.append(enriched)
        return out

    def _project_rows(self) -> list:
        """One row per registry project: registry fields plus cheap rollups."""
        rows = self._registry_rows()
        tasks_payload, runs_payload, banks_payload = self._rollups()
        task_rows = (tasks_payload or {}).get("tasks") or []
        run_rows = (runs_payload or {}).get("runs") or []
        banks = {str(bank.get("bank_id")): bank
                 for bank in (banks_payload or {}).get("banks") or []}
        cutoff = time.time() - RUN_WINDOW_S
        out = []
        for entry in rows:
            degraded = []
            if tasks_payload is None:
                open_tasks = running_tasks = None
                degraded.append("tasks")
            else:
                statuses = [str(row.get("status") or "").strip().lower() for row in task_rows
                            if str(row.get("board") or "") == str(entry.get("board") or "")]
                open_tasks = sum(1 for state in statuses if state not in DONE_STATES)
                running_tasks = sum(1 for state in statuses if state in RUNNING_STATES)
            if runs_payload is None:
                runs_recent = runs_failed = None
                degraded.append("runs")
            else:
                recent = [row for row in run_rows
                          if entry["id"] in _run_project_ids(row)
                          and (_epoch(row.get("started_at") or row.get("updated_at")
                                      or row.get("finished_at")) or 0) >= cutoff]
                runs_recent = len(recent)
                runs_failed = sum(1 for row in recent
                                  if str(row.get("status") or row.get("state") or "").lower()
                                  in FAILED_STATES)
            if banks_payload is None:
                bank_facts = None
                degraded.append("hindsight")
            else:
                bank = banks.get(str(entry.get("bank") or ""))
                bank_facts = int(bank.get("fact_count") or 0) if bank else None
            domain_rows = self._domain_rows(entry, task_rows, run_rows,
                                            tasks_payload is not None,
                                            runs_payload is not None, cutoff)
            out.append({**entry, "domains": domain_rows,
                        "open_tasks": open_tasks, "running_tasks": running_tasks,
                        "runs_recent": runs_recent, "runs_failed": runs_failed,
                        "bank_facts": bank_facts, "degraded_sources": degraded})
        return out

    def projects(self) -> dict:
        try:
            rows = self._project_rows()
        except Exception as exc:  # noqa: BLE001 - the registry is the one hard dependency
            log("warn", "projects registry unavailable", error=redact(exc) or exc.__class__.__name__)
            return {"ok": False, "error": "registry unavailable", "degraded": True,
                    "projects": [], "ts": collectors.now_iso()}
        broken = sorted({source for row in rows for source in row["degraded_sources"]})
        return {"ok": True, "projects": rows, "degraded": bool(broken),
                "degraded_sources": broken, "ts": collectors.now_iso()}

    def project(self, project_id: str) -> tuple:
        """One registry row plus that board's tasks, its recent runs and its relatives."""
        try:
            rows = self._project_rows()
        except Exception as exc:  # noqa: BLE001
            log("warn", "projects registry unavailable", error=redact(exc) or exc.__class__.__name__)
            return 200, {"ok": False, "error": "registry unavailable", "degraded": True,
                         "ts": collectors.now_iso()}
        row = next((item for item in rows if item["id"] == project_id), None)
        if row is None:
            return 404, {"ok": False, "error": "unknown project"}
        tasks_payload = self._cached("tasks", 10.0, lambda: collectors.tasks(self.cfg))[0]
        domains = row.get("domains") or []
        task_list = ([task for task in (tasks_payload or {}).get("tasks") or []
                      if str(task.get("board") or "") == str(row.get("board") or "")]
                     if tasks_payload is not None else [])
        attributed_tasks = []
        unassigned_tasks = 0
        for task in task_list:
            attribution = collectors.attribute(task, domains)
            task = dict(task)
            task["domain"] = attribution
            if attribution is None:
                unassigned_tasks += 1
            attributed_tasks.append(task)
        runs_payload = self._cached("runs", 10.0, lambda: collectors.runs(self.cfg))[0]
        mine = [run for run in (runs_payload or {}).get("runs") or []
                if project_id in _run_project_ids(run)]
        mine.sort(key=lambda run: (str(run.get("started_at") or ""), str(run.get("task_id") or "")),
                  reverse=True)
        attributed_runs = []
        unassigned_runs = 0
        for run in mine[:PROJECT_RUN_LIMIT]:
            attribution = collectors.attribute(run, domains)
            run = dict(run)
            run["domain"] = attribution
            if attribution is None:
                unassigned_runs += 1
            attributed_runs.append(run)
        payload = {"ok": True, "degraded": bool(row["degraded_sources"]), **row,
                   "tasks": attributed_tasks, "runs": attributed_runs,
                   "unassigned": {"tasks": unassigned_tasks, "runs": unassigned_runs}}
        if row.get("parent"):
            parents, siblings = _relatives(rows, row)
            payload["parents"] = parents
            payload["siblings"] = siblings
        payload["ts"] = collectors.now_iso()
        return 200, payload

    # ------------------------------------------------------------------ ideas

    def idea_directory(self):
        projects = collectors.projects_registry(self.cfg)
        by_profile = {p['profile']: p['id'] for p in projects if p.get('profile')}
        descriptions = {p['name']: p['description'] for p in collectors._profile_rows(self.cfg)}
        profiles = set(descriptions) | set(by_profile) | {'chief', 'research', 'ops-readonly'}
        profiles |= {w for f in office_memory.FLOORS_CONFIG for w in f['workers'] if ':' in w}
        agents = []
        for profile in sorted(profiles):
            summary = office_memory.DEFAULT_WORKER_SUMMARIES.get(profile, {})
            agents.append({'id': profile, 'label': profile.split(':', 1)[-1].replace('-', ' ').title(),
                           'project': office_memory.project_for_worker(profile) if ':' in profile else by_profile.get(profile),
                           'description': descriptions.get(profile) or summary.get('summary_rich', '')})
        return {'agents': agents, 'projects': [{'id': p['id'], 'name': p['name']} for p in projects]}

    def idea_principal(self, headers):
        """Scoped credentials never authorize other API routes or founder actions."""
        token = (headers.get('Authorization') or '').removeprefix('Bearer ')
        if not token:
            return None
        try:
            tokens = json.loads(Path(self.cfg.idea_agent_tokens).read_text())
        except (OSError, ValueError):
            return None
        for profile, expected in tokens.items():
            if isinstance(expected, str) and expected and hmac.compare_digest(token, expected):
                return profile
        return None

    def office_ideas(self, method, path, query, body, principal='founder'):
        try:
            directory = self.idea_directory()
            agents = {a['id'] for a in directory['agents']}
            projects = {p['id'] for p in directory['projects']}
            if principal != 'founder' and principal not in agents:
                raise office_ideas.IdeaError('unknown agent credential', 403)
            if path == '/office/ideas/directory' and method == 'GET':
                return 200, {'ok': True, **directory}
            if path == '/office/ideas':
                if method == 'GET':
                    # Agent inbox is isolated; cross-project collaboration uses directed proposals.
                    profile = principal if principal != 'founder' else query.get('profile')
                    return 200, {'ok': True, 'ideas': self.idea_store.list(profile, query.get('project'))}
                if method == 'POST':
                    if not isinstance(body, dict) or body.get('author') != principal:
                        raise office_ideas.IdeaError('author must match authenticated identity', 403)
                    return 201, {'ok': True, 'idea': self.idea_store.create(body, agents, projects)}
            match = re.fullmatch(r'/office/ideas/(idea-[a-f0-9]{16})(/actions)?', path)
            if not match:
                return 404, {'ok': False, 'error': 'not found'}
            idea = self.idea_store.get(match[1])
            if principal != 'founder' and principal not in {idea['author'], idea['recipient']}:
                raise office_ideas.IdeaError('idea is not in this agent inbox', 403)
            if method == 'GET' and not match[2]:
                return 200, {'ok': True, 'idea': idea}
            if method == 'POST' and match[2]:
                if not isinstance(body, dict) or body.get('actor') != principal:
                    raise office_ideas.IdeaError('actor must match authenticated identity', 403)
                result = self.idea_store.action(match[1], body, agents, self._idea_experiment_task, self._idea_lesson)
                return 200, {'ok': True, 'idea': result}
            return 405, {'ok': False, 'error': 'method not allowed'}
        except office_ideas.IdeaError as exc:
            return exc.status, {'ok': False, 'error': str(exc)}
        except Exception as exc:
            return 503, {'ok': False, 'error': redact(exc) or 'idea service unavailable'}

    def _idea_lesson(self, idea):
        project = next(p for p in collectors.projects_registry(self.cfg) if p['id'] == idea['project'])
        return self.office_memory_store.record_idea_outcome(idea, project['profile'] or project['id'])

    def _idea_experiment_task(self, idea):
        project = next(p for p in collectors.projects_registry(self.cfg) if p['id'] == idea['project'])
        # Assign to the affected project's lead, even if the reviewer works elsewhere.
        body = {'board': project['board'] or project['id'], 'project': project['id'],
                'title': ('Experiment: ' + idea['title'])[:200],
                'assignee': project['profile'] or project['id'], 'priority': 'medium',
                'idempotency_key': 'office-' + idea['id'],
                'body': '\n\n'.join(['Source idea: ' + idea['id'],
                    'Observation: ' + idea['observation'], 'Proposal: ' + idea['proposal'],
                    'Expected benefit: ' + idea['benefit'], 'Experiment: ' + idea['experiment'],
                    'Uncertainties: ' + idea['uncertainties'], 'Evidence: ' + '\n'.join(idea['evidence']),
                    'Draft only. Complete scope, acceptance criteria and risk assessment before starting.'])}
        result = collectors.create_task(self.cfg, self.env, body)
        with self._lock:
            self._cache.pop('tasks', None)
        return result

    # ------------------------------------------------------------------ office memory & floors

    def office_memory(self, profile: Optional[str]) -> tuple:
        if not profile or not office_memory.PROFILE_RE.match(profile):
            return 400, {"ok": False, "error": "valid profile is required"}
        data = self.office_memory_store.get_worker_memory(profile)
        # A profile's SOUL.md names its bank; several seats can share one project bank.
        declared = next((row["bank"] for row in collectors._profile_rows(self.cfg)
                         if row["name"] == data["profile"] and row.get("bank")), None)
        if declared:
            data["long_term"]["bank"] = str(declared).split("+")[0]
        bank = data["long_term"]["bank"]
        try:
            hbanks = self.section("memory", 10.0, lambda: collectors.hindsight_banks(self.cfg, self.env))
            if hbanks.get("ok"):
                banks_list = hbanks.get("banks", [])
                matching = next((b for b in banks_list if b.get("bank_id") == bank), None)
                if matching:
                    data["long_term"]["status"] = "available"
                    data["long_term"]["facts_count"] = matching.get("fact_count", 0)
                    data["long_term"]["last_document_at"] = matching.get("last_document_at")
                else:
                    data["long_term"]["status"] = "unavailable"
                    data["long_term"]["error"] = "Memory bank is not registered in Hindsight."
                    data["long_term"]["facts_count"] = None
            else:
                data["long_term"]["status"] = "unavailable"
                data["long_term"]["error"] = hbanks.get("error") or "hindsight unavailable"
        except Exception as exc:
            data["long_term"]["status"] = "unavailable"
            data["long_term"]["error"] = str(exc)
        return 200, {"ok": True, **data}

    def office_memory_working_post(self, body: Any) -> tuple:
        if not isinstance(body, dict):
            return 400, {"ok": False, "error": "JSON body must be an object"}
        profile = body.get("profile")
        if not profile or not office_memory.PROFILE_RE.match(str(profile)):
            return 400, {"ok": False, "error": "valid profile is required"}
        text = str(body.get("text") or "").strip()
        if not text:
            return 400, {"ok": False, "error": "text is required"}
        source = str(body.get("source") or "user").strip()
        focus = str(body["focus"]).strip() if body.get("focus") else None
        author = str(body["author"]).strip() if body.get("author") else None
        entry = self.office_memory_store.add_working_entry(str(profile), text, source=source, focus=focus, author=author)
        return 200, {"ok": True, "entry": entry}

    def office_memory_summaries_post(self, body: Any) -> tuple:
        if not isinstance(body, dict):
            return 400, {"ok": False, "error": "JSON body must be an object"}
        profile = body.get("profile")
        if not profile or not office_memory.PROFILE_RE.match(str(profile)):
            return 400, {"ok": False, "error": "valid profile is required"}
        summary_rich = str(body["summary_rich"]).strip() if "summary_rich" in body else None
        summary_eli14 = str(body["summary_eli14"]).strip() if "summary_eli14" in body else None
        if summary_rich is None and summary_eli14 is None:
            return 400, {"ok": False, "error": "either summary_rich or summary_eli14 is required"}
        res = self.office_memory_store.update_worker_summaries(str(profile), summary_rich, summary_eli14)
        return 200, res

    def office_memory_consolidate_post(self, body: Any) -> tuple:
        if not isinstance(body, dict):
            return 400, {"ok": False, "error": "JSON body must be an object"}
        profile = body.get("profile")
        if not profile or not office_memory.PROFILE_RE.match(str(profile)):
            return 400, {"ok": False, "error": "valid profile is required"}
        summary = str(body.get("summary") or "").strip()
        if not summary:
            return 400, {"ok": False, "error": "summary is required"}
        entry_ids = [str(e) for e in body.get("entry_ids", []) if isinstance(e, str)]
        bank = str(body["bank"]).strip() if body.get("bank") else None
        res = self.office_memory_store.consolidate_memory(str(profile), entry_ids, summary, bank=bank)
        return 200, res

    def office_memory_recall(self, profile: Optional[str], q: Optional[str], limit: Optional[str]) -> tuple:
        if not profile or not office_memory.PROFILE_RE.match(profile):
            return 400, {"ok": False, "error": "valid profile is required"}
        if not q or not str(q).strip():
            return 400, {"ok": False, "error": "q (query) is required"}
        lim = int(limit) if limit and limit.isdigit() else 5
        results = self.office_memory_store.recall_memory(profile, str(q).strip(), limit=lim)
        return 200, {"ok": True, "profile": profile, "query": q, "results": results}

    # ------------------------------------------- recall, needs-you queue, briefs
    def _office_viewer_project(self, profile: str) -> Optional[str]:
        workers = office_chat.load_personas(self.cfg.profiles_source_dir).get("workers", {})
        worker = workers.get(profile) or {}
        if worker.get("project"):
            return worker["project"]
        return profile

    def _office_tasks(self, degraded: list) -> list:
        payload = self.tasks()
        if not payload.get("ok"):
            degraded.append("tasks")
            return []
        degraded.extend(f"tasks:{name}" for name in payload.get("degraded_sources") or [])
        return payload.get("tasks") or []

    def _office_registers(self, degraded: list) -> list:
        """Every readable decision register, each item carrying its latest answer."""
        out = []
        for path in sorted(Path(self.cfg.decisions_dir).glob("*.json")):
            project = path.stem
            try:
                # Status sidecars live in the same folder; only files with items are registers.
                if not json.loads(path.read_text(encoding="utf-8", errors="replace")).get("items"):
                    continue
                register = collectors.decision_register(self.cfg, project)
                latest = collectors.decision_answers(self.cfg, project)["latest"]
                items = [{**item, "answered": latest.get(item.get("id"))} for item in register.get("items") or []]
            except Exception:  # noqa: BLE001 - one bad register must not hide the rest
                degraded.append(f"decisions:{project}")
                continue
            if items:
                out.append({"project": project, "as_of": register.get("as_of"), "items": items})
        return out

    def _office_documents(self, tasks: list, registers: list, degraded: list) -> list:
        """Every record worth recalling, in one shape. Inbound intake is excluded on purpose."""
        docs: list = []

        def gather(name, fn):
            try:
                docs.extend(fn())
            except Exception as exc:  # noqa: BLE001 - search what is readable
                log("warn", "recall source unreadable", source=name, error=redact(exc))
                degraded.append(name)

        gather("memory", self.office_memory_store.recall_records)
        gather("chat", self.chat_store.recall_records)
        gather("tasks", lambda: [{
            "id": f"task:{t.get('board')}:{t.get('id')}", "kind": "task", "profile": t.get("assignee"),
            "project": t.get("project") or t.get("board"), "board": t.get("board"), "task_id": t.get("id"),
            "title": t.get("title") or "",
            "text": " ".join(str(v) for v in (
                t.get("status"), t.get("blocked_reason"), t.get("body"),
                (t.get("latest_run") or {}).get("summary"), (t.get("latest_run") or {}).get("error"),
            ) if v),
            "at": t.get("updated_at") or t.get("created_at"),
        } for t in tasks])
        gather("decisions", lambda: [{
            "id": f"decision:{r['project']}:{i.get('id')}", "kind": "decision", "project": r["project"],
            "title": str(i.get("title") or i.get("id") or ""), "state": "answered" if i.get("answered") else "unanswered",
            "text": " ".join(str(v) for v in (
                i.get("question"), i.get("context"), i.get("recommendation"),
                (i.get("answered") or {}).get("choice"), (i.get("answered") or {}).get("option"),
                (i.get("answered") or {}).get("note"),
            ) if v),
            "at": (i.get("answered") or {}).get("ts") or i.get("doc_date") or r.get("as_of"),
        } for r in registers for i in r["items"]])
        gather("recommendations", lambda: [{
            "id": rec["id"], "kind": "recommendation", "profile": rec["profile"], "project": rec["project"],
            "parties": [rec["profile"]], "title": rec["title"],
            "text": f"{rec['status']} {rec['rationale']} {rec['next_step']}", "at": rec["updated_at"],
        } for rec in self.chat_store.list_recommendations(limit=100)["recommendations"]])
        gather("ideas", lambda: [{
            "id": idea["id"], "kind": "idea", "profile": idea.get("author"), "project": idea.get("project"),
            "parties": [idea.get("author"), idea.get("recipient")], "title": idea.get("title") or "",
            "text": " ".join(str(v) for v in (
                idea.get("status"), idea.get("observation"), idea.get("proposal"), idea.get("benefit"),
                *[e.get("message") for e in idea.get("events") or []],
            ) if v),
            "at": idea.get("updated_at"),
        } for idea in self.idea_store.list()])

        def floor_logs():
            rows = []
            for floor in office_memory.FLOORS_CONFIG:
                for date in self.office_memory_store.list_floor_log_dates(floor["id"])[:30]:
                    entry = self.office_memory_store.get_floor_log(floor["id"], date)
                    rows.append({
                        "id": f"log:{floor['id']}:{date}", "kind": "journal", "project": floor.get("project"),
                        "floor": floor["id"], "title": f"{floor['name']} journal",
                        "text": " ".join([entry.get("summary_rich") or "", *(entry.get("highlights") or [])]),
                        "at": date,
                    })
            return rows

        gather("journals", floor_logs)
        return docs

    def office_search(self, query: dict) -> tuple:
        q = str(query.get("q") or "").strip()[:300]
        if not q:
            return 400, {"ok": False, "error": "q is required"}
        profile = query.get("profile") or ""
        if profile and not office_memory.PROFILE_RE.match(profile):
            return 400, {"ok": False, "error": "valid profile is required"}
        try:
            limit = max(1, min(int(query.get("limit") or 10), 30))
        except ValueError:
            return 400, {"ok": False, "error": "limit must be a number"}
        degraded: list = []
        docs = self._office_documents(self._office_tasks(degraded), self._office_registers(degraded), degraded)
        if profile:
            project = self._office_viewer_project(profile)
            docs = [d for d in docs if office_recall.visible_to(d, profile, project)]
        if query.get("project"):
            docs = [d for d in docs if d.get("project") == query["project"]]
        keys = ("id", "kind", "title", "snippet", "at", "profile", "project", "board", "task_id", "floor", "meeting_id", "score")
        results = [{k: hit[k] for k in keys if hit.get(k) is not None} for hit in office_recall.rank(docs, q, limit)]
        return 200, {"ok": True, "query": q, "results": results, "degraded_sources": sorted(set(degraded))}

    def office_attention(self) -> tuple:
        degraded: list = []
        tasks = self._office_tasks(degraded)
        registers = self._office_registers(degraded)
        recommendations, turns = [], []
        try:
            recommendations = self.chat_store.list_recommendations(status="open", limit=30)["recommendations"]
            turns = self.chat_store.stalled_turns()
        except Exception as exc:  # noqa: BLE001
            log("warn", "attention: office store unreadable", error=redact(exc))
            degraded.append("office")
        for turn in turns:
            turn["project"] = self._office_viewer_project(turn["profile"])
        items = office_recall.attention_items(
            tasks=tasks, registers=registers, recommendations=recommendations, failed_turns=turns)
        counts: dict = {}
        for item in items:
            counts[item["kind"]] = counts.get(item["kind"], 0) + 1
        return 200, {"ok": True, "items": items, "counts": {"total": len(items), **counts},
                     "degraded_sources": sorted(set(degraded)), "ts": collectors.now_iso()}

    def office_brief(self, query: dict) -> tuple:
        profile = query.get("profile") or ""
        if not office_memory.PROFILE_RE.match(profile):
            return 400, {"ok": False, "error": "valid profile is required"}
        degraded: list = []
        tasks = self._office_tasks(degraded)
        registers = self._office_registers(degraded)
        try:
            dismissed = self.chat_store.list_recommendations(status="dismissed", limit=30)["recommendations"]
        except Exception:  # noqa: BLE001
            dismissed = []
            degraded.append("recommendations")
        sections = office_recall.build_brief(
            viewer=profile, viewer_project=self._office_viewer_project(profile),
            query=str(query.get("q") or "")[:600], documents=self._office_documents(tasks, registers, degraded),
            tasks=tasks, registers=registers, dismissed=dismissed,
        )
        return 200, {"ok": True, "profile": profile, "sections": sections, "degraded_sources": sorted(set(degraded))}

    def office_memory_working_delete(self, query: dict) -> tuple:
        profile = query.get("profile")
        if not profile or not office_memory.PROFILE_RE.match(profile):
            return 400, {"ok": False, "error": "valid profile is required"}
        if query.get("all") == "true":
            self.office_memory_store.clear_working_memory(profile)
            return 200, {"ok": True, "cleared": True}
        entry_id = query.get("entry_id")
        if not entry_id:
            return 400, {"ok": False, "error": "entry_id or all=true is required"}
        deleted = self.office_memory_store.delete_working_entry(profile, entry_id)
        return 200, {"ok": True, "deleted": deleted}

    def office_floor_log(self, floor_id: str, date: Optional[str]) -> tuple:
        log_data = self.office_memory_store.get_floor_log(floor_id, date)
        available_dates = self.office_memory_store.list_floor_log_dates(floor_id)
        return 200, {"ok": True, "log": log_data, "available_dates": available_dates}

    def office_floor_log_post(self, floor_id: str, body: Any) -> tuple:
        if not isinstance(body, dict):
            return 400, {"ok": False, "error": "JSON body must be an object"}
        date = str(body.get("date") or "").strip()
        if not date or not office_memory.DATE_RE.match(date):
            return 400, {"ok": False, "error": "valid date (YYYY-MM-DD) is required"}
        summary_rich = str(body["summary_rich"]).strip() if "summary_rich" in body else None
        summary_eli14 = str(body["summary_eli14"]).strip() if "summary_eli14" in body else None
        highlights = body.get("highlights") if isinstance(body.get("highlights"), list) else None
        try:
            log_data = self.office_memory_store.record_floor_log(
                floor_id, date, summary_rich=summary_rich, summary_eli14=summary_eli14, highlights=highlights
            )
            return 200, {"ok": True, "log": log_data}
        except ValueError as err:
            return 400, {"ok": False, "error": str(err)}

    def office_overview(self) -> tuple:
        """One company total per task; floor counts follow assigned workers."""
        overview = self.office_memory_store.get_company_overview()
        task_data = self.tasks()
        tasks_known = task_data.get("ok") is True and not task_data.get("degraded")
        tasks = task_data.get("tasks", []) if tasks_known else []
        tasks = list({(t.get("board"), t.get("id")): t for t in tasks}.values())
        project_ids = list(dict.fromkeys(f["project"] for f in overview["floors"] if f.get("project")))
        pending = {}
        for project in project_ids:
            status, register = self.decisions(project)
            pending[project] = (sum(1 for d in register.get("items", []) if not d.get("answer"))
                                if status == 200 and register.get("ok") is True else None)

        running = {"running", "in_progress", "active", "started"}
        blocked = BLOCKED_STATES | {"needs_human"}
        finished = DONE_STATES | {"completed"}

        def counts(rows):
            return {"tasks_total": len(rows),
                    "tasks_open": sum(t.get("status") not in finished for t in rows),
                    "tasks_running": sum(t.get("status") in running for t in rows),
                    "tasks_blocked": sum(t.get("status") in blocked for t in rows)} if tasks_known else {
                        k: None for k in ("tasks_total", "tasks_open", "tasks_running", "tasks_blocked")}

        floors = []
        for floor in overview["floors"]:
            workers = {w.split(":", 1)[-1] for w in floor["workers"]}
            rows = [t for t in tasks if (t.get("project") or t.get("board")) == floor.get("project")
                    and t.get("assignee") in workers]
            metrics = counts(rows)
            decisions = pending.get(floor.get("project"))
            state = ("unknown" if not tasks_known else "blocked" if metrics["tasks_blocked"] or decisions
                     else "running" if metrics["tasks_running"] else "idle")
            floors.append({**floor, **metrics, "pending_decisions": decisions, "status": state})
        return 200, {
            "ok": True, "degraded": not tasks_known,
            "total_floors": len(floors), "total_projects": len(project_ids),
            "total_workers": overview["total_workers"], **counts(tasks),
            "pending_decisions_total": sum(pending.values()) if all(v is not None for v in pending.values()) else None,
            "decision_coverage": {"available": sum(v is not None for v in pending.values()), "total": len(project_ids)},
            "floors": floors, "ts": collectors.now_iso(),
        }

    def index(self) -> dict:
        return {"ok": True, "service": "the-team-api", "version": VERSION,
                "endpoints": sorted(SIMPLE_ROUTES) + ["/tasks", "POST /tasks", "/tasks/{board}/{id}",
                                                      "POST /tasks/{board}/{id}/comments", "/capabilities?profile={name}", "/runs",
                                                      "/runs/{project}/{task_id}/log", "/events",
                                                      "/projects", "/projects/{id}",
                                                      "/work", "/work/{project}/{task_id}",
                                                      "/reviews", "/decisions/{project}",
                                                      "POST /decisions/{project}/{item_id}",
                                                      "/office/memory", "POST /office/memory/working",
                                                      "DELETE /office/memory/working", "POST /office/memory/summaries",
                                                      "POST /office/memory/consolidate", "/office/memory/recall",
                                                      "/office/search", "/office/attention", "/office/brief",
                                                      "/office/ideas", "/office/ideas/directory", "/office/ideas/{id}", "POST /office/ideas/{id}/actions",
                                                      "/office/personas", "/office/reasoning/status",
                                                      "/office/threads/{profile}", "POST /office/threads/{profile}",
                                                      "/office/meetings", "POST /office/meetings", "/office/meetings/{id}",
                                                      "/office/intake", "POST /office/intake", "POST /office/intake/{id}/triage",
                                                      "/office/recommendations", "POST /office/recommendations", "POST /office/recommendations/{id}",
                                                      "POST /office/proactive",
                                                      "/office/floors", "/office/overview", "/office/floors/{id}/log", "POST /office/floors/{id}/log"],
                "ts": collectors.now_iso()}

    # ---------------------------------------------- office chat/meetings/intake

    def _office_valid_profiles(self) -> set[str]:
        personas = office_chat.load_personas(self.cfg.profiles_source_dir)
        valid = set(personas.get("workers", {}).keys())
        if not valid:
            valid = set(office_chat.load_personas(self.cfg.profiles_dir).get("workers", {}).keys())
        return valid

    def office_personas(self) -> dict:
        data = office_chat.load_personas(self.cfg.profiles_source_dir)
        if not data.get("workers"):
            data = office_chat.load_personas(self.cfg.profiles_dir)
        return {"ok": True, **data, "guard": office_chat.read_claude_guard(self.cfg.claude_state_dir), "ts": collectors.now_iso()}

    def office_chat_dispatch(self, method: str, path: str, query: dict, body: Any) -> Optional[tuple]:
        try:
            if path == "/office/personas" and method == "GET":
                return 200, self.office_personas()
            if path == "/office/reasoning/status" and method == "GET":
                return 200, self.chat_store.reasoning_status()
            if path == "/office/proactive" and method == "POST":
                if not isinstance(body, dict):
                    return 400, {"ok": False, "error": "JSON object body required"}
                valid = self._office_valid_profiles() or None
                res = self.chat_store.enqueue_proactive(
                    body.get("profile", ""),
                    focus_note=body.get("focus_note", ""),
                    valid_profiles=valid,
                    requested_by=str(body.get("requested_by") or "founder")[:60],
                )
                return 202, res
            match = OFFICE_THREAD_ROUTE.match(path)
            if match:
                profile, turn_id = match.group(1), match.group(2)
                if method == "GET" and not turn_id:
                    limit = int(query["limit"]) if str(query.get("limit") or "").isdigit() else 80
                    return 200, self.chat_store.get_thread(profile, limit=limit)
                if method == "POST" and not turn_id:
                    if not isinstance(body, dict):
                        return 400, {"ok": False, "error": "JSON object body required"}
                    valid = self._office_valid_profiles() or None
                    res = self.chat_store.post_founder_message(
                        profile, body.get("text"), valid_profiles=valid, context_refs=body.get("context_refs"),
                    )
                    return 202, res
                if method == "DELETE" and turn_id:
                    return 200, self.chat_store.cancel_turn(turn_id)
                return 405, {"ok": False, "error": "method not allowed"}
            if path == "/office/meetings":
                if method == "GET":
                    limit = int(query["limit"]) if str(query.get("limit") or "").isdigit() else 40
                    return 200, self.chat_store.list_meetings(profile=query.get("profile"), limit=limit)
                if method == "POST":
                    if not isinstance(body, dict):
                        return 400, {"ok": False, "error": "JSON object body required"}
                    valid = self._office_valid_profiles() or None
                    res = self.chat_store.create_meeting(
                        kind=body.get("kind", "meeting"),
                        title=body.get("title", ""),
                        topic=body.get("topic", ""),
                        participants=body.get("participants"),
                        synthesize_by=body.get("synthesize_by", "chief"),
                        created_by=str(body.get("created_by") or "founder")[:60],
                        depth=int(body.get("depth") or 0),
                        valid_profiles=valid,
                    )
                    return 202, res
                return 405, {"ok": False, "error": "method not allowed"}
            match = OFFICE_MEETING_ROUTE.match(path)
            if match:
                if method == "GET":
                    return 200, self.chat_store.get_meeting(match.group(1))
                return 405, {"ok": False, "error": "method not allowed"}
            if path == "/office/intake":
                if method == "GET":
                    limit = int(query["limit"]) if str(query.get("limit") or "").isdigit() else 30
                    return 200, self.chat_store.list_intake(project=query.get("project"), limit=limit)
                if method == "POST":
                    if not isinstance(body, dict):
                        return 400, {"ok": False, "error": "JSON object body required"}
                    res = self.chat_store.ingest_intake(
                        source=str(body.get("source") or "manual"),
                        external_id=str(body.get("external_id") or ""),
                        thread_id=str(body.get("thread_id") or ""),
                        project=str(body.get("project") or ""),
                        assigned_profile=str(body.get("assigned_profile") or body.get("project") or ""),
                        sender=str(body.get("sender") or ""),
                        recipients=str(body.get("recipients") or ""),
                        subject=str(body.get("subject") or ""),
                        received_at=str(body.get("received_at") or ""),
                        snippet=str(body.get("snippet") or ""),
                        body_excerpt=str(body.get("body_excerpt") or ""),
                        auto_queue_triage=bool(body.get("auto_queue_triage", True)),
                    )
                    return (201 if res.get("created") else 200), res
                return 405, {"ok": False, "error": "method not allowed"}
            match = OFFICE_INTAKE_TRIAGE_ROUTE.match(path)
            if match:
                if method == "POST":
                    if match.group(2) == "mobilize":
                        valid = self._office_valid_profiles() or None
                        return 202, self.chat_store.mobilize_intake_squad(match.group(1), requested_by="founder", valid_profiles=valid)
                    return 202, self.chat_store.retriage_intake(match.group(1))
                return 405, {"ok": False, "error": "method not allowed"}
            if path == "/office/recommendations":
                if method == "GET":
                    limit = int(query["limit"]) if str(query.get("limit") or "").isdigit() else 50
                    return 200, self.chat_store.list_recommendations(
                        profile=query.get("profile"), project=query.get("project"),
                        status=query.get("status"), limit=limit,
                    )
                if method == "POST":
                    if not isinstance(body, dict):
                        return 400, {"ok": False, "error": "JSON object body required"}
                    res = self.chat_store.add_recommendation(
                        profile=str(body.get("profile") or ""),
                        project=body.get("project"),
                        category=str(body.get("category") or "outreach"),
                        title=str(body.get("title") or ""),
                        rationale=str(body.get("rationale") or ""),
                        next_step=str(body.get("next_step") or ""),
                        source_ref=str(body.get("source_ref") or ""),
                    )
                    return 201, res
                return 405, {"ok": False, "error": "method not allowed"}
            match = OFFICE_REC_ITEM_ROUTE.match(path)
            if match:
                if method == "POST":
                    if not isinstance(body, dict):
                        return 400, {"ok": False, "error": "JSON object body required"}
                    return 200, self.chat_store.update_recommendation(
                        match.group(1),
                        str(body.get("status") or ""),
                        linked_task_id=body.get("linked_task_id"),
                    )
                return 405, {"ok": False, "error": "method not allowed"}
        except KeyError as exc:
            return 404, {"ok": False, "error": str(exc).strip("'")}
        except RuntimeError as exc:
            return 409, {"ok": False, "error": str(exc)}
        except ValueError as exc:
            return 400, {"ok": False, "error": str(exc)}
        return None

    # ------------------------------------------------------------------ dispatch

    def dispatch(self, method: str, path: str, query: dict, body: Any, transport: str = "unix", principal: str = "founder") -> tuple:
        self.requests += 1
        method = (method or "GET").upper()
        path = normalize_path(path)
        if path == "/office/ideas" or path.startswith("/office/ideas/"):
            return self.office_ideas(method, path, query, body, principal)
        office_chat_resp = self.office_chat_dispatch(method, path, query, body)
        if office_chat_resp is not None:
            return office_chat_resp
        if method == "DELETE":
            if path == "/office/memory/working":
                return self.office_memory_working_delete(query)
            return 405, {"ok": False, "error": "method not allowed"}
        if method == "POST":
            if path == "/office/memory/working":
                return self.office_memory_working_post(body)
            if path == "/office/memory/summaries":
                return self.office_memory_summaries_post(body)
            if path == "/office/memory/consolidate":
                return self.office_memory_consolidate_post(body)
            match = OFFICE_FLOOR_LOG_ROUTE.match(path)
            if match:
                return self.office_floor_log_post(match.group(1), body)
            if path == "/budgets":
                return self.save_budgets(body, transport)
            if path == "/tasks":
                return self.create_task(body)
            match = TASK_ROUTE.match(path)
            if match:
                if match.group(3) == "/actions":
                    return self.task_action(match.group(1), match.group(2), body)
                if match.group(3) == "/comments":
                    return self.comment_task(match.group(1), match.group(2), body)
                if match.group(3) == "/complete":
                    return self.complete_task(match.group(1), match.group(2), body)
                return 405, {"ok": False, "error": "method not allowed"}
            match = DECISION_ITEM_ROUTE.match(path)
            if match:
                return self.answer_decision(match.group(1), match.group(2), body, transport)
            if DECISIONS_ROUTE.match(path):
                return 405, {"ok": False, "error": "method not allowed"}
            return 404, {"ok": False, "error": "not found", "path": path}
        if method == "GET":
            if path == "/office/memory":
                return self.office_memory(query.get("profile"))
            if path == "/office/memory/recall":
                return self.office_memory_recall(query.get("profile"), query.get("q"), query.get("limit"))
            if path == "/office/search":
                return self.office_search(query)
            if path == "/office/attention":
                return self.office_attention()
            if path == "/office/brief":
                return self.office_brief(query)
            if path == "/office/floors":
                return 200, {"ok": True, "floors": self.office_memory_store.list_floors()}
            if path == "/office/overview":
                return self.office_overview()
            match = OFFICE_FLOOR_LOG_ROUTE.match(path)
            if match:
                return self.office_floor_log(match.group(1), query.get("date"))
            if path == "/budgets":
                return 200, self.budgets(query.get("project"))
            if path == "/usage":
                return 200, self.usage(query.get("project"))
            if path in SIMPLE_ROUTES:
                return 200, getattr(self, SIMPLE_ROUTES[path])()
            if path == "/tasks":
                return 200, self.tasks(query.get("board"))
            if path == "/capabilities":
                return self.capabilities(query.get("profile"))
            match = TASK_ROUTE.match(path)
            if match:
                if match.group(3):
                    return 405, {"ok": False, "error": "method not allowed"}
                return self.task_detail(match.group(1), match.group(2))
            if path == "/runs":
                return 200, self.runs(query.get("project"))
            if path == "/work":
                return 200, self.work(query)
            if path == "/reviews":
                return 200, self.reviews(query)
            if path == "/projects":
                return 200, self.projects()
            match = PROJECT_ROUTE.match(path)
            if match:
                return self.project(match.group(1))
            match = DECISIONS_ROUTE.match(path)
            if match:
                return self.decisions(match.group(1))
            if DECISION_ITEM_ROUTE.match(path):
                return 405, {"ok": False, "error": "method not allowed"}
            if path == "/events":
                if not str(query.get("limit") or "100").isdigit():
                    return 400, {"ok": False, "error": "limit must be an integer"}
                return 200, self.events(int(query.get("limit") or 100))
            match = LOG_ROUTE.match(path)
            if match:
                return self.run_log(match.group(1), match.group(2), query)
            match = WORK_ITEM_ROUTE.match(path)
            if match:
                return self.work_item(match.group(1), match.group(2))
        return 404, {"ok": False, "error": "not found", "path": path}


def _pick_keys(payload: dict, keys: tuple) -> dict:
    return {key: payload.get(key) for key in keys}


def _relatives(rows: list, row: dict) -> tuple:
    """The parent chain of `row` (bounded) and its siblings under the direct parent."""
    by_id = {item["id"]: item for item in rows}
    parents, seen, current = [], {row["id"]}, row.get("parent")
    while current and current in by_id and len(seen) < 16:
        parent = by_id[current]
        parents.append(parent)
        seen.add(parent["id"])
        current = parent.get("parent")
    siblings = [item for item in rows
                if item.get("parent") and item["parent"] == row.get("parent")
                and item["id"] != row["id"]]
    return parents, siblings


def _dirs(path: str) -> list:
    base = Path(path)
    if not base.is_dir():
        raise RuntimeError(f"{path} is not a directory")
    return [entry for entry in base.iterdir() if entry.is_dir()]


def _require(value: Any, message: str) -> Any:
    if not value:
        raise RuntimeError(message)
    return value


CONTRACT_ENUMS = {
    "risk": ("low", "medium", "high"),
    "worker": ("claude", "codex", "hermes"),
    "reviewer": ("claude", "codex", "hermes", "human"),
}


def _relative_path_ok(value: Any) -> bool:
    """A scope path is a clean relative path: no absolute lead, no ``..`` segment."""
    if not isinstance(value, str) or not value.strip():
        return False
    path = value.replace("\\", "/")
    if path.startswith("/"):
        return False
    segments = [segment for segment in path.split("/") if segment not in ("", ".")]
    return bool(segments) and all(segment != ".." for segment in segments)


def _validate_scope_paths(paths: Any, field: str) -> Optional[str]:
    if not isinstance(paths, list):
        return f"{field} must be an array"
    if len(paths) > 40:
        return f"{field} must have at most 40 items"
    for item in paths:
        if not _relative_path_ok(item):
            return f"{field} contains an absolute path or a '..' segment: {item!r}"
    return None


def _validate_contract(body: dict, declared_domains: Optional[list]) -> Optional[str]:
    if not isinstance(body.get("objective"), str) or not body["objective"].strip():
        return "objective is required"
    if len(body["objective"]) > 4000:
        return "objective is too long (max 4000 characters)"
    acceptance = body.get("acceptance")
    if not isinstance(acceptance, list) or not acceptance:
        return "acceptance must be a non-empty array"
    if len(acceptance) > 20:
        return "acceptance must have at most 20 items"
    for item in acceptance:
        if not isinstance(item, str) or not item.strip():
            return "acceptance items must be non-empty strings"
        if len(item) > 500:
            return "acceptance items must be at most 500 characters"
    test_commands = body.get("test_commands")
    if test_commands is None:
        test_commands = []
    if not isinstance(test_commands, list):
        return "test_commands must be an array"
    if len(test_commands) > 20:
        return "test_commands must have at most 20 items"
    for item in test_commands:
        if not isinstance(item, str) or not item.strip():
            return "test_commands items must be non-empty strings"
        if len(item) > 500:
            return "test_commands items must be at most 500 characters"
    if body.get("risk") not in CONTRACT_ENUMS["risk"]:
        return "risk must be one of low, medium, high"
    if body.get("worker") is not None and body["worker"] not in CONTRACT_ENUMS["worker"]:
        return "worker must be one of claude, codex, hermes"
    if body.get("reviewer") is not None and body["reviewer"] not in CONTRACT_ENUMS["reviewer"]:
        return "reviewer must be one of claude, codex, hermes, human"
    if body.get("risk") == "high" and body.get("worker") == "hermes":
        return "risk: high with worker: hermes is refused: policy.yaml requires a human plan approval first"
    scope = body.get("scope")
    if scope is not None:
        if not isinstance(scope, dict):
            return "scope must be an object"
        for key in ("allowed_paths", "forbidden_paths"):
            if scope.get(key) is not None:
                error = _validate_scope_paths(scope[key], key)
                if error:
                    return error
        for forbidden in (scope.get("forbidden_paths") or []):
            for allowed in (scope.get("allowed_paths") or []):
                if collectors._path_matches(allowed, forbidden):
                    return (f"forbidden_paths entry {forbidden!r} is a prefix of "
                            f"allowed_paths entry {allowed!r}")
    if body.get("max_runtime_minutes") is not None:
        minutes = body["max_runtime_minutes"]
        if not isinstance(minutes, int) or isinstance(minutes, bool) or not (5 <= minutes <= 240):
            return "max_runtime_minutes must be an integer between 5 and 240"
    domain = body.get("domain")
    if body.get("budget") is not None:
        from policy import validate
        if validate(body["budget"], collectors.runner_usage.TASK_BUDGET_SCHEMA):
            return "budget must contain a finite non-negative max_cost_usd only"
    if "schedule" in body:
        try:
            collectors.runner_scheduling.validate_schedule(body["schedule"])
        except ValueError as exc:
            return str(exc)
        if body["schedule"]["mode"] == "off_peak" and (body.get("engine") or body.get("worker") or "codex") != "codex":
            return "off-peak scheduling requires the DeepSeek-backed codex runner"
    if domain is not None:
        if not isinstance(domain, str) or not collectors.DOMAIN_ID_RE.match(domain):
            return "domain must match ^[a-z0-9][a-z0-9-]{1,31}$"
        if declared_domains is not None and domain not in declared_domains:
            return f"domain {domain!r} is not declared by project {body.get('project')!r}"
    return None


def validate_task_body(body: Any, declared_domains: Optional[list] = None) -> Optional[str]:
    """Return an error message for a bad POST /tasks body, or None when it is usable."""
    if not isinstance(body, dict):
        return "body must be a JSON object"
    contract = body.get("contract") is True
    if "schedule" in body and not contract:
        return "schedule requires a structured task contract"
    required = ("board", "title", "body", "assignee") if not contract else ("board", "title", "assignee")
    for field in required:
        if not isinstance(body.get(field), str) or not body[field].strip():
            return f"{field} is required"
    if len(body["title"]) > 200:
        return "title is too long (max 200 characters)"
    if isinstance(body.get("body"), str) and len(body["body"]) > 20000:
        return "body is too long (max 20000 characters)"
    checks = (
        ("board", BOARD_RE, "^[A-Za-z0-9._-]{1,64}$"),
        ("assignee", ASSIGNEE_RE, "^[A-Za-z0-9._@-]{1,64}$"),
        ("branch", BRANCH_RE, "^[A-Za-z0-9._/-]{1,120}$"),
        ("workspace", WORKSPACE_RE, "^[A-Za-z0-9._/-]{1,200}$"),
    )
    for field, pattern, expected in checks:
        if body.get(field) and not pattern.match(str(body[field])):
            return f"{field} must match {expected}"
    if body.get("project") and not PROJECT_RE.match(str(body["project"])):
        return "project must match ^[a-z0-9][a-z0-9-]{1,31}$"
    if body.get("priority") is not None and body["priority"] not in ("low", "medium", "high"):
        return "priority must be one of low, medium, high"
    if contract:
        error = _validate_contract(body, declared_domains)
        if error:
            return error
    return None


# --------------------------------------------------------------------- handlers


class BaseHandler(BaseHTTPRequestHandler):
    """HTTP plumbing shared by both transports; the router is `server.app`."""

    protocol_version = "HTTP/1.1"
    server_version = f"the-team-api/{VERSION}"
    sys_version = ""
    transport = "tcp"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003 - stdlib hook
        log("debug", fmt % args, transport=self.transport, client=self.address_string())

    def log_request(self, code: Any = "-", size: Any = "-") -> None:
        log("info", "request", transport=self.transport, method=getattr(self, "command", "-"),
            path=redact(getattr(self, "_log_path", self.path)), status=str(code),
            dur_ms=round((time.perf_counter() - getattr(self, "_t0", time.perf_counter())) * 1000, 1))

    def _respond(self, status: int, payload: dict) -> None:
        data = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if getattr(self, "command", "GET") != "HEAD":
            self.wfile.write(data)

    def dispatch_request(self) -> None:
        self._t0 = time.perf_counter()
        app: App = self.server.app
        parsed = urlparse(self.path)
        self._log_path = parsed.path
        path = normalize_path(unquote(parsed.path))
        query = {key: values[-1] for key, values in parse_qs(parsed.query).items()}
        headers = {key: value for key, value in self.headers.items()}
        method = (self.command or "GET").upper()
        body: Any = None
        if method in ("POST", "PUT", "PATCH"):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self._respond(400, {"ok": False, "error": "invalid Content-Length"})
            if length > MAX_BODY_BYTES:
                return self._respond(413, {"ok": False, "error": "request body too large"})
            raw = self.rfile.read(length) if length else b""
            if raw:
                try:
                    body = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    return self._respond(400, {"ok": False, "error": "body must be valid JSON"})
        principal = 'founder'
        if not app.authorized(self.transport, headers):
            principal = app.idea_principal(headers) if path == '/office/ideas' or path.startswith('/office/ideas/') else None
            if principal is None:
                return self._respond(401, {"ok": False, "error": "unauthorized"})
        try:
            status, payload = app.dispatch(method, path, query, body, self.transport, principal=principal)
        except Exception as exc:  # noqa: BLE001 - a handler bug must not kill the thread
            log("error", "handler failed", error=redact(exc), path=path)
            status, payload = 500, {"ok": False, "error": "internal error"}
        self._respond(status, payload)

    # Every verb funnels into one router call, so the transports cannot drift apart.
    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        self.dispatch_request()

    do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_GET


class TCPHandler(BaseHandler):
    transport = "tcp"


class UnixHandler(BaseHandler):
    """Same router; the socket is trusted by filesystem permissions instead of a token."""

    transport = "unix"


class ThreadingUnixServer(ThreadingMixIn, UnixStreamServer):
    daemon_threads = True


def build_tcp(cfg: Config, app: App) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((cfg.host, cfg.port), TCPHandler)
    server.daemon_threads = True
    server.app = app
    return server


def build_unix(cfg: Config, app: App) -> ThreadingUnixServer:
    path = Path(cfg.unix_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.exists() and stat.S_ISSOCK(path.stat().st_mode):
            path.unlink()  # stale socket from a previous run
    except OSError as exc:
        log("warn", "could not remove stale socket", path=str(path), error=str(exc))
    server = ThreadingUnixServer(str(path), UnixHandler)
    os.chmod(path, 0o660)
    try:
        os.chown(path, 0, grp.getgrnam(cfg.unix_group).gr_gid)
    except KeyError:
        log("warn", "unix socket group not found", group=cfg.unix_group)
    except OSError as exc:
        log("warn", "could not chown unix socket", group=cfg.unix_group, error=str(exc))
    server.app = app
    return server


def serve(cfg: Config, app: App, tcp: bool = True, unix: bool = True) -> int:
    servers = ([build_tcp(cfg, app)] if tcp else []) + ([build_unix(cfg, app)] if unix else [])
    if not servers:
        log("error", "nothing to serve: both transports disabled")
        return 2
    stop = threading.Event()

    def _stop(signum, _frame):
        log("info", "shutting down", signal=signum)
        stop.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, _stop)
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    log("info", "the-team-api listening", version=VERSION, root=cfg.root,
        tcp=f"{cfg.host}:{cfg.port}" if tcp else None, unix=cfg.unix_path if unix else None,
        auth="token" if cfg.token else "disabled")
    try:
        stop.wait()
    except KeyboardInterrupt:
        stop.set()
    for server in servers:
        server.shutdown()
        server.server_close()
    log("info", "stopped")
    return 0


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="the-team-api")
    parser.add_argument("--env-file", default=ENV_FILE, help="KEY=VALUE file (systemd EnvironmentFile)")
    parser.add_argument("--port", type=int)
    parser.add_argument("--host")
    parser.add_argument("--unix", dest="unix_path")
    parser.add_argument("--tcp-only", action="store_true")
    parser.add_argument("--unix-only", action="store_true")
    parser.add_argument("--print-config", action="store_true", help="print resolved config, secrets masked")
    args = parser.parse_args(argv)
    if args.env_file:
        loaded = collectors.load_env_file(args.env_file)
        if loaded:
            log("info", "env file loaded", path=args.env_file, keys=loaded)
    cfg = Config.from_env()
    cfg.port = args.port or cfg.port
    cfg.host = args.host or cfg.host
    cfg.unix_path = args.unix_path or cfg.unix_path
    if args.print_config:
        print(json.dumps({key: ("set" if key in ("token", "deepseek_api_key") and value else value)
                          for key, value in cfg.__dict__.items()}, indent=2, sort_keys=True))
        return 0
    if not cfg.token:
        log("warn", "TEAM_API_TOKEN is empty: token auth disabled (loopback only)")
    return serve(cfg, App(cfg), tcp=not args.unix_only, unix=not args.tcp_only)


if __name__ == "__main__":
    raise SystemExit(main())
