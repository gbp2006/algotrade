"""Безопасное переименование робота: ссылки, задания и история. ./run.sh test"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo.robot_store import RobotStore, StoreError  # noqa: E402
from web import instances_api as api  # noqa: E402


class TestInstanceRename(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = RobotStore(Path(self.tmp.name) / "robots.db")
        self.store.init_db()
        self.store.create_instance({
            "id": "old-robot", "spec_id": "prostushka", "instrument": "CNY",
            "params": {"ma_window": 200}, "mode": "live", "status": "paused",
            "note": "Старое имя", "description": "Подробное описание",
        })
        self.store.set_runtime("old-robot", {"symbol": "CNY", "position": -2})
        self.store.add_decision("old-robot", "2026-11-29", "13:50:00",
                                "CNYRUBF@RTSX", -1, 12.3)
        self.store.upsert_job({
            "id": "inst:old-robot:schedule", "owner": "old-robot",
            "command": "./run.sh live-run --config old-robot",
            "times": ["13:50"], "note": "задание old-robot", "enabled": True,
        })
        with self.store._conn() as c:
            c.execute("INSERT INTO scheduler_runs(job_id,slot,status) VALUES (?,?,?)",
                      ("inst:old-robot:schedule", "2026-11-29 13:50", "ok"))

    def test_rename_moves_all_links_and_keeps_trading_state(self):
        result = self.store.rename_instance(
            "old-robot", "new-robot", note="Новое имя")
        self.assertEqual(result["id"], "new-robot")
        self.assertEqual(result["note"], "Новое имя")
        self.assertEqual(result["status"], "paused")
        self.assertEqual(result["version"], 2)
        self.assertIsNone(self.store.get_instance("old-robot"))
        self.assertEqual(self.store.get_runtime("new-robot")["position"], -2)
        self.assertEqual(len(self.store.list_decisions("new-robot")), 1)
        self.assertEqual(len(self.store.param_history("new-robot")), 2)
        jobs = self.store.list_jobs(owner="new-robot")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["id"], "inst:new-robot:schedule")
        self.assertEqual(jobs[0]["enabled"], 1)
        self.assertIn("--config new-robot", jobs[0]["command"])
        with self.store._conn() as c:
            runs = c.execute("SELECT job_id FROM scheduler_runs").fetchall()
            self.assertEqual([r[0] for r in runs], ["inst:new-robot:schedule"])
        actions = [e["action"] for e in self.store.history("new-robot")]
        self.assertIn("rename", actions)

    def test_rename_is_idempotent_and_validates_target(self):
        self.store.rename_instance("old-robot", "new-robot")
        self.assertEqual(self.store.rename_instance("new-robot", "new-robot")["id"],
                         "new-robot")
        self.store.create_instance({
            "id": "taken", "spec_id": "prostushka", "mode": "paper", "status": "draft",
        })
        with self.assertRaises(StoreError):
            self.store.rename_instance("new-robot", "taken")
        with self.assertRaises(StoreError):
            self.store.rename_instance("new-robot", "КлФ-2102993")
        self.assertIsNotNone(self.store.get_instance("new-robot"))

    def test_api_rename_preserves_status_and_skips_pause(self):
        with mock.patch.object(api, "rename_history", return_value={"csv": 0, "db": 0, "state": 0}), \
             mock.patch.object(api, "_auth_path", return_value=Path(self.tmp.name) / "auth.json"):
            result = api.update_view(self.store, "old-robot", {
                "version": 1, "new_id": "new-robot", "note": "Новое имя",
            })
        self.assertEqual(result["id"], "new-robot")
        self.assertEqual(result["status"], "paused")
        self.assertIsNone(self.store.get_instance("old-robot"))


if __name__ == "__main__":
    unittest.main()
