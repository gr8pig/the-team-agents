#!/usr/bin/env python3
"""Data-source collectors for the-team-api (Python 3.12, stdlib only).

One function per source, read-only and fail-soft: a function raises on failure and
team_api.py turns that into {"ok": false, "error": ...}. Hard timeouts: docker 5 s,
HTTP 3 s, sqlite 2 s, task creation 30 s. The wallet key is read at startup and only
ever becomes an Authorization header.
"""
from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence

# Deployment ships these shared stdlib modules alongside the API; the checkout
# uses the same source as the runner, avoiding a second accounting implementation.
SOURCE_ROOT = Path(__file__).resolve().parents[2] if Path(__file__).resolve().parent.parent.name == "surface" else Path(__file__).resolve().parent.parent
if (SOURCE_ROOT / "runners" / "lib").is_dir():
    sys.path.insert(0, str(SOURCE_ROOT / "runners" / "lib"))
import budget as runner_budget
import usage as runner_usage
import scheduling as runner_scheduling

DOCKER_TIMEOUT, HTTP_TIMEOUT, SQLITE_TIMEOUT, POST_TIMEOUT = 5.0, 3.0, 2.0, 30.0
LOG_BYTE_CAP = 32 * 1024
LIST_SUMMARY_CAP = 800        # the list shape keeps a subtitle-length summary; the detail
LIST_FILES_PATHS_CAP = 50     # shape returns the full string/paths (loop 03 §6)
DEFAULT_ROOT = "/srv/the-team"
PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,31}$")
DOMAIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,31}$")
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
PRIORITY_MAP = {"low": "0", "medium": "1", "high": "2"}
PRIORITY_DEFAULT = "1"  # the historical kanban default tier, now explicit
QUEUE_STATES = ("pending", "deferred", "running", "done", "failed", "blocked")
QUEUE_ITEMS_PER_STATE = 25
QUEUE_STALE_S = 600  # scripts/healthcheck.sh flags the oldest pending at >= 10 minutes
REVIEW_WINDOW_DAYS = 30
REVIEW_SEVERITIES = ("blocking", "major", "minor", "nit")
QUEUE_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.json$")
SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{6,}"            # provider API keys
    r"|ghp_[A-Za-z0-9]{20,}"            # GitHub PATs
    r"|age1[a-z0-9]{20,}"               # age recipients/identities
    r"|Bearer\s+[A-Za-z0-9._-]{8,}"     # authorization headers
    r"|\b[0-9a-fA-F]{32,}\b"            # bare hex tokens (TEAM_API_TOKEN is 64-hex)
    r"|\b[A-Za-z0-9+/]{40,}={0,2}\b)"   # base64-ish blobs
)

# Literal secret values are the strongest redaction: exact match on whatever this
# process was given in its environment, whatever shape it has.
_LITERAL_SECRETS = tuple(
    value for value in (os.environ.get("TEAM_API_TOKEN"), os.environ.get("DEEPSEEK_API_KEY"))
    if value and len(value) >= 8
)


def redact(text: Any) -> str:
    """Strip anything credential-shaped before it reaches a log line or a response."""
    out = str(text or "")
    for secret in _LITERAL_SECRETS:
        out = out.replace(secret, "[redacted]")
    return SECRET_RE.sub("[redacted]", out)


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_epoch(value: Any) -> Optional[float]:
    if not value:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed.timestamp()


def _pick(primary: str, *alts: str) -> str:
    """The primary path if it exists and is readable, else the first alternative that does."""
    for candidate in (primary, *alts):
        try:
            if Path(candidate).exists():
                return str(candidate)
        except OSError:
            continue
    return str(primary)


@dataclass
class Config:
    """Runtime configuration; every value defaults to the VPS layout."""

    root: str = DEFAULT_ROOT
    gates_path: str = ""
    projects_path: str = ""
    policy_path: str = ""
    runner_root: str = "/srv/ai-runners"
    hermes_data: str = "/srv/hermes/data"
    profiles_dir: str = ""
    kanban_dir: str = ""
    hindsight_url: str = "http://127.0.0.1:8888"
    events_path: str = ""
    decisions_dir: str = ""
    decisions_state_dir: str = ""
    proc_loadavg: str = "/proc/loadavg"
    proc_meminfo: str = "/proc/meminfo"
    disk_path: str = "/"
    host: str = "127.0.0.1"
    port: int = 8788
    unix_path: str = "/run/team/team.sock"
    unix_group: str = "team-ui"
    token: str = ""
    hermes_container: str = "hermes-control"
    wallet_url: str = "https://api.deepseek.com/user/balance"
    deepseek_api_key: str = ""
    artefact_byte_cap: int = 256 * 1024
    budget_config: str = ""
    budget_ledger: str = ""
    task_start_enabled: bool = False
    memory_working_dir: str = ""
    memory_floors_dir: str = ""
    ideas_db: str = ""
    idea_agent_tokens: str = ""
    chat_db: str = ""
    claude_state_dir: str = "/srv/ai-runners/shared/claude-pro"
    office_daily_turns: int = 40
    profiles_source_dir: str = ""

    def __post_init__(self) -> None:
        repo = Path(__file__).resolve().parents[2]  # <repo>/surface/api/collectors.py
        if not self.budget_config:
            self.budget_config = f"{self.root}/state/budgets/config.json"
        if not self.budget_ledger:
            self.budget_ledger = f"{self.root}/state/budgets/usage/ledger.json"
        if not self.ideas_db:
            self.ideas_db = f"{self.root}/state/ideas/ideas.sqlite3"
        if not self.idea_agent_tokens:
            self.idea_agent_tokens = f"{self.root}/state/ideas/agent-tokens.json"
        if not self.chat_db:
            self.chat_db = f"{self.root}/state/office/office_chat.sqlite3"
        if not self.profiles_source_dir:
            self.profiles_source_dir = _pick(f"{self.root}/profiles", str(repo / "profiles"))
        if not self.memory_working_dir:
            self.memory_working_dir = f"{self.root}/state/memory/working"
        if not self.memory_floors_dir:
            self.memory_floors_dir = f"{self.root}/state/memory/floors"
        if not self.gates_path:
            self.gates_path = _pick(f"{self.root}/GATES.md", str(repo / "GATES.md"))
        # The canonical project registry ships with the repo; the VPS copy lives at
        # <root>/projects.yaml (TEAM_PROJECTS_PATH wins over both).
        if not self.projects_path:
            self.projects_path = _pick(f"{self.root}/projects.yaml", str(repo / "projects.yaml"))
        if not self.policy_path:
            self.policy_path = _pick("/etc/ai-platform/policy.yaml", str(repo / "policies" / "policy.yaml"))
        if not self.profiles_dir:
            self.profiles_dir = _pick(f"{self.hermes_data}/profiles", str(repo / "profiles"))
        if not self.kanban_dir:
            self.kanban_dir = _pick(f"{self.hermes_data}/kanban", f"{self.hermes_data}/boards")
        # Hermes stores boards as <data>/kanban/boards/<slug>/kanban.db; accept either
        # the data root or the boards dir as TEAM_KANBAN_DIR.
        if self.kanban_dir:
            nested = os.path.join(self.kanban_dir, "boards")
            if os.path.isdir(nested) and not glob.glob(os.path.join(self.kanban_dir, "*.db")):
                self.kanban_dir = nested
        if not self.events_path:
            self.events_path = f"{self.root}/state/events.jsonl"
        # The register is a static snapshot shipped with the repo (like GATES.md); the
        # answer log is API-owned state that only ever exists under root/state.
        if not self.decisions_dir:
            self.decisions_dir = _pick(f"{self.root}/decisions", str(repo / "decisions"))
        if not self.decisions_state_dir:
            self.decisions_state_dir = f"{self.root}/state/decisions"

    @classmethod
    def from_env(cls, environ: Optional[dict] = None) -> "Config":
        env = os.environ if environ is None else environ
        mapping = {
            "TEAM_ROOT": "root", "TEAM_GATES_PATH": "gates_path",
            "TEAM_PROJECTS_PATH": "projects_path",
            "TEAM_POLICY_PATH": "policy_path",
            "TEAM_RUNNER_ROOT": "runner_root", "TEAM_HERMES_DATA": "hermes_data",
            "TEAM_HERMES_PROFILES_DIR": "profiles_dir", "TEAM_KANBAN_DIR": "kanban_dir",
            "TEAM_HINDSIGHT_URL": "hindsight_url", "TEAM_EVENTS_PATH": "events_path",
            "TEAM_DECISIONS_DIR": "decisions_dir", "TEAM_DECISIONS_STATE_DIR": "decisions_state_dir",
            "TEAM_PROC_LOADAVG": "proc_loadavg", "TEAM_PROC_MEMINFO": "proc_meminfo",
            "TEAM_DISK_PATH": "disk_path", "TEAM_API_HOST": "host",
            "TEAM_API_UNIX": "unix_path", "TEAM_API_UNIX_GROUP": "unix_group",
            "TEAM_API_TOKEN": "token", "TEAM_HERMES_CONTAINER": "hermes_container",
            "TEAM_WALLET_URL": "wallet_url", "DEEPSEEK_API_KEY": "deepseek_api_key",
            "TEAM_ARTEFACT_BYTE_CAP": "artefact_byte_cap",
            "TEAM_BUDGET_CONFIG": "budget_config", "TEAM_BUDGET_LEDGER": "budget_ledger",
            "TEAM_IDEAS_DB": "ideas_db",
            "TEAM_IDEA_AGENT_TOKENS_FILE": "idea_agent_tokens",
            "TEAM_OFFICE_CHAT_DB": "chat_db",
            "TEAM_CLAUDE_STATE_DIR": "claude_state_dir",
            "TEAM_PROFILES_SOURCE_DIR": "profiles_source_dir",
            "TEAM_MEMORY_WORKING_DIR": "memory_working_dir",
            "TEAM_MEMORY_FLOORS_DIR": "memory_floors_dir",
        }
        values = {name: env[key] for key, name in mapping.items() if env.get(key)}
        if str(env.get("TEAM_OFFICE_DAILY_TURNS") or "").isdigit():
            values["office_daily_turns"] = int(env["TEAM_OFFICE_DAILY_TURNS"])
        if str(env.get("TEAM_API_PORT") or "").isdigit():
            values["port"] = int(env["TEAM_API_PORT"])
        if str(env.get("TEAM_ARTEFACT_BYTE_CAP") or "").isdigit():
            values["artefact_byte_cap"] = int(env["TEAM_ARTEFACT_BYTE_CAP"])
        values["task_start_enabled"] = str(env.get("TEAM_TASK_START_ENABLED", "")).lower() == "true"
        return cls(**values)


def load_env_file(path: str, environ: Optional[dict] = None) -> list:
    """Load KEY=VALUE lines from an env file without overwriting real environment values."""
    env = os.environ if environ is None else environ
    loaded = []
    p = Path(path)
    if not p.is_file():
        return loaded
    for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key and key not in env:
            env[key] = value.strip().strip('"').strip("'")
            loaded.append(key)
    return loaded


def run_cmd(argv: Sequence[str], timeout: float = DOCKER_TIMEOUT, cwd: Optional[str] = None):
    """Run an argv array (never a shell string). Returns (rc, stdout, stderr)."""
    try:
        done = subprocess.run(
            list(argv), cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"{argv[0]}: command not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{argv[0]}: timed out after {timeout:g}s") from exc
    return done.returncode, done.stdout, done.stderr


def http_get_json(url: str, headers: Optional[dict] = None, timeout: float = HTTP_TIMEOUT):
    """GET a JSON document with a hard timeout; raises RuntimeError on any failure."""
    request = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(1_000_000)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise RuntimeError(f"GET {url}: {redact(exc)}") from exc
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"GET {url}: invalid JSON") from exc


@dataclass
class Env:
    """Injection seam: tests replace the command runner and/or the HTTP fetcher."""

    cmd: Optional[Callable[..., tuple]] = None
    http: Optional[Callable[..., Any]] = None

    def run_cmd(self, argv: Sequence[str], timeout: float = DOCKER_TIMEOUT, cwd=None):
        return (self.cmd or run_cmd)(argv, timeout=timeout, cwd=cwd)

    def get_json(self, url: str, headers: Optional[dict] = None, timeout: float = HTTP_TIMEOUT):
        return (self.http or http_get_json)(url, headers=headers, timeout=timeout)


