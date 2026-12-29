"""Shared runner admission ledger. Atomic JSON + flock; no network or LLM calls.

Reservations survive crashes and day boundaries until explicitly settled. Unknown
costs keep the full reservation; configuration/ledger errors refuse paid work.
"""
import argparse
import datetime as dt
import fcntl
import json
import os
import re
import sys
from contextlib import contextmanager, nullcontext
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from usage import number


def money(value):
    if not number(value):
        raise ValueError("USD amounts must be finite non-negative numbers")
    return Decimal(str(value))


def read(path):
    with open(path) as handle:
        return json.load(handle)


def write(path, value, mode=0o660):
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        with os.fdopen(fd, "w") as handle:
            json.dump(value, handle, indent=2, sort_keys=True, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        tmp.unlink(missing_ok=True)


def validate_config(config):
    allowed = {"enabled", "currency", "timezone", "reset_hour", "daily_usd", "per_run_usd", "project_daily_usd", "projects"}
    if not isinstance(config, dict) or set(config) != allowed:
        raise ValueError("budget configuration has missing or unknown fields")
    if type(config["enabled"]) is not bool or config["currency"] != "USD":
        raise ValueError("budget configuration requires enabled boolean and USD currency")
    ZoneInfo(config["timezone"])
    if type(config["reset_hour"]) is not int or not 0 <= config["reset_hour"] <= 23:
        raise ValueError("reset_hour must be 0–23")
    for key in ("daily_usd", "per_run_usd", "project_daily_usd"):
        money(config[key])
    if not isinstance(config["projects"], dict):
        raise ValueError("projects must be an object")
    for project, overrides in config["projects"].items():
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,31}", project):
            raise ValueError("invalid budget project")
        if not isinstance(overrides, dict) or set(overrides) - {"daily_usd", "per_run_usd"}:
            raise ValueError("project overrides accept daily_usd and per_run_usd only")
        for value in overrides.values():
            money(value)
    return config


def load_config(path):
    # An unconfigured legacy installation remains observable without enforcement.
    if not path:
        return {"enabled": False, "currency": "USD", "timezone": "Europe/Berlin", "reset_hour": 3,
                "daily_usd": 1, "per_run_usd": 1, "project_daily_usd": 1, "projects": {}}
    return validate_config(read(path))


def period(config, now=None):
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(ZoneInfo(config["timezone"]))
    start = now.replace(hour=config["reset_hour"], minute=0, second=0, microsecond=0)
    if now < start:
        start -= dt.timedelta(days=1)
    return start.date().isoformat(), (start + dt.timedelta(days=1)).isoformat()


def load_ledger(path, required=False):
    if not Path(path).exists():
        if required:
            raise ValueError("budget ledger is missing; initialise or restore it before starting jobs")
        return {"version": 1, "entries": {}}
    data = read(path)
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("entries"), dict):
        raise ValueError("invalid budget ledger")
    for entry in data["entries"].values():
        if (not isinstance(entry, dict) or entry.get("status") not in ("reserved", "running", "settled", "unknown", "released")
                or not isinstance(entry.get("project"), str) or not isinstance(entry.get("day"), str)):
            raise ValueError("invalid budget ledger entry")
        money(entry.get("reserved_usd"))
        if entry.get("status") == "settled":
            money(entry.get("amount_usd"))
    return data


