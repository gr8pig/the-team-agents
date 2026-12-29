"""Programmatic recall for the office: ranked search, the "needs you" queue and agent briefs.

Everything here reads records the office already keeps and ranks them with
BM25. No model is called, so it is free to run on every turn and every keypress.

Inbound intake is deliberately never indexed: it is untrusted external text and
must only reach an agent through the worker's explicitly labelled section.
"""
from __future__ import annotations

import datetime
import functools
import math
import re
import unicodedata
from collections import Counter
from typing import Any, Iterable, Optional

K1 = 1.5
B = 0.75
TITLE_WEIGHT = 2
MAX_QUERY_TERMS = 24
SNIPPET_LEN = 220
# Roles that coordinate across projects and may read every project's records.
CROSS_PROJECT = {"chief"}

_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an and are as at be been but by can could did do does for from had has have how i if in into is it its "
    "me my no not of on or our please should so that the their them then there these they this to us was we "
    "were what when where which who why will with would you your".split()
)


def _fold(text: str) -> str:
    """Lower-case and strip accents so 'Façade' matches 'facade'."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


def _stem(token: str) -> str:
    """A deliberately small English stemmer: enough for plurals and -ing/-ed."""
    if len(token) > 5 and token.endswith("ing"):
        return token[:-3]
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith("ed"):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


@functools.lru_cache(maxsize=32768)
def tokenize(text: str) -> tuple:
    return tuple(_stem(t) for t in _TOKEN.findall(_fold(text)) if len(t) > 1 and t not in _STOP)


def _age_days(at: Optional[str], now: datetime.datetime) -> float:
    if not at:
        return 365.0
    try:
        parsed = datetime.datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except ValueError:
        return 365.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return max(0.0, (now - parsed).total_seconds() / 86400)


def snippet(text: str, terms: Iterable[str], length: int = SNIPPET_LEN) -> str:
    """The stretch of `text` around its first matching word."""
    flat = " ".join(str(text or "").split())
    if len(flat) <= length:
        return flat
    wanted = set(terms)
    start = 0
    for match in re.finditer(r"\w+", flat):
        if _stem(_fold(match.group(0))) in wanted:
            start = max(0, match.start() - length // 3)
            break
    cut = flat[start:start + length].strip()
    return ("…" if start else "") + cut + ("…" if start + length < len(flat) else "")


def rank(docs: list, query: str, limit: int = 10, *, now: Optional[datetime.datetime] = None) -> list:
    """BM25 over title and text, lightly favouring full coverage and recent records.

    The last word of the query also matches as a prefix, so search works while
    the person is still typing it.
    """
    raw = _TOKEN.findall(_fold(query or ""))
    terms = list(dict.fromkeys(tokenize(query or "")))[:MAX_QUERY_TERMS]
    partial = raw[-1] if raw and len(raw[-1]) >= 2 and not (query or "").endswith(" ") else None
    if not docs or not (terms or partial):
        return []
    now = now or datetime.datetime.now(datetime.timezone.utc)
    counted = []
    for doc in docs:
        bag = Counter(tokenize(doc.get("text") or ""))
        for token in tokenize(doc.get("title") or ""):
            bag[token] += TITLE_WEIGHT
        counted.append((doc, bag, sum(bag.values())))
    average = sum(length for _, _, length in counted) / len(counted) or 1.0

    groups = [{t} for t in terms]
    if partial:
        expanded = {token for _, bag, _ in counted for token in bag if token.startswith(partial)}
        stemmed = _stem(partial)
        for group in groups:
            if stemmed in group or partial in group:
                group.update(expanded)
                break
        else:
            if expanded:
                groups.append(expanded)
    if not groups:
        return []

    total = len(counted)
    frequency = [sum(1 for _, bag, _ in counted if any(t in bag for t in group)) for group in groups]
    scored = []
    for doc, bag, length in counted:
        score, matched, hits = 0.0, 0, set()
        for group, df in zip(groups, frequency):
            present = [t for t in group if t in bag]
            if not present:
                continue
            matched += 1
            hits.update(present)
            tf = sum(bag[t] for t in present)
            idf = math.log(1 + (total - df + 0.5) / (df + 0.5))
            score += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * length / average))
        if not matched:
            continue
        score *= math.sqrt(matched / len(groups))
        score *= 1 + 0.2 / (1 + _age_days(doc.get("at"), now) / 30)
        scored.append((score, str(doc.get("at") or ""), doc, hits))
    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
    out, seen = [], set()
    for score, _, doc, hits in scored:
        key = _fold(" ".join(f"{doc.get('title', '')} {doc.get('text', '')}".split()))
        if key in seen:
            continue
        seen.add(key)
        out.append({**doc, "score": round(score, 3), "snippet": snippet(doc.get("text") or doc.get("title") or "", hits)})
        if len(out) >= limit:
            break
    return out


def visible_to(doc: dict, viewer: str, viewer_project: Optional[str]) -> bool:
    """Scope a record to one agent. Private records name their readers."""
    if viewer in (doc.get("parties") or ()):
        return True
    readers = doc.get("readers")
    if readers is not None:
        return viewer in readers or (viewer in CROSS_PROJECT and doc.get("kind") == "meeting")
    if viewer in CROSS_PROJECT:
        return True
    return bool(viewer_project) and doc.get("project") == viewer_project


def task_needs_founder(task: dict) -> bool:
    return not task.get("is_draft") and task.get("status") in ("blocked", "needs_human")


def attention_items(*, tasks: list, registers: list, recommendations: list, failed_turns: list) -> list:
    """One ordered list of everything waiting on the founder.

    Order is by what is stalling work: blocked tasks, then blocking decisions,
    then replies that failed, then optional recommendations. Decisions collapse
    to one row per project so a large register cannot bury everything else.
    """
    items = []
    for task in sorted(filter(task_needs_founder, tasks), key=lambda t: str(t.get("updated_at") or t.get("created_at") or "")):
        items.append({
            "id": f"task:{task.get('board')}:{task.get('id')}", "kind": "task",
            "project": task.get("project") or task.get("board"), "profile": task.get("assignee"),
            "title": task.get("title") or task.get("id"),
            "detail": task.get("blocked_reason") or "Waiting for your input.",
            "board": task.get("board"), "task_id": task.get("id"),
            "at": task.get("updated_at") or task.get("created_at"),
        })
    for register in registers:
        waiting = [i for i in register["items"] if i.get("blocking") is True and not i.get("answered")]
        if not waiting:
            continue
        items.append({
            "id": f"decisions:{register['project']}", "kind": "decisions", "project": register["project"],
            "profile": None, "count": len(waiting),
            "title": f"{len(waiting)} blocking decision{'' if len(waiting) == 1 else 's'} to answer",
            "detail": "Next: " + str(waiting[0].get("title") or waiting[0].get("id")),
            "at": register.get("as_of"),
        })
    for turn in failed_turns:
        items.append({
            "id": f"turn:{turn['id']}", "kind": "turn", "project": turn.get("project"),
            "profile": turn.get("profile"), "title": f"{turn.get('profile')} could not reply",
            "detail": turn.get("error") or "The turn did not complete.", "at": turn.get("finished_at"),
        })
    for rec in recommendations:
        items.append({
            "id": f"rec:{rec['id']}", "kind": "recommendation", "project": rec.get("project"),
            "profile": rec.get("profile"), "title": rec.get("title"),
            "detail": rec.get("next_step") or rec.get("rationale"), "rec_id": rec["id"],
            "at": rec.get("created_at"),
        })
    return items


def _line(value: Any, limit: int = 240) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def build_brief(
    *, viewer: str, viewer_project: Optional[str], query: str, documents: list, tasks: list,
    registers: list, dismissed: list, limit: int = 6,
) -> list:
    """What an agent should know before it answers, as titled lists of short lines."""
    mine = [d for d in documents if visible_to(d, viewer, viewer_project)]
    sections = []

    open_tasks = [
        t for t in tasks
        if t.get("assignee") in {viewer, viewer.split(":")[-1]}
        and (t.get("project") or t.get("board")) == viewer_project
        and t.get("status") not in ("done", "archived", "cancelled")
    ]
    if open_tasks:
        open_tasks.sort(key=lambda t: not task_needs_founder(t))
        sections.append({"title": "Your open tasks", "lines": [
            _line(f"[{t.get('board')}/{t.get('id')}] {t.get('status')}: {t.get('title')}"
                  + (f" — blocked on: {t['blocked_reason']}" if t.get("blocked_reason") else ""))
            for t in open_tasks[:8]
        ]})

    decided = []
    for register in registers:
        if viewer not in CROSS_PROJECT and register["project"] != viewer_project:
            continue
        for item in register["items"]:
            answer = item.get("answered")
            if answer:
                verdict = " / ".join(str(answer[k]) for k in ("choice", "option") if answer.get(k))
                note = f" ({answer['note']})" if answer.get("note") else ""
                decided.append((str(answer.get("ts") or ""), f"{item.get('title') or item.get('id')} → {verdict or 'see note'}{note}"))
    if decided:
        decided.sort(reverse=True)
        sections.append({"title": "Founder has already decided (do not ask again)", "lines": [_line(t) for _, t in decided[:6]]})

    rejected = [r for r in dismissed if viewer in CROSS_PROJECT or r.get("project") == viewer_project]
    if rejected:
        sections.append({"title": "Founder dismissed these (do not suggest again)", "lines": [_line(r.get("title"), 160) for r in rejected[:6]]})

    shown = {f"task:{t.get('board')}:{t.get('id')}" for t in open_tasks[:8]}
    facts = sorted((d for d in mine if d.get("kind") == "fact"), key=lambda d: str(d.get("at") or ""), reverse=True)[:5]
    if facts:
        shown.update(d["id"] for d in facts)
        sections.append({"title": "Latest retained lessons", "lines": [_line(f["text"], 300) for f in facts]})
    notes = sorted((d for d in mine if d.get("kind") == "note" and viewer in (d.get("readers") or ())),
                   key=lambda d: str(d.get("at") or ""), reverse=True)[:5]
    if notes:
        shown.update(d["id"] for d in notes)
        sections.append({"title": "Latest working notes", "lines": [
            _line(f"{n['text']} (src: {n.get('source') or 'unrecorded'})", 300) for n in notes
        ]})

    if query.strip():
        relevant = rank([d for d in mine if d["id"] not in shown], query, limit)
        if relevant:
            sections.append({"title": "Recalled for this request", "lines": [
                _line(f"[{d.get('state') + ' ' if d.get('state') else ''}{d['kind']} · {str(d.get('at') or '')[:10]}] {d.get('title') + ': ' if d.get('title') else ''}{d['snippet']}", 320)
                for d in relevant
            ]})
    return sections
