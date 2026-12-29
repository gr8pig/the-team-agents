#!/usr/bin/env python3
"""Ranked recall, the needs-you queue and agent briefs: all programmatic, no model calls."""
from __future__ import annotations

import datetime
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collectors
import office_memory
import office_recall
from team_api import App

NOW = datetime.datetime(2026, 12, 19, tzinfo=datetime.timezone.utc)


def doc(doc_id: str, text: str, **extra) -> dict:
    return {"id": doc_id, "kind": "note", "title": "", "text": text, "at": "2026-12-01T00:00:00Z", **extra}


class TestRank(unittest.TestCase):
    def ids(self, docs, query, **kw):
        return [d["id"] for d in office_recall.rank(docs, query, now=NOW, **kw)]

    def test_words_match_in_any_order_and_form(self) -> None:
        docs = [doc("a", "Validated the voucher sync against the accounting endpoint"), doc("b", "Ordered new chairs")]
        self.assertEqual(self.ids(docs, "accounting vouchers syncing"), ["a"])

    def test_rarer_and_fuller_matches_rank_first(self) -> None:
        docs = [
            doc("common", "lease notes lease"), doc("both", "lease surcharge for winter heating"),
            doc("other", "lease"), doc("noise", "lease"),
        ]
        self.assertEqual(self.ids(docs, "heating surcharge lease")[0], "both")

    def test_accents_and_the_half_typed_last_word(self) -> None:
        docs = [doc("fr", "Vérification of the façade drawings")]
        self.assertEqual(self.ids(docs, "verification"), ["fr"])
        self.assertEqual(self.ids(docs, "faca"), ["fr"])

    def test_recency_breaks_ties_and_identical_records_collapse(self) -> None:
        docs = [
            doc("old", "rotate the key monday", at="2025-01-01T00:00:00Z"),
            doc("new", "rotate the key friday", at="2026-12-18T00:00:00Z"),
            doc("copy", "rotate the key friday", at="2026-12-10T00:00:00Z"),
        ]
        self.assertEqual(self.ids(docs, "rotate key"), ["new", "old"])

    def test_empty_and_stopword_queries_return_nothing(self) -> None:
        self.assertEqual(self.ids([doc("a", "the and of")], "the of"), [])
        self.assertEqual(self.ids([], "anything"), [])

    def test_snippet_centres_on_the_match(self) -> None:
        text = "filler " * 80 + "the passphrase rotation happens monthly " + "tail " * 40
        cut = office_recall.rank([doc("a", text)], "rotation", now=NOW)[0]["snippet"]
        self.assertIn("rotation", cut)
        self.assertLess(len(cut), 260)


class TestMemoryCapacity(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="office-recall-"))
        self.store = office_memory.OfficeMemoryStore(str(self.root / "working"), str(self.root / "floors"))

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_repeating_a_note_does_not_spend_a_slot(self) -> None:
        first = self.store.add_working_entry("kiln", "Spread data is stale on Mondays", source="a")
        again = self.store.add_working_entry("kiln", "spread data is  stale on mondays", source="b")
        entries = self.store.get_worker_memory("kiln")["working"]["entries"]
        self.assertEqual([e["id"] for e in entries], [first["id"]])
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(entries[0]["source"], "b")

    def test_notes_pushed_out_of_working_memory_stay_recallable(self) -> None:
        self.store.add_working_entry("kiln", "The zeppelin calibration lives in notebook four")
        for i in range(office_memory.MAX_WORKING_ENTRIES + 5):
            self.store.add_working_entry("kiln", f"Routine observation {i}")
        self.assertEqual(len(self.store.get_worker_memory("kiln")["working"]["entries"]), office_memory.MAX_WORKING_ENTRIES)
        hit = self.store.recall_memory("kiln", "zeppelin calibration")[0]
        self.assertEqual(hit["scope"], "archive")

    def test_outreach_notes_reach_the_agent_whichever_name_saved_them(self) -> None:
        legacy = self.root / "working" / "investor.json"
        legacy.write_text(json.dumps({"working": {"entries": [
            {"id": "entry-old", "text": "Fund size is in the annual report", "created_at": "2026-10-01T00:00:00Z"}]}}))
        self.store.add_working_entry("investor", "Quote figures only with a source")
        texts = [e["text"] for e in self.store.get_worker_memory("outreach:investor")["working"]["entries"]]
        self.assertEqual(texts, ["Fund size is in the annual report", "Quote figures only with a source"])
        self.assertFalse(legacy.exists())

    def test_deleting_a_note_really_removes_it(self) -> None:
        entry = self.store.add_working_entry("kiln", "Private zeppelin remark")
        self.store.delete_working_entry("kiln", entry["id"])
        self.assertEqual(self.store.recall_memory("kiln", "zeppelin"), [])


