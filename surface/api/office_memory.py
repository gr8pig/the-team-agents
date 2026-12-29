#!/usr/bin/env python3
"""Programmatic memory engine and daily floor log service for the Hermes isometric office.

Provides:
  1. Worker working context (short-term observations, active focus, scratchpad) with bounded FIFO persistence.
  2. Worker dual-mode summaries:
     - summary_rich: ~3 sentences of role knowledge and technical context.
     - summary_eli14: ~5 sentences explaining the worker's purpose in plain words.
  3. Long-term memory integration (Hindsight banks, facts, status, consolidation).
  4. Multi-floor building layout, read from profiles/roster-metadata.json.
  5. Date-addressable daily floor logs:
     - summary_rich: progress, blockers and memory for the day.
     - summary_eli14: the same day told in plain words.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import office_recall

MAX_ARCHIVE_RECALL = 2000
MAX_WORKING_ENTRIES = 50
MAX_ENTRY_TEXT_LEN = 4000
MAX_SUMMARY_LEN = 4000
PROFILE_RE = re.compile(r"^[A-Za-z0-9._:@-]{1,64}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

def _load_roster() -> Dict[str, Any]:
    """The roster file defines the building: floors, their workers and default role summaries."""
    here = Path(__file__).resolve()
    candidates = [Path(os.environ["TEAM_ROSTER_PATH"])] if os.environ.get("TEAM_ROSTER_PATH") else []
    # Repository layout (surface/api) first, then the flat deployed layout (/srv/the-team/api).
    candidates += [parent / "profiles" / "roster-metadata.json" for parent in list(here.parents)[1:3]]
    for candidate in candidates:
        try:
            loaded = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(loaded, dict):
            return loaded
    return {}


def _floors_from_roster(roster: Dict[str, Any]) -> List[Dict[str, Any]]:
    floors = []
    for floor_id, cfg in (roster.get("floors") or {}).items():
        floor: Dict[str, Any] = {
            "id": floor_id,
            "floor_number": int(cfg.get("floor_number") or len(floors) + 1),
            "name": str(cfg.get("name") or floor_id),
            "subtitle": str(cfg.get("subtitle") or ""),
            "project": cfg.get("project"),
            "workers": list(cfg.get("workers") or []),
        }
        if cfg.get("lead"):
            floor["lead"] = cfg["lead"]
        if cfg.get("teams"):
            floor["teams"] = [{"id": team_id, **team} for team_id, team in cfg["teams"].items()]
        floors.append(floor)
    return sorted(floors, key=lambda f: f["floor_number"])


_ROSTER = _load_roster()
# Building layout, ordered by floor number. Edit profiles/roster-metadata.json to change it.
FLOORS_CONFIG = _floors_from_roster(_ROSTER)

# Short role descriptions shown until a worker records its own summary.
DEFAULT_WORKER_SUMMARIES: Dict[str, Dict[str, str]] = {
    name: {"summary_rich": str(worker["summary_rich"]), "summary_eli14": str(worker.get("summary_eli14") or "")}
    for name, worker in (_ROSTER.get("workers") or {}).items()
    if worker.get("summary_rich")
}

# Namespaced pod workers ("outreach:investor") may also be addressed by the bare role name.
ROLE_ALIASES = {name.split(":", 1)[1]: name for name in (_ROSTER.get("workers") or {}) if ":" in name}


def project_for_worker(profile: str) -> Optional[str]:
    """The project a roster worker belongs to, or None when the roster does not say."""
    return ((_ROSTER.get("workers") or {}).get(profile) or {}).get("project")


class OfficeMemoryStore:
    """Thread-safe persistent storage for worker working memory and daily floor logs."""

    def __init__(self, working_dir: str, floors_dir: str) -> None:
        self.working_dir = Path(working_dir)
        self.floors_dir = Path(floors_dir)
        self._lock = threading.RLock()
        self._ensure_dirs()

    def _ensure_dirs(self) -> None:
        self.working_dir.mkdir(parents=True, exist_ok=True)
        self.floors_dir.mkdir(parents=True, exist_ok=True)

    def _clean_id(self, raw: str) -> str:
        clean = re.sub(r"[^A-Za-z0-9._:@-]", "_", raw.strip())
        return clean or "unknown"

    def _canonical(self, profile: str) -> str:
        """Pod workers have one identity: a bare role name means `<pod>:<role>`."""
        profile = profile.strip()
        return ROLE_ALIASES.get(profile, profile)

    def _adopt_legacy(self, profile: str) -> None:
        """Fold notes once saved under the bare role name into the agent's own record."""
        if ":" not in profile:
            return
        legacy = self.working_dir / f"{profile.split(':', 1)[1]}.json"
        if not legacy.is_file():
            return
        try:
            old = json.loads(legacy.read_text(encoding="utf-8"))
            path = self.working_dir / f"{self._clean_id(profile)}.json"
            new = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
            for layer, key in (("working", "entries"), ("long_term", "consolidated_facts")):
                moved = (old.get(layer) or {}).get(key) or []
                if moved:
                    target = new.setdefault(layer, {})
                    target[key] = sorted(moved + (target.get(key) or []), key=lambda e: str(e.get("created_at") or ""))
                    if layer == "long_term":
                        target["items"] = target[key]
            self._save_atomic(path, new)
            legacy.replace(legacy.with_name(legacy.name + ".migrated"))
        except (OSError, ValueError, AttributeError):
            return  # Leave an unreadable legacy file where it is.

    def _worker_path(self, profile: str) -> Path:
        filename = f"{self._clean_id(self._canonical(profile))}.json"
        return self.working_dir / filename

    def _floor_dir(self, floor_id: str) -> Path:
        fdir = self.floors_dir / self._clean_id(floor_id)
        fdir.mkdir(parents=True, exist_ok=True)
        return fdir

    def _floor_log_path(self, floor_id: str, date: str) -> Path:
        return self._floor_dir(floor_id) / f"{date}.json"

    # --- Worker Memory Methods ---

    def get_worker_memory(self, profile: str) -> Dict[str, Any]:
        """Returns working memory, summaries, and metadata for a profile."""
        with self._lock:
            profile = self._canonical(profile)
            self._adopt_legacy(profile)
            path = self._worker_path(profile)
            defaults = DEFAULT_WORKER_SUMMARIES.get(profile, {})
            data: Dict[str, Any] = {
                "profile": profile,
                "summary_source": "role-description",
                "summary_rich": defaults.get("summary_rich", f"Active Hermes agent profile {profile}."),
                "summary_eli14": defaults.get("summary_eli14", f"This is {profile}, an AI assistant on our team."),
                "working": {
                    "summary": "",
                    "focus": "",
                    "updated_at": None,
                    "entries": [],
                },
                "long_term": {
                    "bank": self.resolve_bank(profile),
                    "status": "local",
                    "consolidated_facts": [],
                },
            }

            if path.exists():
                try:
                    loaded = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        if "summary_rich" in loaded:
                            data["summary_source"] = loaded.get("summary_source", "recorded-summary")
                            data["summary_rich"] = loaded["summary_rich"]
                        if "summary_eli14" in loaded:
                            data["summary_eli14"] = loaded["summary_eli14"]
                        if "working" in loaded and isinstance(loaded["working"], dict):
                            data["working"].update(loaded["working"])
                        if "long_term" in loaded and isinstance(loaded["long_term"], dict):
                            data["long_term"].update(loaded["long_term"])
                except Exception:
                    pass

            facts = data["long_term"].get("items") or data["long_term"].get("consolidated_facts") or []
            data["long_term"]["items"] = facts
            data["long_term"]["consolidated_facts"] = facts

            return data

    def add_working_entry(
        self,
        profile: str,
        text: str,
        source: str = "user",
        focus: Optional[str] = None,
        author: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Appends a new observation or context item to working memory (bounded FIFO)."""
        text = text.strip()[:MAX_ENTRY_TEXT_LEN]
        source = source.strip()[:200]
        with self._lock:
            data = self.get_worker_memory(profile)
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            entry = {
                "id": f"entry-{uuid.uuid4().hex[:8]}",
                "text": text,
                "source": source,
                "author": (author or "user")[:80],
                "created_at": now_iso,
            }

            entries = data["working"].get("entries", [])
            # The same observation again is a refresh, not a second slot.
            normalized = " ".join(text.lower().split())
            repeat = next((e for e in entries if " ".join(str(e.get("text", "")).lower().split()) == normalized), None)
            if repeat:
                entries.remove(repeat)
                entry = {**repeat, "source": source, "created_at": now_iso}
            entries.append(entry)
            if len(entries) > MAX_WORKING_ENTRIES:
                self._archive(profile, entries[:-MAX_WORKING_ENTRIES])
                entries = entries[-MAX_WORKING_ENTRIES:]

            data["working"]["entries"] = entries
            data["working"]["updated_at"] = now_iso
            if focus:
                data["working"]["focus"] = focus.strip()[:500]
                data["working"]["summary"] = focus.strip()[:500]
            elif text:
                data["working"]["summary"] = text[:200]

            self._save_atomic(self._worker_path(profile), data)
            return entry

    def record_idea_outcome(self, idea: Dict[str, Any], profile: str) -> Dict[str, Any]:
        """Idempotent, sourced local lesson. This does not claim a Hindsight write."""
        outcome = next(e for e in reversed(idea['events']) if e['kind'] == 'outcome')
        with self._lock:
            data = self.get_worker_memory(profile)
            facts = data['long_term'].setdefault('consolidated_facts', [])
            fact_id = 'lesson-' + idea['id']
            existing = next((f for f in facts if f['id'] == fact_id), None)
            if existing:
                return {'id': fact_id, 'profile': profile, 'status': 'local'}
            facts.append({'id': fact_id, 'text': outcome['text'], 'source': idea['id'],
                          'created_at': outcome['created_at'], 'bank': data['long_term']['bank'],
                          'evidence': outcome['evidence'], 'outcome': outcome['state'],
                          'verification': 'founder-recorded', 'task': idea['task']})
            data['long_term']['items'] = facts
            self._save_atomic(self._worker_path(profile), data)
            return {'id': fact_id, 'profile': profile, 'status': 'local'}

    def update_worker_summaries(
        self,
        profile: str,
        summary_rich: Optional[str] = None,
        summary_eli14: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Updates the 3-sentence rich knowledge and/or 5-sentence ELI14 summaries."""
        with self._lock:
            data = self.get_worker_memory(profile)
            if summary_rich is not None:
                data["summary_rich"] = summary_rich.strip()[:MAX_SUMMARY_LEN]
            if summary_eli14 is not None:
                data["summary_eli14"] = summary_eli14.strip()[:MAX_SUMMARY_LEN]

            data["summary_source"] = "recorded-summary"
            self._save_atomic(self._worker_path(profile), data)
            return {
                "ok": True,
                "profile": profile,
                "summary_source": "recorded-summary",
                "summary_rich": data["summary_rich"],
                "summary_eli14": data["summary_eli14"],
            }

    def delete_working_entry(self, profile: str, entry_id: str) -> bool:
        """Removes a specific working memory entry."""
        with self._lock:
            data = self.get_worker_memory(profile)
            entries = data["working"].get("entries", [])
            initial_len = len(entries)
            filtered = [e for e in entries if e.get("id") != entry_id]
            if len(filtered) == initial_len:
                return False

            data["working"]["entries"] = filtered
            data["working"]["updated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            self._save_atomic(self._worker_path(profile), data)
            return True

    def clear_working_memory(self, profile: str) -> bool:
        """Clears working memory entries for a profile."""
        with self._lock:
            data = self.get_worker_memory(profile)
            data["working"]["entries"] = []
            data["working"]["focus"] = ""
            data["working"]["summary"] = ""
            data["working"]["updated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            self._save_atomic(self._worker_path(profile), data)
            return True

    def consolidate_memory(
        self,
        profile: str,
        entry_ids: List[str],
        summary: str,
        bank: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Consolidates working context entries into permanent memory."""
        with self._lock:
            data = self.get_worker_memory(profile)
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            bank_name = bank or data["long_term"].get("bank") or profile

            fact = {
                "id": f"fact-{uuid.uuid4().hex[:8]}",
                "text": summary.strip()[:MAX_SUMMARY_LEN],
                "source": f"consolidation:{profile}",
                "consolidated_from": entry_ids,
                "created_at": now_iso,
                "bank": bank_name,
            }

            facts = data["long_term"].setdefault("consolidated_facts", [])
            facts.append(fact)

            # Optionally prune consolidated entries from working memory
            if entry_ids:
                to_remove = set(entry_ids)
                entries = data["working"].get("entries", [])
                self._archive(profile, [e for e in entries if e.get("id") in to_remove])
                data["working"]["entries"] = [e for e in entries if e.get("id") not in to_remove]
                data["working"]["updated_at"] = now_iso

            data["long_term"]["items"] = data["long_term"]["consolidated_facts"]
            self._save_atomic(self._worker_path(profile), data)
            return {
                "ok": True,
                "fact": fact,
                "total_consolidated": len(facts),
            }

    def recall_memory(self, profile: str, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        """Ranked recall over one worker's notes, lessons and archived notes."""
        docs = [d for d in self.recall_records(profile)]
        return [
            {"id": d["id"], "text": d["text"], "source": d.get("source", ""), "scope": d["scope"],
             "created_at": d.get("at"), "score": d["score"]}
            for d in office_recall.rank(docs, query, limit)
        ]

    def recall_records(self, profile: Optional[str] = None) -> List[Dict[str, Any]]:
        """Every stored note and lesson (one worker's, or all), shaped for office_recall."""
        with self._lock:
            names = [self._canonical(profile)] if profile else sorted({self._canonical(n) for n in (
                {p.name[:-len(".archive.jsonl")] for p in self.working_dir.glob("*.archive.jsonl")}
                | {p.stem for p in self.working_dir.glob("*.json")}
            )})
            records: List[Dict[str, Any]] = []
            for name in names:
                data = self.get_worker_memory(name)
                groups = (
                    ("note", "working", data["working"].get("entries", [])),
                    ("fact", "long_term", data["long_term"].get("consolidated_facts", [])),
                    ("note", "archive", self._archived(name)),
                )
                for kind, scope, entries in groups:
                    for e in entries:
                        records.append({
                            "id": e.get("id"), "kind": kind, "scope": scope, "profile": name, "readers": [name],
                            "title": "", "text": e.get("text", ""), "source": e.get("source", ""),
                            "at": e.get("created_at"),
                        })
            return records

    # --- Floor Building & Daily Floor Log Methods ---

    def list_floors(self) -> List[Dict[str, Any]]:
        """Returns the complete building floor layout with metadata and today's summary teaser."""
        today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        out = []
        for fl in FLOORS_CONFIG:
            floor_id = fl["id"]
            log_data = self.get_floor_log(floor_id, today)
            out.append({
                **fl,
                "date": today,
                "summary_rich": log_data["summary_rich"],
                "summary_eli14": log_data["summary_eli14"],
                "highlights": log_data.get("highlights", []),
                "worker_count": len(fl["workers"]),
            })
        return out

    def get_company_overview(self) -> Dict[str, Any]:
        """Returns consolidated company-wide health rollup across all floors and projects."""
        floors = self.list_floors()
        total_workers = sum(f.get("worker_count", 0) for f in floors)
        projects = list(dict.fromkeys(f.get("project") for f in floors if f.get("project")))
        return {
            "total_floors": len(floors),
            "total_projects": len(projects),
            "total_workers": total_workers,
            "floors": floors,
        }

    def get_floor_log(self, floor_id: str, date: Optional[str] = None) -> Dict[str, Any]:
        """Returns the floor daily log (6 sentences Rich, 10 sentences ELI14) for a given date."""
        target_date = date if (date and DATE_RE.match(date)) else datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        path = self._floor_log_path(floor_id, target_date)

        # Match floor config
        fl = next((f for f in FLOORS_CONFIG if f["id"] == floor_id), None)
        floor_name = fl["name"] if fl else floor_id
        project = fl["project"] if fl else floor_id
        workers = fl["workers"] if fl else []

        log_data: Dict[str, Any] = {
            "floor_id": floor_id,
            "floor_name": floor_name,
            "project": project,
            "date": target_date,
            "summary_rich": "",
            "summary_eli14": "",
            "workers": workers,
            "highlights": [],
            "updated_at": None,
            "recorded": False,
        }

        with self._lock:
            if path.exists():
                try:
                    loaded = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        log_data.update(loaded)
                        log_data["recorded"] = True
                except Exception:
                    pass

        return log_data

    def record_floor_log(
        self,
        floor_id: str,
        date: str,
        summary_rich: Optional[str] = None,
        summary_eli14: Optional[str] = None,
        highlights: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Records or updates a floor daily log for a specific date."""
        if not DATE_RE.match(date):
            raise ValueError(f"Invalid date format: {date}. Expected YYYY-MM-DD.")

        with self._lock:
            current = self.get_floor_log(floor_id, date)
            if summary_rich is not None:
                current["summary_rich"] = summary_rich.strip()[:MAX_SUMMARY_LEN]
            if summary_eli14 is not None:
                current["summary_eli14"] = summary_eli14.strip()[:MAX_SUMMARY_LEN]
            if highlights is not None:
                current["highlights"] = [h.strip()[:300] for h in highlights][:20]

            current["recorded"] = True
            current["updated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            self._save_atomic(self._floor_log_path(floor_id, date), current)
            return current

    def list_floor_log_dates(self, floor_id: str) -> List[str]:
        """Lists available log dates for a floor, ordered newest first."""
        fdir = self._floor_dir(floor_id)
        dates = []
        for p in fdir.glob("*.json"):
            stem = p.stem
            if DATE_RE.match(stem):
                dates.append(stem)
        dates.sort(reverse=True)
        return dates

    # --- Helpers ---

    def _archive_path(self, profile: str) -> Path:
        return self.working_dir / f"{self._clean_id(self._canonical(profile))}.archive.jsonl"

    def _archive(self, profile: str, entries: List[Dict[str, Any]]) -> None:
        """Keep notes that leave working memory, so they can still be recalled."""
        if not entries:
            return
        with self._archive_path(profile).open("a", encoding="utf-8") as handle:
            for entry in entries:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _archived(self, profile: str) -> List[Dict[str, Any]]:
        try:
            lines = self._archive_path(profile).read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines[-MAX_ARCHIVE_RECALL:]:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                out.append(row)
        return out

    def resolve_bank(self, profile: str) -> str:
        """Maps a profile to its Hindsight bank. Pod workers share their project's bank."""
        name = ROLE_ALIASES.get(profile, profile)
        return (project_for_worker(name) or name) if ":" in name else name

    def _save_atomic(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
