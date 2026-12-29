"""Small, transactional adapter to the native Hermes board (no second queue).

Executed inside hermes-control. Payloads are argv data, never Python source.
Only inactive cards can be changed by human edits; `complete`/`fail` allow the
guarded Claude Pro office worker to conclude an `office-claude`-claimed run.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time


class Refused(ValueError):
    pass


def apply_action(conn, task_id, body, *, start_enabled=False, profiles=()):
    conn.row_factory = sqlite3.Row
    conn.execute("BEGIN IMMEDIATE")
    try:
        task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            raise Refused("Task no longer exists.")
        revision = conn.execute("SELECT COALESCE(MAX(id),0) FROM task_events WHERE task_id = ?", (task_id,)).fetchone()[0]
        if revision != body["revision"]:
            raise Refused("Task changed since you opened it. Refresh before trying again.")
        action = body["action"]
        if action in ("complete", "fail"):
            if task["status"] not in ("ready", "running"):
                raise Refused("Only ready or running tasks can be completed or failed.")
            now = int(time.time())
            actor = str(body.get("actor") or "office-worker")[:60]
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if action == "complete":
                fields = {"status": "review", "claim_lock": None, "result": str(body.get("result") or "")[:8000]}
                kind = "review"
                payload = {"actor": actor, "summary": str(body.get("summary") or "")[:500]}
                if "task_runs" in tables:
                    run_row = conn.execute(
                        "SELECT id FROM task_runs WHERE task_id=? AND ended_at IS NULL ORDER BY id DESC LIMIT 1", (task_id,)
                    ).fetchone()
                    if run_row:
                        conn.execute(
                            "UPDATE task_runs SET status='completed', outcome='review', summary=?, ended_at=?, last_heartbeat_at=? WHERE id=?",
                            (str(body.get("summary") or "")[:500], now, now, run_row[0]),
                        )
            else:
                err_text = str(body.get("error") or "task execution failed")[:500]
                fields = {"status": "blocked", "claim_lock": None}
                kind = "blocked"
                payload = {"actor": actor, "reason": err_text}
                if "task_runs" in tables:
                    run_row = conn.execute(
                        "SELECT id FROM task_runs WHERE task_id=? AND ended_at IS NULL ORDER BY id DESC LIMIT 1", (task_id,)
                    ).fetchone()
                    if run_row:
                        conn.execute(
                            "UPDATE task_runs SET status='failed', outcome='failed', error=?, ended_at=?, last_heartbeat_at=? WHERE id=?",
                            (err_text, now, now, run_row[0]),
                        )
            conn.execute("UPDATE tasks SET " + ", ".join(f"{key}=?" for key in fields) + " WHERE id=?", (*fields.values(), task_id))
            conn.execute("INSERT INTO task_events(task_id,kind,payload,created_at) VALUES (?,?,?,?)", (task_id, kind, json.dumps(payload), now))
            conn.commit()
            return {"ok": True, "task_id": task_id, "status": fields["status"]}

        if task["claim_lock"] or task["status"] in ("running", "review"):
            raise Refused("The agent owns this active task. Wait for it to finish or request changes in feedback.")
        if task["status"] == "archived":
            raise Refused("Archived tasks cannot be changed.")
        if action != "archive" and task["status"] not in ("triage", "todo", "ready", "blocked", "scheduled"):
            raise Refused("This task is finished. Create a follow-up instead.")
        fields = {}
        kind = "surface_edited"
        payload = {"actor": "founder"}
        if action == "edit":
            if task["status"] not in ("blocked", "scheduled", "todo"):
                raise Refused("Hold this task before editing its brief.")
            fields = body["fields"]
            if set(fields) - {"title", "body", "assignee", "priority"}:
                raise Refused("Unsupported edit fields.")
            if "assignee" in fields and fields["assignee"] not in profiles:
                raise Refused("Choose a known agent profile.")
            payload["fields"] = sorted(fields)
        elif action == "hold":
            fields = {"status": "scheduled"}
            kind = "scheduled"
            payload["reason"] = body["reason"]
        elif action == "archive":
            children = conn.execute("SELECT t.id FROM task_links l JOIN tasks t ON t.id=l.child_id WHERE l.parent_id=? AND t.status NOT IN ('done','archived')", (task_id,)).fetchall()
            if children:
                raise Refused("This task has unfinished dependent work. Resolve its dependencies before archiving.")
            fields = {"status": "archived"}
            kind = "archived"
        elif action == "start":
            if not start_enabled:
                raise Refused("Starting tasks from the board awaits owner activation (G8).")
            if body.get("confirmed") is not True:
                raise Refused("Confirm starting this task.")
            if task["status"] not in ("todo", "blocked", "scheduled"):
                raise Refused("This task is already queued or needs a concrete brief first.")
            if task["assignee"] not in profiles:
                raise Refused("Choose a known agent profile before starting.")
            if task["body"] != body["validated_body"]:
                raise Refused("The brief changed. Refresh before starting.")
            if body["risk"] not in ("low", "medium"):
                raise Refused("High-risk work needs a separately approved plan.")
            parents = conn.execute("SELECT t.id FROM task_links l JOIN tasks t ON t.id=l.parent_id WHERE l.child_id=? AND t.status NOT IN ('done','archived')", (task_id,)).fetchall()
            if parents:
                raise Refused("Waiting for parent tasks: " + ", ".join(p[0] for p in parents))
            if body.get("worker") == "claude":
                now = int(time.time())
                fields = {"status": "running", "claim_lock": "office-claude", "max_runtime_seconds": body["runtime_seconds"], "max_retries": 1}
                kind = "promoted_manual"
                payload["reason"] = "Started on Claude Pro office worker after confirmation"
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "task_runs" in tables:
                    cols = {r[1] for r in conn.execute("PRAGMA table_info(task_runs)")}
                    if {"task_id", "profile", "status", "started_at", "last_heartbeat_at"}.issubset(cols):
                        conn.execute(
                            "INSERT INTO task_runs(task_id, profile, status, summary, error, started_at, last_heartbeat_at) VALUES (?,?,?,?,?,?,?)",
                            (task_id, task["assignee"], "running", "Queued on Claude Pro office worker", "", now, now),
                        )
            else:
                fields = {"status": "ready", "max_runtime_seconds": body["runtime_seconds"], "max_retries": 1}
                kind = "promoted_manual"
                payload["reason"] = "Started from the Team board after confirmation"
        else:
            raise Refused("Unknown action.")
        allowed = {"title", "body", "assignee", "priority", "status", "claim_lock", "max_runtime_seconds", "max_retries", "result"}
        if not fields or set(fields) - allowed:
            raise Refused("Unsupported task fields.")
        conn.execute("UPDATE tasks SET " + ", ".join(f"{key}=?" for key in fields) + " WHERE id=?", (*fields.values(), task_id))
        if "assignee" in fields and fields["assignee"] != task["assignee"] and "consecutive_failures" in task.keys():
            conn.execute("UPDATE tasks SET consecutive_failures=0,last_failure_error=NULL WHERE id=?", (task_id,))
        conn.execute("INSERT INTO task_events(task_id,kind,payload,created_at) VALUES (?,?,?,?)", (task_id, kind, json.dumps(payload), int(time.time())))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"ok": True, "task_id": task_id, "status": fields.get("status", task["status"])}


def main():
    from hermes_cli.kanban_db import kanban_db_path
    request = json.loads(sys.argv[1])
    path = kanban_db_path(board=request["board"])
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=5)
    try:
        result = apply_action(conn, request["task_id"], request["body"], start_enabled=request["start_enabled"], profiles=request["profiles"])
    except Refused as exc:
        result = {"ok": False, "error": str(exc)}
    finally:
        conn.close()
    print(json.dumps(result))


if __name__ == "__main__":
    main()