def read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def tail_lines(path: str, limit: int, max_bytes: int = LOG_BYTE_CAP):
    """Return (lines, truncated, size) reading at most max_bytes from the file end."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    size = p.stat().st_size
    truncated = size > max_bytes
    with p.open("rb") as handle:
        if truncated:
            handle.seek(size - max_bytes)
        text = handle.read(max_bytes).decode("utf-8", "replace")
    if truncated:
        text = text.split("\n", 1)[-1]
    lines = text.splitlines()
    return (lines[-limit:] if limit > 0 else lines), truncated, size


# ------------------------------------------------------------------------------ host


def host_stats(cfg: Config) -> dict:
    load = [float(x) for x in Path(cfg.proc_loadavg).read_text(errors="replace").split()[:3]]
    meminfo = {}
    for line in Path(cfg.proc_meminfo).read_text(errors="replace").splitlines():
        key, _, value = line.partition(":")
        parts = value.split()
        if parts and parts[0].isdigit():
            meminfo[key.strip()] = int(parts[0])
    total = meminfo.get("MemTotal", 0)
    available = meminfo.get("MemAvailable")
    if available is None:
        available = meminfo.get("MemFree", 0) + meminfo.get("Buffers", 0) + meminfo.get("Cached", 0)
    usage = os.statvfs(cfg.disk_path)
    disk_total = usage.f_blocks * usage.f_frsize
    disk_free = usage.f_bavail * usage.f_frsize
    return {
        "load1": load[0] if load else None,
        "load5": load[1] if len(load) > 1 else None,
        "load15": load[2] if len(load) > 2 else None,
        "cpus": os.cpu_count(),
        "mem_total_bytes": total * 1024,
        "mem_used_bytes": max(total - available, 0) * 1024,
        "mem_available_bytes": available * 1024,
        "disk_path": cfg.disk_path,
        "disk_total_bytes": disk_total,
        "disk_used_bytes": disk_total - disk_free,
        "disk_free_bytes": disk_free,
        "disk_percent": round((disk_total - disk_free) * 100.0 / disk_total, 1) if disk_total else None,
    }


def docker_containers(cfg: Config, env: Env) -> dict:
    rc, out, err = env.run_cmd(["docker", "ps", "--format", "{{json .}}"], timeout=DOCKER_TIMEOUT)
    if rc != 0:
        raise RuntimeError(f"docker ps failed (rc={rc}): {redact(err.strip()[:200])}")
    containers = []
    for line in out.splitlines():
        try:
            row = json.loads(line.strip() or "{}")
        except json.JSONDecodeError:
            continue
        status = str(row.get("Status") or "")
        match = re.search(r"\((healthy|unhealthy|health: starting)\)", status)
        containers.append({
            "name": str(row.get("Names") or row.get("Name") or "").split(",")[0].strip(),
            "status": status,
            "state": str(row.get("State") or ""),
            "image": str(row.get("Image") or ""),
            "health": match.group(1).replace("health: ", "") if match else None,
        })
    containers.sort(key=lambda row: row["name"])
    return {"count": len(containers), "containers": containers}


def wallet(cfg: Config, env: Env) -> dict:
    """DeepSeek wallet balance. The key stays in the Authorization header only."""
    if not cfg.deepseek_api_key:
        raise RuntimeError("DEEPSEEK_API_KEY is not configured")
    data = env.get_json(
        cfg.wallet_url, headers={"Authorization": f"Bearer {cfg.deepseek_api_key}"},
        timeout=HTTP_TIMEOUT,
    )
    data = data if isinstance(data, dict) else {}
    infos = data.get("balance_infos") or []
    info = infos[0] if infos and isinstance(infos[0], dict) else {}
    try:
        balance = float(info.get("total_balance", data.get("balance")))
    except (TypeError, ValueError):
        balance = None
    return {"deepseek": {
        "available": data.get("is_available"),
        "currency": info.get("currency") or "USD",
        "balance": balance,
        "fetched_at": now_iso(),
    }}


# ---------------------------------------------------------------------------- memory


def _bank_rows(payload: Any) -> list:
    if isinstance(payload, dict):
        rows = payload.get("banks") or payload.get("items") or payload.get("data") or []
    else:
        rows = payload if isinstance(payload, list) else []
    return [row for row in rows if isinstance(row, dict)]


def hindsight(cfg: Config, env: Env) -> dict:
    health = env.get_json(f"{cfg.hindsight_url}/health", timeout=HTTP_TIMEOUT)
    banks = _bank_rows(env.get_json(f"{cfg.hindsight_url}/v1/default/banks", timeout=HTTP_TIMEOUT))
    return {
        "status": health.get("status") if isinstance(health, dict) else None,
        "facts_total": sum(int(row.get("fact_count") or 0) for row in banks),
        "banks": len(banks),
        "bank_ids": [row.get("bank_id") for row in banks],
    }


def hindsight_banks(cfg: Config, env: Env) -> dict:
    """Bank list plus optional per-bank document counts (parallel, 2 s each, failures omitted)."""
    rows = _bank_rows(env.get_json(f"{cfg.hindsight_url}/v1/default/banks", timeout=HTTP_TIMEOUT))
    health = env.get_json(f"{cfg.hindsight_url}/health", timeout=HTTP_TIMEOUT)
    try:
        version = env.get_json(f"{cfg.hindsight_url}/version", timeout=HTTP_TIMEOUT).get("api_version")
    except (RuntimeError, AttributeError):
        version = None
    banks = [{
        "bank_id": row.get("bank_id") or row.get("name"),
        "name": row.get("name") or row.get("bank_id"),
        "fact_count": int(row.get("fact_count") or 0),
        "document_count": None,
        "last_document_at": row.get("last_document_at"),
        "created_at": row.get("created_at"),
    } for row in rows]
    targets = [bank for bank in banks if bank["bank_id"]][:16]
    if targets:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {
                bank["bank_id"]: pool.submit(
                    env.get_json, f"{cfg.hindsight_url}/v1/default/banks/{bank['bank_id']}/stats",
                    timeout=2.0,
                )
                for bank in targets
            }
            for bank in targets:
                try:
                    stats = futures[bank["bank_id"]].result()
                except Exception:  # a missing stats endpoint must not fail the section
                    continue
                if isinstance(stats, dict) and stats.get("total_documents") is not None:
                    bank["document_count"] = int(stats["total_documents"])
    return {
        "version": version,
        "status": health.get("status") if isinstance(health, dict) else None,
        "banks": banks,
    }


# ------------------------------------------------------------------------------ team


def _first_paragraph(text: str) -> str:
    for line in text.splitlines():
        raw = line.strip()
        if raw and not raw.startswith("#"):
            return raw.lstrip("*").strip()
    return ""


def _profile_rows(cfg: Config) -> list:
    base = Path(cfg.profiles_dir)
    rows = []
    if not base.is_dir():
        return rows
    for entry in sorted(base.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        description, bank, gateway = "", None, None
        meta = read_json(str(entry / "profile.json")) or read_json(str(entry / "config.json"))
        if meta:
            description = str(meta.get("description") or meta.get("mission") or "")
            bank = meta.get("bank") or meta.get("bank_id")
            gateway = meta.get("gateway")
        soul = entry / "SOUL.md"
        if soul.is_file():
            text = soul.read_text(encoding="utf-8", errors="replace")
            description = description or _first_paragraph(text)
            bank = bank or _bank_from_soul(text)
        rows.append({
            "name": entry.name,
            "description": description[:300],
            "bank": bank or entry.name,
            "gateway_config": gateway,
        })
    return rows


def _registry_domains(value: Any, project_id: str) -> list:
    """Normalise and validate one project's ``domains:`` block.

    A missing key or ``null`` is no domains ([]), never an error. A domain is a facet
    (id + name + optional summary/paths/labels/links), never an object: this function
    creates no board, bank, profile, runner or provisioning step.

    Failure behaviour matches ``projects_registry``: a malformed project raises
    ``RuntimeError`` naming the project (and the offending id), which the API layer
    surfaces as "registry unavailable" rather than a half-parsed registry. This is the
    same all-or-nothing contract the surrounding code already uses for a bad project id.
    """
    if value is None:
        return []
    if not isinstance(value, list):
        raise RuntimeError(f"project {project_id!r}: 'domains' must be a list of mappings")
    domains, seen = [], set()
    for entry in value:
        if not isinstance(entry, dict):
            raise RuntimeError(f"project {project_id!r}: a domain must be a mapping")
        domain_id = _text(entry.get("id"))
        if not domain_id or not DOMAIN_ID_RE.match(domain_id):
            raise RuntimeError(f"project {project_id!r}: invalid domain id {domain_id!r}")
        if domain_id in seen:
            raise RuntimeError(f"project {project_id!r}: duplicate domain id {domain_id!r}")
        seen.add(domain_id)
        for field in ("paths", "labels"):
            raw = entry.get(field)
            if raw is not None and not isinstance(raw, list):
                raise RuntimeError(f"project {project_id!r}: domain {domain_id!r} {field} must be a list")
        paths, labels = [], []
        for item in entry.get("paths") or []:
            if not isinstance(item, str):
                raise RuntimeError(f"project {project_id!r}: domain {domain_id!r} paths must contain only strings")
            paths.append(_text(item))
        for item in entry.get("labels") or []:
            if not isinstance(item, str):
                raise RuntimeError(f"project {project_id!r}: domain {domain_id!r} labels must contain only strings")
            labels.append(_text(item))
        domains.append({
            "id": domain_id,
            "name": _text(entry.get("name")) or domain_id,
            "summary": _text(entry.get("summary")) or None,
            "paths": paths,
            "labels": labels,
            "links": _registry_links(entry.get("links")),
        })
    return domains


# ----------------------------------------------------------- domain attribution

def _normalize_path(path: str) -> str:
    """Normalise a repo-relative path: strip a leading ``./`` and any leading ``/``."""
    text = path.strip()
    while text.startswith("./"):
        text = text[2:]
    return text.lstrip("/")


def _path_matches(file_path: str, prefix: str) -> bool:
    """True when ``prefix`` is a segment-boundary prefix of ``file_path``.

    ``src/app/ontology`` matches ``src/app/ontology/entity.ts`` and does not match
    ``src/app/ontology-legacy/x.ts``. Matching is case-sensitive and a trailing slash
    on the prefix behaves identically to none.
    """
    target = _normalize_path(file_path)
    prefix = _normalize_path(prefix).rstrip("/")
    if not prefix:
        return False
    return target == prefix or target.startswith(prefix + "/")


def attribute_by_paths(files_changed: Optional[list], domains: list) -> Optional[dict]:
    """Path-derived attribution: a strict majority of files under one domain's paths.

    A file is counted for the domain whose prefix is longest; equal-length competing
    prefixes leave the file uncounted (ambiguous). Fires only when one domain holds
    more than half of ``files_changed``.
    """
    if not isinstance(files_changed, list) or not files_changed:
        return None
    total = len(files_changed)
    counts: dict = {}
    prefix_counts: dict = {}
    ambiguous = 0
    for path in files_changed:
        if not isinstance(path, str):
            continue
        matches: list = []
        for domain in domains:
            for prefix in (domain.get("paths") or []):
                if not isinstance(prefix, str) or not _path_matches(path, prefix):
                    continue
                matches.append((len(_normalize_path(prefix).rstrip("/")), domain["id"],
                                _normalize_path(prefix).rstrip("/")))
        if not matches:
            continue
        longest = max(match[0] for match in matches)
        winners = {(match[1], match[2]) for match in matches if match[0] == longest}
        if len(winners) > 1:
            ambiguous += 1
            continue
        domain_id, prefix = winners.pop()
        counts[domain_id] = counts.get(domain_id, 0) + 1
        prefix_counts[(domain_id, prefix)] = prefix_counts.get((domain_id, prefix), 0) + 1
    if not counts:
        return None
    top_id, top_count = max(counts.items(), key=lambda item: item[1])
    if top_count <= total / 2:
        return None
    top_prefix = max(
        (prefix for (domain_id, prefix) in prefix_counts if domain_id == top_id),
        key=lambda prefix: prefix_counts[(top_id, prefix)],
    )
    evidence = f"{top_count} of {total} files under {top_prefix}"
    if ambiguous:
        evidence += f" ({ambiguous} ambiguous)"
    return {"id": top_id, "source": "paths", "evidence": evidence}


def attribute_by_labels(text: Optional[str], domains: list) -> Optional[dict]:
    """Label-derived attribution: a whole-word, case-insensitive label match.

    Labels are regex-escaped and matched against word boundaries (``[A-Za-z0-9_]``
    lookarounds, which is ``\\b``-equivalent for normal labels but also handles labels
    that start or end in non-word characters such as ``c++`` or ``.net``).
    """
    if not text or not domains:
        return None
    haystack = str(text)
    for domain in domains:
        for label in (domain.get("labels") or []):
            if not isinstance(label, str) or not label:
                continue
            pattern = r"(?<![A-Za-z0-9_])" + re.escape(label) + r"(?![A-Za-z0-9_])"
            try:
                if re.search(pattern, haystack, re.IGNORECASE):
                    return {"id": domain["id"], "source": "labels",
                            "evidence": f"label '{label}' matched domain '{domain['id']}'"}
            except re.error:
                continue
    return None


def attribute(item: dict, domains: list) -> Optional[dict]:
    """Attribute one work item to at most one domain (declared → paths → labels).

    A declared ``domain`` that names an unknown id is authoritative but unassignable:
    it returns None rather than falling through to path/label inference or inventing a
    domain. Attribution is computed on read and never mutates ``item``.
    """
    if not domains:
        return None
    declared = _text(item.get("domain"))
    if declared:
        if any(domain.get("id") == declared for domain in domains):
            return {"id": declared, "source": "declared", "evidence": f"declared domain '{declared}'"}
        return None
    paths = attribute_by_paths(item.get("files_changed_list"), domains)
    if paths:
        return paths
    text = " ".join(_text(value) for value in (item.get("title"), item.get("body")) if _text(value))
    return attribute_by_labels(text, domains)


# ------------------------------------------------------------------ registry schema

def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "unknown"


def _resolve_ref(ref: str, root: dict) -> Any:
    if ref == "#":
        return root
    if not ref.startswith("#/"):
        raise ValueError(f"unsupported $ref: {ref!r}")
    node = root
    for part in ref[2:].split("/"):
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node


def validate_registry_document(document: Any, schema: dict) -> list:
    """Validate a parsed registry against a small JSON Schema 2020-12 subset (stdlib only).

    Supports the keywords ``schemas/registry.schema.json`` uses: ``$ref``, ``type``
    (single or list), ``const``, ``enum``, ``pattern``, ``properties``,
    ``additionalProperties``, ``required``, ``items``, ``minItems`` and ``maxItems``.
    Returns a list of human-readable violation strings (empty = valid).
    """
    errors: list = []

    def fail(path: str, message: str) -> None:
        where = path or "$"
        errors.append(f"{where}: {message}")

    def check(instance: Any, sch: Any, path: str) -> None:
        if not isinstance(sch, dict):
            return
        if "$ref" in sch:
            check(instance, _resolve_ref(sch["$ref"], schema), path)
            return
        if "const" in sch:
            if instance != sch["const"]:
                fail(path, f"expected const {sch['const']!r}, got {instance!r}")
                return
        if "enum" in sch:
            if instance not in sch["enum"]:
                fail(path, f"value {instance!r} not in enum {sch['enum']!r}")
                return
        if "type" in sch:
            wanted = sch["type"] if isinstance(sch["type"], list) else [sch["type"]]
            if _json_type(instance) not in wanted:
                fail(path, f"expected type {wanted}, got {_json_type(instance)!r}")
                return
        if isinstance(instance, str) and "pattern" in sch:
            try:
                matched = re.search(sch["pattern"], instance)
            except re.error:
                matched = True  # a broken schema is not the registry's fault
            if not matched:
                fail(path, f"value {instance!r} does not match pattern {sch['pattern']!r}")
        if isinstance(instance, dict):
            if "properties" in sch:
                for key, sub in sch["properties"].items():
                    if key in instance:
                        child = f"{path}.{key}" if path else key
                        check(instance[key], sub, child)
                if sch.get("additionalProperties") is False:
                    for key in instance:
                        if key not in sch["properties"]:
                            child = f"{path}.{key}" if path else key
                            fail(child, "additional property not allowed")
            if "required" in sch:
                for key in sch["required"]:
                    if key not in instance:
                        fail(path, f"missing required property {key!r}")
        if isinstance(instance, list):
            if "items" in sch:
                for index, item in enumerate(instance):
                    child = f"{path}[{index}]" if path else f"[{index}]"
                    check(item, sch["items"], child)
            if "minItems" in sch and len(instance) < sch["minItems"]:
                fail(path, f"expected at least {sch['minItems']} items, got {len(instance)}")
            if "maxItems" in sch and len(instance) > sch["maxItems"]:
                fail(path, f"expected at most {sch['maxItems']} items, got {len(instance)}")

    check(document, schema, "")
    return errors


def _registry_schema_path() -> str:
    return str(SOURCE_ROOT / "schemas" / "registry.schema.json")


def _validate_registry(path: str) -> int:
    schema = read_json(_registry_schema_path())
    if not isinstance(schema, dict):
        print("FATAL: registry schema is empty or unreadable", file=sys.stderr)
        return 2
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"FATAL: cannot read {path}: {exc}", file=sys.stderr)
        return 2
    try:
        document = parse_registry_yaml(text)
    except ValueError as exc:
        print(f"FATAL: {path} is not parseable: {exc}", file=sys.stderr)
        return 1
    errors = validate_registry_document(document, schema)
    entries = document.get("projects") if isinstance(document, dict) else None
    if not isinstance(entries, list) or not entries:
        print("FATAL: registry has no projects list", file=sys.stderr)
        return 1
    for entry in entries:
        project_id = _text(entry.get("id")) if isinstance(entry, dict) else ""
        kind = _text(entry.get("kind")) if isinstance(entry, dict) else ""
        status = _text(entry.get("status")) if isinstance(entry, dict) else ""
        raw_domains = entry.get("domains") if isinstance(entry, dict) else None
        try:
            domains = _registry_domains(raw_domains, project_id)
        except RuntimeError as exc:
            errors.append(str(exc))
            domains = []
        count = len(domains) if isinstance(domains, list) else 0
        print(f"{project_id}  {kind}  {status}  {count} domains")
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print("registry OK")
    return 0


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="the-team registry tooling")
    parser.add_argument("--validate-registry", metavar="PATH",
                        help="parse a projects.yaml and validate it against schemas/registry.schema.json")
    args = parser.parse_args(argv)
    if args.validate_registry:
        return _validate_registry(args.validate_registry)
    parser.error("give --validate-registry PATH")
    return 2


def _bank_from_soul(text: str) -> Optional[str]:
    """SOUL.md states the mapping verbatim: 'Hindsight bank: `x`' or the recall-only form."""
    match = re.search(r"Hindsight bank:?\**\s*`?([A-Za-z0-9._-]+)`?", text)
    if match:
        return match.group(1)
    match = re.search(
        r"Hindsight recall-only across\s*`?([A-Za-z0-9._-]+)`?(?:\s*and\s*`?([A-Za-z0-9._-]+)`?)?",
        text,
    )
    return "+".join(part for part in match.groups() if part) if match else None


def _truthy_state(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    return str(value).strip().lower() in {"running", "active", "up", "true", "healthy", "started", "1"}


def _parse_gateways(stdout: str) -> dict:
    """Tolerate whatever `hermes gateway list --json` returns: list, dict or plain text."""
    text = (stdout or "").strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = None
    rows: list = []
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        rows = next((data[key] for key in ("gateways", "items", "agents", "profiles", "data", "result")
                     if isinstance(data.get(key), list)), [])
        if not rows:
            rows = [{"name": key, **(value if isinstance(value, dict) else {"status": value})}
                    for key, value in data.items()]
    out = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = row.get("name") or row.get("profile") or row.get("agent") or row.get("id")
        if name:
            out[str(name)] = _truthy_state(row.get("status", row.get("state", row.get("running"))))
    if not out:
        # `hermes gateway list` table form:
        #   ✓ default (current)        — PID 149
        #   ✗ chief                    — not running
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped[0] not in "✓✗✔✘xX*":
                continue
            body = stripped[1:].strip()
            name = body.split()[0] if body.split() else ""
            if not name or name == "default":
                name = name or ""
            state_text = body.split("—")[-1].strip().lower() if "—" in body else body.lower()
            running = not any(word in state_text for word in ("not running", "stopped", "down", "✗", "inactive"))
            if name:
                out[name] = bool(running)
    if not out:
        for line in text.splitlines():
            parts = line.replace("*", " ").replace("|", " ").split()
            if len(parts) >= 2 and _truthy_state(parts[-1]) is not None:
                out[parts[0].strip(":")] = _truthy_state(parts[-1])
    return out


def team(cfg: Config, env: Env) -> dict:
    profiles = _profile_rows(cfg)
    gateways: dict = {}
    gateway_error = None
    try:
        rc, out, err = env.run_cmd(
            # NOTE: `hermes gateway list` has no --json flag; the table output is parsed.
            ["docker", "exec", cfg.hermes_container, "hermes", "gateway", "list"],
            timeout=DOCKER_TIMEOUT,
        )
        if rc != 0:
            raise RuntimeError(f"gateway list failed (rc={rc}): {redact(err.strip()[:200])}")
        gateways = _parse_gateways(out)
    except Exception as exc:  # noqa: BLE001 - the roster still renders without gateway state
        gateway_error = redact(exc)
    for profile in profiles:
        running = gateways.get(profile["name"])
        if running is None:
            running = next((value for key, value in gateways.items()
                            if key.endswith(f"-{profile['name']}")), None)
        # Unknown (no gateway list) stays null: "configured" is not "running".
        profile["gateway_running"] = running
    return {"profiles": profiles, "gateways": gateways, "gateway_error": gateway_error}


def capabilities(cfg: Config, env: Env, profile: str) -> dict:
    """Read the selected profile's CLI tool configuration without invoking a model."""
    if profile not in {row["name"] for row in _profile_rows(cfg)}:
        raise FileNotFoundError("unknown profile")
    rc, out, err = env.run_cmd(
        ["docker", "exec", cfg.hermes_container, "hermes", "-p", profile, "tools", "list"],
        timeout=DOCKER_TIMEOUT,
    )
    if rc != 0:
        raise RuntimeError(f"tool inventory failed (rc={rc}): {redact(err.strip()[:300])}")
    tools, group = [], "builtin"
    for line in out.splitlines():
        if "Plugin toolsets" in line:
            group = "plugin"
        elif "MCP" in line and not line.lstrip().startswith(("✓", "✗")):
            group = "mcp"
        match = re.match(r"\s*[✓✔✗✘]\s+(enabled|disabled)\s+([A-Za-z0-9_.:/-]+)\s*(.*)", line)
        if match:
            label = re.search(r"[A-Za-z].*", match[3])
            tools.append({"id": match[2], "enabled": match[1] == "enabled", "group": group,
                          "label": redact(label[0] if label else match[2])[:160]})
    if not tools:
        raise RuntimeError("tool inventory returned no recognised tool rows")
    return {"profile": profile, "platform": "cli", "tools": tools,
            "source": f"hermes -p {profile} tools list", "checked_at": now_iso(),
            "runtime_verified": False}


