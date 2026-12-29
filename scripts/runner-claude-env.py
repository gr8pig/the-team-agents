#!/usr/bin/env python3
"""Preserve a runner's Claude provider when deploying other engine settings.

Reads and writes env files without printing their contents. --subscription prepares
an existing env for a separately authenticated claude.ai login; it does not log in.
"""
import argparse
import os
from pathlib import Path


def key(line):
    return line.partition("=")[0].strip() if "=" in line and not line.lstrip().startswith("#") else ""


def claude_setting(name):
    return name == "TEAM_CLAUDE_PROVIDER" or name.startswith(
        ("ANTHROPIC_", "CLAUDE_", "AGENT_CLAUDE_", "VERTEX_REGION_")
    )


def merge(existing, generated):
    saved = [line for line in existing.splitlines() if claude_setting(key(line))]
    if not saved:
        return generated
    kept = [line for line in generated.splitlines() if not claude_setting(key(line))]
    return "\n".join(kept + saved) + "\n"


def subscription(existing):
    # Retain tool permissions and turn limits, but remove competing credentials,
    # endpoints and provider selections. Retain an existing subscription token;
    # cached CLI logins work as well when no server token is configured.
    kept = [line for line in existing.splitlines()
            if not claude_setting(key(line)) or key(line).startswith("AGENT_CLAUDE_")
            or key(line) == "CLAUDE_CODE_OAUTH_TOKEN"]
    return "\n".join(kept + ["TEAM_CLAUDE_PROVIDER=claudeai", "ANTHROPIC_MODEL=sonnet"]) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("existing", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--generated", type=Path)
    parser.add_argument("--subscription", action="store_true")
    args = parser.parse_args()
    if args.subscription == bool(args.generated):
        parser.error("choose exactly one of --subscription or --generated")
    existing = args.existing.read_text() if args.existing.exists() else ""
    result = subscription(existing) if args.subscription else merge(existing, args.generated.read_text())
    # Do not truncate an existing file in place, or expose secrets through umask.
    with open(args.output, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as out:
        out.write(result)


if __name__ == "__main__":
    main()
