"""Рабочий путь фонда денежного рынка: лимит из кэша и свежесть котировки.

Исследовательская модель `algo/money_market.py` удалена 28.11; здесь остались
проверки того, что реально участвует в ребалансировке (`position_ops`).
./run.sh test
"""

from __future__ import annotations

import datetime as dt
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo.broker import position_ops as pos  # noqa: E402
from algo.broker.position_ops import OpError, mm_limits  # noqa: E402


class TestMmLimits(unittest.TestCase):
    """Потолок фонда — свободный кэш счёта, а не числа из карточки (ADR 29.11)."""

    def test_limits_follow_free_cash(self):
        limits = mm_limits({}, cash=20_000.0, price=14.212)
        self.assertEqual(limits.max_qty, int(20_000.0 / 14.212))
        self.assertAlmostEqual(limits.max_notional, 20_000.0)

    def test_old_limit_params_are_ignored(self):
        ctx = {"params": {"max_qty": 3, "max_exposure": 0.01, "max_units": 5}}
        limits = mm_limits(ctx, cash=20_000.0, price=14.212)
        self.assertGreater(limits.max_qty, 1000)
        self.assertAlmostEqual(limits.max_notional, 20_000.0)

    def test_cash_is_read_from_broker_when_not_passed(self):
        broker = SimpleNamespace(account=lambda account=None: {
            "portfolio_mc": {"available_cash": {"value": "15000"}}})
        limits = mm_limits({"broker": broker, "acc_id": "A1"}, price=14.212)
        self.assertEqual(limits.max_qty, int(15_000.0 / 14.212))
        self.assertAlmostEqual(limits.max_notional, 15_000.0)


class TestFundQuoteAge(unittest.TestCase):
    """Паи котируются реже фьючерсов — лимит возраста настраивается роботом."""

    def test_custom_age_allows_six_minute_quote(self):
        stamp = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=6)).isoformat()
        broker = SimpleNamespace(quote=lambda symbol: SimpleNamespace(
            timestamp=stamp, bid=14.211, ask=14.212, last=14.212))
        with self.assertRaises(OpError):
            pos._quote(broker, "FMMM@MISX", 0.0001)
        quote = pos._quote(broker, "FMMM@MISX", 0.0001, max_age=3600)
        self.assertEqual(quote.ask, 14.212)


if __name__ == "__main__":
    unittest.main()
