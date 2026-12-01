"""Тесты API управления инстансами (без HTTP-клиента). ./run.sh test"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import HTTPException  # noqa: E402

from algo.robot_store import RobotStore  # noqa: E402
from web import app as web_app  # noqa: E402
from web import instances_api as api  # noqa: E402
from web import market_history_api  # noqa: E402


class TestApiViews(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = RobotStore(Path(self.tmp.name) / "robots.db")
        self.store.init_db()

    def test_specs(self):
        specs = api.specs_view()
        self.assertTrue(any(s["id"] == "prostushka" for s in specs))
        self.assertIn("ma_window", specs[0]["schema"])

    def test_instance_market_symbol_uses_the_collector_registry(self):
        fixed = {"mode": "live", "status": "active", "spec_id": "prostushka"}
        rows = [
            dict(fixed, id="cny", instrument="CNY"),
            dict(fixed, id="si", instrument="Si"),
            dict(fixed, id="paper", mode="paper", instrument="CNY"),
            dict(fixed, id="archive", status="archived", instrument="Si"),
            dict(fixed, id="fund", spec_id="money_market", instrument="CNY"),
            dict(fixed, id="unknown", instrument="UNKNOWN"),
            dict(fixed, id="unavailable", instrument="RTS"),
        ]
        store = mock.Mock(spec=RobotStore)
        store.list_instances.side_effect = lambda mode=None, status=None: [
            row for row in rows if mode is None or row["mode"] == mode
        ]

        def resolve(inst, day):
            if inst.code == "RTS":
                raise RuntimeError("нет активного контракта")
            return {"CNY": "CNYRUBF@RTSX", "Si": "SiZ6@RTSX"}[inst.code]

        with (
            mock.patch.object(market_history_api, "_robot_symbols", (None, {})),
            mock.patch.object(market_history_api, "front_symbol", side_effect=resolve) as front,
            mock.patch.object(market_history_api.market_history, "add") as add,
            self.assertLogs(market_history_api.LOG, level="ERROR"),
        ):
            self.assertIsNone(api.instances_view(store)[0]["market_symbol"])
            self.assertTrue(market_history_api.seed(store, {"CNYRUBF@RTSX"}))
            add.assert_called_once_with("SiZ6@RTSX", "USD/RUB фьючерс")
            result = {row["id"]: row["market_symbol"] for row in api.instances_view(store)}
            self.assertEqual(front.call_count, 3)
            self.assertEqual(result, {
                "cny": "CNYRUBF@RTSX", "si": "SiZ6@RTSX", "paper": None,
                "archive": None, "fund": None, "unknown": None, "unavailable": None,
            })

    def test_single_source_of_strategy_names(self):
        from algo import strategy_descriptions as sd
        self.assertEqual(sd.name("prostushka"), "Простушка")
        self.assertEqual(sd.name("unknown"), "unknown")
        specs = {s["id"]: s for s in api.specs_view()}
        self.assertEqual(specs["donchian"]["title"], "Donchian 20/10")
        api.create_view(self.store, {"id": "name-1", "spec_id": "prostushka",
                                     "instrument": "CNY", "mode": "paper"})
        row = api.instances_view(self.store)[0]
        self.assertEqual(row["strategy_name"], "Простушка")
        self.assertTrue(row["about"].startswith("Простушка"))

    def test_refresh_account_returns_fresh_equity(self):
        api.create_account({"id": "2102993", "mode": "LIVE",
                            "key_ref": "acc:2102993"}, self.store)
        outcome = api.account_poller.PollOutcome("2102993", True, equity=49_940.82)
        with mock.patch.object(api.account_poller, "sync_accounts",
                               return_value=[outcome]):
            result = api.refresh_account("2102993", self.store)
        self.assertTrue(result["ok"])
        self.assertEqual(result["equity"], 49_940.82)

    def test_patch_attaches_already_saved_key_ref(self):
        """Ключ из /api/keys должен привязываться к счёту, а не отбрасываться."""
        api.create_account({"id": "2115213", "mode": "LIVE"}, self.store)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "auth.json"
            with mock.patch.object(api, "_auth_path", return_value=path):
                api._write_key("acc:2115213", "tapi_sk_тест")
                api.update_account("2115213", {"key_ref": "acc:2115213"}, self.store)
        acc = self.store.get_account("2115213")
        self.assertEqual(acc["key_ref"], "acc:2115213")

    def test_refresh_adopts_saved_key_when_account_has_no_ref(self):
        api.create_account({"id": "2115213", "mode": "LIVE"}, self.store)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "auth.json"
            with mock.patch.object(api, "_auth_path", return_value=path):
                api._write_key("acc:2115213", "tapi_sk_тест")
                outcome = api.account_poller.PollOutcome("2115213", True, equity=20_000)
                with mock.patch.object(api.account_poller, "sync_accounts",
                                       return_value=[outcome]):
                    result = api.refresh_account("2115213", self.store)
        self.assertTrue(result["ok"])
        self.assertEqual(self.store.get_account("2115213")["key_ref"], "acc:2115213")

    def test_account_id_can_be_renamed_with_all_references(self):
        created = api.create_account({
            "id": "КлФ-2115210", "mode": "LIVE",
        }, self.store)
        self.store.create_instance({
            "id": "r-on-acc", "spec_id": "prostushka", "mode": "paper",
            "status": "active", "account": created["id"],
        })
        self.store.update_account("2115210", {"key_ref": "acc:2115210"})
        path = Path(self.tmp.name) / "auth.json"
        with mock.patch.object(api, "_auth_path", return_value=path):
            api._write_key("acc:2115210", "tapi_sk_тест")
            api.update_account("2115210", {
                "new_id": "КлФ-2115211", "label": "Новый счёт",
            }, self.store)
            data = __import__("json").loads(path.read_text(encoding="utf-8"))
        self.assertNotIn("2115210", [a["id"] for a in api.accounts(self.store)])
        updated = self.store.get_account("2115211")
        self.assertEqual(updated["label"], "Новый счёт")
        self.assertEqual(updated["key_ref"], "acc:2115211")
        self.assertEqual(self.store.get_instance("r-on-acc")["account"], "2115211")
        self.assertIn("acc:2115211", data["finam"])
        self.assertNotIn("acc:2115210", data["finam"])

    def test_account_id_keeps_only_digits_for_broker(self):
        created = api.create_account({
            "id": "КлФ-2115210", "label": "КлФ-2115210", "mode": "LIVE",
        }, self.store)
        self.assertEqual(created["id"], "2115210")
        acc = self.store.get_account("2115210")
        self.assertEqual(acc["label"], "КлФ-2115210")

    def test_create_account_writes_key_before_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "auth.json"
            with mock.patch.object(api, "_auth_path", return_value=path):
                created = api.create_account({
                    "id": "счёт (live)", "mode": "LIVE",
                    "key_ref": "tapi_sk_тестовый",
                }, self.store)
            acc = self.store.get_account(created["id"])
            self.assertEqual(acc["key_ref"], "acc:счёт (live)")
            data = __import__("json").loads(path.read_text(encoding="utf-8"))
            self.assertIn("acc:счёт (live)", data["finam"])

    def test_duplicate_account_conflict_does_not_overwrite_key(self):
        api.create_account({"id": "КлФ-2115210", "mode": "LIVE",
                            "key_ref": "acc:2115210"}, self.store)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "auth.json"
            with mock.patch.object(api, "_auth_path", return_value=path):
                api._write_key("acc:2115210", "tapi_sk_старый")
                with self.assertRaises(HTTPException) as ctx:
                    api.create_account({"id": "2115210", "mode": "LIVE",
                                        "key_ref": "tapi_sk_новый"}, self.store)
            self.assertEqual(ctx.exception.status_code, 409)
            self.assertIn("уже добавлен", str(ctx.exception.detail))
            data = __import__("json").loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["finam"]["acc:2115210"], "tapi_sk_старый")

    def test_key_ref_allows_robot_name_with_brackets(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "auth.json"
            with mock.patch.object(api, "_auth_path", return_value=path):
                api._write_key("acc:Дневной канал (cb-day)", "tapi_sk_тест")
                ref = api._write_key("acc:Простушка база", "tapi_sk_тест2")
            data = __import__("json").loads(path.read_text(encoding="utf-8"))
            self.assertEqual(ref, "acc:Простушка база")
            self.assertIn("acc:Дневной канал (cb-day)", data["finam"])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_description_is_returned_not_overwritten_by_name(self):
        api.create_view(self.store, {
            "id": "desc-1", "spec_id": "prostushka", "mode": "paper",
            "note": "Коротко", "description": "Подробная идея робота",
        })
        row = api.instances_view(self.store)[0]
        self.assertEqual(row["note"], "Коротко")
        self.assertEqual(row["description"], "Подробная идея робота")

    def test_repeated_start_is_idempotent(self):
        api.create_view(self.store, {"id": "p-repeat", "spec_id": "prostushka",
                                     "mode": "paper"})
        api.action_view(self.store, "p-repeat", "start")
        again = api.action_view(self.store, "p-repeat", "start")
        self.assertEqual(again["status"], "active")

    def test_start_live_without_pricing_uses_param_default(self):
        self.store.create_account({"id": "2102993", "mode": "LIVE"})
        api.create_view(self.store, {
            "id": "fund-api", "spec_id": "money_market", "mode": "live",
            "account": "2102993", "params": {},
        })
        started = api.action_view(self.store, "fund-api", "start")
        self.assertEqual(started["status"], "active")
        self.assertEqual(started["pricing"], "marketable")

    def test_create_list_action_history(self):
        created = api.create_view(self.store, {
            "id": "p-api", "spec_id": "prostushka", "instrument": "CNY",
            "params": {"ma_window": 55}, "mode": "paper",
        })
        self.assertEqual(created["status"], "draft")
        rows = api.instances_view(self.store, mode="paper")
        self.assertEqual([r["id"] for r in rows], ["p-api"])
        api.action_view(self.store, "p-api", "start")
        api.action_view(self.store, "p-api", "pause")
        self.assertEqual(self.store.get_instance("p-api")["status"], "paused")
        self.assertGreaterEqual(len(api.history_view(self.store, "p-api")), 3)

    def test_update_with_version(self):
        created = api.create_view(self.store, {
            "id": "p-api", "spec_id": "prostushka", "mode": "paper"})
        upd = api.update_view(self.store, "p-api",
                              {"version": created["version"],
                               "params": {"ma_window": 77}, "reason": "тест"})
        self.assertEqual(upd["params"]["ma_window"], 77)
        self.assertEqual(upd["version"], 2)

    def test_archive_includes_stopped(self):
        created = api.create_view(self.store, {"id": "stopped-1", "spec_id": "prostushka",
                                               "instrument": "CNY", "mode": "paper"})
        api.action_view(self.store, "stopped-1", "start")
        self.store.set_status("stopped-1", "stopping", "тест")
        api.action_view(self.store, "stopped-1", "stop")
        self.assertEqual(created["status"], "draft")
        self.assertIn("stopped-1", [x["id"] for x in api.archive_list(self.store)])

    def test_delete_paper_draft(self):
        api.create_view(self.store, {"id": "draft-1", "spec_id": "prostushka",
                                     "instrument": "CNY", "mode": "paper"})
        self.assertIsNotNone(api.delete_instance("draft-1", store=self.store))
        self.assertIsNone(self.store.get_instance("draft-1"))

    def test_analytics_cache_ttl_and_invalidation(self):
        api.invalidate_analytics()
        with mock.patch.object(api, "account_analytics",
                               side_effect=lambda store: {"n": 1}) as fake:
            first = api.cached_analytics(self.store)
            second = api.cached_analytics(self.store)
            self.assertEqual((first, second), ({"n": 1}, {"n": 1}))
            self.assertEqual(fake.call_count, 1)
            api.invalidate_analytics()
            api.cached_analytics(self.store)
            self.assertEqual(fake.call_count, 2)

    def test_real_account_analytics_hides_secret(self):
        self.store.create_account({"id": "acc-1", "label": "Тест", "capital": 100000,
                                "max_exposure": 1.0, "key_ref": "acc:acc-1"})
        class Broker:
            def __init__(self, *a, **k): pass
            def account(self, acc):
                return {"equity": {"value": "123456"},
                        "cash": {"value": "50000"},
                        "unrealized_profit": {"value": "15"},
                        "positions": [{"symbol": "CNYRUBF@RTSX",
                                       "quantity": {"value": "-2"},
                                       "average_price": {"value": "12.300"},
                                       "current_price": {"value": "12.338"},
                                       "daily_pnl": {"value": "7"},
                                       "unrealized_pnl": {"value": "15"}}]}
        with mock.patch.object(api, "FinamBroker", Broker), \
             mock.patch.object(api, "resolve_secret", lambda ref: "super-secret"):
            data = api.account_analytics(self.store)
        row = data["real"][0]
        self.assertEqual(row["equity"], 123456.0)
        self.assertEqual(row["cash"], 50000.0)
        self.assertEqual(row["unrealized_profit"], 15.0)
        pos = row["positions"][0]
        self.assertEqual(pos["qty"], -2.0)
        self.assertEqual(pos["price"], 12.338)
        self.assertEqual(pos["avg_price"], 12.3)
        self.assertEqual(pos["daily_pnl"], 7.0)
        self.assertEqual(pos["value"], 2 * 12.338 * 1000)
        self.assertEqual(row["status"], "ok")
        self.assertNotIn("super-secret", str(data))
        self.assertNotIn("key_ref", str(data))

    def test_mutations_invalidate_analytics(self):
        created = api.create({"id": "p-cache", "spec_id": "prostushka",
                              "instrument": "CNY", "mode": "paper"}, store=self.store)
        with mock.patch.object(api, "invalidate_analytics") as inv:
            api.update("p-cache", {"version": created["version"],
                                   "params": {"ma_window": 77}}, store=self.store)
            api.action("p-cache", "start", store=self.store)
            api.action("p-cache", "pause", store=self.store)
            api.action("p-cache", "archive", store=self.store)
            api.delete_instance("p-cache", store=self.store)
        self.assertEqual(inv.call_count, 5)

    def test_brokers_list(self):
        self.assertIn("finam", [b["name"] for b in api.brokers()])

    def test_generated_id_from_name(self):
        payload = {"name": "База на юане", "spec_id": "prostushka",
                   "instrument": "CNY", "mode": "paper"}
        first = api.create_view(self.store, payload)
        self.assertEqual(first["id"], "baza-na-yuane")
        self.assertEqual(first["note"], "База на юане")
        second = api.create_view(self.store, payload)
        self.assertEqual(second["id"], "baza-na-yuane-2")

    def test_account_lifecycle(self):
        created = api.create_account(
            {"id": "paper-2", "label": "Второй виртуальный", "mode": "TEST",
             "capital": 200_000}, self.store)
        self.assertEqual(created["id"], "paper-2")
        acc = next(a for a in api.accounts(self.store) if a["id"] == "paper-2")
        self.assertEqual(acc["mode"], "TEST")
        self.assertEqual(acc["capital"], 200_000)
        self.assertEqual(acc["enabled"], 1)

        api.update_account("paper-2", {"label": "Переименован",
                                       "enabled": False}, self.store)
        acc = next(a for a in api.accounts(self.store) if a["id"] == "paper-2")
        self.assertEqual(acc["label"], "Переименован")
        self.assertEqual(acc["enabled"], 0)

        self.assertEqual(api.delete_account("paper-2", self.store)["deleted"], True)
        self.assertNotIn("paper-2", [a["id"] for a in api.accounts(self.store)])

    def test_account_delete_guarded_by_robots(self):
        api.create_account({"id": "acc-1", "label": "Счёт", "mode": "TEST"}, self.store)
        api.create_view(self.store, {"id": "r-1", "spec_id": "prostushka",
                                     "instrument": "CNY", "mode": "paper",
                                     "account": "acc-1"})
        with self.assertRaises(Exception) as ctx:
            api.delete_account("acc-1", self.store)
        self.assertIn("робот", str(ctx.exception))
        self.assertIn("acc-1", [a["id"] for a in api.accounts(self.store)])

    def test_analytics_skips_local_test_accounts(self):
        api.create_account({"id": "paper-x", "label": "Локальный", "mode": "TEST",
                            "capital": 200_000}, self.store)
        self.store.create_instance({"id": "x", "spec_id": "prostushka",
                                    "instrument": "CNY", "mode": "paper",
                                    "account": "paper-x", "capital": 200_000})
        data = api.account_analytics(self.store)
        self.assertEqual(data["real"], [])
        self.assertEqual(data["virtual"], [])

    def test_create_instance_keeps_algorithm_params(self):
        inst = api.create_view(self.store, {
            "id": "with-params", "spec_id": "prostushka", "instrument": "CNY",
            "mode": "paper", "params": {"ma_window": 48, "entry": "13:50"},
        })
        self.assertEqual(inst["params"]["ma_window"], 48)
        self.assertEqual(inst["params"]["entry"], "13:50")

    def test_api_exposes_source_config_of_live_robot(self):
        api.create_account({"id": "live-acc", "label": "Бой", "capital": 50_000},
                           self.store)
        api.create_view(self.store, {
            "id": "live-1", "spec_id": "prostushka", "instrument": "CNY",
            "mode": "live", "account": "live-acc", "pricing": "marketable",
            "source_config": "p-base",
            "params": {"ma_window": 200, "entry": "13:50"},
        })
        row = api.instances_view(self.store, "live")[0]
        self.assertEqual(row["source_config"], "p-base")

    def test_generated_id_fallback(self):
        inst = api.create_view(self.store, {"spec_id": "prostushka",
                                            "instrument": "CNY", "mode": "paper"})
        self.assertEqual(inst["id"], "prostushka-cny")

    def test_form_uses_name_and_toggles(self):
        path = (Path(__file__).resolve().parent.parent / "webui" / "src"
                / "sections" / "Robots.tsx")
        if not path.exists():
            self.skipTest("исходники UI не входят в whitelist деплоя WSL")
        src = path.read_text(encoding="utf-8")
        self.assertIn("Мои роботы", src)
        self.assertNotIn("Прогон сейчас", src)  # ручного запуска нет
        schedule_panel = src.split('<TabPanel value="schedule">', 1)[1].split("</TabPanel>", 1)[0]
        self.assertNotIn("Повторить", schedule_panel)  # реплей торговых запусков удалён
        self.assertIn("сигнал:", src)  # живой робот показывает источник сигнала
        self.assertNotIn("Проверить бой", src)
        self.assertNotIn("dry-run", src)
        self.assertNotIn("register('id')", src)

    def test_backtest_preview(self):
        r = api.backtest_preview_view({
            "spec_id": "prostushka", "instrument": "CNY",
            "params": {"ma_window": 48}, "days": 5,
        })
        self.assertTrue(r["ok"], r)
        self.assertIn("trades", r)
        bad = api.backtest_preview_view({"spec_id": "unknown"})
        self.assertFalse(bad["ok"])

    def test_backtest_preview_is_json_safe_and_has_a_button(self):
        """PF без убыточных сделок = inf, а JSON/панель такое не разбирают."""
        import pandas as pd

        from algo import backtest_preview as bp

        frame = pd.DataFrame(
            {"open": [1.0, 1.1], "high": [1.1, 1.2], "low": [1.0, 1.1],
             "close": [1.1, 1.2], "volume": [1, 1]},
            index=pd.to_datetime(["2026-11-03 10:00", "2026-11-03 10:05"]))
        result = mock.Mock(stats={
            "trades": 1, "net_profit": 10.5, "profit_factor": float("inf"),
            "max_drawdown": -1.0, "win_rate": 100.0})
        with mock.patch.object(bp, "load_m5", return_value=frame), \
                mock.patch.object(bp.engine, "run", return_value=result):
            out = bp.preview("prostushka", "CNY", {"ma_window": 48}, 5)
        self.assertTrue(out["ok"], out)
        self.assertIsNone(out["profit_factor"])
        json.dumps(out, allow_nan=False)  # Starlette JSONResponse делает то же

        root = Path(__file__).resolve().parent.parent / "webui" / "src"
        if not (root / "sections" / "Library.tsx").exists():
            self.skipTest("исходники UI не входят в whitelist деплоя WSL")
        self.assertIn("Проверить на истории",
                      (root / "sections" / "Library.tsx").read_text(encoding="utf-8"))
        self.assertIn("/api/backtest-preview",
                      (root / "lib" / "api.ts").read_text(encoding="utf-8"))

    def test_live_views(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            live = root / "live.csv"
            live.write_text(
                "ts,client_id,client_order_id,order_id,config,symbol,side,qty,price,"
                "multiplier,status,reason,response,account,pricing,order_type\n"
                "2026-11-23T13:57:22,p-base:1,abc,42,p-base,CNYRUBF@RTSX,buy,32,"
                "12.3,1000,sent,,{},A1,marketable,limit\n", encoding="utf-8")
            with mock.patch.multiple(
                    api, LIVE=live, PAPER=root / "paper.csv",
                    HEALTH=root / "health.json",
                    ROLLOVER=root / "rollover.json", STOP=root / "STOP"):
                orders = api.live_orders_view()
                self.assertEqual(len(orders), 1)
                self.assertEqual(orders[0]["config"], "p-base")
                state = api.live_state_view()
                self.assertIn("live_trading_enabled", state)


class TestPanelSafety(unittest.TestCase):
    def test_read_health_survives_broken_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "health.json"
            with mock.patch.object(web_app, "HEALTH", path):
                self.assertIsNone(web_app.read_health())
                path.write_text("{битый", encoding="utf-8")
                self.assertIsNone(web_app.read_health())
                path.write_text('{"ok": true}', encoding="utf-8")
                self.assertEqual(web_app.read_health(), {"ok": True})

    def test_ui_has_no_paper_mode(self):
        path = (Path(__file__).resolve().parent.parent / "webui" / "src"
                / "App.tsx")
        if not path.exists():
            self.skipTest("исходники UI не входят в whitelist деплоя WSL")
        src = path.read_text(encoding="utf-8")
        self.assertIn("Боевые", src)
        self.assertNotIn("Тестовые", src)
        self.assertNotIn("simulation", src)
        self.assertNotIn("STOP бумаги", src)

    def test_legacy_runtime_migrate_removed_and_mm_close_present(self):
        paths = {getattr(route, "path", "") for route in api.router.routes}
        self.assertNotIn("/api/runtime/migrate", paths)
        self.assertIn("/api/money-market/{iid}/close", paths)


if __name__ == "__main__":
    unittest.main()