@contextmanager
def locked(path):
    lock = str(path) + ".lock"
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o660)
    with os.fdopen(fd, "r+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def totals(entries, day, project=None):
    spent, reserved, unknown = Decimal(0), Decimal(0), 0
    for e in entries.values():
        if project and e["project"] != project:
            continue
        if e["status"] in ("reserved", "running", "unknown"):
            reserved += money(e["reserved_usd"])
            unknown += e["status"] == "unknown"
        elif e["status"] == "settled" and e.get("settled_day", e["day"]) == day:
            spent += money(e["amount_usd"])
    return spent, reserved, unknown


def snapshot(config, ledger, project=None, now=None):
    day, reset = period(config, now)
    overrides = config["projects"].get(project, {})
    limit = money(overrides.get("daily_usd", config["project_daily_usd"]) if project else config["daily_usd"])
    spent, reserved, unknown = totals(ledger["entries"], day, project)
    return {"day": day, "resets_at": reset, "project": project, "limit_usd": float(limit),
            "spent_usd": float(spent), "reserved_usd": float(reserved), "unknown_runs": unknown,
            "remaining_usd": float(max(Decimal(0), limit - spent - reserved)),
            "exhausted": bool(config["enabled"] and spent + reserved >= limit)}


def reserve(config_path, ledger_path, project, task_id, engine, task_limit=None, dry_run=False, now=None):
    config = load_config(config_path)
    if not config["enabled"]:
        return {"status": "disabled", "reason": "budget enforcement disabled", "max_cost_usd": None}
    with (nullcontext() if dry_run else locked(ledger_path)):
        config = load_config(config_path)
        if not config["enabled"]:
            return {"status": "disabled", "reason": "budget enforcement disabled", "max_cost_usd": None}
        ledger = load_ledger(ledger_path, required=True)
        key = f"{project}/{task_id}"
        global_state = snapshot(config, ledger, now=now)
        project_state = snapshot(config, ledger, project, now)
        override = config["projects"].get(project, {})
        caps = [money(override.get("per_run_usd", config["per_run_usd"])),
                money(global_state["remaining_usd"]), money(project_state["remaining_usd"])]
        if task_limit is not None:
            caps.append(money(task_limit))
        cap = min(caps)
        result = {"status": "admitted", "reason": None, "max_cost_usd": float(cap),
                  "reserved_usd": float(cap), "day": global_state["day"], "resets_at": global_state["resets_at"],
                  "enforcement": "cli_estimate" if engine == "claude" else "admission_only"}
        if key in ledger["entries"]:
            return {**result, "status": "blocked", "reason": "run already has a budget receipt"}
        if cap <= 0:
            return {**result, "status": "blocked", "reason": "daily or per-run budget exhausted"}
        if not dry_run:
            ledger["entries"][key] = {**result, "status": "reserved", "project": project, "task_id": task_id,
                                      "timezone": config["timezone"], "reset_hour": config["reset_hour"],
                                      "engine": engine, "updated_at": dt.datetime.now(dt.timezone.utc).isoformat()}
            write(ledger_path, ledger)
        return result


def update(ledger_path, project, task_id, action, cost=None, operator=False):
    with locked(ledger_path):
        ledger = load_ledger(ledger_path)
        key = f"{project}/{task_id}"
        if key not in ledger["entries"]:
            raise ValueError("no reservation for this run")
        entry = ledger["entries"][key]
        if action == "start":
            if entry["status"] != "reserved":
                raise ValueError("reservation is not ready to start")
            entry["status"] = "running"
        elif action == "settle":
            if entry["status"] == "settled":
                if operator and money(cost["amount_usd"]) != money(entry["amount_usd"]):
                    raise ValueError("run is already settled; explicit corrections require ledger review")
                return dict(entry)  # idempotent cleanup must not charge twice
            if cost and cost.get("status") in ("reported", "estimated") and number(cost.get("amount_usd")):
                entry.update(status="settled", amount_usd=cost["amount_usd"], cost_status=cost["status"],
                             settled_day=period({"timezone": entry.get("timezone", "Europe/Berlin"),
                                                "reset_hour": entry.get("reset_hour", 3)})[0],
                             exceeded=money(cost["amount_usd"]) > money(entry["reserved_usd"]))
                if operator:
                    entry["reconciled_by"] = "operator"
            else:
                entry["status"] = "unknown"
        elif action == "cleanup":
            if entry["status"] == "reserved":
                entry["status"] = "released"  # failed before engine launch; no spend
            elif entry["status"] == "running":
                entry["status"] = "unknown"  # never silently release a killed engine
        else:
            raise ValueError("unknown budget action")
        entry["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
        write(ledger_path, ledger)
        return dict(entry)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("reserve", "start", "settle", "cleanup", "status"))
    parser.add_argument("--config", default=os.environ.get("AGENT_BUDGET_CONFIG", ""))
    parser.add_argument("--ledger", default=os.environ.get("AGENT_BUDGET_LEDGER", ""))
    parser.add_argument("--project")
    parser.add_argument("--task")
    parser.add_argument("--engine", choices=("claude", "codex"))
    parser.add_argument("--task-file")
    parser.add_argument("--result")
    parser.add_argument("--amount-usd", type=float, help="explicit operator reconciliation of unknown spend")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        if args.action == "reserve":
            task = read(args.task_file)
            result = reserve(args.config, args.ledger, args.project, args.task, args.engine,
                             (task.get("budget") or {}).get("max_cost_usd"), args.dry_run)
        elif args.action == "status":
            config = load_config(args.config)
            result = {"config": config, "global": snapshot(config, load_ledger(args.ledger, required=config["enabled"]))}
        else:
            receipt = read(args.result) if args.result else None
            if receipt and (receipt.get("project") != args.project or receipt.get("task_id") != args.task):
                raise ValueError("result identity does not match the reservation")
            cost = receipt.get("cost") if receipt else None
            if args.amount_usd is not None:
                money(args.amount_usd)
                cost = {"status": "reported", "amount_usd": args.amount_usd}
            result = update(args.ledger, args.project, args.task, args.action, cost, operator=args.amount_usd is not None)
            if receipt and args.action == "settle":
                receipt["budget"] = result
                if args.amount_usd is not None:
                    receipt["cost"] = {**cost, "currency": "USD", "rate_card": "operator-reconciliation"}
                    receipt["warnings"] = [w for w in receipt.get("warnings", []) if w not in ("cost unavailable; full budget reservation retained", "cost reconciled by operator")] + ["cost reconciled by operator"]
                write(args.result, receipt)
                write(Path(args.result).with_name("budget.json"), result)
        print(json.dumps(result, allow_nan=False))
        return 3 if result.get("status") == "blocked" else 0
    except Exception as exc:
        print(json.dumps({"status": "blocked", "reason": f"budget unavailable: {exc}", "max_cost_usd": None}))
        return 3


if __name__ == "__main__":
    sys.exit(main())
