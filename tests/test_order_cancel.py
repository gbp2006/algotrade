"""Отмена активных заявок при авто-паузе счёта: только роботы счёта, без фонда."""

from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from algo import trade_journal as tj  # noqa: E402
from algo.broker.order_cancel import cancel_account_orders  # noqa: E402


class Broker:
    def __init__(self):
        self.cancelled: list[tuple[str, str | None]] = []
        self.found: dict[str, dict] = {}

    def find_order(self, client_order_id, account=None):
        return self.found.get(client_order_id)

    def cancel_order(self, order_id, account=None):
        self.cancelled.append((order_id, account))
        return {"ok": True}


def row(cid: str, config: str, status: str, order_id: str,
        account: str = "A1") -> dict:
    return {
        "ts": "2026-11-30T13:50:00", "client_id": cid, "client_order_id": cid,
        "order_id": order_id, "config": config, "symbol": "CNYRUBF@RTSX",
        "side": "buy", "qty": 2, "price": 12.3, "multiplier": 1000.0,
        "status": status, "reason": "", "response": "", "account": account,
        "pricing": "marketable", "order_type": "limit",
    }


class TestOrderCancel(unittest.TestCase):
    def test_cancels_only_paused_robots_and_writes_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            csv_path = Path(tmp) / "live.csv"
            rows = [
                row("r1", "robot-1", "sent", "o1"),
                row("r2", "robot-2", "partial", ""),
                row("fund", "money-market-1", "sent", "o-fund"),
                row("reserved", "robot-1", "pending", ""),
                row("other", "robot-1", "sent", "o-other", account="A2"),
            ]
            for item in rows:
                tj.append(item, db)
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=tj.FIELDS)
                w.writeheader()
                w.writerows(rows)
            broker = Broker()
            broker.found["r2"] = {"order": {"order_id": "o2"}}
            out = cancel_account_orders(broker, "A1", {"robot-1", "robot-2"},
                                        journal=db, csv_path=csv_path)
            self.assertEqual(out["checked"], 2)
            self.assertEqual(set(out["cancelled"]), {"r1", "r2"})
            self.assertEqual(set(broker.cancelled), {("o1", "A1"), ("o2", "A1")})
            statuses = {r["client_order_id"]: r["status"]
                        for r in tj.records(limit=10, path=db)}
            self.assertEqual(statuses["r1"], "cancelled")
            self.assertEqual(statuses["r2"], "cancelled")
            self.assertEqual(statuses["fund"], "sent")
            self.assertEqual(statuses["reserved"], "pending")
            self.assertEqual(statuses["other"], "sent")
            mirror = list(csv.DictReader(csv_path.open(encoding="utf-8")))
            self.assertEqual([r["status"] for r in mirror if r["client_order_id"] == "r1"],
                             ["cancelled"])

    def test_failed_cancel_does_not_block_others(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            tj.append(row("bad", "robot-1", "sent", "o-bad"), db)
            tj.append(row("good", "robot-1", "sent", "o-good"), db)

            class Broken(Broker):
                def cancel_order(self, order_id, account=None):
                    if order_id == "o-bad":
                        raise RuntimeError("API 500")
                    return super().cancel_order(order_id, account)

            out = cancel_account_orders(Broken(), "A1", ["robot-1"], journal=db)
            self.assertEqual(out["cancelled"], ["good"])
            self.assertEqual(len(out["failed"]), 1)
            self.assertFalse(tj.exists_active("good", db))


if __name__ == "__main__":
    unittest.main()
