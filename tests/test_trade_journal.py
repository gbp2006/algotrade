"""Тесты долгосрочного журнала сделок (SQLite + зеркало CSV)."""

from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from algo import trade_journal as tj  # noqa: E402


def row(cid: str, status: str = "planned") -> dict:
    return {"ts": "2026-11-23T13:55:00", "client_id": cid,
            "client_order_id": cid, "order_id": "", "config": "p-base", "symbol": "CNYRUBF@RTSX",
            "side": "buy", "qty": 1, "price": 12.3, "multiplier": 1000.0,
            "status": status, "reason": "", "response": "", "account": "2102993",
            "pricing": "marketable", "order_type": "limit"}


class TestTradeJournal(unittest.TestCase):
    def test_append_and_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            self.assertTrue(tj.append(row("a", "sent"), db))
            self.assertFalse(tj.append(row("a", "sent"), db))
            self.assertTrue(tj.exists("a", db))
            self.assertTrue(tj.exists_active("a", db))
            self.assertEqual(len(tj.records(limit=10, path=db)), 1)

    def test_exists_active_only_for_real_orders(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            for status in ("planned", "rejected", "blocked", "error"):
                cid = "dry-" + status
                tj.append(row(cid, status), db)
                self.assertFalse(tj.exists_active(cid, db), status)
            tj.append(row("uncertain", "uncertain"), db)
            self.assertTrue(tj.exists_active("uncertain", db))

    def test_planned_upgrades_to_sent_and_keeps_one_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            tj.append(row("retry"), db)
            self.assertFalse(tj.exists_active("retry", db))
            self.assertTrue(tj.append(row("retry", "sent"), db))
            self.assertTrue(tj.exists_active("retry", db))
            self.assertEqual(len(tj.records(limit=10, path=db)), 1)
            self.assertEqual(tj.records(limit=10, path=db)[0]["status"], "sent")

    def test_reservation_blocks_duplicate_and_finalizes_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            self.assertTrue(tj.reserve(row("res"), db))
            self.assertTrue(tj.exists_active("res", db))
            self.assertFalse(tj.reserve(row("res"), db))
            self.assertFalse(tj.append(row("res", "sent"), db))  # без allow_pending
            self.assertTrue(tj.append(row("res", "sent"), db, allow_pending=True))
            self.assertFalse(tj.append(row("res", "filled"), db, allow_pending=True))
            self.assertEqual(tj.records(limit=10, path=db)[0]["status"], "sent")

    def test_stale_pending_released_when_broker_has_no_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            old = row("stale", "pending")
            old["ts"] = "2026-01-01T00:00:00"
            tj.append(old, db)

            class Broker:
                def orders(self, account):
                    return []

            out = tj.refresh_executions(Broker(), "2102993", path=db)
            self.assertEqual(out["checked"], 1)
            self.assertFalse(tj.exists_active("stale", db))
            self.assertEqual(tj.records(limit=10, path=db)[0]["status"], "error")

    def test_pending_with_broker_order_writes_mirror(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            csv_path = Path(tmp) / "live.csv"
            tj.reserve(row("filled-pending"), db)

            class Broker:
                def orders(self, account):
                    return [{"order": {"client_order_id": "filled-pending"},
                             "status": "ORDER_STATUS_FILLED",
                             "executed_quantity": 1, "limit_price": 12.3,
                             "transact_at": "2026-11-29T13:50:00"}]

            out = tj.refresh_executions(Broker(), "2102993", path=db,
                                        csv_path=csv_path)
            self.assertEqual(out["updated"], 1)
            self.assertEqual(tj.executed_qty("filled-pending", db), 1)
            self.assertIn("filled", csv_path.read_text(encoding="utf-8"))

    def test_records_filtered_by_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            tj.append(row("a"), db)
            r = row("b")
            r["account"] = "other"
            tj.append(r, db)
            self.assertEqual(len(tj.records(limit=10, account="2102993", path=db)), 1)

    def test_events_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            tj.append(row("a", "planned"), db)
            tj.append(row("a", "sent"), db)  # репетиция → боевая отправка
            tj.append(row("a", "sent"), db)  # дубль — событие не добавится
            with tj.connect(db) as c:
                events = [dict(x) for x in c.execute(
                    "SELECT status FROM order_events WHERE client_order_id='a'")]
            self.assertEqual([e["status"] for e in events], ["planned", "sent"])

    def test_migrate_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "live.csv"
            db = Path(tmp) / "trades.db"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=tj.FIELDS)
                w.writeheader()
                w.writerow(row("old"))
            self.assertEqual(tj.migrate_csv(csv_path, db), 1)
            self.assertEqual(tj.migrate_csv(csv_path, db), 0)

    def test_mark_execution_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            csv_path = Path(tmp) / "live.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=tj.FIELDS)
                w.writeheader()
                w.writerow(row("a", "sent"))
            tj.append(row("a", "sent"), db)
            self.assertTrue(tj.mark_execution(
                "a", status="filled", executed_qty=1, price=12.35,
                ts="2026-11-24T14:00:24", detail="filled:1@12.35",
                path=db, csv_path=str(csv_path)))
            self.assertFalse(tj.mark_execution(
                "a", status="filled", executed_qty=1, price=12.35,
                detail="filled:1@12.35", path=db, csv_path=csv_path))
            rec = tj.records(limit=10, path=db)[0]
            self.assertEqual(rec["status"], "filled")
            with tj.connect(db) as c:
                trades = [dict(x) for x in c.execute("SELECT * FROM trades")]
            self.assertEqual(len(trades), 1)
            self.assertEqual(trades[0]["price"], 12.35)
            with csv_path.open(encoding="utf-8") as f:
                mirror = list(csv.DictReader(f))
            self.assertEqual(mirror[0]["status"], "filled")

    def test_refresh_executions(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            tj.append(row("a", "sent"), db)

            class Broker:
                def orders(self, account):
                    return [{"order_id": "ord-1", "status": "ORDER_STATUS_FILLED",
                             "executed_quantity": {"value": "1"},
                             "transact_at": "2026-11-24T14:00:24",
                             "order": {"client_order_id": "a",
                                       "limit_price": {"value": "12.35"}}}]

            result = tj.refresh_executions(Broker(), "2102993", path=db)
            self.assertEqual((result["checked"], result["updated"]), (1, 1))
            self.assertEqual(result["details"]["a"]["price"], 12.35)
            self.assertEqual(tj.records(limit=10, path=db)[0]["status"], "filled")

    def test_corrected_price_does_not_duplicate_fill(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            tj.append(row("cid-price", "sent"), db)
            kw = dict(status="filled", executed_qty=5,
                      ts="2026-11-24T14:00:24", path=db)
            self.assertTrue(tj.mark_execution("cid-price", price=12.28, **kw))
            self.assertFalse(tj.mark_execution("cid-price", price=12.30, **kw))
            self.assertEqual(tj.executed_qty("cid-price", db), 5)
            with tj.connect(db) as c:
                fills = [dict(x) for x in c.execute(
                    "SELECT qty,price FROM trades WHERE client_order_id='cid-price'")]
            self.assertEqual(len(fills), 1)
            self.assertEqual(fills[0]["price"], 12.30)

    def test_full_broker_response_is_preserved_and_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            response = {"order_id": "42", "status": "ORDER_STATUS_FILLED",
                        "payload": {"nested": ["x" * 400, {"a": 1}]}}
            self.assertTrue(tj.store_response("cid-full", response, db))
            self.assertFalse(tj.store_response("cid-full", response, db))
            self.assertEqual(tj.full_response("cid-full", db), [response])
            self.assertEqual(tj.full_response("unknown", db), [])

    def test_confirmed_uncertain_is_refreshed_not_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            tj.append(row("unc-1", "uncertain"), db)

            class Broker:
                def orders(self, account):
                    return [{"order_id": "ord-1", "status": "ORDER_STATUS_FILLED",
                             "executed_quantity": {"value": "1"},
                             "transact_at": "2026-11-24T14:00:24",
                             "order": {"client_order_id": "unc-1",
                                       "limit_price": {"value": "12.35"}}}]

            result = tj.refresh_executions(Broker(), "2102993", path=db)
            self.assertEqual((result["checked"], result["updated"]), (1, 1))
            self.assertEqual(tj.records(limit=10, path=db)[0]["status"], "filled")
            self.assertEqual(tj.executed_qty("unc-1", db), 1)

    def test_sync_trades_enriches_real_price_and_commission(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            tj.append(dict(row("cid-sync", "sent"), order_id="ord-sync"), db)
            tj.mark_execution("cid-sync", status="filled", executed_qty=2,
                              price=12.338, path=db)

            class Broker:
                def trades(self, account, limit=50):
                    return [{"trade_id": "trade-1", "order_id": "ord-sync",
                             "symbol": "CNYRUBF@RTSX", "price": {"value": "12.337"},
                             "size": {"value": "2.0"}, "side": "SIDE_BUY",
                             "timestamp": "2026-11-27T10:50:08Z",
                             "account_id": "2102993",
                             "commission": {"value": {"value": "1.14"},
                                            "currency": "RUB"}}]

            first = tj.sync_trades(Broker(), "2102993", path=db)
            second = tj.sync_trades(Broker(), "2102993", path=db)
            self.assertEqual((first["enriched"], first["added"]), (1, 0))
            self.assertEqual((second["enriched"], second["added"]), (0, 0))
            with tj.connect(db) as c:
                trades = [dict(r) for r in c.execute("SELECT * FROM trades")]
            self.assertEqual(len(trades), 1)
            self.assertEqual(trades[0]["price"], 12.338)  # цена заявки не тронута
            self.assertEqual(trades[0]["real_price"], 12.337)
            self.assertEqual(trades[0]["commission"], 1.14)
            self.assertEqual(trades[0]["trade_id"], "trade-1")

    def test_executions_view_calculates_fifo_pnl(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            with tj.connect(db) as c:
                c.executemany(
                    "INSERT INTO trades (ts, symbol, side, qty, price, account, "
                    "real_price, commission) VALUES (?,?,?,?,?,?,?,?)",
                    [("2026-11-24T11:00:24", "CNYRUBF@RTSX", "sell", 2,
                      12.288, "2102993", 12.289, 1.14),
                     ("2026-11-27T10:50:08", "CNYRUBF@RTSX", "buy", 2,
                      12.338, "2102993", 12.337, 1.14)])
            rows = tj.executions_view(limit=10, path=db)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["real_price"], 12.337)
            self.assertEqual(rows[0]["pnl"], -97.14)  # -(12.337-12.289)*2*1000 - 1.14
            self.assertEqual(rows[1]["pnl"], -1.14)   # открытие шорта: только комиссия

    def test_reconcile_fund_trades_uses_confirmed_lots_without_replaying(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            account, config, symbol = "2102993", "money_market:mm1", "FMMM@MISX"
            order = dict(row("fund", "sent"), order_id="fund-order", config=config,
                         symbol=symbol, qty=5)
            tj.append(order, db)
            tj.append(dict(order, client_id="future", client_order_id="future",
                           order_id="future-order", config="future"), db)
            tj.mark_execution("fund", status="partial", executed_qty=2, path=db)

            first = {"trade_id": "lot-1", "order_id": "fund-order",
                     "account_id": account, "symbol": symbol, "side": "SIDE_BUY",
                     "size": {"value": "3"}, "price": {"value": "109.1"},
                     "timestamp": "2026-11-23T10:56:01Z"}
            second = dict(first, trade_id="lot-2", size={"value": "2"})

            class Broker:
                trades_seen = [first]

                def trades(self, account, limit):
                    return self.trades_seen

            broker = Broker()
            self.assertTrue(tj.fund_reconciliation_needed(account, {config}, "2026-11-23", path=db))
            self.assertEqual(tj.reconcile_fund_trades(broker, account, {config}, path=db)["filled"], 0)
            self.assertEqual(tj.executed_qty("fund", db), 3)
            broker.trades_seen = [first, second,
                                  dict(first, trade_id="wrong-account", account_id="other"),
                                  dict(second, trade_id="wrong-side", side="SIDE_SELL"),
                                  dict(second, trade_id="future-lot", order_id="future-order")]
            self.assertEqual(tj.reconcile_fund_trades(broker, account, {config}, path=db)["filled"], 1)
            self.assertEqual(tj.reconcile_fund_trades(broker, account, {config}, path=db)["filled"], 0)
            self.assertFalse(tj.fund_reconciliation_needed(account, {config}, "2026-11-23", path=db))
            self.assertEqual(tj.executed_qty("fund", db), 5)
            self.assertFalse(tj.mark_execution("fund", status="partial", executed_qty=2, path=db))
            with tj.connect(db) as c:
                self.assertEqual(list(map(tuple, c.execute(
                    "SELECT trade_id,qty FROM trades ORDER BY trade_id"))), [("lot-1", 3), ("lot-2", 2)])
                self.assertEqual(c.execute(
                    "SELECT COUNT(*) FROM order_events WHERE status='filled'").fetchone()[0], 1)

    def test_chart_executions_filters_confirmed_trades_by_moscow_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            with tj.connect(db) as c:
                c.executemany(
                    "INSERT INTO trades (trade_id, ts, symbol, config, side, qty, price) "
                    "VALUES (?, ?, ?, ?, 'buy', 1, 100)",
                    [("utc", "2026-11-30T21:05:00Z", "A", "r1"),
                     ("local", "2026-12-01 09:00:00", "A", "r2"),
                     ("before", "2026-12-01T01:00:00+05:00", "A", "r1"),
                     ("other", "2026-12-01T12:00:00+03:00", "B", "r1"),
                     ("", "2026-12-01 09:01:00", "A", "r1")])
            days = ("2026-12-01", "2026-12-01")
            by_symbol = tj.chart_executions(*days, symbol="A", path=db)
            by_robot = tj.chart_executions(*days, config="r1", path=db)
            self.assertEqual({r["trade_id"] for r in by_symbol}, {"utc", "local"})
            self.assertEqual({r["trade_id"] for r in by_robot}, {"utc", "other"})

    def test_refresh_executions_reports_open_sent_new_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            tj.append(dict(row("cid-new", "sent"), symbol="FMMM@MISX", qty=6673), db)

            class Broker:
                def orders(self, account):
                    return [{"order_id": "ord-new", "status": "ORDER_STATUS_NEW",
                             "executed_quantity": {"value": "0"},
                             "order": {"client_order_id": "cid-new"}}]

            result = tj.refresh_executions(Broker(), "2102993", path=db)
            self.assertEqual(result["open_sent"], [{
                "client_order_id": "cid-new",
                "symbol": "FMMM@MISX",
                "side": "buy",
                "qty": 6673.0,
            }])

    def test_backup_is_readable(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "trades.db"
            tj.append(row("a"), db)
            dst = tj.backup(Path(tmp) / "backup.db", db)
            self.assertTrue(tj.exists("a", dst))


if __name__ == "__main__":
    unittest.main()
