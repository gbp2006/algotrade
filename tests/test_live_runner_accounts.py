"""Боевой раннер: сбой одного счёта не останавливает остальные. ./run.sh test"""

from __future__ import annotations

import csv
import importlib.util
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from algo import live_config as lc  # noqa: E402
from algo.broker import execution as ex  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "live_runner_34", ROOT / "scripts" / "34_live_execute.py")
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)


class FakeBroker:
    def __init__(self, quote_age=0):
        self.quote_age = quote_age

    def account(self, account=None):
        return {"equity": 200_000.0, "positions": []}

    def quote(self, symbol):
        ts = datetime.now(timezone.utc) - timedelta(seconds=self.quote_age)
        return SimpleNamespace(timestamp=ts.isoformat(), bid=12.40, ask=12.41)


class BrokerFactory:
    """Первый счёт без ключа, на третьем котировка устарела."""

    @staticmethod
    def service():
        return object()

    def __new__(cls, secret=None, account=None):
        if account == "A1":
            raise RuntimeError("нет ключа")
        return FakeBroker(quote_age=120 if account == "A3" else 0)


class FakeGateway:
    seen: list[str] = []

    def __init__(self, broker, limits=None, journal=None, **kw):
        pass

    def submit(self, order, account=None, **kw):
        self.seen.append(account or order.account)
        return ex.Result("sent", "", {"order_id": "o-1"}, "cid", "o-1")

    def log_decision(self, order, status, reason):
        pass


