"""Deterministic task admission and durable acknowledgements; no model calls.

The existing queue remains the task store. Decisions are replaceable projections;
task contracts and results are authoritative. Running work is never auto-replayed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

from budget import locked, read, write

UTC = dt.timezone.utc
STATES = ("pending", "deferred", "running", "done", "failed", "blocked")
SCHEDULE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["mode"],
    "properties": {
        "mode": {"type": "string", "enum": ["off_peak", "anytime"]},
        "not_before": {"type": "string", "minLength": 1},
        "priority": {"type": "string", "enum": ["low", "medium", "high"]},
        "depends_on": {"type": "array", "items": {"type": "string", "pattern": "^t_[0-9]{3,6}$"}},
    },
}


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("not_before must be an ISO timestamp with a timezone")
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("not_before must be an ISO timestamp with a timezone") from exc
    if parsed.tzinfo is None:
        raise ValueError("not_before must include a timezone")
    return parsed.astimezone(UTC)


def iso(value):
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def validate_schedule(schedule, task_id=None):
    # Import lazily: policy.py also imports the shared schema from this module.
    from policy import validate
    errors = validate(schedule, SCHEDULE_SCHEMA)
    if errors:
        raise ValueError("invalid schedule: " + errors[0])
    if "not_before" in schedule:
        timestamp(schedule["not_before"])
    dependencies = schedule.get("depends_on", [])
    if len(dependencies) > 40 or len(set(dependencies)) != len(dependencies):
        raise ValueError("depends_on must contain at most 40 unique task IDs")
    if task_id in dependencies:
        raise ValueError("a task cannot depend on itself")
    return schedule


def config_path(root=None):
    if os.environ.get("AGENT_SCHEDULING_FILE"):
        return Path(os.environ["AGENT_SCHEDULING_FILE"])
    candidates = ([Path(root) / "policies/scheduling.json"] if root else []) + [
        Path(__file__).resolve().parent / "scheduling.json",
        Path(__file__).resolve().parents[1] / "policies/scheduling.json",
        Path(__file__).resolve().parents[2] / "policies/scheduling.json",
    ]
    return next((path for path in candidates if path.is_file()), candidates[0])


def calendar(path, now):
    data = read(path)
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("unsupported pricing calendar")
    verified = dt.date.fromisoformat(data["verified_at"])
    expires = dt.date.fromisoformat(data["valid_until"])
    if not verified <= now.date() <= expires:
        raise ValueError("pricing calendar is stale or future-dated; verify DeepSeek pricing")
    if not isinstance(data["models"], list) or not data["models"] or any(not isinstance(m, str) for m in data["models"]):
        raise ValueError("pricing calendar requires model IDs")
    days, windows = data["peak_weekdays_utc"], data["peak_hours_utc"]
    if not isinstance(days, list) or not days or any(type(d) is not int or not 0 <= d <= 6 for d in days):
        raise ValueError("invalid pricing weekdays")
    if not isinstance(windows, list) or not windows:
        raise ValueError("pricing calendar requires peak windows")
    for window in windows:
        if (not isinstance(window, list) or len(window) != 2 or
                any(type(h) is not int for h in window) or not 0 <= window[0] < window[1] <= 24):
            raise ValueError("invalid pricing window")
    buffer = data["admission_buffer_seconds"]
    if type(buffer) is not int or not 0 <= buffer <= 3600:
        raise ValueError("invalid admission buffer")
    return data


def next_window(start, seconds, config):
    """First interval fitting the whole runtime, including UTC weekend crossings."""
    candidate = start
    for _ in range(64):
        finish = candidate + dt.timedelta(seconds=seconds)
        overlaps = []
        day = candidate.replace(hour=0, minute=0, second=0, microsecond=0)
        while day < finish:
            if day.weekday() in config["peak_weekdays_utc"]:
                for begin, end in config["peak_hours_utc"]:
                    left, right = day + dt.timedelta(hours=begin), day + dt.timedelta(hours=end)
                    if candidate < right and finish > left:
                        overlaps.append(right)
            day += dt.timedelta(days=1)
        if not overlaps:
            return candidate
        candidate = max(overlaps)
    raise ValueError("no off-peak window fits the task runtime")


def decide(task, *, engine=None, model=None, root=None, pricing=None, now=None):
    now = (now or dt.datetime.now(UTC)).astimezone(UTC)
    schedule = task.get("schedule", {"mode": "anytime"})
    base = {"state": "ready", "reason": "Task is eligible for runner admission.",
            "next_eligible_at": None, "checked_at": iso(now), "mode": None,
            "model": model, "pricing_source": None}
    try:
        validate_schedule(schedule, task.get("task_id"))
        base["mode"] = schedule["mode"]
        if root:
            for dependency in schedule.get("depends_on", []):
                path = Path(root) / "runs" / dependency / "result.json"
                result = read(path) if path.is_file() and not path.is_symlink() else {}
                if not isinstance(result, dict):
                    raise ValueError(f"invalid dependency receipt for {dependency}")
                if (result.get("task_id") != dependency or result.get("project") != task.get("project") or
                        result.get("status") != "success"):
                    return {**base, "state": "deferred", "reason": f"Waiting for successful dependency {dependency}."}
        elif schedule.get("depends_on"):
            return {**base, "state": "deferred", "reason": "Dependency receipts must be checked by the runner."}
        start = max(now, timestamp(schedule["not_before"])) if "not_before" in schedule else now
        if schedule["mode"] == "off_peak":
            engine = engine or task.get("engine") or task.get("worker")
            if engine != "codex":
                raise ValueError("off-peak admission requires the DeepSeek-backed codex runner")
            config = calendar(pricing or config_path(root), now)
            base["pricing_source"] = config["source"]
            if model not in config["models"]:
                raise ValueError("off-peak admission requires a verified Flash model in AGENT_CODEX_MODEL")
            # Do not promise a discount using a calendar that will have expired.
            minutes = task.get("max_runtime_minutes", 45)
            if type(minutes) is not int or not 1 <= minutes <= 240:
                raise ValueError("invalid task runtime")
            start = next_window(start, minutes * 60 + config["admission_buffer_seconds"], config)
            if (start + dt.timedelta(seconds=minutes * 60 + config["admission_buffer_seconds"])).date() > dt.date.fromisoformat(config["valid_until"]):
                raise ValueError("next eligible time is beyond pricing verification; refresh the calendar")
        if start > now:
            return {**base, "state": "deferred", "next_eligible_at": iso(start),
                    "reason": "Waiting for an eligible execution window."}
        return base
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        return {**base, "state": "blocked", "reason": str(exc)}


def checked_task(path, project):
    from policy import load_schema, validate
    if path.is_symlink():
        raise ValueError("symlink task files are refused")
    task = read(path)
    candidates = [Path(__file__).resolve().parents[1] / "schemas", Path(__file__).resolve().parents[2] / "schemas"]
    directory = os.environ.get("AGENT_SCHEMA_DIR") or str(next((p for p in candidates if p.is_dir()), candidates[0]))
    errors = validate(task, load_schema("task", directory)[0])
    if errors:
        raise ValueError(errors[0])
    if task["project"] != project:
        raise ValueError("task project does not match the runner")
    if "schedule" in task:
        validate_schedule(task["schedule"], task["task_id"])
    return task


def record_decision(queue, task_id, decision):
    path = queue / "decisions" / f"{task_id}.json"
    path.parent.mkdir(exist_ok=True)
    try:
        previous = read(path) if path.is_file() else {}
    except (OSError, ValueError):
        previous = {}
    if not isinstance(previous, dict):
        previous = {}
    # A waiting worker must not continually rewrite identical decisions.
    if {k: v for k, v in previous.items() if k != "checked_at"} != {k: v for k, v in decision.items() if k != "checked_at"}:
        write(path, decision)


def enqueue(task_path, root, project, *, model=None, pricing=None, now=None):
    task = checked_task(Path(task_path), project)
    task.setdefault("schedule", {"mode": "off_peak" if (task.get("engine") or task["worker"]) == "codex" else "anytime"})
    queue = Path(root) / "queue"
    queue.mkdir(parents=True, exist_ok=True)
    task_id = task["task_id"]
    duplicate = False
    with locked(queue / "admission"):
        for state in STATES:
            path = queue / state / f"{task_id}.json"
            if path.exists() or path.is_symlink():
                if path.is_symlink() or read(path) != task:
                    raise ValueError("task ID already exists with a different contract")
                duplicate = True
                break
        else:
            if (Path(root) / "runs" / task_id).exists():
                raise ValueError("task ID already has a run; use a new ID for follow-up work")
            path = queue / "pending" / f"{task_id}.json"
            path.parent.mkdir(exist_ok=True)
            write(path, task)
        decision = decide(task, root=root, model=model, pricing=pricing, now=now)
        record_decision(queue, task_id, decision)
    return {"ok": True, "task_id": task_id, "stored": True, "duplicate": duplicate,
            "queue_state": path.parent.name, "decision": decision,
            "acknowledgement": f"Saved {task_id}. " + ("Already recorded; no duplicate was created." if duplicate else decision["reason"])}


def claim(root, project, *, model=None, pricing=None, retry_blocked=False, now=None):
    """Scan all tasks so a waiting task cannot starve eligible work. Claim once."""
    queue = Path(root) / "queue"
    for state in STATES:
        (queue / state).mkdir(parents=True, exist_ok=True)
    with locked(queue / "admission"):
        candidates = []
        states = ("pending", "deferred", "blocked") if retry_blocked else ("pending", "deferred")
        for state in states:
            for path in sorted((queue / state).glob("*.json")):
                try:
                    task = checked_task(path, project)
                    if path.stem != task["task_id"]:
                        raise ValueError("queue filename must match task_id")
                    if any((queue / s / path.name).exists() for s in STATES if s != state):
                        raise ValueError("task ID exists in another queue state")
                    if (Path(root) / "runs" / task["task_id"] / "result.json").exists():
                        raise ValueError("task already has a result; automatic replay refused")
                    decision = decide(task, root=root, model=model, pricing=pricing, now=now)
                    record_decision(queue, path.stem, decision)
                    if decision["state"] != "ready":
                        target = queue / "deferred" / path.name
                        if path != target:
                            path.rename(target)
                        continue
                    priority = {"high": 2, "medium": 1, "low": 0}[task.get("schedule", {}).get("priority", "medium")]
                    candidates.append((-priority, path.stat().st_mtime_ns, path.name, path))
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    record_decision(queue, path.stem, {"state": "blocked", "reason": str(exc), "next_eligible_at": None})
                    # Keep conflicting files in place; never overwrite a receipt.
                    target = queue / "failed" / path.name
                    if not target.exists():
                        path.rename(target)
        if not candidates:
            return None
        path = min(candidates)[-1]
        target = queue / "running" / path.name
        path.rename(target)
        return target


def status(root, project, task_id):
    if not isinstance(task_id, str) or not re.fullmatch(r"t_[0-9]{3,6}", task_id):
        raise ValueError("invalid task ID")
    queue = Path(root) / "queue"
    for state in ("running", "deferred", "blocked", "pending", "done", "failed"):
        if (queue / state / f"{task_id}.json").is_file():
            try:
                decision = read(queue / "decisions" / f"{task_id}.json")
            except (OSError, ValueError):
                decision = {}
            if state == "blocked":
                try:
                    decision = read(Path(root) / "runs" / task_id / "budget.json")
                except (OSError, ValueError):
                    decision = {}
            waiting = state in ("pending", "deferred", "blocked")
            return {"task_id": task_id, "project": project, "state": state,
                    "reason": decision.get("reason") if waiting and isinstance(decision, dict) else None,
                    "next_eligible_at": decision.get("next_eligible_at") if waiting and isinstance(decision, dict) else None}
    path = Path(root) / "runs" / task_id / "state.json"
    if path.is_file():
        return read(path)
    return {"task_id": task_id, "project": project, "state": "unknown"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "enqueue", "claim", "status"))
    parser.add_argument("--task-file")
    parser.add_argument("--task")
    parser.add_argument("--runner-root", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--engine")
    parser.add_argument("--model", default=os.environ.get("AGENT_CODEX_MODEL"))
    parser.add_argument("--pricing")
    parser.add_argument("--retry-blocked", action="store_true")
    args = parser.parse_args()
    try:
        if args.action == "status":
            result = status(args.runner_root, args.project, args.task)
            print(json.dumps(result))
            return 1 if result["state"] == "unknown" else 0
        if args.action == "claim":
            path = claim(args.runner_root, args.project, model=args.model, pricing=args.pricing, retry_blocked=args.retry_blocked)
            if path:
                print(path)
            return 0
        if not args.task_file:
            parser.error("--task-file is required for check/enqueue")
        if args.action == "enqueue":
            print(json.dumps(enqueue(args.task_file, args.runner_root, args.project, model=args.model, pricing=args.pricing)))
            return 0
        task = checked_task(Path(args.task_file), args.project)
        result = decide(task, engine=args.engine, model=args.model, root=args.runner_root, pricing=args.pricing)
        print(json.dumps(result))
        return 0 if result["state"] == "ready" else 4
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