# ------------------------------------------------------------- queue visibility

def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _queue_task_id(name: str) -> Optional[str]:
    """The task id for a queue filename; None when the name is not a clean ``*.json``."""
    if not QUEUE_FILE_RE.match(name or ""):
        return None
    return name[:-5]  # strip ".json"


def _queue_item(path: Path, state: str) -> dict:
    name = path.name
    task_id = _queue_task_id(name)
    mtime = _mtime(path)
    queued_at = (
        datetime.datetime.fromtimestamp(mtime, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if mtime else None
    )
    if task_id is None:
        # A hostile name (e.g. a traversal fragment) is refused before any read.
        return {"file": name, "task_id": None, "engine": None, "queued_at": queued_at,
                "state": state, "reason": "refused: unsafe filename"}
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"file": name, "task_id": None, "engine": None, "queued_at": queued_at,
                "state": state, "reason": f"unreadable: {redact(exc)}"}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {"file": name, "task_id": task_id, "engine": None, "queued_at": queued_at,
                "state": state, "reason": "not JSON"}
    if not isinstance(data, dict):
        return {"file": name, "task_id": task_id, "engine": None, "queued_at": queued_at,
                "state": state, "reason": "not a JSON object"}
    decision_path = path.parent.parent / "decisions" / name
    decision = read_json(str(decision_path)) if not decision_path.is_symlink() else {}
    if state == "blocked":
        decision = read_json(str(path.parent.parent.parent / "runs" / task_id / "budget.json"))
    if not isinstance(decision, dict):
        decision = {}
    return {"file": name, "task_id": data.get("task_id") or task_id,
            "engine": data.get("engine") or data.get("worker"),
            "queued_at": queued_at, "state": state,
            "reason": redact(decision.get("reason")) if state in ("deferred", "blocked", "failed") and decision.get("reason") else None,
            "next_eligible_at": decision.get("next_eligible_at") if state == "deferred" else None,
            "schedule": data.get("schedule")}


