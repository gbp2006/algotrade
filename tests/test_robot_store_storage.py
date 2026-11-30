"""Режим БД роботов и индексы под запросы панели. ./run.sh test"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo.robot_store import RobotStore, StoreError  # noqa: E402


class TestRobotStoreStorage(unittest.TestCase):
    def test_wal_busy_timeout_and_indexes(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "robots.db"
            store = RobotStore(db)
            store.init_db()
            with store._conn() as c:
                mode = c.execute("PRAGMA journal_mode").fetchone()[0]
                names = {r[1] for r in c.execute("PRAGMA index_list(param_versions)")}
                all_idx = {r[0] for r in c.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'")}
                timeout = c.execute("PRAGMA busy_timeout").fetchone()[0]
            self.assertEqual(mode, "wal")
            self.assertIn("ux_param_versions", names)
            for name in ("idx_instance_events_inst", "idx_scheduler_runs_status",
                         "idx_runtime_updated"):
                self.assertIn(name, all_idx)
            self.assertGreaterEqual(timeout, 3000)

    def test_migration_adds_columns_without_losing_data(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "old.db"
            with sqlite3.connect(db) as c:
                c.execute("CREATE TABLE instances (id TEXT PRIMARY KEY, spec_id TEXT, "
                          "instrument TEXT, params_json TEXT, mode TEXT, status TEXT, "
                          "account TEXT, pricing TEXT, capital REAL, exposure REAL, "
                          "max_qty INTEGER, trade_on_expiry INTEGER DEFAULT 0, "
                          "version INTEGER DEFAULT 1, note TEXT, "
                          "created_at TEXT, updated_at TEXT)")
                c.execute("INSERT INTO instances (id,spec_id,instrument,params_json,mode,status) "
                          "VALUES ('old','prostushka','CNY','{}','paper','active')")
                c.execute("CREATE TABLE accounts (id TEXT PRIMARY KEY, label TEXT, "
                          "capital REAL, max_exposure REAL)")
            store = RobotStore(db)
            store.init_db()
            with sqlite3.connect(db) as c:
                cols = {r[1] for r in c.execute("PRAGMA table_info(instances)")}
                acols = {r[1] for r in c.execute("PRAGMA table_info(accounts)")}
                kept = c.execute("SELECT id,status FROM instances").fetchone()
            self.assertIn("key_ref", cols)
            self.assertIn("source_config", cols)
            self.assertIn("key_ref", acols)
            self.assertIn("trading_code", acols)
            self.assertEqual(tuple(kept), ("old", "active"))

    def test_description_is_editable_without_status_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            store.create_instance({
                "id": "d-1", "spec_id": "prostushka", "mode": "paper",
                "status": "draft", "note": "Коротко",
                "description": "Подробная идея робота",
            })
            row = store.get_instance("d-1")
            self.assertEqual(row["note"], "Коротко")
            self.assertEqual(row["description"], "Подробная идея робота")
            updated = store.update_instance(
                "d-1", {"description": "Новая идея"}, row["version"])
            self.assertEqual(updated["description"], "Новая идея")
            self.assertEqual(updated["status"], "draft")

    def test_live_robot_requires_enabled_live_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            store.create_account({"id": "paper-v", "mode": "TEST"})
            with self.assertRaisesRegex(StoreError, "виртуальный или выключен"):
                store.create_instance({
                    "id": "v-1", "spec_id": "prostushka", "mode": "live",
                    "status": "active", "account": "paper-v",
                    "pricing": "marketable",
                })
            store.create_account({"id": "real-1", "mode": "LIVE"})
            store.create_instance({
                "id": "r-1", "spec_id": "prostushka", "mode": "live",
                "status": "active", "account": "real-1", "pricing": "marketable",
            })
            with self.assertRaisesRegex(StoreError, "активных боевых роботов"):
                store.update_account("real-1", {"mode": "TEST"})

    def test_init_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "robots.db"
            store = RobotStore(db)
            store.init_db()
            store.init_db()
            with sqlite3.connect(db) as c:
                n = c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='index' "
                              "AND name LIKE 'ux_%'").fetchone()[0]
            self.assertEqual(n, 1)

    def test_decision_links_signal_to_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            signal_id, inserted = store.add_decision(
                "r-1", "2026-11-30", "13:50", "CNYRUBF@RTSX", 1, 12.345,
                "close 12.345 vs MA3 12.3360", signal_id="sig-1",
                params_version=4, inputs={"ma": 12.336, "close": 12.345},
                status="noop")
            self.assertTrue(inserted)
            self.assertEqual(signal_id, "sig-1")
            self.assertFalse(store.link_decision("", "cid-1", "sent"))
            self.assertTrue(store.link_decision(
                "sig-1", "cid-1", "sent", "заявка отправлена"))
            self.assertFalse(store.link_decision("sig-1", "", "noop"))
            self.assertFalse(store.link_decision("sig-1", "", "skipped"))
            self.assertFalse(store.link_decision("sig-1", "cid-1", "duplicate"))
            row = store.list_decisions("r-1")[0]
            self.assertEqual(row["signal_id"], "sig-1")
            self.assertEqual(row["client_id"], "cid-1")
            self.assertEqual(row["status"], "sent")
            self.assertEqual(row["params_version"], 4)
            self.assertIn("ma", row["inputs_json"])

    def test_legacy_decision_gets_signal_id_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            args = ("r-1", "2026-11-30", "13:50", "CNYRUBF@RTSX", 1, 12.345)
            self.assertEqual(store.add_decision(*args), ("", True))
            self.assertEqual(store.add_decision(*args, signal_id="sig-1"), ("sig-1", False))
            self.assertEqual(store.add_decision(*args, signal_id="sig-2"), ("sig-1", False))


if __name__ == "__main__":
    unittest.main()
