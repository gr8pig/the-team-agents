#!/usr/bin/env python3
"""Serialize the owner's Claude Code jobs and stop on subscription/auth limits.

This invokes the official CLI, never Anthropic HTTP APIs. It has no account
rotation, paid fallback, automatic hold expiry, or credential logging.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

HELD = 75
CONFLICTS = (
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
    "ANTHROPIC_PROFILE", "ANTHROPIC_FEDERATION_RULE_ID", "ANTHROPIC_ORGANIZATION_ID",
    "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_FOUNDRY",
)


def configuration_error():
    if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return "subscription login missing"
    if any(os.environ.get(key) for key in CONFLICTS):
        return "competing authentication or provider configured"
    if os.environ.get("AGENT_CLAUDE_PERMISSION_MODE") == "bypassPermissions":
        return "permission bypass is disabled"
    # Project settings must not redirect the owner's token to another endpoint
    # or override the selected authentication method.
    paths = [Path.home() / ".claude" / name for name in ("settings.json", "settings.local.json")]
    paths += [parent / ".claude" / name for parent in (Path.cwd(), *Path.cwd().parents)
              for name in ("settings.json", "settings.local.json")]
    paths += [Path("/etc/claude-code/managed-settings.json")]
    for path in paths:
        if path.exists():
            data = json.loads(path.read_text())
            if not isinstance(data, dict) or not isinstance(data.get("env", {}), dict):
                raise ValueError("invalid Claude settings")
            if data.get("apiKeyHelper") or any(data.get("env", {}).get(key) for key in CONFLICTS):
                return "settings contain competing authentication or provider"
    return None


def failure_kind(output, stderr, returncode):
    try:
        receipt = json.loads(output)
    except (ValueError, TypeError):
        receipt = {}
    if not isinstance(receipt, dict):
        receipt = {}
    if returncode == 0 and not receipt.get("is_error"):
        return None
    message = (json.dumps(receipt) + "\n" + output + "\n" + stderr).lower()
    if re.search(r"rate_limit|usage.limit|quota.exceeded|rate.limit|you.ve hit your limit|\b429\b", message):
        return "subscription_limit"
    if re.search(r"authentication_error|invalid.oauth|token.expired|login.expired|not.logged.in|please.run./login|\b401\b|\b403\b", message):
        return "authentication_required"
    return None


def write_hold(directory, reason):
    # Store only a generic reason; error messages can contain credentials.
    data = {"reason": reason, "created_at": int(time.time()), "action": "owner review required"}
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as out:
        name = out.name
        json.dump(data, out)
    os.chmod(name, 0o660)
    os.replace(name, directory / "hold.json")


def check(directory):
    error = configuration_error()
    if error:
        print("Claude subscription held: " + error, file=sys.stderr)
        return HELD
    if (directory / "hold.json").exists():
        print("Claude subscription held across both runners; owner must review and clear the hold", file=sys.stderr)
        return HELD
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "run", "status", "clear"])
    parser.add_argument("--state-dir", type=Path,
                        default=Path(os.environ.get("AGENT_CLAUDE_STATE_DIR", "/srv/ai-runners/shared/claude-pro")))
    args, command = parser.parse_known_args()
    if command[:1] == ["--"]:
        command = command[1:]
    directory = args.state_dir
    try:
        if not directory.is_dir():
            raise RuntimeError("shared subscription guard has not been provisioned")
        if args.action == "status":
            hold = directory / "hold.json"
            print(hold.read_text() if hold.exists() else '{"status":"ready"}')
            return 0
        if args.action == "clear" and os.geteuid() != 0:
            raise RuntimeError("only the owner via sudo may clear a hold")
        if args.action == "check":
            return check(directory)
        with open(directory / "request.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if args.action == "clear":
                (directory / "hold.json").unlink(missing_ok=True)
                print("Claude subscription hold cleared by owner")
                return 0
            if check(directory):
                return HELD
            if not command:
                raise RuntimeError("missing Claude Code command")
            # -p returns a final JSON receipt. Preserve both output streams for
            # the existing runner mapper, without ever persisting credentials.
            with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
                result = subprocess.run(command, stdout=stdout, stderr=stderr)
                stdout.seek(0); output = stdout.read()
                stderr.seek(0); errors = stderr.read()
            reason = failure_kind(output.decode(errors="replace"), errors.decode(errors="replace"), result.returncode)
            if reason:
                write_hold(directory, reason)
                print("Claude subscription stopped: " + reason + "; owner review required", file=sys.stderr)
            sys.stdout.buffer.write(output)
            sys.stderr.buffer.write(errors)
            return result.returncode or (1 if reason else 0)
    except (OSError, ValueError, RuntimeError):
        print("Claude subscription guard unavailable; request refused", file=sys.stderr)
        return HELD


if __name__ == "__main__":
    sys.exit(main())
