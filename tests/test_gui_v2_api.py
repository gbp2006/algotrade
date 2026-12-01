"""Тесты новых API GUI v2: архив, аналитика счетов, единый лог."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from algo.robot_store import RobotStore, StoreError  # noqa: E402
from algo.strategy_descriptions import describe  # noqa: E402
from web import instances_api as ia  # noqa: E402


class TestGuiV2Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = RobotStore(Path(self.tmp.name) / "robots.db")
        self.store.init_db()
        self.store.create_instance({
            "id": "old-bot", "spec_id": "prostushka", "mode": "paper",
            "status": "active", "instrument": "CNY", "params": {},
        })

    def test_archive_only_decommissioned(self):
        self.assertEqual(ia.archive_list(self.store), [])
        self.store.set_status("old-bot", "archived")
        items = ia.archive_list(self.store)
        self.assertEqual([x["id"] for x in items], ["old-bot"])
        self.assertEqual(items[0]["mode"], "paper")
        self.assertEqual(items[0]["status"], "archived")

    def test_archive_disables_all_jobs_and_preserves_schedule(self):
        for job_id, owner in (("primary", "old-bot"), ("secondary", "old-bot"),
                              ("unrelated", "system")):
            self.store.upsert_job({
                "id": job_id, "owner": owner, "command": "./run.sh test",
                "times": ["13:50"], "enabled": True,
            })

        self.assertEqual(ia.action_view(self.store, "old-bot", "archive")["status"],
                         "archived")
        jobs = self.store.list_jobs(owner="old-bot")
        self.assertEqual([job["enabled"] for job in jobs], [False, False])
        self.assertEqual([job["times"] for job in jobs], [["13:50"], ["13:50"]])
        self.assertFalse(self.store.upsert_job({**jobs[0], "enabled": True})["enabled"])
        self.assertEqual([job["id"] for job in self.store.list_jobs(enabled_only=True)],
                         ["unrelated"])

    def test_scheduler_cannot_claim_cached_job_after_archive(self):
        self.store.upsert_job({
            "id": "primary", "owner": "old-bot", "command": "./run.sh test",
            "times": ["13:50"], "enabled": True,
        })
        job = self.store.list_jobs(enabled_only=True)[0]
        first_slot = "2026-12-01 13:50"
        self.assertIsNotNone(self.store.claim_run(job["id"], first_slot))
        self.assertIsNone(self.store.claim_run(job["id"], first_slot))

        ia.action_view(self.store, "old-bot", "archive")

        self.assertIsNone(self.store.claim_run(job["id"], "2026-12-02 13:50"))
        self.assertEqual([run["slot"] for run in self.store.list_runs()], [first_slot])

    def test_account_analytics_has_no_virtual_contour(self):
        self.store.set_runtime("old-bot", {"position": 3, "equity": 203000})
        data = ia.account_analytics(self.store)
        self.assertEqual(data["real"], [])
        # Поле сохранено для совместимости, но бумажного контура больше нет.
        self.assertEqual(data["virtual"], [])

    def test_logs_aggregate_has_instance_events(self):
        entries = ia.logs_aggregate(self.store)
        self.assertTrue(any(x["source"] == "instances" and "old-bot" in x["text"]
                            for x in entries))
        feed = self.store.events_feed(limit=5)
        self.assertTrue(any(x["instance_id"] == "old-bot" for x in feed))

    def test_analytics_cache_and_invalidation(self):
        ia._analytics_cache = None
        self.addCleanup(lambda: setattr(ia, "_analytics_cache", None))
        first = ia.cached_analytics(self.store)
        self.assertIs(ia.cached_analytics(self.store), first)
        ia.invalidate_analytics()
        self.assertIsNone(ia._analytics_cache)

    def test_descriptions_in_api(self):
        specs = {s["id"]: s for s in ia.specs_view()}
        self.assertIn("SMA", specs["prostushka"]["about"])
        self.assertIn("репер", specs["universal"]["about"])
        rows = ia.instances_view(self.store)
        self.assertEqual(rows[0]["about"], describe("prostushka"))
        self.assertEqual(rows[0]["description"], rows[0].get("note") or "")

    def test_delete_only_archived_paper(self):
        with self.assertRaises(StoreError):
            self.store.delete_instance("old-bot")  # active
        self.store.set_status("old-bot", "archived")
        self.assertEqual(self.store.delete_instance("old-bot")["deleted"],
                         "old-bot")
        self.assertIsNone(self.store.get_instance("old-bot"))
        self.assertEqual(ia.archive_list(self.store), [])

    def test_live_cannot_be_deleted(self):
        self.store.create_instance({
            "id": "live-x", "spec_id": "prostushka", "mode": "live",
            "status": "draft", "account": "A1", "instrument": "CNY",
            "params": {},
        })
        with self.assertRaises(StoreError):
            self.store.delete_instance("live-x")


if __name__ == "__main__":
    unittest.main()