class TestOfficeEndpoints(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="office-attn-"))
        for board, rows in {
            "harbor": [("t_sync", "Validate voucher sync", "blocked", "harbor", "Endpoint returns 403")],
            "kiln": [("t_spread", "Backfill spreads", "running", "kiln", None)],
        }.items():
            folder = self.root / "boards" / board
            folder.mkdir(parents=True)
            with closing(sqlite3.connect(folder / "kanban.db")) as conn, conn:
                conn.executescript(
                    "CREATE TABLE tasks(id TEXT PRIMARY KEY,title TEXT,body TEXT,status TEXT,assignee TEXT);"
                    "CREATE TABLE task_events(id INTEGER PRIMARY KEY AUTOINCREMENT,task_id TEXT,kind TEXT,payload TEXT,created_at INTEGER);")
                for task_id, title, status, assignee, reason in rows:
                    conn.execute("INSERT INTO tasks VALUES(?,?,?,?,?)", (task_id, title, title, status, assignee))
                    conn.execute("INSERT INTO task_events(task_id,kind,payload,created_at) VALUES(?,?,?,?)",
                                 (task_id, status, json.dumps({"reason": reason} if reason else {}), 1797600000))
        decisions = self.root / "decisions"
        decisions.mkdir()
        items = [{"id": item_id, "group": "g", "kind": 'decision', "answer_shape": 'choice', "blocking": True,
                  "title": title, "question": title + "?", "options": ['One area at a time', 'All at once']}
                 for item_id, title in (("d-open", "Choose the rent notice wording"), ("d-done", "Keep accounting read-only"))]
        (decisions / "harbor.json").write_text(json.dumps({
            "project": "harbor", "as_of": "2026-12-01", "groups": [{"id": "g", "name": "Ledger"}], "items": items,
        }), encoding="utf-8")
        state = self.root / "state" / "decisions"
        state.mkdir(parents=True)
        (state / "harbor.jsonl").write_text(
            json.dumps({"item_id": "d-done", "choice": "yes", "ts": "2026-12-02T00:00:00Z"}) + "\n", encoding="utf-8")
        cfg = collectors.Config(
            root=str(self.root), kanban_dir=str(self.root / "boards"), decisions_dir=str(decisions),
            decisions_state_dir=str(state), hindsight_url="http://127.0.0.1:1")
        self.app = App(cfg)

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def get(self, path, **query):
        status, payload = self.app.dispatch("GET", path, query, None)
        self.assertEqual(status, 200, payload)
        return payload

    def test_attention_lists_blocked_work_before_decisions_and_suggestions(self) -> None:
        self.app.chat_store.add_recommendation(profile="kiln", project="kiln", title="Add a data check", rationale="Stale rows")
        items = self.get("/office/attention")["items"]
        self.assertEqual([i["kind"] for i in items], ["task", "decisions", "recommendation"])
        self.assertEqual(items[0]["detail"], "Endpoint returns 403")
        self.assertEqual(items[1]["count"], 1)
        self.assertIn("rent notice", items[1]["detail"])

    def test_a_dismissed_suggestion_does_not_come_back(self) -> None:
        first = self.app.chat_store.add_recommendation(profile="kiln", project="kiln", title="Add a data check", rationale="x")
        self.app.chat_store.update_recommendation(first["id"], "dismissed")
        again = self.app.chat_store.add_recommendation(profile="kiln", project="kiln", title="add a data check", rationale="x")
        self.assertTrue(again["duplicate"])
        self.assertEqual(self.get("/office/attention")["counts"].get("recommendation"), None)

    def test_search_covers_stores_and_scopes_an_agent_to_its_project(self) -> None:
        self.app.office_memory_store.add_working_entry("harbor", "Voucher writes need a separate licence")
        kinds = {r["kind"] for r in self.get("/office/search", q="voucher")["results"]}
        self.assertEqual(kinds, {"note", "task"})
        self.assertEqual(self.get("/office/search", q="voucher", profile="kiln")["results"], [])
        self.assertTrue(self.get("/office/search", q="voucher", profile="chief")["results"][0])
        # A colleague's private note stays private even to the coordinator.
        chief = self.get("/office/search", q="voucher licence", profile="chief")["results"]
        self.assertNotIn("note", {r["kind"] for r in chief})

    def test_search_rejects_bad_input(self) -> None:
        for query in ({}, {"q": "x", "profile": "../etc"}, {"q": "x", "limit": "many"}):
            self.assertEqual(self.app.dispatch("GET", "/office/search", query, None)[0], 400)

    def test_brief_gives_an_agent_tasks_decisions_and_relevant_history(self) -> None:
        store = self.app.office_memory_store
        store.add_working_entry("harbor", "Winter heating surcharge is billed quarterly")
        for i in range(8):
            store.add_working_entry("harbor", f"Routine observation {i}")
        sections = {s["title"]: "\n".join(s["lines"]) for s in
                    self.get("/office/brief", profile="harbor", q="how is the heating surcharge billed?")["sections"]}
        self.assertIn("blocked on: Endpoint returns 403", sections["Your open tasks"])
        self.assertIn("Keep accounting read-only → yes", sections["Founder has already decided (do not ask again)"])
        # Older than the five latest notes, so only ranked recall can surface it.
        self.assertNotIn("surcharge", sections["Latest working notes"])
        self.assertIn("surcharge", sections["Recalled for this request"])
        other = json.dumps(self.get("/office/brief", profile="kiln", q="heating surcharge voucher")["sections"])
        self.assertNotIn("surcharge", other)
        self.assertNotIn("Voucher", other)

    def test_brief_shows_the_newest_lessons(self) -> None:
        for i in range(9):
            self.app.office_memory_store.consolidate_memory("kiln", [], f"Lesson number {i}")
        sections = {s["title"]: s["lines"] for s in self.get("/office/brief", profile="kiln")["sections"]}
        self.assertEqual(len(sections["Latest retained lessons"]), 5)
        self.assertIn("Lesson number 8", " ".join(sections["Latest retained lessons"]))


if __name__ == "__main__":
    unittest.main()
