"""Durable SQLite state for Claude Pro office chat, peer consults, meetings, intake & proactive recommendations.

Pure Python stdlib (sqlite3 WAL + immediate transactions). Never invokes a model directly;
the dedicated low-privilege `run-office` worker claims queued turns and executes them via
the official `claude -p` CLI behind `claude_subscription.py`.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Optional, Sequence

PROFILE_RE = re.compile(r"^[a-z0-9][a-z0-9:_-]{1,48}$")
MAX_TEXT = 4000
MAX_BODY_EXCERPT = 8000
MAX_PARTICIPANTS = 4
MAX_CONSULT_DEPTH = 1
DEFAULT_DAILY_TURN_CAP = 40
STALE_RUNNING_SECONDS = 600

TURN_PRIORITIES = {
    "chat": 10,
    "task_execution": 15,
    "consult": 20,
    "meeting": 20,
    "squad": 22,
    "intake_triage": 25,
    "proactive": 40,
}

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS thread_messages (
    id TEXT PRIMARY KEY,
    profile TEXT NOT NULL,
    sender TEXT NOT NULL,
    text TEXT NOT NULL,
    reply_to TEXT,
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_thread_messages_profile ON thread_messages(profile, created_at);

CREATE TABLE IF NOT EXISTS office_turns (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    profile TEXT NOT NULL,
    ref_id TEXT NOT NULL,
    prompt_context_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 20,
    result_text TEXT NOT NULL DEFAULT '',
    result_meta_json TEXT NOT NULL DEFAULT '{}',
    error TEXT NOT NULL DEFAULT '',
    requested_by TEXT NOT NULL DEFAULT 'founder',
    depth INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_office_turns_status ON office_turns(status, priority, created_at);
CREATE INDEX IF NOT EXISTS idx_office_turns_profile ON office_turns(profile, status);

CREATE TABLE IF NOT EXISTS office_meetings (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    topic TEXT NOT NULL,
    participants_json TEXT NOT NULL,
    synthesize_by TEXT,
    status TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS office_meeting_entries (
    id TEXT PRIMARY KEY,
    meeting_id TEXT NOT NULL REFERENCES office_meetings(id) ON DELETE CASCADE,
    speaker TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    dissent INTEGER NOT NULL DEFAULT 0,
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_meeting_entries_mid ON office_meeting_entries(meeting_id, created_at);

CREATE TABLE IF NOT EXISTS office_intake (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    external_id TEXT NOT NULL UNIQUE,
    thread_id TEXT NOT NULL DEFAULT '',
    project TEXT NOT NULL,
    assigned_profile TEXT NOT NULL,
    sender TEXT NOT NULL,
    recipients TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL,
    received_at TEXT NOT NULL,
    snippet TEXT NOT NULL DEFAULT '',
    body_excerpt TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'new',
    triage_summary TEXT NOT NULL DEFAULT '',
    recommended_actions_json TEXT NOT NULL DEFAULT '[]',
    draft_reply TEXT NOT NULL DEFAULT '',
    attachments_json TEXT NOT NULL DEFAULT '[]',
    squad_meeting_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_office_intake_project ON office_intake(project, received_at DESC);

CREATE TABLE IF NOT EXISTS office_recommendations (
    id TEXT PRIMARY KEY,
    profile TEXT NOT NULL,
    project TEXT,
    category TEXT NOT NULL DEFAULT 'outreach',
    title TEXT NOT NULL,
    rationale TEXT NOT NULL,
    next_step TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    linked_task_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_office_recs_status ON office_recommendations(status, created_at DESC);
"""


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_day() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


def _clean_text(value: Any, name: str, limit: int = MAX_TEXT, required: bool = True) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise ValueError(f"{name} is required")
    if len(text) > limit:
        raise ValueError(f"{name} must be at most {limit} characters")
    return text


def _clean_profile(value: Any, valid: Optional[set[str]] = None) -> str:
    profile = str(value or "").strip().lower()
    if not PROFILE_RE.match(profile):
        raise ValueError(f"invalid profile: {profile!r}")
    if valid is not None and profile not in valid:
        raise ValueError(f"unknown profile: {profile}")
    return profile


