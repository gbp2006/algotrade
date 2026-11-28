"""Библиотека роботов: шаблоны без счёта, развёртывание и варианты параметров.

./run.sh test
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from algo import robot_schedule  # noqa: E402
from algo import robot_templates as rt  # noqa: E402
from algo.robot_store import ConflictError, RobotStore, StoreError  # noqa: E402
from web import instances_api as ia  # noqa: E402
from web import library_api as la  # noqa: E402


class TestRobotTemplates(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = RobotStore(Path(self.tmp.name) / "robots.db")
        self.store.init_db()

    def _template(self, **overrides):
        data = {
            "id": "prostushka-master", "spec_id": "prostushka",
            "name": "Простушка · мастер", "instrument": "CNY",
            "params": {"ma_window": 200, "entry": "13:50"},
            "description": "Идея: тренд на открытии",
            "schedule": {"times": ["13:50"], "weekdays": [0, 1, 2, 3, 4]},
        }
        data.update(overrides)
        return self.store.create_template(data)

    def _instance(self, iid="p-base", account="paper-1"):
        return ia.create_view(self.store, {
            "id": iid, "spec_id": "prostushka", "instrument": "CNY",
            "name": "Простушка база", "mode": "paper", "account": account,
            "params": {"ma_window": 200, "entry": "13:50"},
        })

    def test_template_all_settings_and_description(self):
        t = self._template(capital=300000, exposure=2, max_qty=5,
                           pricing="marketable", mode="live",
                           trade_on_expiry=True)
        self.assertEqual(t["description"], "Идея: тренд на открытии")
        self.assertEqual(t["capital"], 300000)
        self.assertEqual(t["exposure"], 2)
        self.assertEqual(t["max_qty"], 5)
        self.assertEqual(t["pricing"], "marketable")
        self.assertEqual(t["mode"], "live")
        self.assertTrue(t["trade_on_expiry"])
        self.assertEqual(t["schedule"]["times"], ["13:50"])

    def test_update_template_version_and_conflict(self):
        self._template()
        updated = self.store.update_template(
            "prostushka-master", {"params": {"ma_window": 100}}, 1,
            reason="тест")
        self.assertEqual(updated["version"], 2)
        self.assertEqual(updated["params"]["ma_window"], 100)
        with self.assertRaises(ConflictError):
            self.store.update_template("prostushka-master", {"version": 1}, 1)

    def test_algorithm_description_override(self):
        self.assertEqual(self.store.get_algorithm_description("prostushka"), "")
        self.store.set_algorithm_description("prostushka", "Почему торгуем: тренд")
        specs = {s["id"]: s for s in la.specs_payload(self.store)}
        self.assertEqual(specs["prostushka"]["description"], "Почему торгуем: тренд")
        self.assertTrue(specs["prostushka"]["custom_description"])

    def test_from_instance_and_clone(self):
        inst = self._instance()
        self.store.upsert_job(robot_schedule.default_schedule(inst))
        data = rt.template_from_instance(inst, self.store, name="Простушка снимок")
        data["id"] = "prostushka-snapshot"
        self.store.create_template(data)
        snap = self.store.get_template("prostushka-snapshot")
        self.assertEqual(snap["source_instance_id"], "p-base")
        self.assertEqual(snap["schedule"]["times"], ["13:50"])
        clone = rt.clone_template(snap, "Простушка копия", self.store.get_template)
        clone["id"] = "prostushka-copy"
        self.store.create_template(clone)
        self.assertEqual(self.store.get_template("prostushka-copy")["origin_template_id"],
                         "prostushka-snapshot")

    def test_snapshot_drops_obsolete_params(self):
        inst = self._instance()
        inst["params"]["risk_vol"] = 0.02  # устаревший параметр после ADR 27.11
        data = rt.template_from_instance(inst, self.store)
        data["id"] = "prostushka-legacy"
        self.store.create_template(data)
        self.assertNotIn("risk_vol",
                         self.store.get_template("prostushka-legacy")["params"])

    def test_deploy_to_accounts_keeps_template_and_rewrites_schedule(self):
        self.store.create_account({"id": "paper-1", "mode": "TEST", "capital": 200000})
        self.store.create_account({"id": "paper-2", "mode": "TEST", "capital": 200000})
        self.store.create_account({"id": "2102993", "mode": "LIVE",
                                   "enabled": 1, "key_ref": "acc:2102993"})
        self._template()
        result = la.deploy_template("prostushka-master", {
            "accounts": ["paper-1", "paper-2", "2102993"]}, self.store)
        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["created"]), 3)
        self.assertEqual(self.store.get_template("prostushka-master")["name"],
                         "Простушка · мастер")
        by_account = {r["account"]: r for r in result["created"]}
        self.assertEqual(by_account["paper-1"]["status"], "active")
        self.assertEqual(by_account["2102993"]["status"], "paused")
        self.assertEqual(by_account["2102993"]["mode"], "live")
        for iid, row in by_account.items():
            job = robot_schedule.read_schedule(self.store, row)
            if row["mode"] == "paper":
                self.assertIn(iid, job["command"])
            else:
                self.assertEqual(job["command"], "./run.sh live-run")
            self.assertEqual(job["times"], ["13:50"])
        deployments = la.deployments("prostushka-master", self.store)
        self.assertEqual(len(deployments), 3)
        self.assertTrue(all(d["params_match"] for d in deployments))

    def test_drift_and_apply_same_account(self):
        self.store.create_account({"id": "paper-1", "mode": "TEST", "capital": 200000})
        self._template()
        la.deploy_template("prostushka-master", {"accounts": ["paper-1"]}, self.store)
        deployed = self.store.list_instances(template_id="prostushka-master")[0]
        ia.update_view(self.store, deployed["id"], {
            "version": deployed["version"], "params": {"ma_window": 50}})
        drifted = la.deployments("prostushka-master", self.store)[0]
        self.assertFalse(drifted["params_match"])
        applied = la.apply_template("prostushka-master", deployed["id"], self.store)
        self.assertEqual(applied["params"]["ma_window"], 200)
        self.assertEqual(applied["status"], "paused")
        self.assertTrue(la.deployments("prostushka-master", self.store)[0]["params_match"])

    def test_restore_param_version_on_same_instance(self):
        inst = self._instance()
        ia.update_view(self.store, inst["id"], {
            "version": inst["version"], "params": {"ma_window": 50},
            "reason": "эксперимент"})
        self.assertEqual(len(self.store.param_history(inst["id"])), 2)
        restored = ia.restore_version_view(self.store, inst["id"], 1)
        self.assertEqual(restored["params"]["ma_window"], 200)
        self.assertEqual(len(self.store.param_history(inst["id"])), 3)

    def test_template_delete_blocked_while_deployed(self):
        self.store.create_account({"id": "paper-1", "mode": "TEST", "capital": 200000})
        self._template()
        la.deploy_template("prostushka-master", {"accounts": ["paper-1"]}, self.store)
        with self.assertRaises(StoreError):
            self.store.delete_template("prostushka-master")


if __name__ == "__main__":
    unittest.main()