def _queue_snapshot(queue_dir: Path) -> dict:
    """Read-only queue picture: counts + a capped item list, newest first per state."""
    snapshot = {"pending": 0, "deferred": 0, "running": 0, "done": 0, "failed": 0, "blocked": 0,
                "oldest_pending_age_s": None, "items": []}
    if not queue_dir.is_dir():
        return snapshot
    now = time.time()
    oldest_pending = None
    for state in QUEUE_STATES:
        state_dir = queue_dir / state
        if not state_dir.is_dir():
            continue
        try:
            entries = [e for e in state_dir.iterdir() if e.is_file() and not e.is_symlink()]
        except OSError:
            continue
        snapshot[state] = len(entries)
        if not entries:
            continue
        entries.sort(key=_mtime, reverse=True)
        for entry in entries[:QUEUE_ITEMS_PER_STATE]:
            snapshot["items"].append(_queue_item(entry, state))
        if state == "pending":
            oldest_pending = min(_mtime(e) for e in entries)
    if oldest_pending is not None:
        snapshot["oldest_pending_age_s"] = max(0, int(now - oldest_pending))
    return snapshot


def _join_wrapped_flows(text: str) -> str:
    """Join inline ``[..]``/``{..}`` flows that wrap across lines (policy.yaml's ``record:``)."""
    logical: list = []
    buffer = ""
    depth = 0
    quote = ""
    for raw in text.splitlines():
        line = _strip_comment(raw).rstrip()
        buffer = line if not buffer else buffer + " " + line.strip()
        for ch in line:
            if quote:
                if ch == quote:
                    quote = ""
            elif ch in "\"'":
                quote = ch
            elif ch in "[{":
                depth += 1
            elif ch in "]}":
                depth -= 1
        if depth <= 0 and not quote:
            logical.append(buffer)
            buffer = ""
    if buffer:
        logical.append(buffer)
    return "\n".join(logical)


def _policy_document(cfg: Config) -> dict:
    path = Path(cfg.policy_path)
    if not path.is_file():
        raise RuntimeError(f"policy file not found: {cfg.policy_path}")
    try:
        text = _join_wrapped_flows(path.read_text(encoding="utf-8", errors="replace"))
        doc = parse_registry_yaml(text)
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"policy file unreadable: {redact(exc)}") from exc
    return doc if isinstance(doc, dict) else {}


def _in_flight(cfg: Config, project: str) -> int:
    """Active jobs for a project, matching policy.py's queued/running state scan."""
    runs_dir = Path(cfg.runner_root) / project / "runs"
    if not runs_dir.is_dir():
        return 0
    active = 0
    for entry in runs_dir.iterdir():
        if not entry.is_dir():
            continue
        if read_json(str(entry / "state.json")).get("state") in ("queued", "running"):
            active += 1
    return active


def _concurrency(cfg: Config, project: str) -> Optional[dict]:
    """Per-project concurrency from policy.yaml; None when the policy is unreadable."""
    try:
        doc = _policy_document(cfg)
    except Exception:  # noqa: BLE001 - unreadable policy degrades, not fatal
        return None
    risk_classes = doc.get("risk_classes")
    medium = risk_classes.get("medium") if isinstance(risk_classes, dict) else None
    limit = medium.get("concurrency_limit") if isinstance(medium, dict) else None
    if not isinstance(limit, int) or isinstance(limit, bool):
        limit = None
    return {"limit": limit, "in_flight": _in_flight(cfg, project),
            "source": f"{cfg.policy_path} risk_classes.medium"}


def _worktrees(home: Path) -> dict:
    wt_dir = home / "worktrees"
    paths: list = []
    if wt_dir.is_dir():
        try:
            paths = sorted(str(p) for p in wt_dir.iterdir() if p.is_dir() and not p.is_symlink())
        except OSError:
            paths = []
    return {"count": len(paths), "paths": paths[:QUEUE_ITEMS_PER_STATE]}


def runners(cfg: Config, env: Env) -> dict:
    base = Path(cfg.runner_root)
    rows = []
    # The registry names each project's runner account; run-<project> otherwise.
    try:
        declared = {r["id"]: r["runner"] for r in projects_registry(cfg) if r.get("runner")}
    except RuntimeError:
        declared = {}

    def runner_user_for(project):
        return declared.get(project) or f"run-{project}"

    if base.is_dir():
        for entry in sorted(base.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            project = entry.name
            user = runner_user_for(project)
            service = f"the-team-runner-{project}"
            try:
                rc, out, _ = env.run_cmd(["systemctl", "is-active", service], timeout=5)
                service_state = out.strip() or ("active" if rc == 0 else "unknown")
            except Exception:  # noqa: BLE001 - systemd may not be reachable
                service_state = "unknown"
            queue_dir = entry / "queue"
            queue = _queue_snapshot(queue_dir) if queue_dir.is_dir() else None
            pending = (queue or {}).get("pending", 0) if queue else 0
            concurrency = _concurrency(cfg, project)
            rows.append({
                "user": user,
                "project": project,
                "home": str(entry),
                "repo_present": (entry / "repo" / ".git").exists(),
                "engine_claude": (entry / "bin" / "agent-claude").exists(),
                "engine_codex": (entry / "bin" / "agent-codex").exists(),
                "runs_present": (entry / "runs").is_dir(),
                "service": service,
                "service_state": service_state,
                "queue_pending": pending,
                "queue": queue,
                "queue_alert": bool(service_state and service_state != "active" and (pending + (queue or {}).get("deferred", 0)) > 0),
                "concurrency": concurrency,
                "worktrees": _worktrees(entry),
            })
    engines = {}
    for engine in ("claude", "codex"):
        try:
            rc, out, _ = env.run_cmd([engine, "--version"], timeout=DOCKER_TIMEOUT)
            engines[f"{engine}_version"] = out.strip().splitlines()[0] if rc == 0 and out.strip() else None
        except Exception as exc:  # noqa: BLE001 - a missing engine binary is not fatal
            engines[f"{engine}_version"] = None
            engines[f"{engine}_error"] = redact(exc)
    return {"runners": rows, "engines": engines}


# ----------------------------------------------------------------------------- tasks

_TASK_TABLES = ("tasks", "kanban_tasks", "cards")
_COLUMNS = {
    "id": ("id", "task_id", "card_id", "key"),
    "title": ("title", "name", "summary", "subject"),
    "status": ("status", "state", "column", "stage"),
    "assignee": ("assignee", "owner", "profile", "agent", "assigned_to"),
    "priority": ("priority", "prio", "severity"),
    "branch": ("branch", "branch_name", "git_branch"),
    "project": ("project", "project_id", "repo"),
    "domain": ("domain", "domain_id", "area"),
    "body": ("body", "description", "detail", "notes"),
    "created_at": ("created_at", "created", "created_ts"),
    "updated_at": ("updated_at", "updated", "modified_at", "ts_updated"),
    "created_by": ("created_by",),
}


def _kanban_boards(cfg: Config) -> list:
    base = Path(cfg.kanban_dir)
    found = []
    if base.is_dir():
        found = [p.stem for p in base.glob("*.db")] + [p.stem for p in base.glob("*.sqlite")]
        found += [p.parent.name for p in base.glob("*/kanban.db")]
    return sorted({b for b in found if b and not b.startswith(".")})


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=SQLITE_TIMEOUT)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _connect_with_fallback(path: Path) -> sqlite3.Connection:
    """Read a kanban board even while Hermes holds it open in WAL mode.

    A read-only URI open fails with "unable to open database file" when the WAL
    sidecar is not readable by this process (Hermes writes as the hermes user).
    Probing with SELECT 1 ensures WAL/lock errors actually trigger the snapshot copy.
    """
    try:
        conn = _connect(path)
        try:
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            return conn
        except sqlite3.Error:
            conn.close()
            raise
    except sqlite3.Error:
        import shutil
        import tempfile
        tmp_dir = tempfile.mkdtemp(prefix="team-kanban-")
        for suffix in ("", "-wal", "-shm"):
            src = Path(str(path) + suffix)
            if src.exists():
                try:
                    shutil.copyfile(src, Path(tmp_dir) / (path.name + suffix))
                except OSError:
                    pass
        return _connect(Path(tmp_dir) / path.name)


def _resolve_columns(available: Iterable[str]) -> dict:
    have = {name.lower(): name for name in available}
    return {field: next(have[c] for c in candidates if c in have)
            for field, candidates in _COLUMNS.items() if any(c in have for c in candidates)}


