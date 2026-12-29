#!/usr/bin/env python3
"""Generate ``surface/ui/src/registry.generated.ts`` from ``projects.yaml`` and ``profiles/``.

Usage:
    python3 scripts/gen-project-nav.py            # write the generated module
    python3 scripts/gen-project-nav.py --check    # exit 1 if it differs on disk
    python3 scripts/gen-project-nav.py --stdout   # print, write nothing

The generated module is checked in with the UI so the sidebar draws instantly from the
registry, with no API round-trip. ``UI_SRC`` points at the UI app (default: ``surface/ui``). The
registry is read through the same stdlib parser the-team-api uses (``collectors``) — this
script deliberately does not write a second parser. It also emits ``PROFILES`` from
``profiles/<name>/SOUL.md`` so the roster and assignee lists are derived, never hand-copied:
``role`` is the SOUL heading and ``note`` is the first paragraph.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "surface" / "api"
DEFAULT_UI_SRC = ROOT / "surface" / "ui"

sys.path.insert(0, str(API))
import collectors  # noqa: E402


def ui_root() -> Path:
    return Path(os.environ.get("UI_SRC") or DEFAULT_UI_SRC)


def _soul_role(text: str) -> str:
    """The SOUL.md heading (the profile's canonical title), with the ``#`` marks removed."""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#"):
            return line.lstrip("#").strip()
    return ""


def _soul_first_paragraph(text: str) -> str:
    """The first prose paragraph (not the heading), joined to one line and truncated there."""
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#"):
            if lines:
                break
            continue
        if not line:
            if lines:
                break
            continue
        lines.append(line)
    return " ".join(lines).strip()


def _project_objects(rows: list[dict]) -> list[dict]:
    """Only what the nav and the domain tabs need — never roots, runner, or repo remote.

    ``hasRunner`` is a boolean derived from the runner account, emitted instead of the
    account name itself so the mode label can tell "can execute" from "cannot"
    without shipping runner identities to the browser.
    """
    objects = []
    for row in rows:
        objects.append(
            {
                "id": row["id"],
                "name": row["name"],
                "kind": row["kind"],
                "status": row["status"],
                "parent": row.get("parent"),
                "subprojects": row.get("subprojects") or [],
                "domains": [
                    {
                        "id": domain["id"],
                        "name": domain["name"],
                        "summary": domain.get("summary"),
                    }
                    for domain in (row.get("domains") or [])
                ],
                "opsSurface": bool(row.get("ops_surface")),
                "hasRunner": bool(row.get("runner")),
            }
        )
    return objects


def _profile_objects(cfg: collectors.Config, rows: list[dict]) -> list[dict]:
    """One profile per directory under ``profiles/``, derived from its SOUL.md."""
    base = Path(cfg.profiles_dir)
    if not base.is_dir():
        return []
    project_by_profile = {row["profile"]: row["id"] for row in rows if row.get("profile")}
    roster_meta = base / "roster-metadata.json"
    if roster_meta.is_file():
        try:
            workers = json.loads(roster_meta.read_text(encoding="utf-8")).get("workers") or {}
            for wname, wmeta in workers.items():
                if isinstance(wmeta, dict) and wmeta.get("project") and wname not in project_by_profile:
                    project_by_profile[wname] = wmeta["project"]
        except (OSError, ValueError):
            pass
    objects = []
    for entry in sorted(base.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        soul = entry / "SOUL.md"
        role = ""
        note = ""
        bank = None
        if soul.is_file():
            text = soul.read_text(encoding="utf-8", errors="replace")
            role = _soul_role(text)
            note = _soul_first_paragraph(text)
            bank = collectors._bank_from_soul(text)
        objects.append({
            "name": entry.name,
            "project": project_by_profile.get(entry.name),
            "bank": bank,
            "role": role,
            "note": note,
        })
    return objects


def render(projects_path: str | Path) -> str:
    cfg = collectors.Config.from_env()
    cfg.projects_path = str(projects_path)
    document = collectors.parse_registry_yaml(
        Path(cfg.projects_path).read_text(encoding="utf-8", errors="replace")
    )
    rows = collectors.projects_registry(cfg)
    objects = _project_objects(rows)
    profiles = _profile_objects(cfg, rows)
    version = document.get("version", 1)
    updated = str(document.get("updated") or "")
    domain_count = sum(len(project["domains"]) for project in objects)

    lines = [
        "// GENERATED BY scripts/gen-project-nav.py FROM projects.yaml — DO NOT EDIT",
        f"// registry version {version}, updated {updated}, {len(objects)} projects, {domain_count} domains, {len(profiles)} profiles",
        "export interface RegistryDomain { id: string; name: string; summary: string | null }",
        "export interface RegistryProject {",
        "  id: string; name: string; kind: string; status: string;",
        "  parent: string | null; subprojects: string[]; domains: RegistryDomain[];",
        "  opsSurface: boolean; hasRunner: boolean;",
        "}",
        "export interface RegistryProfile { name: string; project: string | null; bank: string | null; role: string; note: string }",
        f"export const REGISTRY_VERSION = {version};",
        f"export const REGISTRY_UPDATED = {json.dumps(updated, ensure_ascii=False)};",
        "export const PROJECTS: RegistryProject[] = [",
    ]
    for index, obj in enumerate(objects):
        comma = "," if index < len(objects) - 1 else ""
        lines.append("  " + json.dumps(obj, ensure_ascii=False) + comma)
    lines.append("];")
    lines.append("export const PROFILES: RegistryProfile[] = [")
    for index, obj in enumerate(profiles):
        comma = "," if index < len(profiles) - 1 else ""
        lines.append("  " + json.dumps(obj, ensure_ascii=False) + comma)
    lines.append("];")
    return "\n".join(lines) + "\n"


def _target() -> Path:
    return ui_root() / "src" / "registry.generated.ts"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="exit 1 if the file on disk differs")
    group.add_argument("--stdout", action="store_true", help="print to stdout, write nothing")
    args = parser.parse_args()

    cfg = collectors.Config.from_env()
    if not cfg.projects_path:
        cfg.projects_path = str(ROOT / "projects.yaml")
    if not Path(cfg.projects_path).is_file():
        print(f"registry not found: {cfg.projects_path}", file=sys.stderr)
        return 2

    text = render(cfg.projects_path)
    if args.stdout:
        sys.stdout.write(text)
        return 0

    target = _target()
    if args.check:
        on_disk = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else None
        if on_disk != text:
            print(f"generated file differs: {target}")
            return 1
        return 0

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print(f"wrote {target} ({len(text)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