class _LiveEventsIsolated:
    """Тесты не должны писать событий в боевой journal results/live_events.jsonl."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(
            mod.live_events, "EVENTS", Path(tmp.name) / "live_events.jsonl")
        patcher.start()
        self.addCleanup(patcher.stop)


class TestAccountIsolation(_LiveEventsIsolated, unittest.TestCase):
    def test_bad_key_and_stale_signal_quote_skip_only_affected_accounts(self):
        settings = lc.parse_settings({
            "defaults": {"pricing": "signal"},
            "accounts": {"A1": {}, "A2": {}, "A3": {}},
            "robots": {"r1": {"account": "A1"}, "r2": {"account": "A2"},
                       "r3": {"account": "A3"}},
        })
        plan = {"target": 1, "price": 12.29, "robots": ["r1"],
                "pricings": {"signal"}, "expiry": True,
                "exposures": [2.0], "when": "13:50"}
        plans = {("A1", ""): {"CNYRUBF@RTSX": dict(plan, robots=["r1"])},
                 ("A2", ""): {"CNYRUBF@RTSX": dict(plan, robots=["r2"])},
                 ("A3", ""): {"CNYRUBF@RTSX": dict(plan, robots=["r3"])}}
        FakeGateway.seen = []
        sync = mock.Mock(return_value={"added": 0, "enriched": 0})

        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "live_run.json"
            patches = (
                mock.patch.object(mod, "live_settings_from_store", return_value=settings),
                mock.patch.object(mod, "collect_signals", return_value=(plans, [], [])),
                mock.patch.object(mod, "FinamBroker", BrokerFactory),
                mock.patch.object(mod, "resolve_secret", return_value="test-secret"),
                mock.patch.object(mod, "account_equity", return_value=200_000.0),
                mock.patch.object(mod, "journal_positions", return_value=({}, 0)),
                mock.patch.object(mod, "reconcile_guard", return_value=[]),
                mock.patch.object(mod, "broker_positions", return_value={}),
                mock.patch.object(mod, "expiry_ok", return_value=True),
                mock.patch.object(mod.tj, "refresh_executions",
                                  return_value={"updated": 0, "checked": 0, "details": {}}),
                mock.patch.object(mod.tj, "sync_trades", sync),
                mock.patch.object(mod, "sync_live_runtime", return_value=[]),
                mock.patch.object(mod, "RobotStore",
                                  return_value=SimpleNamespace()),
                mock.patch.object(mod, "OrderGateway", FakeGateway),
                mock.patch.object(mod, "SUMMARY", summary),
            )
            with ExitStack() as stack:
                for patcher in patches:
                    stack.enter_context(patcher)
                rc = mod.main([])
            data = json.loads(summary.read_text(encoding="utf-8"))

        self.assertEqual(rc, 0)
        self.assertEqual(FakeGateway.seen, ["A2"])
        self.assertTrue(any("ключ счёта недоступен" in n for n in data["notes"]))
        self.assertIn("A3/CNYRUBF@RTSX: котировка устарела", data["notes"])
        self.assertEqual(sync.call_args.kwargs, {})  # без несуществующего csv_path

    def test_uncertain_pauses_only_its_account(self):
        """Неопределённая заявка: пауза счёта A2, сводка свежая, заявок нет."""
        settings = lc.parse_settings({
            "defaults": {"pricing": "signal"},
            "accounts": {"A2": {}},
            "robots": {"r2": {"account": "A2"}},
        })
        plan = {"target": 1, "price": 12.29, "robots": ["r2"],
                "pricings": {"signal"}, "expiry": True,
                "exposures": [2.0], "when": "13:50"}
        plans = {("A2", ""): {"CNYRUBF@RTSX": dict(plan)}}
        FakeGateway.seen = []
        pause = mock.Mock()

        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "live_run.json"
            patches = (
                mock.patch.object(mod, "live_settings_from_store", return_value=settings),
                mock.patch.object(mod, "collect_signals", return_value=(plans, [], [])),
                mock.patch.object(mod, "FinamBroker", BrokerFactory),
                mock.patch.object(mod, "resolve_secret", return_value="test-secret"),
                mock.patch.object(mod, "account_equity", return_value=200_000.0),
                mock.patch.object(mod, "journal_positions", return_value=({}, 2)),
                mock.patch.object(mod, "auto_pause_account", pause),
                mock.patch.object(mod, "broker_positions", return_value={}),
                mock.patch.object(mod, "expiry_ok", return_value=True),
                mock.patch.object(mod.tj, "refresh_executions",
                                  return_value={"updated": 0, "checked": 0, "details": {}}),
                mock.patch.object(mod, "sync_live_runtime", return_value=[]),
                mock.patch.object(mod, "RobotStore", return_value=SimpleNamespace()),
                mock.patch.object(mod, "OrderGateway", FakeGateway),
                mock.patch.object(mod, "SUMMARY", summary),
            )
            with ExitStack() as stack:
                for patcher in patches:
                    stack.enter_context(patcher)
                rc = mod.main([])
            data = json.loads(summary.read_text(encoding="utf-8"))

        self.assertEqual(rc, 0)
        self.assertEqual(FakeGateway.seen, [])  # заявка не ушла
        pause.assert_called_once()
        self.assertEqual(pause.call_args.args[1], "A2")
        self.assertIsNotNone(pause.call_args.kwargs.get("broker"))  # отмена заявок
        self.assertEqual(data["paused"], ["A2"])

    def test_partial_fill_is_caught_up_with_new_client_id(self):
        """После partial следующий прогон отправляет только разницу до target."""
        settings = lc.parse_settings({
            "defaults": {"pricing": "signal"},
            "accounts": {"A2": {}},
            "robots": {"r2": {"account": "A2"}},
        })
        sym = "CNYRUBF@RTSX"
        plan = {"target": 1, "price": 12.29, "robots": ["r2"],
                "pricings": {"signal"}, "expiry": True,
                "exposures": [2.0], "when": "13:50"}
        plans = {("A2", ""): {sym: dict(plan)}}
        state = {"pos": {}}

        class FillBroker(FakeBroker):
            @staticmethod
            def service():
                return object()

            def __init__(self, secret=None, account=None):
                super().__init__()

            def place_limit(self, symbol, side, qty, price, account, client_id):
                return {"order_id": f"o-{client_id[:6]}"}

        def broker_positions(broker, account):
            return dict(state["pos"])

        with tempfile.TemporaryDirectory() as tmp:
            journal = Path(tmp) / "live.csv"
            summary = Path(tmp) / "live_run.json"
            patches = (
                mock.patch.object(mod, "live_settings_from_store", return_value=settings),
                mock.patch.object(mod, "collect_signals", return_value=(plans, [], [])),
                mock.patch.object(mod, "FinamBroker", FillBroker),
                mock.patch.object(mod, "resolve_secret", return_value="test-secret"),
                mock.patch.object(mod, "account_equity", return_value=200_000.0),
                mock.patch.object(mod, "journal_positions", return_value=({}, 0)),
                mock.patch.object(mod, "reconcile_guard", return_value=[]),
                mock.patch.object(mod, "broker_positions", new=broker_positions),
                mock.patch.object(mod, "size_contracts", return_value=5),
                mock.patch.object(mod, "expiry_ok", return_value=True),
                mock.patch.object(mod.tj, "refresh_executions",
                                  return_value={"updated": 0, "checked": 0, "details": {}}),
                mock.patch.object(mod, "sync_live_runtime", return_value=[]),
                mock.patch.object(mod, "RobotStore",
                                  return_value=SimpleNamespace()),
                mock.patch.object(mod, "OrderGateway", ex.OrderGateway),
                mock.patch.object(mod, "LIVE", journal),
                mock.patch.object(mod, "SUMMARY", summary),
            )
            with ExitStack() as stack:
                for patcher in patches:
                    stack.enter_context(patcher)
                self.assertEqual(mod.main([]), 0)
                with journal.open(encoding="utf-8") as f:
                    first = list(csv.DictReader(f))

                # брокер исполнил 2 из 5: позиция та же, target неизменён
                state["pos"] = {sym: 2}
                self.assertEqual(mod.main([]), 0)
                with journal.open(encoding="utf-8") as f:
                    rows = list(csv.DictReader(f))
                data = json.loads(summary.read_text(encoding="utf-8"))

        self.assertEqual(len(first), 1)
        self.assertEqual(int(first[0]["qty"]), 5)
        self.assertEqual(len(rows), 2)
        self.assertEqual(int(rows[1]["qty"]), 3)  # остаток, не полный target
        self.assertNotEqual(rows[1]["client_id"], rows[0]["client_id"])
        self.assertEqual(rows[1]["status"], "sent")  # не duplicate
        self.assertTrue(any("догон после частичного исполнения" in n
                            for n in data["notes"]))


    def test_empty_account_links_decision_without_alert(self):
        settings = lc.parse_settings({
            "defaults": {"pricing": "signal"},
            "accounts": {"A1": {}},
            "robots": {"r1": {"account": "A1"}},
        })
        plan = {"target": 1, "price": 12.29, "robots": ["r1"],
                "signal_ids": {"r1": "sig-1"}, "pricings": {"signal"},
                "expiry": True, "exposures": [1.0], "when": "13:50"}
        store = mock.MagicMock()
        with tempfile.TemporaryDirectory() as tmp:
            patches = (
                mock.patch.object(mod, "live_settings_from_store",
                                  return_value=settings),
                mock.patch.object(mod, "collect_signals",
                                  return_value=({("A1", ""):
                                                 {"CNYRUBF@RTSX": plan}}, [], [])),
                mock.patch.object(mod, "FinamBroker"),
                mock.patch.object(mod, "resolve_secret", return_value="s"),
                mock.patch.object(mod, "account_equity", return_value=0.0),
                mock.patch.object(mod, "RobotStore", return_value=store),
                mock.patch.object(mod, "SUMMARY", Path(tmp) / "live_run.json"),
                mock.patch.object(mod, "write_summary"),
                mock.patch.object(mod, "sync_live_runtime", return_value=[]),
                mock.patch.object(mod.live_events, "record"),
            )
            with ExitStack() as stack:
                for patcher in patches:
                    stack.enter_context(patcher)
                self.assertEqual(mod.main([]), 0)
                mod.live_events.record.assert_not_called()
        store.link_decision.assert_called_once_with(
            "sig-1", "", "skipped", "A1: пустой счёт")


class TestPerInstanceRun(_LiveEventsIsolated, unittest.TestCase):
    """Одно задание планировщика = один робот, общая сводка не перетирается."""

    def setUp(self):
        self.settings = lc.parse_settings({
            "accounts": {"A1": {}, "A2": {}},
            "robots": {"r1": {"account": "A1", "pricing": "signal"},
                       "r2": {"account": "A2", "pricing": "signal"}},
        })

    def _run(self, env: dict[str, str]):
        with mock.patch.dict("os.environ", env), \
             mock.patch.object(mod, "live_settings_from_store",
                               return_value=self.settings), \
             mock.patch.object(mod, "FinamBroker"), \
             mock.patch.object(mod, "account_equity", return_value=100_000.0), \
             mock.patch.object(mod, "collect_signals", return_value=({}, [], [])) as collect, \
             mock.patch.object(mod, "sync_executions"), \
             mock.patch.object(mod, "write_summary"), \
             mock.patch.object(mod, "sync_live_runtime", return_value=[]):
            rc = mod.main(["--day", "2026-11-27"])
        return rc, collect

    def test_owner_from_env_limits_robots(self):
        rc, collect = self._run({"ALGO_JOB_OWNER": "r2"})
        self.assertEqual(rc, 0)
        self.assertEqual(list(collect.call_args.args[1].robots), ["r2"])

    def test_explicit_instance_overrides_env(self):
        with mock.patch.dict("os.environ", {"ALGO_JOB_OWNER": "r1"}):
            with mock.patch.object(mod, "live_settings_from_store",
                                   return_value=self.settings), \
                         mock.patch.object(mod, "FinamBroker"), \
                 mock.patch.object(mod, "account_equity", return_value=100_000.0), \
                 mock.patch.object(mod, "collect_signals",
                                   return_value=({}, [], [])) as collect, \
                 mock.patch.object(mod, "sync_executions"), \
                 mock.patch.object(mod, "write_summary"), \
                 mock.patch.object(mod, "sync_live_runtime", return_value=[]):
                rc = mod.main(["--instance", "r2", "--day", "2026-11-27"])
        self.assertEqual(rc, 0)
        self.assertEqual(list(collect.call_args.args[1].robots), ["r2"])

    def test_summary_is_separate_for_instance(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(mod, "SUMMARY", Path(tmp) / "live_run.json"):
                self.assertEqual(mod.summary_path("r1").name, "live_run_r1.json")
                self.assertEqual(mod.summary_path("").name, "live_run.json")


    def test_early_exit_is_recorded_and_summarized(self):
        args = SimpleNamespace(day="2026-11-30", instance="r1")
        with mock.patch.object(mod.live_events, "record") as record, \
             mock.patch.object(mod, "write_summary") as summary:
            rc = mod.early_exit(args, "no_service_key", "нет ключа для баров",
                                robots=["r1"])
        self.assertEqual(rc, 2)
        record.assert_called_once()
        self.assertEqual(record.call_args.args[1:], ("r1", "no_service_key",
                                                     "нет ключа для баров"))
        summary.assert_called_once()
        self.assertEqual(summary.call_args.args[2], {"no_service_key": 1})


class TestExecutionBackfill(_LiveEventsIsolated, unittest.TestCase):
    """Слот без сигналов всё равно обновляет исполнения из брокера."""

    class Broker(BrokerFactory):
        @staticmethod
        def service():
            return object()

        def __new__(cls, secret=None, account=None):
            return FakeBroker()

    def test_no_plans_still_syncs_executions(self):
        settings = lc.parse_settings({
            "accounts": {"A1": {}},
            "robots": {"r1": {"account": "A1", "pricing": "signal"}},
        })
        with mock.patch.object(mod, "live_settings_from_store", return_value=settings), \
             mock.patch.object(mod, "FinamBroker", self.Broker), \
             mock.patch.object(mod, "resolve_secret", return_value="test-secret"), \
             mock.patch.object(mod, "collect_signals", return_value=({}, [], [])), \
             mock.patch.object(mod.tj, "sync_trades",
                               return_value={"added": 1, "enriched": 2}) as sync, \
             mock.patch.object(mod, "RobotStore", return_value=SimpleNamespace()), \
             mock.patch.object(mod, "write_summary") as summary, \
             mock.patch.object(mod, "sync_live_runtime", return_value=[]):
            rc = mod.main([])
        self.assertEqual(rc, 0)
        sync.assert_called_once()
        self.assertEqual(sync.call_args.args[1], "A1")
        # регрессия: sync_trades() не принимает csv_path (это было TypeError в бою)
        self.assertEqual(sync.call_args.kwargs, {})
        notes = summary.call_args.args[5]
        self.assertTrue(any("факты брокера" in n for n in notes))

    def test_pre_reconcile_refreshes_open_sent_order(self):
        """Открытая sent-заявка соседнего робота (ORDER_STATUS_NEW) не вызывает авто-паузу."""
        settings = lc.parse_settings({
            "defaults": {"pricing": "signal"},
            "accounts": {"A2": {}},
            "robots": {"r2": {"account": "A2"}},
        })
        plan = {"target": 0, "price": 12.29, "robots": ["r2"],
                "pricings": {"signal"}, "expiry": True,
                "exposures": [2.0], "when": "23:00"}
        plans = {("A2", ""): {"CNYRUBF@RTSX": dict(plan)}}
        pause = mock.Mock()
        seen_expected = []

        def check_reconcile(broker, expected, *, account=None, enforce=True):
            seen_expected.append(dict(expected))
            return []

        refresh_result = {
            "checked": 1, "updated": 0, "details": {},
            "open_sent": [{"client_order_id": "mm-1", "symbol": "FMMM@MISX",
                           "side": "buy", "qty": 6673.0}],
        }
        refresh = mock.Mock(return_value=refresh_result)
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "live_run.json"
            patches = (
                mock.patch.object(mod, "live_settings_from_store", return_value=settings),
                mock.patch.object(mod, "collect_signals", return_value=(plans, [], [])),
                mock.patch.object(mod, "FinamBroker", BrokerFactory),
                mock.patch.object(mod, "resolve_secret", return_value="test-secret"),
                mock.patch.object(mod, "account_equity", return_value=200_000.0),
                mock.patch.object(mod, "journal_positions",
                                  return_value=({"FMMM@MISX": 6673}, 0)),
                mock.patch.object(mod, "reconcile_guard", side_effect=check_reconcile),
                mock.patch.object(mod, "auto_pause_account", pause),
                mock.patch.object(mod, "broker_positions", return_value={}),
                mock.patch.object(mod, "expiry_ok", return_value=True),
                mock.patch.object(mod.tj, "refresh_executions", refresh),
                mock.patch.object(mod.tj, "sync_trades",
                                  return_value={"added": 0, "enriched": 0}),
                mock.patch.object(mod, "sync_live_runtime", return_value=[]),
                mock.patch.object(mod, "RobotStore", return_value=SimpleNamespace()),
                mock.patch.object(mod, "OrderGateway", FakeGateway),
                mock.patch.object(mod, "SUMMARY", summary),
            )
            with ExitStack() as stack:
                for patcher in patches:
                    stack.enter_context(patcher)
                rc = mod.main([])

        self.assertEqual(rc, 0)
        pause.assert_not_called()
        self.assertGreaterEqual(refresh.call_count, 1)
        self.assertEqual(seen_expected, [{}])


if __name__ == "__main__":
    unittest.main()