def _kanban_time(value: Any) -> Optional[str]:
    """Native Hermes timestamps are Unix seconds; the API's date contract is ISO text."""
    if value is None or isinstance(value, bool) or value == "":
        return None
    if isinstance(value, (int, float)) or re.fullmatch(r"\d+(?:\.\d+)?", str(value)):
        try:
            return datetime.datetime.fromtimestamp(float(value), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (ValueError, OverflowError, OSError):
            return None
    return str(value)


def _kanban_path(cfg: Config, board: str) -> Path:
    if not re.match(r"^[A-Za-z0-9._-]{1,64}$", board or ""):
        raise RuntimeError(f"invalid board name: {board!r}")
    candidates = [Path(cfg.kanban_dir) / f"{board}.db", Path(cfg.kanban_dir) / board / "kanban.db"]
    db = next((path for path in candidates if path.is_file()), None)
    if db is None:
        raise FileNotFoundError(f"no kanban database for board '{board}' in {cfg.kanban_dir}")
    return db


def kanban_tasks(cfg: Config, board: str) -> dict:
    db = _kanban_path(cfg, board)
    try:
        conn = _connect_with_fallback(db)
    except sqlite3.Error as exc:
        raise RuntimeError(f"cannot read {db}: {exc}") from exc
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        table = next((name for name in _TASK_TABLES if name in tables), None)
        if table is None:
            raise RuntimeError(f"no tasks table in {db}")
        mapping = _resolve_columns(row[1] for row in conn.execute(f"PRAGMA table_info({table})"))
        rows = conn.execute(f"SELECT * FROM {table}").fetchall()
        last_events = _last_events(conn, tables)
        activity, attempts, blocked = _native_task_progress(conn, tables)
        native_fields = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        controls_supported = table == "tasks" and {"claim_lock", "max_runtime_seconds", "max_retries", "created_by"} <= native_fields and bool(activity or not rows)
    finally:
        conn.close()
    tasks = []
    for row in rows:
        def value(field, default=None):
            column = mapping.get(field)
            return row[column] if column and row[column] is not None else default

        task_id = value("id")
        body_raw = value("body")
        task = {
            "board": board,
            "id": None if task_id is None else str(task_id),
            "title": redact(value("title", "")),
            "status": value("status", "unknown"),
            "assignee": value("assignee"),
            "priority": {"0": "low", "1": "medium", "2": "high"}.get(str(value("priority")), value("priority")),
            "branch": value("branch"),
            "project": value("project"),
            "body": redact(body_raw) if body_raw is not None else None,
            "created_at": _kanban_time(value("created_at")),
            "updated_at": _kanban_time(value("updated_at") or last_events.get(str(task_id))),
            "last_event": _kanban_time(last_events.get(str(task_id))) if task_id is not None else None,
            "activity": activity.get(str(task_id)),
            "latest_run": attempts.get(str(task_id)),
            "blocked_reason": blocked.get(str(task_id)) if value("status") == "blocked" else None,
            "is_draft": value("created_by") == "team-surface" and value("status") == "blocked" and not attempts.get(str(task_id)) and blocked.get(str(task_id)) == "initial_status",
            "revision": (activity.get(str(task_id)) or {}).get("id"),
            "controls_supported": controls_supported,
        }
        if "domain" in mapping:
            task["domain"] = value("domain")
        tasks.append(task)
    tasks.sort(key=lambda row: (str(row.get("created_at") or ""), str(row.get("id") or "")))
    return {"board": board, "tasks": tasks}


def _native_event(row) -> dict:
    try:
        payload = json.loads(row["payload"] or "{}")
    except (ValueError, TypeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    text = next((payload[key] for key in ("reason", "summary", "message", "error") if isinstance(payload.get(key), str)), None)
    return {"id": row["id"], "kind": row["kind"], "text": redact(text)[:800] if text else None,
            "actor": redact(payload.get("actor")), "created_at": _kanban_time(row["created_at"])}


def _native_run(row) -> dict:
    return {"id": row["id"], "profile": row["profile"], "status": row["status"],
            "outcome": row["outcome"], "summary": redact(row["summary"])[:800],
            "error": redact(row["error"])[:800], "started_at": _kanban_time(row["started_at"]),
            "ended_at": _kanban_time(row["ended_at"]), "last_heartbeat_at": _kanban_time(row["last_heartbeat_at"])}


def _native_task_progress(conn, tables) -> tuple:
    activity, attempts, blocked = {}, {}, {}
    event_fields = {r[1] for r in conn.execute("PRAGMA table_info(task_events)")} if "task_events" in tables else set()
    if {"id", "kind", "payload", "task_id", "created_at"} <= event_fields:
        for row in conn.execute("SELECT e.* FROM task_events e JOIN (SELECT task_id, MAX(id) AS id FROM task_events GROUP BY task_id) latest ON e.id=latest.id"):
            activity[str(row["task_id"])] = _native_event(row)
        for row in conn.execute("SELECT e.* FROM task_events e JOIN (SELECT task_id, MAX(id) AS id FROM task_events WHERE kind='blocked' GROUP BY task_id) latest ON e.id=latest.id"):
            blocked[str(row["task_id"])] = _native_event(row)["text"]
    run_fields = {r[1] for r in conn.execute("PRAGMA table_info(task_runs)")} if "task_runs" in tables else set()
    if {"id", "task_id", "profile", "status", "outcome", "summary", "error", "started_at", "ended_at", "last_heartbeat_at"} <= run_fields:
        for row in conn.execute("SELECT r.*, latest.attempt_count FROM task_runs r JOIN (SELECT task_id, MAX(id) AS id, COUNT(*) AS attempt_count FROM task_runs GROUP BY task_id) latest ON r.id=latest.id"):
            attempts[str(row["task_id"])] = {**_native_run(row), "attempt_count": row["attempt_count"]}
    return activity, attempts, blocked


def _last_events(conn: sqlite3.Connection, tables: set) -> dict:
    """MAX(timestamp) per task from an events table, when the board has one."""
    table = next((name for name in ("task_events", "events") if name in tables), None)
    if table is None:
        return {}
    fields = {row[1].lower(): row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    task_col = next((fields[n] for n in ("task_id", "card_id", "task") if n in fields), None)
    time_col = next((fields[n] for n in ("created_at", "occurred_at", "ts", "at", "timestamp")
                     if n in fields), None)
    if not (task_col and time_col):
        return {}
    try:
        query = f"SELECT {task_col} AS tid, MAX({time_col}) AS last FROM {table} GROUP BY {task_col}"
        return {str(row["tid"]): row["last"] for row in conn.execute(query)}
    except sqlite3.Error:
        return {}


def tasks(cfg: Config, board: Optional[str] = None) -> dict:
    if board:
        return kanban_tasks(cfg, board)
    boards, flat, errors = [], [], []
    for name in _kanban_boards(cfg):
        try:
            data = kanban_tasks(cfg, name)
        except Exception as exc:  # noqa: BLE001 - one broken board must not hide the others
            errors.append({"board": name, "error": redact(exc)})
            continue
        boards.append(data)
        flat.extend(data["tasks"])
    # `boards` is the list of board *names* (the UI's board selector); `tasks` is
    # every board's rows flattened, each row carrying its own "board".
    return {"boards": [d.get("board") for d in boards if d.get("board")], "tasks": flat, "board_errors": errors}


def task_detail(cfg: Config, board: str, task_id: str) -> dict:
    task = next((row for row in kanban_tasks(cfg, board)["tasks"] if row["id"] == task_id), None)
    if task is None:
        raise FileNotFoundError("task not found on this board")
    conn = _connect_with_fallback(_kanban_path(cfg, board))
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        comments = []
        if "task_comments" in tables:
            rows = conn.execute(
                "SELECT id, author, body, created_at FROM task_comments WHERE task_id = ? "
                "ORDER BY id DESC LIMIT 101", (task_id,),
            ).fetchall()
            comments = [{"id": str(row["id"]), "author": redact(row["author"]),
                         "text": redact(row["body"]), "created_at": _kanban_time(row["created_at"])}
                        for row in reversed(rows[:100])]
        else:
            rows = []
        result = None
        events, runs = [], []
        if task.get("revision") is not None:
            events = [_native_event(row) for row in reversed(conn.execute("SELECT * FROM task_events WHERE task_id=? ORDER BY id DESC LIMIT 50", (task_id,)).fetchall())]
        if task.get("latest_run"):
            runs = [_native_run(row) for row in conn.execute("SELECT * FROM task_runs WHERE task_id=? ORDER BY id DESC LIMIT 10", (task_id,))]
        fields = {row[1] for row in conn.execute("PRAGMA table_info(tasks)")}
        if "result" in fields:
            row = conn.execute("SELECT result FROM tasks WHERE id = ?", (task_id,)).fetchone()
            result = redact(row[0]) if row and row[0] else None
    finally:
        conn.close()
    return {"task": task, "comments": comments, "comments_truncated": len(rows) > 100,
            "comments_supported": "task_comments" in tables, "result": result,
            "events": events, "runs": runs, "start_enabled": cfg.task_start_enabled}


def task_action(cfg: Config, env: Env, board: str, task_id: str, body: dict, profiles: list) -> dict:
    script = Path(__file__).with_name("task_control.py").read_text(encoding="utf-8")
    request = {"board": board, "task_id": task_id, "body": body,
               "start_enabled": cfg.task_start_enabled, "profiles": profiles}
    argv = ["docker", "exec", cfg.hermes_container, "python", "-c", script, json.dumps(request)]
    rc, out, err = env.run_cmd(argv, timeout=POST_TIMEOUT)
    if rc:
        raise RuntimeError(f"task action failed (rc={rc}): {redact(err.strip()[:300])}")
    result = json.loads(out)
    if not isinstance(result, dict) or "ok" not in result:
        raise RuntimeError("task action returned an invalid receipt")
    return result


def comment_task(cfg: Config, env: Env, board: str, task_id: str, text: str) -> dict:
    """Append feedback through Hermes so its task event trail remains authoritative."""
    argv = ["docker", "exec", "-e", f"HERMES_KANBAN_BOARD={board}", cfg.hermes_container,
            "hermes", "kanban", "comment", "--author", "founder", task_id, "--", text]
    rc, out, err = env.run_cmd(argv, timeout=POST_TIMEOUT)
    if rc != 0:
        raise RuntimeError(f"task feedback failed (rc={rc}): {redact(err.strip()[:300])}")
    return {"ok": True, "board": board, "task_id": task_id}


# -------------------------------------------------------------- brief contract

BRIEF_FIELDS = ("objective", "acceptance", "test_commands", "risk", "worker",
                "reviewer", "scope", "max_runtime_minutes", "domain", "priority",
                "project", "title", "budget", "schedule", "engine")
TASK_CONTRACT_FIELDS = ("objective", "acceptance", "test_commands", "risk", "worker",
                        "reviewer", "engine", "scope", "max_runtime_minutes", "domain", "budget", "schedule")
_BRIEF_FENCE_RE = re.compile(r"```json\s*\n(.*?)\n```", re.S)


def compose_brief(body: dict) -> dict:
    """The structured brief stored on a kanban card for a contract task.

    Deliberately excludes a run-space task_id: the kanban row's own id lives in the
    disjoint t_<hex> space (docs/surface/join-key-measurement.md) and the run-space id
    is minted at dispatch, which is owner-gated (G8). The brief is the source a human
    copies into queue/pending/<task_id>.json.
    """
    brief = {}
    for key in BRIEF_FIELDS:
        if key in body and body[key] is not None:
            brief[key] = body[key]
    if "test_commands" not in brief:
        brief["test_commands"] = []
    return brief


def compose_task_contract(body: dict, task_id: str) -> dict:
    """The full schemas/task.schema.json document this brief represents once dispatched."""
    contract = {
        "task_id": task_id,
        "project": str(body.get("project") or "unassigned"),
        "title": body["title"],
        "worker": body.get("worker") or "codex",
    }
    for key in TASK_CONTRACT_FIELDS:
        if key in body and body[key] is not None:
            contract[key] = body[key]
    contract.setdefault("acceptance", [])
    contract.setdefault("test_commands", [])
    return contract


def embed_brief(prose: str, brief: dict) -> str:
    """Append a fenced JSON brief block after the prose body (storage option (a))."""
    fence = json.dumps(brief, sort_keys=True, indent=2)
    return f"{prose}\n\n```json\n{fence}\n```"


def brief_from_body(text: Optional[str]) -> tuple:
    """(prose, brief|None) — split a kanban body into prose and a fenced JSON brief."""
    if not isinstance(text, str):
        return ("", None)
    match = _BRIEF_FENCE_RE.search(text)
    if not match:
        return (text.strip(), None)
    prose = text[:match.start()].strip()
    try:
        brief = json.loads(match.group(1))
    except json.JSONDecodeError:
        return (prose, None)
    return (prose, brief if isinstance(brief, dict) else None)


def _task_schema() -> dict:
    schema = read_json(str(SOURCE_ROOT / "schemas" / "task.schema.json"))
    return schema if isinstance(schema, dict) else {}


def validate_task_contract(contract: dict) -> list:
    """Validate a full task contract against schemas/task.schema.json (stdlib subset)."""
    schema = _task_schema()
    if not schema:
        return ["schemas/task.schema.json unavailable"]
    return validate_registry_document(contract, schema)


def create_task(cfg: Config, env: Env, body: dict) -> dict:
    """POST /tasks — the only write in this service. argv array, no shell, 30 s cap."""
    # `hermes kanban create` has no --board/--title flags: the board is pinned with
    # the HERMES_KANBAN_BOARD env var and the title is the positional argument.
    priority = PRIORITY_MAP.get(str(body.get("priority") or ""), PRIORITY_DEFAULT)
    prose = body.get("body") or ""
    if body.get("contract") is True:
        brief = compose_brief(body)
        contract = compose_task_contract(body, "t_000000")
        errors = validate_task_contract(contract)
        if errors:
            raise RuntimeError("contract failed task.schema.json validation: " + errors[0])
        prose = embed_brief(prose, brief)
    argv = ["docker", "exec", "-e", f"HERMES_KANBAN_BOARD={body['board']}",
            cfg.hermes_container, "hermes", "kanban", "create", "--json",
            "--initial-status", "blocked", "--created-by", "team-surface",
            "--body", prose, "--assignee", body["assignee"],
            "--priority", priority]
    if body.get("idempotency_key"):
        argv.extend(["--idempotency-key", str(body["idempotency_key"])])
    for field in ("workspace", "branch", "project"):
        if body.get(field):
            argv.extend([f"--{field}", str(body[field])])
    argv.append(body["title"])
    rc, out, err = env.run_cmd(argv, timeout=POST_TIMEOUT)
    if rc != 0:
        raise RuntimeError(f"kanban create failed (rc={rc}): {redact(err.strip()[:300])}")
    task_id = _task_id_from_cli(out)
    if task_id is None:
        # Never report success without a task id: the caller would believe a task exists.
        raise RuntimeError(f"kanban create returned rc=0 but no task id: {redact(out.strip()[:300])}")
    return {"ok": True, "task_id": task_id, "board": body["board"], "status": "blocked", "is_draft": True,
            "schedule": body.get("schedule"),
            "acknowledgement": f"Saved draft {task_id}. " + (
                "After approval and runner dispatch, Python will wait for an eligible Flash off-peak window."
                if (body.get("schedule") or {}).get("mode") == "off_peak" else "Ready for review before execution.")}


def _task_id_from_cli(stdout: str) -> Optional[str]:
    text = (stdout or "").strip()
    # `hermes kanban create --json` pretty-prints a single object across many lines.
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, dict):
        for key in ("id", "task_id", "key"):
            if payload.get(key):
                return str(payload[key])
        if isinstance(payload.get("task"), dict):
            return str(payload["task"].get("id") or payload["task"].get("task_id") or "") or None
    # Fall back to the last JSON line, then to a regex over the raw text.
    for line in reversed((stdout or "").splitlines()):
        if not line.strip().startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            break
        for key in ("task_id", "id", "key"):
            if payload.get(key):
                return str(payload[key])
        if isinstance(payload.get("task"), dict):
            return str(payload["task"].get("id") or payload["task"].get("task_id") or "") or None
        break
    match = re.search(r'"(?:id|task_id|key)"\s*:\s*"([A-Za-z0-9][A-Za-z0-9_-]{1,63})"', text)
    if match:
        return match.group(1)
    return None


# ------------------------------------------------------------------------------ runs


def _run_rows_for_project(project: str, root: Path, artefact_byte_cap: int = 256 * 1024) -> list:
    runs_dir = root / project / "runs"
    rows = []
    if not runs_dir.is_dir():
        return rows
    for entry in sorted(runs_dir.iterdir()):
        if not entry.is_dir():
            continue
        state = read_json(str(entry / "state.json"))
        result = read_json(str(entry / "result.json"))
        review = read_json(str(entry / "review.json"))
        brief_slot = _read_artefact_json(entry / "task.json", artefact_byte_cap)
        brief = brief_slot.get("data") if isinstance(brief_slot.get("data"), dict) else {}
        if not state and not result:
            continue
        files = result.get("files_changed") or []
        tests = result.get("tests") or []
        warnings = result.get("warnings") or []
        blocking = sum(1 for finding in review.get("findings") or []
                       if isinstance(finding, dict) and finding.get("severity") == "blocking")
        rows.append({
            "project": state.get("project") or result.get("project") or project,
            "task_id": state.get("task_id") or result.get("task_id") or entry.name,
            "title": redact(brief.get("title"))[:200] if isinstance(brief.get("title"), str) else None,
            "risk": brief.get("risk") if brief.get("risk") in ("low", "medium", "high") else None,
            "state": state.get("state") or result.get("status"),
            "status": result.get("status") or state.get("state"),
            "engine": result.get("engine") or state.get("engine"),
            "started_at": result.get("started_at") or state.get("started_at"),
            "finished_at": result.get("finished_at") or state.get("finished_at"),
            "updated_at": state.get("updated_at"),
            "duration_s": result.get("duration_s"),
            "usage": safe_meter(result.get("usage"), runner_usage.USAGE_SCHEMA),
            "cost": safe_meter(result.get("cost"), runner_usage.COST_SCHEMA),
            "budget": safe_meter(result.get("budget") or read_json(str(entry / "budget.json")), runner_usage.BUDGET_SCHEMA),
            "exit_code": state.get("exit_code"),
            "branch": result.get("branch") or state.get("branch"),
            "commit": result.get("commit"),
            "files_changed": len(files),
            "files_changed_list": files,
            "files_changed_paths": files[:LIST_FILES_PATHS_CAP],
            "tests_total": len(tests),
            "tests_failed": sum(1 for test in tests
                                if isinstance(test, dict) and test.get("exit_code") not in (0, "0")),
            "warnings_count": len(warnings),
            "pr_url": result.get("pr_url"),
            "has_review": bool(review),
            "review_verdict": review.get("verdict") if review else None,
            "review_blocking_count": blocking,
            "review_stale": bool(review.get("reviewed_commit") and result.get("commit")
                                 and review["reviewed_commit"] != result["commit"]),
            "memory_retained": result.get("memory_retained"),
            "needs_human": result.get("needs_human"),
            "summary": redact(result.get("summary"))[:LIST_SUMMARY_CAP] if result.get("summary") else None,
            "log_path": result.get("log_path") or str(entry / "stdout.log"),
            "run_dir": str(entry),
        })
    return rows


def runs(cfg: Config, project: Optional[str] = None) -> dict:
    base = Path(cfg.runner_root)
    if project and not PROJECT_RE.match(project):
        raise RuntimeError(f"invalid project id: {project!r}")
    if project:
        projects = [project]
    elif base.is_dir():
        projects = sorted(p.name for p in base.iterdir() if p.is_dir() and not p.name.startswith("."))
    else:
        projects = []
    rows = [row for name in projects for row in _run_rows_for_project(name, base, cfg.artefact_byte_cap)]
    rows.sort(key=lambda row: (str(row.get("started_at") or ""), str(row.get("task_id") or "")), reverse=True)
    return {"project": project, "runs": rows, "count": len(rows)}


def run_index(cfg: Config, project: str, limit: int = 500) -> dict:
    """The append-only runs/index.jsonl tail: cheapest run history, survives run-dir cleanup."""
    if project and not PROJECT_RE.match(project):
        raise RuntimeError(f"invalid project id: {project!r}")
    limit = max(1, min(int(limit or 500), 5000))
    path = Path(cfg.runner_root) / project / "runs" / "index.jsonl"
    if not path.is_file():
        return {"project": project, "entries": [], "count": 0, "skipped": 0,
                "path": str(path), "present": False}
    lines, truncated, size = tail_lines(str(path), limit, max_bytes=256 * 1024)
    entries, skipped = [], 0
    for line in lines:
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            skipped += 1
            continue
        if isinstance(data, dict):
            entries.append(data)
        else:
            skipped += 1
    return {"project": project, "entries": entries, "count": len(entries),
            "skipped": skipped, "path": str(path), "present": True,
            "truncated": truncated, "size_bytes": size}


# ------------------------------------------------------------------- run detail
#
# Every run-directory artefact is returned through the same four-key envelope
# (present / parsed / data / error) so a consumer has one rule to render, not five.
# `present` and `parsed` are deliberately separate: "the agent produced nothing"
# (no file) and "the agent produced something unreadable" (bad JSON) have different
# remedies and a human must be able to tell them apart.

_ARTEFACT_FILES = {
    "brief": ("task.json", "task"),
    "state": ("state.json", None),
    "postcheck": ("postcheck.json", None),
    "result": ("result.json", "result"),
    "review": ("review.json", "review"),
    "budget": ("budget.json", None),
}


def _read_artefact_json(path: Path, byte_cap: int) -> dict:
    """Read one artefact into {present, parsed, data, error, truncated, byte_cap}.

    This is the one bounded JSON reader for run artefacts. ``read_json`` cannot do
    this job: it collapses a missing file and invalid JSON to the same ``{}``, which
    is exactly the distinction loop 03 forbids swallowing. Reads at most ``byte_cap``
    bytes so a large ``result.json`` cannot pin memory.
    """
    if not path.is_file():
        return {"present": False, "parsed": False, "data": None,
                "error": f"no {path.name} in the run directory",
                "truncated": False, "byte_cap": byte_cap}
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            raw = handle.read(byte_cap)
    except OSError as exc:
        return {"present": True, "parsed": False, "data": None,
                "error": f"cannot read {path.name}: {exc}",
                "truncated": False, "byte_cap": byte_cap}
    truncated = size > byte_cap
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"present": True, "parsed": False, "data": None,
                "error": f"{path.name} is not valid JSON: {exc}",
                "truncated": truncated, "byte_cap": byte_cap}
    return {"present": True, "parsed": True, "data": data,
            "error": None, "truncated": truncated, "byte_cap": byte_cap}


def _redact_artefact(data: dict, name: str) -> dict:
    """Redact free-text fields before an artefact leaves the module (read-only)."""
    out = dict(data)
    if name == "budget":
        return safe_meter(data, runner_usage.BUDGET_SCHEMA) or {}
    if name == "brief":
        for key in ("title", "objective"):
            if out.get(key):
                out[key] = redact(out[key])
        if isinstance(out.get("acceptance"), list):
            out["acceptance"] = [redact(item) for item in out["acceptance"]]
    elif name == "result":
        for key, schema in (("usage", runner_usage.USAGE_SCHEMA), ("cost", runner_usage.COST_SCHEMA), ("budget", runner_usage.BUDGET_SCHEMA)):
            if key in out:
                out[key] = safe_meter(out[key], schema)
        if out.get("summary"):
            out["summary"] = redact(out["summary"])
        if isinstance(out.get("warnings"), list):
            out["warnings"] = [redact(item) for item in out["warnings"]]
    elif name == "review":
        if out.get("summary"):
            out["summary"] = redact(out["summary"])
        if isinstance(out.get("findings"), list):
            findings = []
            for finding in out["findings"]:
                if isinstance(finding, dict):
                    finding = dict(finding)
                    for key in ("title", "detail"):
                        if finding.get(key):
                            finding[key] = redact(finding[key])
                findings.append(finding)
            out["findings"] = findings
    return out


def _artefact_schema(name: str) -> dict:
    schema = read_json(str(SOURCE_ROOT / "schemas" / f"{name}.schema.json"))
    return schema if isinstance(schema, dict) else {}


def run_detail(cfg: Config, project: str, task_id: str) -> dict:
    """Everything about one run, uncapped within the byte limits, redacted on the way out."""
    if not PROJECT_RE.match(project or ""):
        raise RuntimeError(f"invalid project id: {project!r}")
    if not TASK_ID_RE.match(task_id or ""):
        raise RuntimeError(f"invalid task id: {task_id!r}")
    root = Path(cfg.runner_root).resolve()
    run_dir = (Path(cfg.runner_root) / project / "runs" / task_id).resolve()
    # The regexes constrain the *name*; resolution constrains what the name points at.
    if run_dir != root and root not in run_dir.parents:
        raise RuntimeError(f"run directory escapes runner_root: {run_dir}")
    slots: dict = {}
    violations: dict = {}
    for name, (filename, schema_name) in _ARTEFACT_FILES.items():
        slot = _read_artefact_json(run_dir / filename, cfg.artefact_byte_cap)
        if slot["parsed"] and isinstance(slot["data"], dict):
            slot["data"] = _redact_artefact(slot["data"], name)
        slots[name] = slot
        if schema_name and slot["parsed"] and isinstance(slot["data"], dict):
            schema = _artefact_schema(schema_name)
            if schema:
                errors = validate_registry_document(slot["data"], schema)
                if errors:
                    violations[name] = errors
    return {
        "project": project, "task_id": task_id, "run_dir": str(run_dir),
        "brief": slots["brief"], "state": slots["state"], "postcheck": slots["postcheck"],
        "result": slots["result"], "review": slots["review"],
        "budget": slots["budget"],
        "schema_violations": violations,
        "ts": now_iso(),
    }


def safe_meter(value: Any, schema: dict) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    from policy import validate
    if validate(value, schema):
        return None
    return {key: redact(item) if isinstance(item, str) else item for key, item in value.items()}


def budgets(cfg: Config, project: Optional[str] = None) -> dict:
    if project and not PROJECT_RE.fullmatch(project):
        raise ValueError("invalid budget project")
    config = runner_budget.load_config(cfg.budget_config)
    ledger = runner_budget.load_ledger(cfg.budget_ledger, required=config["enabled"])
    project_ids = sorted(set(config["projects"]) | {e["project"] for e in ledger["entries"].values()})
    if project:
        project_ids = [project]
    return {"config": config, "global": runner_budget.snapshot(config, ledger),
            "projects": [runner_budget.snapshot(config, ledger, p) for p in project_ids],
            "scope": "runner_jobs", "ts": now_iso()}


def save_budgets(cfg: Config, config: dict) -> dict:
    runner_budget.validate_config(config)
    path = Path(cfg.budget_config)
    path.parent.mkdir(parents=True, exist_ok=True)
    # The config is owner/API writable, runner readable. Ledger writers cannot
    # change policy even though they share the separate usage directory.
    with runner_budget.locked(path):
        previous = runner_budget.read(path) if path.exists() else None
        with (path.parent / "changes.jsonl").open("a") as handle:
            handle.write(json.dumps({"ts": now_iso(), "actor": "founder", "before": previous, "after": config}) + "\n")
        runner_budget.write(path, config, 0o644)
    return {"config": config, "ts": now_iso()}


def usage_summary(cfg: Config, project: Optional[str] = None) -> dict:
    config = runner_budget.load_config(cfg.budget_config)
    day, reset = runner_budget.period(config)
    rows = runs(cfg, project)["runs"]
    today = []
    for row in rows:
        timestamp = _iso_epoch(row.get("finished_at") or row.get("started_at"))
        if timestamp is not None and runner_budget.period(config, datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc))[0] == day:
            today.append(row)
    known = [r["cost"]["amount_usd"] for r in today if r.get("cost") and r["cost"].get("status") in ("reported", "estimated") and runner_usage.number(r["cost"].get("amount_usd"))]
    return {"project": project, "day": day, "resets_at": reset, "runs": len(today),
            "known_cost_usd": float(sum(runner_budget.money(v) for v in known)),
            "unpriced_runs": len(today) - len(known), "legacy_runs": sum(r.get("usage") is None for r in rows),
            "input_tokens": sum((r.get("usage") or {}).get("input_tokens") or 0 for r in today),
            "output_tokens": sum((r.get("usage") or {}).get("output_tokens") or 0 for r in today),
            "cached_input_tokens": sum((r.get("usage") or {}).get("cached_input_tokens") or 0 for r in today),
            "scope": "runner_jobs", "ts": now_iso()}


