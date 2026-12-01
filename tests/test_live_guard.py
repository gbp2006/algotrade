"""Тесты предохранителей боевого контура. ./run.sh test"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from algo.broker import execution as ex  # noqa: E402
from algo.broker import live_guard as lg  # noqa: E402


class FakeBroker:
    def __init__(self, positions=None, fail=False):
        self.positions = positions if positions is not None else []
        self.fail = fail
        self.calls = []

    def account(self, account=None):
        if self.fail:
            raise RuntimeError("API down")
        return {"positions": self.positions}

    def place_limit(self, symbol, side, qty, price, account=None, client_order_id=None):
        self.calls.append((symbol, side, qty, client_order_id))
        return {"order_id": "1"}


class TestEquitySizing(unittest.TestCase):
    def test_account_equity_for_empty_finam_account(self):
        data = {"account_id": "211", "cash": [], "positions": []}
        broker = Mock()
        broker.account.return_value = data
        self.assertEqual(lg.account_equity(broker, "211"), 0.0)
        incomplete_responses = (
            {},
            {**data, "account_id": "212"},
            {**data, "cash": None},
            {**data, "cash": [{"currency_code": "RUB", "units": "1"}]},
            {**data, "positions": [{"symbol": "SiZ6@RTSX"}]},
            {**data, "equity": None},
            {**data, "equity": {"value": "NaN"}},
        )
        for response in incomplete_responses:
            with self.subTest(response=response):
                broker.account.return_value = response
                self.assertIsNone(lg.account_equity(broker, "211"))
        broker.account.side_effect = RuntimeError("API down")
        self.assertIsNone(lg.account_equity(broker, "211"))

    def test_account_equity_keeps_explicit_values(self):
        broker = Mock()
        for value in ("0", "120.50", "-10"):
            with self.subTest(value=value):
                broker.account.return_value = {"equity": {"value": value}}
                self.assertEqual(lg.account_equity(broker, "211"), float(value))

    def test_lots_from_equity(self):
        self.assertEqual(lg.lots_for_equity(50_000, 0.7, 18_000), 1)
        self.assertEqual(lg.lots_for_equity(100_000, 1.0, 18_000), 5)
        self.assertEqual(lg.lots_for_equity(26_000, 0.7, 18_000), 1)
        self.assertEqual(lg.lots_for_equity(20_000, 0.7, 18_000), 0)

    def test_caps(self):
        self.assertEqual(lg.lots_for_equity(1_000_000, 1.5, 18_000, max_lots=10), 10)
        self.assertEqual(lg.lots_for_equity(1_000, 2.0, 18_000, min_lots=1), 1)

    def test_no_equity(self):
        self.assertEqual(lg.lots_for_equity(0, 0.7, 18_000), 0)


class TestBattleLimits(unittest.TestCase):
    def test_from_capital(self):
        lim = lg.battle_limits(2_000_000, max_exposure=1.5, max_qty=40)
        self.assertEqual(lim.max_notional, 3_000_000)
        out = lim.as_limits()
        self.assertIsInstance(out, ex.Limits)
        self.assertEqual(out.max_qty, 40)

    def test_bad_capital(self):
        with self.assertRaises(ValueError):
            lg.battle_limits(0)


class TestClientId(unittest.TestCase):
    def test_unique_per_decision(self):
        a = lg.decision_client_id("p-base", "2026-11-23", "buy", "13:55", 0)
        b = lg.decision_client_id("p-base", "2026-11-23", "buy", "13:55", 1)
        c = lg.decision_client_id("p-base", "2026-11-23", "sell", "13:55", 0)
        self.assertEqual(len({a, b, c}), 3)
        self.assertEqual(len({ex.client_order_id(x) for x in (a, b, c)}), 3)
        self.assertLessEqual(len(ex.client_order_id(a)), 20)


class TestReconcileGuard(unittest.TestCase):
    def test_match(self):
        broker = FakeBroker([{"symbol": "CNYRUBF@RTSX", "quantity": 32}])
        self.assertEqual(lg.reconcile_guard(broker, {"CNYRUBF@RTSX": 32}), [])

    def test_mismatch_raises_for_runner_to_pause_account(self):
        broker = FakeBroker([{"symbol": "CNYRUBF@RTSX", "quantity": 0}])
        with self.assertRaises(ex.ExecutionError):
            lg.reconcile_guard(broker, {"CNYRUBF@RTSX": 32})

    def test_rehearsal_only_reports(self):
        broker = FakeBroker([{"symbol": "CNYRUBF@RTSX", "quantity": 0}])
        issues = lg.reconcile_guard(broker, {"CNYRUBF@RTSX": 32}, enforce=False)
        self.assertEqual(len(issues), 1)


if __name__ == "__main__":
    unittest.main()
