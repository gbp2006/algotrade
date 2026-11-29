"""Идемпотентная миграция Библиотеки: связи шаблонов и параметры под SPEC.

./run.sh test
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo import robot_templates as rt  # noqa: E402
from algo.robot_store import RobotStore  # noqa: E402
from web import library_api as la  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "migrate_library", ROOT / "scripts" / "99_migrate_library.py")
migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migration)


class TestLibraryMigration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "robots.db"
        self.store = RobotStore(self.db)
        self.store.init_db()
        self.store.create_template({
            "id": "money", "spec_id": "money_market", "name": "Фонд",
            "params": {"symbol": "FMMM@MISX", "max_quote_age_sec": 3600},
            "source_instance_id": "fund",
        })
        self.store.create_account({"id": "A1", "mode": "LIVE", "enabled": 1,
                                   "key_ref": "acc:A1"})
        self.store.create_instance({
            "id": "fund", "spec_id": "money_market", "instrument": "CASH",
            "name": "Фонд", "mode": "live", "account": "A1", "status": "active",
            "pricing": "marketable",
            "params": {"symbol": "FMMM@MISX", "max_quote_age_sec": 3600},
        })
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE robot_templates SET params_json=? WHERE id=?",
                      (json.dumps({"symbol": "FMMM@MISX", "max_exposure": 1.0,
                                   "reserve_abs": 20000}), "money"))
            c.execute("UPDATE instances SET params_json=? WHERE id=?",
                      (json.dumps({"symbol": "FMMM@MISX", "max_exposure": 1.0,
                                   "min_trade": 5000}), "fund"))

    def test_migration_links_legacy_and_cleans_params(self):
        counts = migration.migrate(self.db)
        self.assertEqual(counts, {"params": 2, "links": 1})

        template = self.store.get_template("money")
        instance = self.store.get_instance("fund")
        self.assertNotIn("max_exposure", template["params"])
        self.assertNotIn("reserve_abs", template["params"])
        self.assertNotIn("max_exposure", instance["params"])
        self.assertNotIn("min_trade", instance["params"])
        self.assertEqual(instance["template_id"], "money")
        self.assertEqual(instance["status"], "active")
        self.assertEqual(len(la.deployments("money", self.store)), 1)

        clone = rt.clone_template(template, "Копия", self.store.get_template)
        self.store.create_template(clone)
        self.assertNotIn("max_exposure", self.store.get_template(clone["id"])["params"])

    def test_second_run_changes_nothing(self):
        migration.migrate(self.db)
        self.assertEqual(migration.migrate(self.db),
                         {"params": 0, "links": 0})


if __name__ == "__main__":
    unittest.main()