def run_log(cfg: Config, project: str, task_id: str, stream: str = "stdout", tail: int = 200) -> dict:
    if not PROJECT_RE.match(project or ""):
        raise RuntimeError(f"invalid project id: {project!r}")
    if not TASK_ID_RE.match(task_id or ""):
        raise RuntimeError(f"invalid task id: {task_id!r}")
    if stream not in ("stdout", "stderr"):
        raise RuntimeError("stream must be stdout or stderr")
    tail = max(1, min(int(tail or 200), 5000))
    path = Path(cfg.runner_root) / project / "runs" / task_id / f"{stream}.log"
    lines, truncated, size = tail_lines(str(path), tail)
    # Defence in depth: a run log can contain anything the engine printed, so the
    # API redacts on the way out even if the runner-side scrubber missed a shape.
    lines = [redact(line) for line in lines]
    return {
        "project": project, "task_id": task_id, "stream": stream, "tail": tail,
        "lines_returned": len(lines), "truncated": truncated, "size_bytes": size,
        "byte_cap": LOG_BYTE_CAP, "path": str(path), "lines": lines,
    }


# ------------------------------------------------------------------ review surface

def _review_schema() -> dict:
    schema = read_json(str(SOURCE_ROOT / "schemas" / "review.schema.json"))
    return schema if isinstance(schema, dict) else {}