def read_claude_guard(state_dir: str) -> dict[str, Any]:
    """Read Claude Pro shared guard state without invoking any model."""
    base = Path(state_dir)
    if not base.is_dir():
        return {"status": "unprovisioned", "state_dir": str(base)}
    hold = base / "hold.json"
    if hold.exists():
        try:
            payload = json.loads(hold.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {"reason": "unreadable hold record"}
        return {
            "status": "held",
            "reason": str(payload.get("reason") or "hold active"),
            "created_at": payload.get("created_at"),
            "action": str(payload.get("action") or "owner review required"),
        }
    return {"status": "ready"}


DEFAULT_CLAUDE_ACCOUNT = "default"


def load_claude_accounts(path: Optional[str] = None, *, default_state_dir: str = "/srv/ai-runners/shared/claude-pro") -> dict[str, Any]:
    """Which Claude sign-in each office floor works from.

    The file holds account names, floor bindings and paths. It never holds a
    credential. A floor that is not listed works from the default account.
    """
    here = Path(__file__).resolve()
    candidates = [Path(c) for c in (path, os.environ.get("TEAM_CLAUDE_ACCOUNTS_FILE")) if c]
    candidates += [here.parents[1] / "policies" / "claude-accounts.json"]
    if len(here.parents) > 2:
        candidates.append(here.parents[2] / "policies" / "claude-accounts.json")
    raw: dict[str, Any] = {}
    for cand in candidates:
        if cand.is_file():
            try:
                loaded = json.loads(cand.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(loaded, dict):
                raw = loaded
                break
    default = str(raw.get("default_account") or DEFAULT_CLAUDE_ACCOUNT)
    accounts: dict[str, dict[str, Any]] = {}
    for name, cfg in (raw.get("accounts") or {}).items():
        if not isinstance(cfg, dict) or not PROFILE_RE.match(str(name)):
            continue
        accounts[str(name)] = {
            "name": str(name),
            "label": str(cfg.get("label") or name),
            "state_dir": str(cfg.get("state_dir") or ""),
            "env_file": str(cfg.get("env_file") or ""),
            "daily_turn_cap": int(cfg.get("daily_turn_cap") or DEFAULT_DAILY_TURN_CAP),
        }
    accounts.setdefault(default, {
        "name": default, "label": "Default Claude account", "state_dir": default_state_dir,
        "env_file": "", "daily_turn_cap": DEFAULT_DAILY_TURN_CAP,
    })
    if not accounts[default]["state_dir"]:
        accounts[default]["state_dir"] = default_state_dir
    floors = {
        str(floor): str(account)
        for floor, account in (raw.get("floors") or {}).items()
        if str(account) in accounts
    }
    return {"default_account": default, "accounts": accounts, "floors": floors}


def account_for_profile(profile: str, personas: dict[str, Any], accounts: dict[str, Any]) -> str:
    floor = ((personas.get("workers") or {}).get(profile) or {}).get("floor")
    return (accounts.get("floors") or {}).get(str(floor or "")) or accounts["default_account"]


def lane_for_account(name: str, personas: dict[str, Any], accounts: dict[str, Any]) -> dict[str, Any]:
    """The turns one account's worker may take.

    A named account serves only the profiles on its floors. The default account
    serves everyone else, so no turn can run on an account it is not bound to.
    """
    if name not in accounts["accounts"]:
        raise ValueError(f"unknown Claude account: {name}")
    bound = {p: account_for_profile(p, personas, accounts) for p in (personas.get("workers") or {})}
    cfg = accounts["accounts"][name]
    lane = {"account": name, "label": cfg["label"], "state_dir": cfg["state_dir"],
            "env_file": cfg["env_file"], "daily_turn_cap": cfg["daily_turn_cap"]}
    if name == accounts["default_account"]:
        return {**lane, "only": None, "exclude": sorted(p for p, a in bound.items() if a != name)}
    return {**lane, "only": sorted(p for p, a in bound.items() if a == name), "exclude": None}


def read_account_guard(account: dict[str, Any]) -> dict[str, Any]:
    """Guard state for one account, plus whether a sign-in is installed. Never returns the token."""
    guard = read_claude_guard(account.get("state_dir") or "")
    env_file = account.get("env_file") or ""
    if guard.get("status") != "ready" or not env_file:
        return guard
    try:
        lines = Path(env_file).read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        lines = []
    except OSError:
        return guard  # not readable from this process; the worker's own check decides
    signed_in = any(
        line.partition("=")[0].strip() == "CLAUDE_CODE_OAUTH_TOKEN" and line.partition("=")[2].strip()
        for line in lines if not line.lstrip().startswith("#")
    )
    if signed_in:
        return guard
    return {
        "status": "disconnected",
        "reason": "no Claude sign-in is installed for this account",
        "action": "owner installs a Claude sign-in token in this account's env file",
    }


def load_squads(profiles_dir: Optional[str] = None) -> dict[str, dict[str, Any]]:
    """Project squads from the roster: {project: {name, lead, members[]}}."""
    candidates = [Path(profiles_dir) / "roster-metadata.json"] if profiles_dir else []
    candidates += [parent / "profiles" / "roster-metadata.json" for parent in list(Path(__file__).resolve().parents)[1:3]]
    for cand in candidates:
        try:
            squads = json.loads(cand.read_text(encoding="utf-8")).get("squads")
        except (OSError, ValueError, AttributeError):
            continue
        return squads if isinstance(squads, dict) else {}
    return {}


def load_personas(profiles_dir: str, roster_path: Optional[str] = None) -> dict[str, Any]:
    """Load structured persona/skills metadata merged with SOUL.md and SKILLS.md."""
    pdir = Path(profiles_dir)
    candidates = []
    if roster_path:
        candidates.append(Path(roster_path))
    candidates.extend([
        pdir / "roster-metadata.json",
        Path(__file__).resolve().parents[2] / "profiles" / "roster-metadata.json",
    ])
    meta: dict[str, Any] = {}
    for cand in candidates:
        if cand.is_file():
            try:
                meta = json.loads(cand.read_text(encoding="utf-8"))
                break
            except (OSError, ValueError):
                pass
    workers_meta = meta.get("workers") if isinstance(meta.get("workers"), dict) else {}
    workers: dict[str, dict[str, Any]] = {}
    names = set(workers_meta.keys())
    if pdir.is_dir():
        for entry in pdir.iterdir():
            if entry.is_dir() and (entry / "SOUL.md").is_file():
                names.add(entry.name)
    for name in sorted(names):
        base = dict(workers_meta.get(name) or {})
        soul_path = pdir / name / "SOUL.md"
        skills_path = pdir / name / "SKILLS.md"
        soul_exists = soul_path.is_file()
        skills_exists = skills_path.is_file()
        base.setdefault("id", name)
        base["id"] = name
        base.setdefault("title", name.replace("-", " ").title())
        base.setdefault("focus_tags", [])
        base.setdefault("skills", [])
        base.setdefault("collaborators", [])
        base.setdefault("starter_prompts", [])
        base.setdefault("github", {"repo": None, "access": "local-only"})
        base["has_soul"] = soul_exists
        base["has_skills_doc"] = skills_exists
        base["reasoning_engine"] = meta.get("reasoning_engine") or "Claude Pro (claude -p, guarded)"
        workers[name] = base
    return {
        "version": meta.get("version", 1),
        "updated": meta.get("updated"),
        "focus_bias": meta.get("focus_bias", "delivery-first"),
        "reasoning_engine": meta.get("reasoning_engine", "Claude Pro (claude -p, guarded)"),
        "floors": meta.get("floors") if isinstance(meta.get("floors"), dict) else {},
        "squads": meta.get("squads") if isinstance(meta.get("squads"), dict) else {},
        "proactive_rotation": list(meta.get("proactive_rotation") or []),
        "workers": workers,
    }


class OfficeChatStore:
    """Thread-safe SQLite store for 1:1 threads, peer consults, meetings, intake & recommendations."""

    def __init__(
        self,
        db_path: str,
        *,
        claude_state_dir: str = "/srv/ai-runners/shared/claude-pro",
        daily_turn_cap: int = DEFAULT_DAILY_TURN_CAP,
        profiles_dir: Optional[str] = None,
    ) -> None:
        self.squads = load_squads(profiles_dir)
        self.db_path = Path(db_path)
        self.claude_state_dir = claude_state_dir
        self.daily_turn_cap = max(1, int(daily_turn_cap))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(office_intake)").fetchall()}
            if "attachments_json" not in cols:
                conn.execute("ALTER TABLE office_intake ADD COLUMN attachments_json TEXT NOT NULL DEFAULT '[]'")
            if "squad_meeting_id" not in cols:
                conn.execute("ALTER TABLE office_intake ADD COLUMN squad_meeting_id TEXT NOT NULL DEFAULT ''")
        try:
            os.chmod(self.db_path, 0o664)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    @staticmethod
    def _lane_sql(only: Optional[Sequence[str]], exclude: Optional[Sequence[str]]) -> tuple[str, list[str]]:
        """SQL fragment restricting a query to one account lane's profiles."""
        if only is not None:
            if not only:
                return " AND 0", []
            return f" AND profile IN ({','.join('?' * len(only))})", list(only)
        if exclude:
            return f" AND profile NOT IN ({','.join('?' * len(exclude))})", list(exclude)
        return "", []

    def _turns_today(
        self,
        conn: sqlite3.Connection,
        only: Optional[Sequence[str]] = None,
        exclude: Optional[Sequence[str]] = None,
    ) -> int:
        prefix = utc_day() + "%"
        lane, params = self._lane_sql(only, exclude)
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM office_turns WHERE created_at LIKE ? AND status IN ('running','completed')" + lane,
            (prefix, *params),
        ).fetchone()
        return int(row["n"]) if row else 0

    def _recover_stale(self, conn: sqlite3.Connection) -> int:
        cutoff = (
            datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(seconds=STALE_RUNNING_SECONDS)
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        now = utc_now()
        cur = conn.execute(
            "UPDATE office_turns SET status='failed', error='worker timed out or interrupted', finished_at=? "
            "WHERE status='running' AND started_at IS NOT NULL AND started_at < ?",
            (now, cutoff),
        )
        return cur.rowcount

    # ------------------------------------------------------------------ status
    def reasoning_status(
        self,
        *,
        only_profiles: Optional[Sequence[str]] = None,
        exclude_profiles: Optional[Sequence[str]] = None,
        daily_cap: Optional[int] = None,
        guard: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Queue and quota state. With a lane given, the day's count, cap and recent list are that lane's."""
        lane, lane_params = self._lane_sql(only_profiles, exclude_profiles)
        cap = max(1, int(daily_cap)) if daily_cap else self.daily_turn_cap
        with self._connect() as conn:
            self._recover_stale(conn)
            active = conn.execute(
                "SELECT id, kind, profile, ref_id, started_at, requested_by FROM office_turns "
                "WHERE status='running' ORDER BY started_at ASC"
            ).fetchall()
            queued = conn.execute(
                "SELECT id, kind, profile, ref_id, priority, created_at, requested_by FROM office_turns "
                "WHERE status='queued' ORDER BY priority ASC, created_at ASC LIMIT 25"
            ).fetchall()
            recent = conn.execute(
                "SELECT id, kind, profile, ref_id, status, error, started_at, finished_at FROM office_turns "
                "WHERE status IN ('completed','failed','held')" + lane + " ORDER BY finished_at DESC LIMIT 10",
                lane_params,
            ).fetchall()
            used_today = self._turns_today(conn, only_profiles, exclude_profiles)
        if guard is None:
            guard = read_claude_guard(self.claude_state_dir)
        return {
            "ok": True,
            "engine": "Claude Pro (claude -p, guarded)",
            "guard": guard,
            "daily_turns_used": used_today,
            "daily_turn_cap": cap,
            "daily_turns_remaining": max(0, cap - used_today),
            "active": [dict(r) for r in active],
            "queued": [dict(r) for r in queued],
            "queued_count": len(queued),
            "recent": [dict(r) for r in recent],
            "ts": utc_now(),
        }

    # ------------------------------------------------------------- 1:1 threads
    def get_thread(self, profile: str, *, limit: int = 80) -> dict[str, Any]:
        profile = _clean_profile(profile)
        limit = max(1, min(int(limit), 200))
        with self._connect() as conn:
            self._recover_stale(conn)
            rows = conn.execute(
                "SELECT * FROM thread_messages WHERE profile=? ORDER BY created_at DESC LIMIT ?",
                (profile, limit),
            ).fetchall()
            turns = conn.execute(
                "SELECT id, kind, status, error, created_at, started_at, finished_at FROM office_turns "
                "WHERE profile=? AND kind='chat' AND status IN ('queued','running') ORDER BY created_at ASC",
                (profile,),
            ).fetchall()
            last_turn = conn.execute(
                "SELECT id, status, error, finished_at FROM office_turns "
                "WHERE profile=? AND kind='chat' ORDER BY created_at DESC LIMIT 1",
                (profile,),
            ).fetchone()
            used_today = self._turns_today(conn)
        messages = []
        for row in reversed(rows):
            meta = {}
            try:
                meta = json.loads(row["meta_json"] or "{}")
            except ValueError:
                pass
            messages.append({
                "id": row["id"],
                "profile": row["profile"],
                "from": row["sender"],
                "text": row["text"],
                "reply_to": row["reply_to"],
                "meta": meta,
                "ts": row["created_at"],
            })
        active_turns = [dict(t) for t in turns]
        return {
            "ok": True,
            "profile": profile,
            "running": any(t["status"] == "running" for t in active_turns),
            "queued": any(t["status"] == "queued" for t in active_turns),
            "pending_turns": active_turns,
            "last_turn": dict(last_turn) if last_turn else None,
            "messages": messages,
            "guard": read_claude_guard(self.claude_state_dir),
            "daily_turns_used": used_today,
            "daily_turn_cap": self.daily_turn_cap,
        }

    def post_founder_message(
        self,
        profile: str,
        text: Any,
        *,
        valid_profiles: Optional[set[str]] = None,
        context_refs: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        profile = _clean_profile(profile, valid_profiles)
        clean = _clean_text(text, "text", MAX_TEXT)
        refs = [str(r).strip()[:120] for r in (context_refs or []) if str(r).strip()][:5]
        now = utc_now()
        msg_id = "msg-" + uuid.uuid4().hex[:16]
        turn_id = "turn-" + uuid.uuid4().hex[:16]
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._recover_stale(conn)
            existing = conn.execute(
                "SELECT id, status FROM office_turns WHERE profile=? AND kind='chat' AND status IN ('queued','running')",
                (profile,),
            ).fetchone()
            if existing:
                conn.execute("ROLLBACK")
                raise RuntimeError(f"{profile} already has a {existing['status']} turn; wait for it to finish.")
            conn.execute(
                "INSERT INTO thread_messages(id, profile, sender, text, reply_to, meta_json, created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (msg_id, profile, "founder", clean, None, json.dumps({"context_refs": refs}), now),
            )
            ctx = {"message_id": msg_id, "user_text": clean, "context_refs": refs}
            conn.execute(
                "INSERT INTO office_turns(id, kind, profile, ref_id, prompt_context_json, status, priority, requested_by, depth, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (turn_id, "chat", profile, profile, json.dumps(ctx), "queued", TURN_PRIORITIES["chat"], "founder", 0, now),
            )
            conn.execute("COMMIT")
        return {
            "ok": True,
            "profile": profile,
            "message_id": msg_id,
            "turn_id": turn_id,
            "status": "queued",
            "ts": now,
        }

    def cancel_turn(self, turn_id: str) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT id, status FROM office_turns WHERE id=?", (turn_id,)).fetchone()
            if not row:
                conn.execute("ROLLBACK")
                raise KeyError("turn not found")
            if row["status"] != "queued":
                conn.execute("ROLLBACK")
                raise RuntimeError(f"cannot cancel turn in status {row['status']}")
            conn.execute(
                "UPDATE office_turns SET status='cancelled', finished_at=? WHERE id=?",
                (now, turn_id),
            )
            conn.execute("COMMIT")
        return {"ok": True, "turn_id": turn_id, "status": "cancelled"}

    # ---------------------------------------------- peer consults & meetings
    def list_meetings(self, *, profile: Optional[str] = None, limit: int = 40) -> dict[str, Any]:
        limit = max(1, min(int(limit), 100))
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM office_meetings ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            meetings = []
            for r in rows:
                participants = json.loads(r["participants_json"])
                if profile and profile not in participants and r["synthesize_by"] != profile:
                    continue
                cnt = conn.execute(
                    "SELECT COUNT(*) AS n FROM office_meeting_entries WHERE meeting_id=?",
                    (r["id"],),
                ).fetchone()["n"]
                meetings.append({
                    "id": r["id"],
                    "kind": r["kind"],
                    "title": r["title"],
                    "topic": r["topic"],
                    "participants": participants,
                    "synthesize_by": r["synthesize_by"],
                    "status": r["status"],
                    "created_by": r["created_by"],
                    "entry_count": int(cnt),
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                })
        return {"ok": True, "meetings": meetings}

    def get_meeting(self, meeting_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM office_meetings WHERE id=?", (meeting_id,)).fetchone()
            if not row:
                raise KeyError("meeting not found")
            entries = conn.execute(
                "SELECT * FROM office_meeting_entries WHERE meeting_id=? ORDER BY created_at ASC",
                (meeting_id,),
            ).fetchall()
            turns = conn.execute(
                "SELECT id, kind, profile, status, error, created_at, started_at, finished_at FROM office_turns "
                "WHERE ref_id=? ORDER BY created_at ASC",
                (meeting_id,),
            ).fetchall()
        return {
            "ok": True,
            "meeting": {
                "id": row["id"],
                "kind": row["kind"],
                "title": row["title"],
                "topic": row["topic"],
                "participants": json.loads(row["participants_json"]),
                "synthesize_by": row["synthesize_by"],
                "status": row["status"],
                "created_by": row["created_by"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "entries": [
                    {
                        "id": e["id"],
                        "speaker": e["speaker"],
                        "role": e["role"],
                        "text": e["text"],
                        "dissent": bool(e["dissent"]),
                        "meta": json.loads(e["meta_json"] or "{}"),
                        "ts": e["created_at"],
                    }
                    for e in entries
                ],
                "turns": [dict(t) for t in turns],
            },
        }

    def create_meeting(
        self,
        *,
        kind: str = "meeting",
        title: Any = "",
        topic: Any = "",
        participants: Any = None,
        synthesize_by: Optional[str] = "chief",
        created_by: str = "founder",
        depth: int = 0,
        valid_profiles: Optional[set[str]] = None,
        extra_context: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        kind = str(kind or "meeting").strip().lower()
        if kind not in {"consult", "meeting", "squad"}:
            raise ValueError("kind must be 'consult', 'meeting' or 'squad'")
        if depth > MAX_CONSULT_DEPTH:
            raise ValueError("maximum colleague consult depth reached")
        raw_parts = participants if isinstance(participants, list) else []
        cleaned: list[str] = []
        for p in raw_parts:
            cp = _clean_profile(p, valid_profiles)
            if cp not in cleaned:
                cleaned.append(cp)
        if len(cleaned) < 2:
            raise ValueError("at least 2 distinct participants are required")
        if len(cleaned) > MAX_PARTICIPANTS:
            raise ValueError(f"at most {MAX_PARTICIPANTS} participants allowed per meeting")
        if kind == "consult" and len(cleaned) != 2:
            raise ValueError("a peer consult requires exactly 2 participants")
        clean_topic = _clean_text(topic, "topic", 2000)
        clean_title = _clean_text(title or clean_topic[:90], "title", 140)
        synth: Optional[str] = None
        if synthesize_by:
            synth = _clean_profile(synthesize_by, valid_profiles)
            if kind == "consult":
                synth = None
        now = utc_now()
        mtg_id = "mtg-" + uuid.uuid4().hex[:16]
        entry_id = "entry-" + uuid.uuid4().hex[:16]
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO office_meetings(id, kind, title, topic, participants_json, synthesize_by, status, created_by, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (mtg_id, kind, clean_title, clean_topic, json.dumps(cleaned), synth, "queued", created_by, now, now),
            )
            conn.execute(
                "INSERT INTO office_meeting_entries(id, meeting_id, speaker, role, text, dissent, meta_json, created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (entry_id, mtg_id, created_by, "brief", clean_topic, 0, "{}", now),
            )
            turn_ids = []
            seq = list(cleaned)
            if synth:
                seq.append(synth)
            base_prio = TURN_PRIORITIES[kind]
            for idx, speaker in enumerate(seq):
                is_synth = synth is not None and idx == len(seq) - 1
                tid = "turn-" + uuid.uuid4().hex[:16]
                turn_ids.append(tid)
                ctx = {
                    "meeting_id": mtg_id,
                    "meeting_kind": kind,
                    "title": clean_title,
                    "topic": clean_topic,
                    "participants": cleaned,
                    "step_index": idx,
                    "is_synthesis": is_synth,
                    **(extra_context or {}),
                }
                conn.execute(
                    "INSERT INTO office_turns(id, kind, profile, ref_id, prompt_context_json, status, priority, requested_by, depth, created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (tid, kind, speaker, mtg_id, json.dumps(ctx), "queued", base_prio + idx, created_by, depth, now),
                )
            conn.execute("COMMIT")
        return {
            "ok": True,
            "meeting_id": mtg_id,
            "kind": kind,
            "participants": cleaned,
            "synthesize_by": synth,
            "turn_ids": turn_ids,
            "status": "queued",
            "ts": now,
        }

    # ------------------------------------------------------------ inbound intake
    def ingest_intake(
        self,
        *,
        source: str,
        external_id: str,
        thread_id: str = "",
        project: str,
        assigned_profile: str,
        sender: str,
        recipients: str = "",
        subject: str,
        received_at: str,
        snippet: str = "",
        body_excerpt: str = "",
        attachments: Optional[list[dict[str, Any]]] = None,
        auto_queue_triage: bool = True,
        auto_mobilize_squad: bool = True,
        refresh_existing: bool = False,
    ) -> dict[str, Any]:
        ext = _clean_text(external_id, "external_id", 200)
        proj = _clean_profile(project)
        prof = _clean_profile(assigned_profile)
        clean_sender = _clean_text(sender, "sender", 300)
        clean_subject = _clean_text(subject or "(no subject)", "subject", 400)
        clean_snippet = str(snippet or "").strip()[:600]
        clean_body = str(body_excerpt or "").strip()[:MAX_BODY_EXCERPT]
        clean_att = json.dumps((attachments or [])[:10], ensure_ascii=False)
        now = utc_now()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT id, status FROM office_intake WHERE external_id=?", (ext,)
            ).fetchone()
            if existing:
                if refresh_existing:
                    conn.execute(
                        "UPDATE office_intake SET thread_id=?, body_excerpt=?, snippet=?, attachments_json=?, updated_at=? WHERE id=?",
                        (thread_id[:200], clean_body, clean_snippet, clean_att, now, existing["id"]),
                    )
                conn.execute("COMMIT")
                return {"ok": True, "id": existing["id"], "created": False, "refreshed": refresh_existing, "status": existing["status"]}
            intake_id = "intake-" + uuid.uuid4().hex[:16]
            status = "triaging" if auto_queue_triage else "new"
            conn.execute(
                "INSERT INTO office_intake(id, source, external_id, thread_id, project, assigned_profile, "
                "sender, recipients, subject, received_at, snippet, body_excerpt, attachments_json, status, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (intake_id, source[:120], ext, thread_id[:200], proj, prof, clean_sender, recipients[:400],
                 clean_subject, received_at or now, clean_snippet, clean_body, clean_att, status, now, now),
            )
            turn_id = None
            if auto_queue_triage:
                turn_id = "turn-" + uuid.uuid4().hex[:16]
                ctx = {
                    "intake_id": intake_id,
                    "thread_id": thread_id[:200],
                    "project": proj,
                    "subject": clean_subject,
                    "sender": clean_sender,
                    "auto_mobilize_squad": bool(auto_mobilize_squad and proj in self.squads),
                }
                conn.execute(
                    "INSERT INTO office_turns(id, kind, profile, ref_id, prompt_context_json, status, priority, requested_by, depth, created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (turn_id, "intake_triage", prof, intake_id, json.dumps(ctx), "queued",
                     TURN_PRIORITIES["intake_triage"], "intake", 0, now),
                )
            conn.execute("COMMIT")
        return {"ok": True, "id": intake_id, "created": True, "turn_id": turn_id, "status": status}

    def list_intake(self, *, project: Optional[str] = None, limit: int = 30) -> dict[str, Any]:
        limit = max(1, min(int(limit), 100))
        with self._connect() as conn:
            if project:
                rows = conn.execute(
                    "SELECT * FROM office_intake WHERE project=? ORDER BY received_at DESC LIMIT ?",
                    (project, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM office_intake ORDER BY received_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        items = []
        for r in rows:
            items.append({
                "id": r["id"],
                "source": r["source"],
                "external_id": r["external_id"],
                "thread_id": r["thread_id"],
                "project": r["project"],
                "assigned_profile": r["assigned_profile"],
                "sender": r["sender"],
                "recipients": r["recipients"],
                "subject": r["subject"],
                "received_at": r["received_at"],
                "snippet": r["snippet"],
                "body_excerpt": r["body_excerpt"],
                "attachments": json.loads(r["attachments_json"] or "[]"),
                "squad_meeting_id": r["squad_meeting_id"] or "",
                "status": r["status"],
                "triage_summary": r["triage_summary"],
                "recommended_actions": json.loads(r["recommended_actions_json"] or "[]"),
                "draft_reply": r["draft_reply"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            })
        return {"ok": True, "items": items}

    def mobilize_intake_squad(
        self,
        intake_id: str,
        *,
        requested_by: str = "founder",
        valid_profiles: Optional[set[str]] = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM office_intake WHERE id=?", (intake_id,)).fetchone()
        if not row:
            raise KeyError("intake item not found")
        squad = self.squads.get(row["project"]) or {}
        lead = str(squad.get("lead") or row["assigned_profile"])
        participants = [p for p in squad.get("members") or [] if valid_profiles is None or p in valid_profiles]
        if len(participants) < 2:
            participants = list(dict.fromkeys([lead, "chief"]))
            synth = None
        else:
            synth = lead
        title = f"{squad.get('name') or row['project']} · {row['subject'][:70]}"
        topic = (
            f"Inspect and act on the inbound request from {row['sender']} ({row['received_at']}): "
            f"\"{row['subject']}\". Each participant verifies real context (codebase, site content, full thread and attachments), "
            f"produces concrete drafts or Kanban tasks, and hands off to the lead for synthesis."
        )
        created = self.create_meeting(
            kind="squad",
            title=title,
            topic=topic,
            participants=participants,
            synthesize_by=synth,
            created_by=requested_by,
            depth=0,
            valid_profiles=valid_profiles,
            extra_context={"intake_id": intake_id, "thread_id": row["thread_id"], "project": row["project"]},
        )
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                "UPDATE office_intake SET squad_meeting_id=?, updated_at=? WHERE id=?",
                (created["meeting_id"], now, intake_id),
            )
        return {"ok": True, "intake_id": intake_id, **created}

    def update_intake_triage(
        self,
        intake_id: str,
        *,
        triage_summary: str,
        recommended_actions: list[dict[str, Any]],
        draft_reply: str = "",
        status: str = "triaged",
    ) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT id, project, assigned_profile FROM office_intake WHERE id=?", (intake_id,)).fetchone()
            if not row:
                conn.execute("ROLLBACK")
                raise KeyError("intake item not found")
            conn.execute(
                "UPDATE office_intake SET status=?, triage_summary=?, recommended_actions_json=?, draft_reply=?, updated_at=? WHERE id=?",
                (status, triage_summary[:4000], json.dumps(recommended_actions[:10]), draft_reply[:4000], now, intake_id),
            )
            conn.execute("COMMIT")
        return {"ok": True, "id": intake_id, "status": status}

    def retriage_intake(self, intake_id: str) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM office_intake WHERE id=?", (intake_id,)).fetchone()
            if not row:
                conn.execute("ROLLBACK")
                raise KeyError("intake item not found")
            turn_id = "turn-" + uuid.uuid4().hex[:16]
            ctx = {"intake_id": intake_id, "project": row["project"], "subject": row["subject"], "sender": row["sender"]}
            conn.execute(
                "UPDATE office_intake SET status='triaging', updated_at=? WHERE id=?",
                (now, intake_id),
            )
            conn.execute(
                "INSERT INTO office_turns(id, kind, profile, ref_id, prompt_context_json, status, priority, requested_by, depth, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (turn_id, "intake_triage", row["assigned_profile"], intake_id, json.dumps(ctx),
                 "queued", TURN_PRIORITIES["intake_triage"], "founder", 0, now),
            )
            conn.execute("COMMIT")
        return {"ok": True, "id": intake_id, "turn_id": turn_id, "status": "triaging"}

    def enqueue_task_execution(
        self,
        *,
        board: str,
        task_id: str,
        profile: str,
        title: str,
        project: Optional[str],
        brief: dict[str, Any],
        body: str = "",
        requested_by: str = "founder",
    ) -> dict[str, Any]:
        prof = _clean_profile(profile)
        now = utc_now()
        ref = f"{board}:{task_id}"
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT id FROM office_turns WHERE kind='task_execution' AND ref_id=? AND status IN ('queued','running')",
                (ref,),
            ).fetchone()
            if existing:
                conn.execute("COMMIT")
                return {"ok": True, "turn_id": existing["id"], "already_queued": True}
            turn_id = "turn-" + uuid.uuid4().hex[:16]
            ctx = {
                "board": board,
                "task_id": task_id,
                "project": project or board,
                "title": title[:200],
                "brief": brief,
                "body": body[:4000],
            }
            conn.execute(
                "INSERT INTO office_turns(id, kind, profile, ref_id, prompt_context_json, status, priority, requested_by, depth, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (turn_id, "task_execution", prof, ref, json.dumps(ctx), "queued",
                 TURN_PRIORITIES["task_execution"], requested_by, 0, now),
            )
            conn.execute("COMMIT")
        return {"ok": True, "turn_id": turn_id, "profile": prof, "ref_id": ref, "status": "queued"}
    def enqueue_proactive(
        self,
        profile: str,
        *,
        focus_note: str = "",
        valid_profiles: Optional[set[str]] = None,
        requested_by: str = "proactive-timer",
    ) -> dict[str, Any]:
        profile = _clean_profile(profile, valid_profiles)
        now = utc_now()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT id FROM office_turns WHERE profile=? AND kind='proactive' AND status IN ('queued','running')",
                (profile,),
            ).fetchone()
            if existing:
                conn.execute("COMMIT")
                return {"ok": True, "profile": profile, "turn_id": existing["id"], "already_queued": True}
            turn_id = "turn-" + uuid.uuid4().hex[:16]
            ctx = {"focus_note": str(focus_note or "").strip()[:500]}
            conn.execute(
                "INSERT INTO office_turns(id, kind, profile, ref_id, prompt_context_json, status, priority, requested_by, depth, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (turn_id, "proactive", profile, profile, json.dumps(ctx), "queued",
                 TURN_PRIORITIES["proactive"], requested_by, 0, now),
            )
            conn.execute("COMMIT")
        return {"ok": True, "profile": profile, "turn_id": turn_id, "status": "queued"}

    def recall_records(self, limit: int = 2000) -> list[dict[str, Any]]:
        """Newest thread messages and meeting entries, shaped for office_recall."""
        records: list[dict[str, Any]] = []
        with self._connect() as conn:
            for row in conn.execute(
                "SELECT id, profile, sender, text, created_at FROM thread_messages ORDER BY created_at DESC LIMIT ?", (limit,)
            ):
                records.append({
                    "id": row["id"], "kind": "message", "profile": row["profile"], "readers": [row["profile"]],
                    "title": "", "text": f"{row['sender']}: {row['text']}", "at": row["created_at"],
                })
            for row in conn.execute(
                "SELECT e.id, e.speaker, e.text, e.created_at, m.id AS meeting_id, m.title, m.participants_json "
                "FROM office_meeting_entries e JOIN office_meetings m ON m.id=e.meeting_id "
                "ORDER BY e.created_at DESC LIMIT ?", (limit,)
            ):
                try:
                    participants = json.loads(row["participants_json"])
                except ValueError:
                    participants = []
                records.append({
                    "id": row["id"], "kind": "meeting", "profile": row["speaker"], "readers": participants,
                    "title": row["title"], "text": f"{row['speaker']}: {row['text']}", "at": row["created_at"],
                    "meeting_id": row["meeting_id"],
                })
        return records

    def stalled_turns(self, *, max_age_days: int = 3, limit: int = 10) -> list[dict[str, Any]]:
        """Recent failed or held turns that no later success for that profile replaced."""
        cutoff = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=max_age_days)).strftime("%Y-%m-%d")
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT t.id, t.profile, t.error, t.finished_at FROM office_turns t "
                "WHERE t.status IN ('failed','held') AND t.finished_at >= ? AND NOT EXISTS ("
                "  SELECT 1 FROM office_turns n WHERE n.profile=t.profile AND n.created_at > t.created_at "
                "  AND n.status IN ('queued','running','completed','failed','held')) "
                "ORDER BY t.finished_at DESC LIMIT ?",
                (cutoff, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_recommendation(
        self,
        *,
        profile: str,
        project: Optional[str],
        category: str = "outreach",
        title: str,
        rationale: str,
        next_step: str = "",
        source_ref: str = "",
    ) -> dict[str, Any]:
        prof = _clean_profile(profile)
        cat = str(category or "outreach").strip().lower()
        if cat not in {"outreach", "marketing", "stakeholder", "product", "ops"}:
            cat = "outreach"
        clean_title = _clean_text(title, "title", 180)
        clean_rat = _clean_text(rationale, "rationale", 1500)
        clean_step = str(next_step or "").strip()[:1000]
        now = utc_now()
        rec_id = "rec-" + uuid.uuid4().hex[:16]
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # One record per normalized title and profile: an open one is not repeated,
            # and a dismissed one is not allowed to come back.
            dup = conn.execute(
                "SELECT id FROM office_recommendations WHERE profile=? AND LOWER(title)=LOWER(?) AND status IN ('open','dismissed')",
                (prof, clean_title),
            ).fetchone()
            if dup:
                conn.execute("COMMIT")
                return {"ok": True, "id": dup["id"], "duplicate": True}
            conn.execute(
                "INSERT INTO office_recommendations(id, profile, project, category, title, rationale, next_step, source_ref, status, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (rec_id, prof, project, cat, clean_title, clean_rat, clean_step, source_ref[:120], "open", now, now),
            )
            conn.execute("COMMIT")
        return {"ok": True, "id": rec_id, "duplicate": False}

    def list_recommendations(
        self, *, profile: Optional[str] = None, project: Optional[str] = None, status: Optional[str] = None, limit: int = 50
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 100))
        clauses, params = [], []
        if profile:
            clauses.append("profile=?")
            params.append(profile)
        if project:
            clauses.append("project=?")
            params.append(project)
        if status:
            norm_status = "open" if str(status).strip().lower() == "pending" else str(status).strip().lower()
            clauses.append("status=?")
            params.append(norm_status)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM office_recommendations {where} ORDER BY created_at DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
        return {"ok": True, "recommendations": [dict(r) for r in rows]}

    def update_recommendation(self, rec_id: str, status: str, *, linked_task_id: Optional[str] = None) -> dict[str, Any]:
        if status not in {"open", "accepted", "dismissed"}:
            raise ValueError("status must be open, accepted or dismissed")
        now = utc_now()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT id FROM office_recommendations WHERE id=?", (rec_id,)).fetchone()
            if not row:
                conn.execute("ROLLBACK")
                raise KeyError("recommendation not found")
            conn.execute(
                "UPDATE office_recommendations SET status=?, linked_task_id=COALESCE(?, linked_task_id), updated_at=? WHERE id=?",
                (status, linked_task_id, now, rec_id),
            )
            conn.execute("COMMIT")
        return {"ok": True, "id": rec_id, "status": status}

    # ---------------------------------------------------- worker claim/finish
    def claim_next_turn(
        self,
        *,
        only_profiles: Optional[Sequence[str]] = None,
        exclude_profiles: Optional[Sequence[str]] = None,
        daily_cap: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        """Atomically claim the highest-priority queued turn within the daily cap.

        With a lane given (`only_profiles` or `exclude_profiles`) the cap, the
        one-running-turn rule and the pick all apply to that lane alone, so each
        Claude account has its own serialized queue.
        """
        now = utc_now()
        lane, params = self._lane_sql(only_profiles, exclude_profiles)
        cap = max(1, int(daily_cap)) if daily_cap else self.daily_turn_cap
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._recover_stale(conn)
            if self._turns_today(conn, only_profiles, exclude_profiles) >= cap:
                conn.execute("COMMIT")
                return None
            # One running turn per account lane (matches that account's serialized lock)
            running = conn.execute(
                "SELECT id FROM office_turns WHERE status='running'" + lane + " LIMIT 1", params
            ).fetchone()
            if running:
                conn.execute("COMMIT")
                return None
            row = None
            for cand in conn.execute(
                "SELECT * FROM office_turns WHERE status='queued'" + lane
                + " ORDER BY priority ASC, created_at ASC LIMIT 25",
                params,
            ).fetchall():
                if cand["kind"] in {"consult", "meeting", "squad"}:
                    # A meeting can span two lanes: never speak before an earlier speaker has finished.
                    earlier = conn.execute(
                        "SELECT 1 FROM office_turns WHERE ref_id=? AND kind=? AND priority<? "
                        "AND status IN ('queued','running') LIMIT 1",
                        (cand["ref_id"], cand["kind"], cand["priority"]),
                    ).fetchone()
                    if earlier:
                        continue
                row = cand
                break
            if not row:
                conn.execute("COMMIT")
                return None
            conn.execute(
                "UPDATE office_turns SET status='running', started_at=? WHERE id=?",
                (now, row["id"]),
            )
            if row["kind"] in {"consult", "meeting", "squad"}:
                conn.execute(
                    "UPDATE office_meetings SET status='running', updated_at=? WHERE id=?",
                    (now, row["ref_id"]),
                )
            conn.execute("COMMIT")
            result = dict(row)
            result["prompt_context"] = json.loads(result.pop("prompt_context_json") or "{}")
            result["status"] = "running"
            result["started_at"] = now
            return result

    def latest_meeting_by_title(self, title: str) -> Optional[dict[str, Any]]:
        """Newest meeting with exactly this title, for once-per-session scheduling."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, status, created_at FROM office_meetings WHERE title=? ORDER BY created_at DESC LIMIT 1",
                (str(title),),
            ).fetchone()
        return dict(row) if row else None

    def complete_turn(
        self,
        turn_id: str,
        *,
        text: str,
        meta: Optional[dict[str, Any]] = None,
        dissent: bool = False,
        recommendations: Optional[list[dict[str, Any]]] = None,
        intake_update: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        now = utc_now()
        meta_obj = meta or {}
        clean = str(text or "").strip()[:MAX_TEXT] or "(no response)"
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            turn = conn.execute("SELECT * FROM office_turns WHERE id=?", (turn_id,)).fetchone()
            if not turn:
                conn.execute("ROLLBACK")
                raise KeyError("turn not found")
            ctx = json.loads(turn["prompt_context_json"] or "{}")
            conn.execute(
                "UPDATE office_turns SET status='completed', result_text=?, result_meta_json=?, finished_at=? WHERE id=?",
                (clean, json.dumps(meta_obj), now, turn_id),
            )
            kind = turn["kind"]
            profile = turn["profile"]
            if kind == "chat":
                msg_id = "msg-" + uuid.uuid4().hex[:16]
                conn.execute(
                    "INSERT INTO thread_messages(id, profile, sender, text, reply_to, meta_json, created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (msg_id, profile, profile, clean, ctx.get("message_id"), json.dumps(meta_obj), now),
                )
            elif kind in {"consult", "meeting", "squad"}:
                entry_id = "entry-" + uuid.uuid4().hex[:16]
                role = "synthesis" if ctx.get("is_synthesis") else ("dissent" if dissent else "contribution")
                conn.execute(
                    "INSERT INTO office_meeting_entries(id, meeting_id, speaker, role, text, dissent, meta_json, created_at) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (entry_id, turn["ref_id"], profile, role, clean, 1 if dissent else 0, json.dumps(meta_obj), now),
                )
                remaining = conn.execute(
                    "SELECT COUNT(*) AS n FROM office_turns WHERE ref_id=? AND status IN ('queued','running')",
                    (turn["ref_id"],),
                ).fetchone()["n"]
                new_status = "completed" if remaining == 0 else "running"
                conn.execute(
                    "UPDATE office_meetings SET status=?, updated_at=? WHERE id=?",
                    (new_status, now, turn["ref_id"]),
                )
                if ctx.get("is_synthesis") and ctx.get("intake_id") and intake_update:
                    upd = intake_update
                    conn.execute(
                        "UPDATE office_intake SET status='triaged', triage_summary=?, draft_reply=CASE WHEN ?!='' THEN ? ELSE draft_reply END, updated_at=? WHERE id=?",
                        (str(upd.get("summary") or clean)[:4000], str(upd.get("draft_reply") or "")[:4000], str(upd.get("draft_reply") or "")[:4000], now, ctx["intake_id"]),
                    )
            elif kind == "task_execution":
                msg_id = "msg-" + uuid.uuid4().hex[:16]
                task_meta = {**meta_obj, "origin": "task_execution", "board": ctx.get("board"), "task_id": ctx.get("task_id"), "title": ctx.get("title")}
                conn.execute(
                    "INSERT INTO thread_messages(id, profile, sender, text, reply_to, meta_json, created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (msg_id, profile, profile, clean, None, json.dumps(task_meta), now),
                )
            elif kind == "proactive":
                # Also drop a concise proactive briefing message into the worker's thread so founder sees it
                msg_id = "msg-" + uuid.uuid4().hex[:16]
                proactive_meta = {**meta_obj, "origin": "proactive"}
                conn.execute(
                    "INSERT INTO thread_messages(id, profile, sender, text, reply_to, meta_json, created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (msg_id, profile, profile, clean, None, json.dumps(proactive_meta), now),
                )
            elif kind == "intake_triage":
                upd = intake_update or {}
                conn.execute(
                    "UPDATE office_intake SET status='triaged', triage_summary=?, recommended_actions_json=?, draft_reply=?, updated_at=? WHERE id=?",
                    (
                        str(upd.get("summary") or clean)[:4000],
                        json.dumps((upd.get("actions") or [])[:10]),
                        str(upd.get("draft_reply") or "")[:4000],
                        now,
                        turn["ref_id"],
                    ),
                )
                msg_id = "msg-" + uuid.uuid4().hex[:16]
                triage_meta = {**meta_obj, "origin": "intake_triage", "intake_id": turn["ref_id"]}
                conn.execute(
                    "INSERT INTO thread_messages(id, profile, sender, text, reply_to, meta_json, created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (msg_id, profile, profile, clean, None, json.dumps(triage_meta), now),
                )
            conn.execute("COMMIT")
        # Persist any structured recommendations outside the main transaction
        for rec in (recommendations or [])[:5]:
            if isinstance(rec, dict) and rec.get("title") and rec.get("rationale"):
                try:
                    self.add_recommendation(
                        profile=profile,
                        project=rec.get("project"),
                        category=str(rec.get("category") or "outreach"),
                        title=str(rec["title"]),
                        rationale=str(rec["rationale"]),
                        next_step=str(rec.get("next_step") or ""),
                        source_ref=f"{kind}:{turn['ref_id']}",
                    )
                except ValueError:
                    pass
        return {"ok": True, "turn_id": turn_id, "status": "completed"}

    def fail_turn(self, turn_id: str, error: str, *, held: bool = False) -> dict[str, Any]:
        now = utc_now()
        status = "held" if held else "failed"
        clean_err = str(error or "worker failed")[:500]
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            turn = conn.execute("SELECT * FROM office_turns WHERE id=?", (turn_id,)).fetchone()
            if not turn:
                conn.execute("ROLLBACK")
                raise KeyError("turn not found")
            if held:
                # Re-queue held work only as 'held' so owner sees it clearly without spinning
                conn.execute(
                    "UPDATE office_turns SET status='held', error=?, finished_at=? WHERE id=?",
                    (clean_err, now, turn_id),
                )
            else:
                conn.execute(
                    "UPDATE office_turns SET status='failed', error=?, finished_at=? WHERE id=?",
                    (clean_err, now, turn_id),
                )
            if turn["kind"] in {"consult", "meeting", "squad"}:
                conn.execute(
                    "UPDATE office_meetings SET status=?, updated_at=? WHERE id=?",
                    ("held" if held else "failed", now, turn["ref_id"]),
                )
            elif turn["kind"] == "intake_triage":
                conn.execute(
                    "UPDATE office_intake SET status='new', updated_at=? WHERE id=?",
                    (now, turn["ref_id"]),
                )
            conn.execute("COMMIT")
        return {"ok": True, "turn_id": turn_id, "status": status, "error": clean_err}
