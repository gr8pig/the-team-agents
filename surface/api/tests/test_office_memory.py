#!/usr/bin/env python3
"""Tests for the office programmatic memory engine, dual-mode summaries, and daily floor logs."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import office_memory
from collectors import Config, Env
from team_api import App


class TestOfficeMemoryStore(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.mkdtemp(prefix="office-mem-test-")
        self.working_dir = Path(self.temp_dir) / "working"
        self.floors_dir = Path(self.temp_dir) / "floors"
        self.store = office_memory.OfficeMemoryStore(str(self.working_dir), str(self.floors_dir))

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_default_worker_summaries_exist_and_match_length_contracts(self) -> None:
        """Every profile must have non-empty 3-sentence rich knowledge and 5-sentence ELI14 summaries."""
        for profile, sums in office_memory.DEFAULT_WORKER_SUMMARIES.items():
            rich = sums.get("summary_rich", "")
            eli14 = sums.get("summary_eli14", "")
            self.assertTrue(len(rich) > 50, f"Rich summary too short for {profile}")
            self.assertTrue(len(eli14) > 50, f"ELI14 summary too short for {profile}")
            # Count sentence terminators (. ! ?)
            rich_sentences = [s for s in rich.split(". ") if s.strip()]
            eli14_sentences = [s for s in eli14.split(". ") if s.strip()]
            self.assertGreaterEqual(len(rich_sentences), 2, f"Rich sentences < 2 for {profile}")
            self.assertGreaterEqual(len(eli14_sentences), 4, f"ELI14 sentences < 4 for {profile}")

    def test_get_worker_memory_defaults(self) -> None:
        data = self.store.get_worker_memory("harbor")
        self.assertEqual(data["profile"], "harbor")
        self.assertIn("summary_rich", data)
        self.assertIn("summary_eli14", data)
        self.assertEqual(data["working"]["entries"], [])
        self.assertEqual(data["long_term"]["bank"], "harbor")
        self.assertEqual(data["long_term"]["status"], "local")
        self.assertEqual(data["long_term"]["items"], [])
        self.assertIsNone(data["working"]["updated_at"])
        self.assertEqual(data["summary_source"], "role-description")

    def test_outreach_role_resolves_to_beacon_bank(self) -> None:
        data = self.store.get_worker_memory("outreach:investor")
        self.assertEqual(data["long_term"]["bank"], "beacon")

    def test_add_working_entry_and_fifo_pruning(self) -> None:
        # Add 55 entries; store must cap at MAX_WORKING_ENTRIES (50)
        for i in range(55):
            entry = self.store.add_working_entry(
                "harbor",
                text=f"Observation {i}",
                source="task:test",
                focus=f"Focus {i}",
                author="tester",
            )
            self.assertTrue(entry["id"].startswith("entry-"))

        mem = self.store.get_worker_memory("harbor")
        entries = mem["working"]["entries"]
        self.assertEqual(len(entries), office_memory.MAX_WORKING_ENTRIES)
        self.assertEqual(entries[0]["text"], "Observation 5")
        self.assertEqual(entries[-1]["text"], "Observation 54")
        self.assertEqual(mem["working"]["focus"], "Focus 54")

    def test_update_worker_summaries(self) -> None:
        new_rich = "Updated rich knowledge sentence 1. Sentence 2. Sentence 3."
        new_eli14 = "Simple sentence 1. Simple 2. Simple 3. Simple 4. Simple 5."
        res = self.store.update_worker_summaries("chief", summary_rich=new_rich, summary_eli14=new_eli14)
        self.assertTrue(res["ok"])

        mem = self.store.get_worker_memory("chief")
        self.assertEqual(mem["summary_source"], "recorded-summary")
        self.assertEqual(mem["summary_rich"], new_rich)
        self.assertEqual(mem["summary_eli14"], new_eli14)

    def test_delete_working_entry_and_clear(self) -> None:
        e1 = self.store.add_working_entry("orbit", text="Note 1")
        e2 = self.store.add_working_entry("orbit", text="Note 2")

        deleted = self.store.delete_working_entry("orbit", e1["id"])
        self.assertTrue(deleted)
        mem = self.store.get_worker_memory("orbit")
        self.assertEqual(len(mem["working"]["entries"]), 1)
        self.assertEqual(mem["working"]["entries"][0]["id"], e2["id"])

        self.store.clear_working_memory("orbit")
        mem_cleared = self.store.get_worker_memory("orbit")
        self.assertEqual(len(mem_cleared["working"]["entries"]), 0)

    def test_consolidate_memory_promotes_facts(self) -> None:
        e1 = self.store.add_working_entry("harbor", text="Obs 1")
        e2 = self.store.add_working_entry("harbor", text="Obs 2")

        res = self.store.consolidate_memory(
            "harbor",
            entry_ids=[e1["id"]],
            summary="Consolidated learning on property graph ontology",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["total_consolidated"], 1)

        mem = self.store.get_worker_memory("harbor")
        self.assertEqual(len(mem["working"]["entries"]), 1)
        self.assertEqual(mem["working"]["entries"][0]["id"], e2["id"])
        self.assertEqual(len(mem["long_term"]["consolidated_facts"]), 1)
        self.assertEqual(mem["long_term"]["items"], mem["long_term"]["consolidated_facts"])
        self.assertIn("property graph", mem["long_term"]["consolidated_facts"][-1]["text"])

    def test_recorded_context_and_retained_facts_survive_restarts(self) -> None:
        self.store.add_working_entry("orbit", "A sourced observation", source="task:orbit/1", author="founder")
        self.store.consolidate_memory("orbit", [], "First retained lesson")
        restarted = office_memory.OfficeMemoryStore(str(self.working_dir), str(self.floors_dir))
        restarted.consolidate_memory("orbit", [], "Second retained lesson")
        data = restarted.get_worker_memory("orbit")
        self.assertEqual(data["working"]["entries"][0]["source"], "task:orbit/1")
        self.assertEqual([f["text"] for f in data["long_term"]["items"]], ["First retained lesson", "Second retained lesson"])
        self.assertEqual(data["summary_source"], "role-description")

    def test_recall_memory_searches_both_layers(self) -> None:
        self.store.add_working_entry("tidal", text="Risk bound test passing")
        self.store.consolidate_memory("tidal", [], summary="Long-term trading risk contract rule")

        results = self.store.recall_memory("tidal", query="risk", limit=5)
        self.assertEqual(len(results), 2)
        scopes = {r["scope"] for r in results}
        self.assertEqual(scopes, {"working", "long_term"})

    def test_building_floor_layout(self) -> None:
        floors = self.store.list_floors()
        # 12 floors total: Beacon has 2 floors, plus 9 other projects (including Lumen), plus Chief Penthouse
        self.assertEqual(len(floors), 12)
        floor_ids = [f["id"] for f in floors]
        self.assertIn("beacon-outreach", floor_ids)
        self.assertIn("beacon-core", floor_ids)
        self.assertIn("harbor", floor_ids)
        self.assertIn("lumen", floor_ids)
        self.assertIn("chief-executive", floor_ids)

        outreach_floor = next(f for f in floors if f["id"] == "beacon-outreach")
        self.assertEqual(outreach_floor["worker_count"], 7)
        self.assertEqual(outreach_floor["project"], "beacon")

    def test_floor_daily_logs_and_recording(self) -> None:
        log = self.store.get_floor_log("harbor", "2026-10-13")
        self.assertEqual(log["floor_id"], "harbor")
        self.assertEqual(log["date"], "2026-10-13")
        self.assertEqual(log["summary_rich"], "")
        self.assertEqual(log["summary_eli14"], "")
        self.assertFalse(log["recorded"])
        self.assertEqual(log["highlights"], [])
        self.assertIsNone(log["updated_at"])

        # Update log
        updated = self.store.record_floor_log(
            "harbor",
            "2026-10-13",
            summary_rich="Rich floor log 1. Log 2. Log 3. Log 4. Log 5. Log 6.",
            summary_eli14="ELI14 log 1. 2. 3. 4. 5. 6. 7. 8. 9. 10.",
            highlights=["Deployed ontology update", "Passed read-only check"],
        )
        self.assertEqual(updated["highlights"][0], "Deployed ontology update")

        read_again = self.store.get_floor_log("harbor", "2026-10-13")
        self.assertTrue(read_again["recorded"])
        self.assertEqual(read_again["summary_rich"], "Rich floor log 1. Log 2. Log 3. Log 4. Log 5. Log 6.")
        available = self.store.list_floor_log_dates("harbor")
        self.assertIn("2026-10-13", available)


class FakeEnv:
    def get_json(self, url, headers=None, timeout=None):
        if url.endswith("/health"):
            return {"status": "healthy", "database": "connected"}
        if url.endswith("/v1/default/banks"):
            return {"banks": [
                {"bank_id": "harbor", "fact_count": 42, "last_document_at": "2026-10-13T12:00:00Z"},
                {"bank_id": "beacon", "fact_count": 14378, "last_document_at": "2026-10-13T12:00:00Z"},
            ]}
        if url.endswith("/version"):
            return {"api_version": "0.10.0"}
        if url.endswith("/stats"):
            return {"total_documents": 100}
        raise RuntimeError(f"unexpected url: {url}")


class TestOfficeMemoryAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.mkdtemp(prefix="office-api-test-")
        self.cfg = Config(
            root=self.temp_dir,
            memory_working_dir=str(Path(self.temp_dir) / "working"),
            memory_floors_dir=str(Path(self.temp_dir) / "floors"),
        )
        self.env = Env(http=FakeEnv().get_json)
        self.app = App(self.cfg, self.env)

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_get_office_memory_success_and_validation(self) -> None:
        code, body = self.app.dispatch("GET", "/office/memory", {"profile": "harbor"}, None)
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["profile"], "harbor")
        self.assertIn("summary_rich", body)
        self.assertIn("summary_eli14", body)
        self.assertIn("working", body)
        self.assertIn("long_term", body)

        # Missing profile
        code, err = self.app.dispatch("GET", "/office/memory", {}, None)
        self.assertEqual(code, 400)
        self.assertFalse(err["ok"])

        # Invalid profile pattern
        code, err = self.app.dispatch("GET", "/office/memory", {"profile": "invalid/profile"}, None)
        self.assertEqual(code, 400)

    def test_normalized_prefix_path(self) -> None:
        code, body = self.app.dispatch("GET", "/api/team/office/memory", {"profile": "chief"}, None)
        self.assertEqual(code, 200)
        self.assertEqual(body["profile"], "chief")

    def test_post_working_entry(self) -> None:
        code, res = self.app.dispatch(
            "POST",
            "/office/memory/working",
            {},
            {"profile": "harbor", "text": "Observed schema migration", "source": "task:t_1"},
        )
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(res["entry"]["text"], "Observed schema migration")

        # Verify reflected in GET
        code, mem = self.app.dispatch("GET", "/office/memory", {"profile": "harbor"}, None)
        self.assertEqual(code, 200)
        self.assertEqual(len(mem["working"]["entries"]), 1)

    def test_post_summaries_update(self) -> None:
        code, res = self.app.dispatch(
            "POST",
            "/office/memory/summaries",
            {},
            {"profile": "kiln", "summary_rich": "Rich test 1. 2. 3.", "summary_eli14": "ELI 1. 2. 3. 4. 5."},
        )
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])

        code, mem = self.app.dispatch("GET", "/office/memory", {"profile": "kiln"}, None)
        self.assertEqual(code, 200)
        self.assertEqual(mem["summary_rich"], "Rich test 1. 2. 3.")

    def test_consolidate_and_recall_endpoints(self) -> None:
        # Add entry
        self.app.dispatch(
            "POST",
            "/office/memory/working",
            {},
            {"profile": "anvil", "text": "Testing industrial furnace scheduling curve", "source": "task:anvil/1"},
        )
        # Consolidate
        code, cons = self.app.dispatch(
            "POST",
            "/office/memory/consolidate",
            {},
            {"profile": "anvil", "summary": "Furnace scheduling optimization calibrated", "entry_ids": []},
        )
        self.assertEqual(code, 200)
        self.assertTrue(cons["ok"])

        # Recall
        code, rec = self.app.dispatch("GET", "/office/memory/recall", {"profile": "anvil", "q": "furnace"}, None)
        self.assertEqual(code, 200)
        self.assertTrue(rec["ok"])
        self.assertGreaterEqual(len(rec["results"]), 1)

    def test_delete_working_entry_endpoint(self) -> None:
        code, res = self.app.dispatch(
            "POST",
            "/office/memory/working",
            {},
            {"profile": "orbit", "text": "Temporary note"},
        )
        entry_id = res["entry"]["id"]

        code, del_res = self.app.dispatch("DELETE", "/office/memory/working", {"profile": "orbit", "entry_id": entry_id}, None)
        self.assertEqual(code, 200)
        self.assertTrue(del_res["deleted"])

        code, del_all = self.app.dispatch("DELETE", "/office/memory/working", {"profile": "orbit", "all": "true"}, None)
        self.assertEqual(code, 200)
        self.assertTrue(del_all["cleared"])

    def test_floors_list_endpoint(self) -> None:
        code, res = self.app.dispatch("GET", "/office/floors", {}, None)
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["floors"]), 12)

    def test_floor_log_get_and_post(self) -> None:
        code, res = self.app.dispatch("GET", "/office/floors/beacon-core/log", {"date": "2026-10-13"}, None)
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(res["log"]["floor_id"], "beacon-core")
        self.assertEqual(res["log"]["date"], "2026-10-13")

        # POST update
        code, post_res = self.app.dispatch(
            "POST",
            "/office/floors/beacon-core/log",
            {},
            {
                "date": "2026-10-13",
                "summary_rich": "Floor log rich sentence 1. 2. 3. 4. 5. 6.",
                "summary_eli14": "Floor log ELI14 1. 2. 3. 4. 5. 6. 7. 8. 9. 10.",
                "highlights": ["Milestone A complete"],
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(post_res["ok"])
        self.assertEqual(post_res["log"]["highlights"], ["Milestone A complete"])

    def test_hindsight_failure_graceful_degradation(self) -> None:
        """When Hindsight is offline, office memory returns ok=True and working memory, with status=unavailable."""
        with patch.object(self.app, "section", return_value={"ok": False, "error": "connection refused"}):
            code, mem = self.app.dispatch("GET", "/office/memory", {"profile": "harbor"}, None)
            self.assertEqual(code, 200)
            self.assertTrue(mem["ok"])
            self.assertEqual(mem["long_term"]["status"], "unavailable")
            self.assertEqual(mem["long_term"]["error"], "connection refused")
            self.assertIn("working", mem)
            self.assertIn("summary_rich", mem)

    def test_office_overview_endpoint(self) -> None:
        """GET /office/overview returns company-wide rollup across floors and projects."""
        code, res = self.app.dispatch("GET", "/office/overview", {}, None)
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(res["total_floors"], 12)
        self.assertGreaterEqual(res["total_projects"], 9)
        self.assertGreaterEqual(res["total_workers"], 18)
        self.assertIn("tasks_total", res)
        self.assertIn("floors", res)
        for fl in res["floors"]:
            self.assertIn("id", fl)
            self.assertIn("status", fl)
            self.assertIn("worker_count", fl)

    def test_company_totals_count_each_project_task_once(self) -> None:
        tasks = [
            {"id": "outreach-1", "board": "beacon", "assignee": "investor", "status": "blocked"},
            {"id": "core-1", "board": "beacon", "assignee": "beacon", "status": "running"},
            {"id": "done-1", "board": "harbor", "assignee": "harbor", "status": "completed"},
            {"id": "new-1", "board": "harbor", "status": "todo"},
        ]
        def decisions(project):
            return 200, {"ok": True, "items": ([{"id": "d1", "answer": None}, {"id": "d2", "answer": {"choice": "yes"}}] if project == "beacon" else [])}
        with patch.object(self.app, "tasks", return_value={"ok": True, "tasks": tasks + tasks[:1]}), patch.object(self.app, "decisions", side_effect=decisions) as decision_call:
            code, data = self.app.dispatch("GET", "/api/team/office/overview", {}, None)
        self.assertEqual(code, 200)
        self.assertEqual(data["total_projects"], 10)
        self.assertEqual(data["tasks_total"], 4)
        self.assertEqual(data["tasks_open"], 3)
        self.assertEqual(data["tasks_running"], 1)
        self.assertEqual(data["tasks_blocked"], 1)
        self.assertEqual(data["pending_decisions_total"], 1)
        self.assertEqual(decision_call.call_count, 10)
        floors = {f["id"]: f for f in data["floors"]}
        self.assertEqual(floors["beacon-outreach"]["tasks_total"], 1)
        self.assertEqual(floors["beacon-core"]["tasks_total"], 1)
        self.assertEqual(floors["harbor"]["tasks_open"], 0)

    def test_company_unavailable_sources_remain_unknown(self) -> None:
        with patch.object(self.app, "tasks", return_value={"ok": False, "error": "offline"}), patch.object(self.app, "decisions", return_value=(404, {"ok": False})):
            _, data = self.app.dispatch("GET", "/office/overview", {}, None)
        self.assertTrue(data["degraded"])
        self.assertIsNone(data["tasks_total"])
        self.assertIsNone(data["pending_decisions_total"])
        self.assertTrue(all(f["status"] == "unknown" for f in data["floors"]))

    def test_missing_bank_is_unavailable_instead_of_invented_facts(self) -> None:
        with patch.object(self.app, "section", return_value={"ok": True, "banks": []}):
            _, data = self.app.dispatch("GET", "/office/memory", {"profile": "harbor"}, None)
        self.assertEqual(data["long_term"]["status"], "unavailable")
        self.assertIsNone(data["long_term"]["facts_count"])
        self.assertEqual(data["long_term"]["items"], [])


if __name__ == "__main__":
    unittest.main()