def _review_row(project: str, task_id: str, review: dict, result: dict) -> dict:
    """One row for a run that has a review.json; never grades or softens the verdict."""
    findings = review.get("findings") if isinstance(review.get("findings"), list) else []
    counts = {severity: 0 for severity in REVIEW_SEVERITIES}
    for finding in findings:
        if isinstance(finding, dict) and finding.get("severity") in counts:
            counts[finding["severity"]] += 1
    reviewed_commit = review.get("reviewed_commit")
    result_commit = result.get("commit")
    if result_commit is None:
        stale = None
    elif not reviewed_commit:
        stale = False
    else:
        stale = reviewed_commit != result_commit
    row = {
        "project": project, "task_id": task_id,
        "verdict": review.get("verdict"), "reviewer": review.get("reviewer"),
        "reviewed_commit": reviewed_commit, "result_commit": result_commit,
        "stale": stale,
        "blocking": counts["blocking"], "major": counts["major"],
        "minor": counts["minor"], "nit": counts["nit"],
        "summary": redact(review.get("summary")) if review.get("summary") else None,
        "created_at": review.get("created_at"),
        "href": f"/projects/{project}/work/{task_id}",
    }
    schema = _review_schema()
    if schema:
        violations = validate_registry_document(review, schema)
        if violations:
            row["schema_violations"] = violations
    return row


def reviews(cfg: Config, project: Optional[str] = None, verdict: Optional[str] = None,
            severity: Optional[str] = None, limit: int = 50) -> dict:
    """Verdict rows plus a measured coverage number over real run directories."""
    limit = max(1, min(int(limit or 50), 200))
    base = Path(cfg.runner_root)
    if project:
        if not PROJECT_RE.match(project):
            raise RuntimeError(f"invalid project id: {project!r}")
        projects = [project]
    elif base.is_dir():
        projects = sorted(p.name for p in base.iterdir() if p.is_dir() and not p.name.startswith("."))
    else:
        projects = []
    cutoff = time.time() - REVIEW_WINDOW_DAYS * 24 * 3600
    rows: list = []
    coverage = {"window_days": REVIEW_WINDOW_DAYS, "runs_total": 0,
                "runs_requiring_review": 0, "runs_with_review": 0,
                "runs_missing_review": 0, "risk_unknown": 0, "ratio": None, "note": ""}
    for name in projects:
        runs_dir = base / name / "runs"
        if not runs_dir.is_dir():
            continue
        for entry in sorted(runs_dir.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            state = read_json(str(entry / "state.json"))
            result = read_json(str(entry / "result.json"))
            task_json = read_json(str(entry / "task.json"))
            review = read_json(str(entry / "review.json"))
            if not state and not result:
                continue
            started = result.get("started_at") or state.get("started_at")
            epoch = _iso_epoch(started)
            if epoch is not None and epoch < cutoff:
                continue
            coverage["runs_total"] += 1
            risk = task_json.get("risk") if isinstance(task_json, dict) else None
            if risk in ("medium", "high"):
                coverage["runs_requiring_review"] += 1
                if review:
                    coverage["runs_with_review"] += 1
            elif risk == "low":
                pass
            else:
                coverage["risk_unknown"] += 1
            if review:
                rows.append(_review_row(name, entry.name, review, result))
    if verdict:
        rows = [row for row in rows if row.get("verdict") == verdict]
    if severity in REVIEW_SEVERITIES:
        rows = [row for row in rows if (row.get(severity) or 0) > 0]
    rows.sort(key=lambda row: (str(row.get("created_at") or ""), str(row.get("task_id") or "")),
              reverse=True)
    coverage["runs_missing_review"] = coverage["runs_requiring_review"] - coverage["runs_with_review"]
    coverage["ratio"] = (coverage["runs_with_review"] / coverage["runs_requiring_review"]
                         if coverage["runs_requiring_review"] else None)
    coverage["note"] = (
        "risk class read from task.json; "
        f"{coverage['risk_unknown']} runs have no readable risk so their requirement is "
        "unknown and they are excluded from both numerators and denominators"
    )
    return {"project": project, "verdict": verdict, "severity": severity,
            "items": rows[:limit], "total": len(rows), "limit": limit, "cap": 200,
            "coverage": coverage}


# ---------------------------------------------------------------------- gates/events

_GATE_FIELDS = {
    "id": ("#", "id", "no", "gate id", "gate_id"),
    "gate": ("gate", "what", "title", "name"),
    "why": ("why it is human", "why", "why human", "rationale", "reason"),
    "clear_with": ("clear it with", "clear with", "how", "clear_it_with"),
    "status": ("status", "state"),
}


def _table_cells(line: str) -> list:
    text = line.strip().replace("\\|", "\x00").strip("|")
    return [cell.strip().replace("\x00", "|") for cell in text.split("|")]


def gates(cfg: Config) -> dict:
    """Parse the first markdown table in GATES.md: #, Gate, Why, Clear with, Status."""
    path = Path(cfg.gates_path)
    if not path.is_file():
        raise RuntimeError(f"GATES.md not found at {cfg.gates_path}")
    rows, header = [], None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip().startswith("|"):
            if rows:
                break
            header = None
            continue
        cells = _table_cells(line)
        if header is None:
            header = [cell.lower() for cell in cells]
            continue
        if cells and all(re.fullmatch(r":?-{2,}:?", cell or "") for cell in cells):
            continue
        row = {}
        for field, candidates in _GATE_FIELDS.items():
            index = next((header.index(name) for name in candidates if name in header), None)
            if index is not None and index < len(cells):
                row[field] = cells[index].replace("**", "").strip()
        row.setdefault("id", (cells[0].replace("**", "").strip() if cells else ""))
        if row["id"]:
            rows.append({field: row.get(field) for field in _GATE_FIELDS})
    open_states = {"open", "watch", "pending", "in progress"}
    return {"gates": rows,
            "open": sum(1 for row in rows if (row.get("status") or "").lower() in open_states)}


def events(cfg: Config, limit: int = 100) -> dict:
    limit = max(1, min(int(limit or 100), 1000))
    path = Path(cfg.events_path)
    if not path.is_file():
        return {"events": [], "count": 0, "path": str(path), "present": False}
    lines, truncated, size = tail_lines(str(path), limit, max_bytes=256 * 1024)
    parsed = []
    for line in lines:
        try:
            parsed.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return {"events": parsed, "count": len(parsed), "path": str(path), "present": True,
            "truncated": truncated, "size_bytes": size}


# ------------------------------------------------------------------------- decisions
#
# Decision register — shared contract v1 (docs handed down alongside this wave). The
# register is a static per-project snapshot shipped with the repo (like GATES.md); the
# answer log is the one piece of state this module writes, append-only, latest line per
# item wins. Answers are RECORDED ONLY: nothing here executes a flag or clears a gate.

DECISION_ITEM_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")
DECISION_KINDS = ("decision", "flag", "gate", "adr", "checklist")
DECISION_ANSWER_SHAPES = ("yes_no", "choice", "free_text")
DECISION_OPTIONS_MAX = 8
DECISION_OPTION_LEN_MAX = 120


def _decision_options(item_id: str, path: Path, value: Any, answer_shape: str) -> list:
    if value is None:
        value = []
    if not isinstance(value, list) or not all(isinstance(option, str) for option in value):
        raise RuntimeError(f"decision register at {path}: item {item_id!r} options must be a list of strings")
    if len(value) > DECISION_OPTIONS_MAX or any(len(option) > DECISION_OPTION_LEN_MAX for option in value):
        raise RuntimeError(f"decision register at {path}: item {item_id!r} options exceed the size limits")
    if answer_shape == "choice" and not value:
        raise RuntimeError(f"decision register at {path}: item {item_id!r} is answer_shape=choice with no options")
    if answer_shape != "choice" and value:
        raise RuntimeError(
            f"decision register at {path}: item {item_id!r} has options but answer_shape={answer_shape!r}"
        )
    return value


def decision_register(cfg: Config, project: str) -> dict:
    """Read and structurally validate ``<decisions_dir>/<project>.json``.

    Raises ``FileNotFoundError`` when there is no register for this project (the API
    turns that into 404 "no decision register") and ``RuntimeError`` when the document
    does not match the register shape the contract defines — a missing/duplicate item
    id, a group reference that does not exist, a bad enum, or an options list that
    breaks the choice/non-choice rule (the API turns that into a degraded 200, the same
    fail-soft treatment ``projects_registry`` gets for a broken ``projects.yaml``).
    """
    path = Path(cfg.decisions_dir) / f"{project}.json"
    if not path.is_file():
        raise FileNotFoundError(str(path))
    try:
        document = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"decision register at {path} is not valid JSON: {redact(exc)}") from exc
    if not isinstance(document, dict):
        raise RuntimeError(f"decision register at {path} must be a JSON object")
    if _text(document.get("project")) != project:
        raise RuntimeError(f"decision register at {path}: 'project' does not match {project!r}")
    groups = document.get("groups")
    if not isinstance(groups, list) or not groups:
        raise RuntimeError(f"decision register at {path}: 'groups' must be a non-empty list")
    group_ids = set()
    for group in groups:
        if not isinstance(group, dict) or not _text(group.get("id")) or not _text(group.get("name")):
            raise RuntimeError(f"decision register at {path}: every group needs an id and a name")
        group_ids.add(_text(group["id"]))
    items = document.get("items")
    if not isinstance(items, list) or not items:
        raise RuntimeError(f"decision register at {path}: 'items' must be a non-empty list")
    seen_ids = set()
    for item in items:
        if not isinstance(item, dict):
            raise RuntimeError(f"decision register at {path}: every item must be an object")
        item_id = _text(item.get("id"))
        if not item_id or not DECISION_ITEM_ID_RE.match(item_id):
            raise RuntimeError(f"decision register at {path}: invalid item id {item_id!r}")
        if item_id in seen_ids:
            raise RuntimeError(f"decision register at {path}: duplicate item id {item_id!r}")
        seen_ids.add(item_id)
        if _text(item.get("group")) not in group_ids:
            raise RuntimeError(
                f"decision register at {path}: item {item_id!r} has unknown group {item.get('group')!r}"
            )
        if item.get("kind") not in DECISION_KINDS:
            raise RuntimeError(f"decision register at {path}: item {item_id!r} has invalid kind {item.get('kind')!r}")
        answer_shape = item.get("answer_shape")
        if answer_shape not in DECISION_ANSWER_SHAPES:
            raise RuntimeError(
                f"decision register at {path}: item {item_id!r} has invalid answer_shape {answer_shape!r}"
            )
        if item.get("blocking") not in (True, False, None):
            raise RuntimeError(f"decision register at {path}: item {item_id!r} blocking must be true, false or null")
        for key in ("title", "question"):
            if not _text(item.get(key)):
                raise RuntimeError(f"decision register at {path}: item {item_id!r} is missing {key!r}")
        item["options"] = _decision_options(item_id, path, item.get("options"), answer_shape)
    return document


