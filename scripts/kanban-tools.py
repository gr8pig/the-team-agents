#!/usr/bin/env python3
"""Run inside hermes-control via configure-kanban-tools.sh; no model calls.

Use the supported Hermes enable command. Probe each profile in a fresh process
because Hermes caches profile paths/configuration at import time. Config bodies
and subprocess logs never go into the public receipt.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

PROFILES = ("harbor", "default")

PROBE = r'''
import hashlib, json, os, tempfile
from pathlib import Path
from hermes_cli.config import load_config_readonly
from hermes_cli.tools_config import PLATFORMS, _get_platform_tools

config = load_config_readonly()
platforms = set(PLATFORMS) | set(config.get("platform_toolsets") or {})
inventory = {p: sorted(_get_platform_tools(config, p)) for p in sorted(platforms)}
non_tools = {k: v for k, v in config.items() if k not in {
    "platform_toolsets", "known_builtin_toolsets", "known_plugin_toolsets", "_config_version"}}
result = {"profile": os.environ["HERMES_PROFILE"], "platform": "cli",
          "enabled": "kanban" in inventory["cli"], "inventory": inventory,
          "settings_sha256": hashlib.sha256(json.dumps(non_tools, sort_keys=True,
              default=str).encode()).hexdigest()}

if os.environ.get("TEAM_KANBAN_SMOKE") == "1":
    if not result["enabled"]:
        raise RuntimeError("Kanban must be enabled before the smoke check")
    # Clear worker/board/session pins before importing any Kanban runtime module.
    for key in list(os.environ):
        if key.startswith("HERMES_KANBAN_") or key in {"HERMES_SESSION_ID", "HERMES_TENANT"}:
            os.environ.pop(key)
    with tempfile.TemporaryDirectory(prefix="team-kanban-smoke-") as isolated:
        os.environ["HERMES_KANBAN_HOME"] = isolated
        from hermes_cli import kanban_db as kb
        from model_tools import get_tool_definitions
        from tools.registry import registry
        board = "native-tools-smoke"
        target = kb.kanban_db_path(board=board).resolve()
        if not target.is_relative_to(Path(isolated).resolve()):
            raise RuntimeError("Smoke database escaped temporary storage")
        definitions = get_tool_definitions(enabled_toolsets=inventory["cli"],
            disabled_toolsets=(config.get("agent") or {}).get("disabled_toolsets"),
            quiet_mode=True, skip_tool_search_assembly=True)
        names = sorted(d["function"]["name"] for d in definitions
                       if d["function"]["name"].startswith("kanban_"))
        required = {"kanban_create", "kanban_show", "kanban_list", "kanban_comment", "kanban_block"}
        if not required.issubset(names):
            raise RuntimeError("Required native Kanban schemas are unavailable")

        def call(name, **args):
            payload = json.loads(registry.dispatch(name, {"board": board, **args}))
            if payload.get("error"):
                raise RuntimeError(name + " failed: " + str(payload["error"]))
            return payload

        # The board is temporary and undiscoverable by the running gateway.
        created = call("kanban_create", title="Isolated native-tool verification",
            body="Fixture only; no worker should run.", assignee=os.environ["HERMES_PROFILE"],
            workspace_kind="scratch", project="", initial_status="running",
            idempotency_key="native-smoke")
        tid = created["task_id"]
        repeated = call("kanban_create", title="Isolated native-tool verification",
            assignee=os.environ["HERMES_PROFILE"], workspace_kind="scratch", project="",
            initial_status="running", idempotency_key="native-smoke")
        if repeated["task_id"] != tid:
            raise RuntimeError("Idempotent create returned a second task")
        initial = call("kanban_show", task_id=tid)
        if initial["task"]["title"] != "Isolated native-tool verification" or initial["runs"]:
            raise RuntimeError("Task read did not round-trip")
        call("kanban_list", assignee=os.environ["HERMES_PROFILE"], limit=10)
        call("kanban_comment", task_id=tid, body="Native comment round-trip")
        call("kanban_block", task_id=tid, reason="Verification complete; human hold", kind="needs_input")
        final = call("kanban_show", task_id=tid)
        # Native block records a synthetic lifecycle run even without a worker.
        if final["task"]["status"] != "blocked" or any(r["outcome"] != "blocked" for r in final["runs"]):
            raise RuntimeError("Smoke task did not record the expected held lifecycle")
        if not any(c["body"] == "Native comment round-trip" for c in final["comments"]):
            raise RuntimeError("Comment read did not round-trip")
        parked = call("kanban_create", title="Parked planning fixture",
            assignee=os.environ["HERMES_PROFILE"], workspace_kind="scratch", project="",
            initial_status="blocked")
        if call("kanban_show", task_id=parked["task_id"])["task"]["status"] != "blocked":
            raise RuntimeError("Explicit held create did not remain blocked")
        result["native_tools"] = names
        result["checks"] = ["create", "idempotent_create", "show", "list", "comment", "block", "held_create"]
        result["worker_runs"] = 0
        result["lifecycle_records"] = len(final["runs"])
        result["storage"] = "temporary; removed after verification"
print(json.dumps(result, sort_keys=True))
'''


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def probe(profile: str, home: Path, *, smoke: bool = False, log_dir: Path | None = None) -> dict:
    env = dict(os.environ, HERMES_HOME=str(home), HERMES_PROFILE=profile,
               TEAM_KANBAN_SMOKE="1" if smoke else "0")
    process = subprocess.run([sys.executable, "-c", PROBE], env=env,
                             capture_output=True, text=True, timeout=60)
    if process.returncode:
        # Framework/plugin logs can contain configuration values. Keep them private.
        if log_dir is not None:
            log = log_dir / ("probe-" + profile + ".log")
            log.write_text(process.stdout + process.stderr, encoding="utf-8")
            log.chmod(0o600)
            raise RuntimeError(f"{profile}: native probe failed; private diagnostics: {log}")
        raise RuntimeError(f"{profile}: native probe failed (exit {process.returncode}); no config/log values printed")
    return json.loads(process.stdout.strip().splitlines()[-1])


def check_change(before: dict, after: dict) -> None:
    expected = dict(before["inventory"])
    expected["cli"] = sorted(set(expected["cli"]) | {"kanban"})
    if after["inventory"] != expected or after["settings_sha256"] != before["settings_sha256"]:
        raise RuntimeError(f"{before['profile']}: enable changed unrelated tools or settings")


def save_receipt(directory: Path, receipt: dict) -> None:
    path = directory / "receipt.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    path.chmod(0o600)


def public_report(report: dict) -> dict:
    return {k: v for k, v in report.items() if k not in {"inventory", "settings_sha256"}}


def rollback(directory: Path, homes: dict[str, Path]) -> dict:
    root = homes["default"] / ".kanban-tools-backups"
    if directory.is_symlink() or directory.resolve().parent != root.resolve():
        raise ValueError("Rollback must name a direct backup directory")
    receipt = json.loads((directory / "receipt.json").read_text())
    records = receipt["changes"]
    # Preflight every hash before restoring anything; never overwrite subsequent edits.
    for record in records:
        if record["profile"] not in homes:
            raise ValueError("Backup contains an unselected profile")
        current = homes[record["profile"]] / "config.yaml"
        backup = directory / (record["profile"] + ".yaml")
        if backup.is_symlink() or digest(backup) != record["before_sha256"]:
            raise RuntimeError("Backup integrity check failed")
        if current.is_symlink() or digest(current) != record["after_sha256"]:
            raise RuntimeError(f"{record['profile']}: config changed since enablement; refusing rollback")
    for record in records:
        current = homes[record["profile"]] / "config.yaml"
        with tempfile.NamedTemporaryFile(dir=current.parent, prefix=".kanban-restore-", delete=False) as staged:
            staged.write((directory / (record["profile"] + ".yaml")).read_bytes())
        replacement = Path(staged.name)
        try:
            replacement.chmod(record["mode"])
            replacement.replace(current)
        finally:
            replacement.unlink(missing_ok=True)
    receipt["rolled_back_at"] = datetime.now(timezone.utc).isoformat()
    save_receipt(directory, receipt)
    return {"rolled_back": [r["profile"] for r in records], "backup": str(directory)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--verify", action="store_true")
    modes.add_argument("--apply", action="store_true")
    modes.add_argument("--rollback", type=Path)
    args = parser.parse_args()
    from hermes_cli.profiles import get_profile_dir
    homes = {p: get_profile_dir(p) for p in PROFILES}
    for profile, home in homes.items():
        config = home / "config.yaml"
        if not config.is_file() or config.is_symlink():
            raise RuntimeError(f"{profile}: missing or shared/symlinked config")
    if args.rollback:
        print(json.dumps(rollback(args.rollback, homes), indent=2))
        return
    before = {p: probe(p, homes[p]) for p in PROFILES}
    if not args.apply:
        reports = [probe(p, homes[p], smoke=True) if args.verify else before[p] for p in PROFILES]
        print(json.dumps({"profiles": [public_report(r) for r in reports]}, indent=2))
        return

    root = homes["default"] / ".kanban-tools-backups"
    root.mkdir(mode=0o700, exist_ok=True)
    root.chmod(0o700)
    directory = root / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:8])
    directory.mkdir(mode=0o700)
    receipt = {"created_at": datetime.now(timezone.utc).isoformat(), "changes": []}
    reports = []
    try:
        for profile in PROFILES:
            config = homes[profile] / "config.yaml"
            if not before[profile]["enabled"]:
                backup = directory / (profile + ".yaml")
                backup.write_bytes(config.read_bytes())
                backup.chmod(0o600)
                record = {"profile": profile, "before_sha256": digest(backup),
                          "mode": config.stat().st_mode & 0o777, "after_sha256": digest(config)}
                receipt["changes"].append(record)
                save_receipt(directory, receipt)
                try:
                    subprocess.run(["hermes", "-p", profile, "tools", "enable", "kanban", "--platform", "cli"],
                                   check=True, capture_output=True, timeout=60)
                finally:
                    record["after_sha256"] = digest(config)
                    save_receipt(directory, receipt)
            report = probe(profile, homes[profile], smoke=True, log_dir=directory)
            check_change(before[profile], report)
            reports.append(report)
    except Exception:
        rollback(directory, homes)
        raise
    receipt["verified"] = True
    receipt["profiles"] = reports
    save_receipt(directory, receipt)
    print(json.dumps({"profiles": [public_report(r) for r in reports], "backup": str(directory),
                      "changed": [r["profile"] for r in receipt["changes"]]}, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
