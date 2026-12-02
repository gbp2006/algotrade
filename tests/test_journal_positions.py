"""Общая модель позиций по журналу заявок для сверки с брокером. ./run.sh test"""

from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo import trade_journal as tj  # noqa: E402
from algo.journal_positions import journal_positions


class TestJournalPositions(unittest.TestCase):
    def test_model_and_uncertain_from_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "live.csv"
            base = {"ts": "2026-11-27T13:50:00", "client_id": "r:d",
                    "order_id": "1", "config": "r", "symbol": "CNYRUBF@RTSX",
                    "price": 12.3, "multiplier": 1000.0, "reason": "",
                    "response": "", "pricing": "marketable", "order_type": "limit"}
            rows = [
                dict(base, client_order_id="c1", side="buy", qty=2,
                     status="sent", account="A1"),
                dict(base, client_order_id="c2", side="sell", qty=2,
                     status="filled", account="A1"),
                dict(base, client_order_id="c3", side="buy", qty=9,
                     status="uncertain", account="A1"),
                dict(base, client_order_id="c4", side="buy", qty=5,
                     status="sent", account="A2"),
            ]
            with path.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=tj.FIELDS)
                writer.writeheader()
                writer.writerows(rows)
            # Исполнение накопительное: filled с qty=2 в CSV может значить 3 контракта.
            with mock.patch.object(tj, "executed_qty", return_value=3):
                model, uncertain = journal_positions("A1", path)
        self.assertEqual(model, {"CNYRUBF@RTSX": -1})
        self.assertEqual(uncertain, 1)

    def test_cancelled_order_keeps_partial_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "live.csv"
            base = {"ts": "2026-11-30T13:50:00", "client_id": "r:cancel",
                    "client_order_id": "c-cancel", "order_id": "1",
                    "config": "r", "symbol": "CNYRUBF@RTSX", "side": "buy",
                    "qty": 3, "price": 12.3, "multiplier": 1000.0, "status": "cancelled",
                    "reason": "", "response": "", "pricing": "marketable",
                    "order_type": "limit", "account": "A1"}
            with path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=tj.FIELDS)
                w.writeheader()
                w.writerow(base)
            with mock.patch.object(tj, "executed_qty", return_value=2):
                model, uncertain = journal_positions("A1", path)
        self.assertEqual((model, uncertain), ({"CNYRUBF@RTSX": 2}, 0))

    def test_partial_order_with_zero_executed_is_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "live.csv"
            base = {"ts": "2026-12-01T23:01:07", "client_id": "mm:1",
                    "client_order_id": "c-part", "order_id": "1",
                    "config": "mm", "symbol": "FMMM@MISX", "side": "buy",
                    "qty": 6673, "price": 14.236, "multiplier": 1.0, "status": "partial",
                    "reason": "", "response": "", "pricing": "marketable",
                    "order_type": "limit", "account": "A1"}
            with path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=tj.FIELDS)
                w.writeheader()
                w.writerow(base)
            with mock.patch.object(tj, "executed_qty", return_value=0):
                model, uncertain = journal_positions("A1", path)
        self.assertEqual((model, uncertain), ({}, 0))

    def test_missing_journal_is_empty_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            model, uncertain = journal_positions("A1", Path(tmp) / "live.csv")
        self.assertEqual((model, uncertain), ({}, 0))


if __name__ == "__main__":
    unittest.main()