def decision_answers(cfg: Config, project: str) -> dict:
    """Latest answer per item from ``<decisions_state_dir>/<project>.jsonl``.

    Append-only log, one JSON object per line, latest line per item wins. A corrupt
    line (bad JSON, not an object, or missing ``item_id``) is skipped and counted in
    ``skipped_lines`` rather than failing the read — this function never raises.
    """
    path = Path(cfg.decisions_state_dir) / f"{project}.jsonl"
    latest: dict = {}
    counts: dict = {}
    skipped = 0
    if not path.is_file():
        return {"path": str(path), "present": False, "latest": latest, "counts": counts, "skipped_lines": 0}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"path": str(path), "present": False, "latest": latest, "counts": counts, "skipped_lines": 0}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            skipped += 1
            continue
        if not isinstance(record, dict) or not _text(record.get("item_id")):
            skipped += 1
            continue
        item_id = _text(record["item_id"])
        latest[item_id] = record  # later lines overwrite earlier ones: latest wins
        counts[item_id] = counts.get(item_id, 0) + 1
    return {"path": str(path), "present": True, "latest": latest, "counts": counts, "skipped_lines": skipped}


def record_decision_answer(cfg: Config, project: str, record: dict) -> dict:
    """Append one answer line, then one non-blocking audit line to ``events.jsonl``.

    The state directory is created 0750 on first write (root-owned on the VPS, the same
    convention the unix-socket directory uses). The answer write uses O_APPEND so a
    line is never torn by a concurrent writer; team_api.py additionally serialises
    writers with a lock so two answers to the same item cannot interleave. A failure
    writing the audit event must not fail the answer: it is reported back as
    ``event_error`` (never raised) so the caller — team_api.py, the only module with a
    logger — can log a warning without this module needing one of its own.
    """
    state_dir = Path(cfg.decisions_state_dir)
    if not state_dir.is_dir():
        state_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(state_dir, 0o750)
        except OSError:
            pass
    path = state_dir / f"{project}.jsonl"
    line = (json.dumps(record, sort_keys=True) + "\n").encode("utf-8")
    fd = os.open(str(path), os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o640)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)
    event_error = None
    try:
        event = {
            "ts": now_iso(), "type": "decision.answered", "project": project,
            "item_id": record.get("item_id"), "choice": record.get("choice"),
            "answer_id": record.get("answer_id"),
        }
        events_path = Path(cfg.events_path)
        events_path.parent.mkdir(parents=True, exist_ok=True)
        efd = os.open(str(events_path), os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o640)
        try:
            os.write(efd, (json.dumps(event, sort_keys=True) + "\n").encode("utf-8"))
        finally:
            os.close(efd)
    except OSError as exc:
        event_error = redact(exc)
    return {"event_error": event_error}


# ------------------------------------------------------------------ project registry
#
# `projects.yaml` at the repo root is the single source of truth for the project
# structure (the UI and scripts/setup-projects.sh read the same file). PyYAML is not
# available on the VPS and must not be added, so this is a deliberately small reader
# for exactly the subset that file uses:
#
#   version: 1                       block mapping
#   projects:                        block sequence
#     - id: beacon                   sequence item whose first key is inline
#       roots:                       nested block sequence
#         - /path/one
#       repo: {remote: null, default_branch: main}    flow mapping
#       links: [{name: Live app, url: https://x, note: beta}]   flow seq of flow maps
#       tagline: "quoted # text"     plain/quoted scalars, `#` comments, null, true/false
#
# Anything outside that subset raises ValueError, which surfaces as a failed collector
# ("registry unavailable" at the API layer) rather than a half-parsed registry.

_INT_RE = re.compile(r"^-?\d+$")
_QUOTES = "\"'"


def _strip_comment(line: str) -> str:
    """Drop a trailing `# comment` that is not inside quotes."""
    quote = ""
    for index, char in enumerate(line):
        if quote:
            if char == quote:
                quote = ""
        elif char in _QUOTES:
            quote = char
        elif char == "#" and (index == 0 or line[index - 1] in " \t"):
            return line[:index]
    return line


def _split_top(text: str, separator: str = ",") -> list:
    """Split on `separator` at bracket depth 0, ignoring separators inside quotes."""
    parts, current, quote, depth = [], [], "", 0
    for char in text:
        if quote:
            current.append(char)
            if char == quote:
                quote = ""
            continue
        if char in _QUOTES:
            quote = char
        elif char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
        elif char == separator and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(char)
    parts.append("".join(current))
    return parts


def _split_key_value(text: str) -> tuple:
    """("key", "value") for `key: value` at depth 0, else (None, None)."""
    quote, depth = "", 0
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = ""
            continue
        if char in _QUOTES:
            quote = char
        elif char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
        elif char == ":" and depth == 0:
            rest = text[index + 1:]
            if rest == "" or rest[0] in " \t":
                return text[:index].strip(), rest.strip()
    return None, None


def _unquote(raw: str) -> str:
    body = raw[1:-1]
    return body.replace('\\"', '"').replace("\\\\", "\\") if raw[0] == '"' else body


def _parse_scalar(raw: str) -> Any:
    text = raw.strip()
    if not text:
        return None
    if len(text) >= 2 and text[0] == text[-1] and text[0] in _QUOTES:
        return _unquote(text)
    if text[0] == "{":
        body = text[1:-1].strip() if text.endswith("}") else text[1:]
        out: dict = {}
        for part in _split_top(body):
            key, value = _split_key_value(part)
            if key:
                out[key] = _parse_scalar(value)
        return out
    if text[0] == "[":
        body = text[1:-1].strip() if text.endswith("]") else text[1:]
        return [] if not body else [_parse_scalar(part) for part in _split_top(body)]
    lowered = text.lower()
    if lowered in ("null", "~"):
        return None
    if lowered in ("true", "false"):
        return lowered == "true"
    if _INT_RE.match(text):
        return int(text)
    return text


def _parse_block(lines: list, pos: int, indent: int) -> tuple:
    """Parse the block (mapping or sequence) that starts at `pos`, indented >= `indent`."""
    if pos >= len(lines):
        return None, pos
    if lines[pos][1] == "-" or lines[pos][1].startswith("- "):
        return _parse_sequence(lines, pos, lines[pos][0])
    return _parse_mapping(lines, pos, lines[pos][0])


def _parse_mapping(lines: list, pos: int, indent: int) -> tuple:
    out: dict = {}
    while pos < len(lines):
        line_indent, content = lines[pos]
        if line_indent < indent or content == "-" or content.startswith("- "):
            break
        if line_indent > indent:
            raise ValueError(f"unexpected indentation before {content!r}")
        key, raw = _split_key_value(content)
        if key is None:
            raise ValueError(f"not a mapping entry: {content!r}")
        pos += 1
        if not raw and pos < len(lines) and lines[pos][0] > indent:
            out[key], pos = _parse_block(lines, pos, indent + 1)
        else:
            out[key] = _parse_scalar(raw)
    return out, pos


def _parse_sequence(lines: list, pos: int, indent: int) -> tuple:
    items: list = []
    while pos < len(lines):
        line_indent, content = lines[pos]
        if line_indent < indent or not (content == "-" or content.startswith("- ")):
            break
        if line_indent > indent:
            raise ValueError(f"unexpected indentation before {content!r}")
        body = content[2:].strip()
        item_indent = indent + 2  # the column where an inline item's keys continue
        pos += 1
        if not body:
            if pos < len(lines) and lines[pos][0] > indent:
                block, pos = _parse_block(lines, pos, indent + 1)
            else:
                block = None
            items.append(block)
            continue
        key, raw = _split_key_value(body)
        if key is None:
            items.append(_parse_scalar(body))
            continue
        item: dict = {key: None}
        if raw:
            item[key] = _parse_scalar(raw)
        elif pos < len(lines) and lines[pos][0] > indent:
            item[key], pos = _parse_block(lines, pos, item_indent)
        if pos < len(lines) and lines[pos][0] == item_indent and not lines[pos][1].startswith("- "):
            rest, pos = _parse_mapping(lines, pos, item_indent)
            item.update(rest)
        items.append(item)
    return items, pos


def parse_registry_yaml(text: str) -> dict:
    """Parse the `projects.yaml` subset into plain dicts/lists (stdlib only)."""
    lines = []
    for raw in text.splitlines():
        if raw[:1] == "\t":
            raise ValueError("tabs are not valid YAML indentation")
        body = _strip_comment(raw).rstrip()
        if body.strip():
            lines.append((len(body) - len(body.lstrip(" ")), body.strip()))
    if not lines:
        raise ValueError("empty document")
    document, pos = _parse_block(lines, 0, lines[0][0])
    if pos != len(lines):
        raise ValueError(f"unparsed content: {lines[pos][1]!r}")
    if not isinstance(document, dict):
        raise ValueError("document must be a mapping")
    return document


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _registry_repo(value: Any) -> dict:
    repo = value if isinstance(value, dict) else {}
    return {"remote": _text(repo.get("remote")) or None,
            "default_branch": _text(repo.get("default_branch")) or None}


def _registry_ids(value: Any) -> list:
    """A list of non-empty strings from a `roots:`/`subprojects:` sequence."""
    if not isinstance(value, (list, tuple)):
        return []
    return [text for item in value if (text := _text(item))]


def _registry_links(value: Any) -> list:
    rows = []
    for entry in value or []:
        if not isinstance(entry, dict) or not entry.get("name") or not entry.get("url"):
            continue
        rows.append({"name": _text(entry["name"]), "url": _text(entry["url"]),
                     "note": _text(entry.get("note")) or None})
    return rows


def projects_registry(cfg: Config) -> list:
    """Load and normalise the canonical project registry; raises on anything unusable."""
    path = Path(cfg.projects_path)
    if not path.is_file():
        raise RuntimeError(f"projects registry not found at {cfg.projects_path}")
    try:
        document = parse_registry_yaml(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"projects registry at {path} is not parseable: {redact(exc)}") from exc
    entries = document.get("projects")
    if not isinstance(entries, list) or not entries:
        raise RuntimeError(f"projects registry at {path} has no projects list")
    rows, seen = [], set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise RuntimeError(f"projects registry at {path} has a non-mapping entry")
        project_id = _text(entry.get("id"))
        if not project_id or project_id in seen:
            raise RuntimeError(f"projects registry at {path} has a missing or duplicate id")
        seen.add(project_id)
        rows.append({
            "id": project_id,
            "name": _text(entry.get("name")) or project_id,
            "tagline": _text(entry.get("tagline")),
            "status": _text(entry.get("status")) or "unknown",
            "kind": _text(entry.get("kind")) or "unknown",
            "parent": _text(entry.get("parent")) or None,
            "subprojects": _registry_ids(entry.get("subprojects")),
            "board": _text(entry.get("board")) or None,
            "bank": _text(entry.get("bank")) or None,
            "profile": _text(entry.get("profile")) or None,
            "runner": _text(entry.get("runner")) or None,
            "roots": _registry_ids(entry.get("roots")),
            "repo": _registry_repo(entry.get("repo")),
            "links": _registry_links(entry.get("links")),
            "ops_surface": bool(entry.get("ops_surface")),
            "domains": _registry_domains(entry.get("domains"), project_id),
        })
    return rows


if __name__ == "__main__":
    raise SystemExit(main())
