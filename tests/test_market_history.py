"""Закрытые M1 и независимые курсоры текущих данных и архива."""

import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from fastapi import HTTPException, Response

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from algo import market_events, market_history, store
from algo.broker.finam import FinamBroker
from web import market_history_api


class MarketHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = patch.object(store, "DB_PATH", Path(tmp.name) / "market.db")
        db.start()
        self.addCleanup(db.stop)
        self.symbol = "CNYRUBF@RTSX"
        market_history.add(self.symbol, "Юань", dt.date(2026, 11, 1))
        self.now = dt.datetime(2026, 11, 30, 14, 0, 21)
        self.calls = []

    def bars(self, symbol, timeframe, start, end):
        self.calls.append((symbol, timeframe, start, end))
        right = dt.datetime.fromisoformat(end).astimezone(market_history.MSK).replace(tzinfo=None)
        index = pd.DatetimeIndex([right - dt.timedelta(minutes=1), right])
        return pd.DataFrame({column: [12.1, 12.2] for column in store.COLS}, index=index)

    def row(self):
        return market_history.instruments()[0]

    def test_schedule_reads_the_exact_registered_contract_without_caching(self):
        response = Response()
        broker = FinamBroker(secret="test")
        payload = {"symbol": self.symbol, "sessions": [
            {"type": "CORE_TRADING", "interval": {
                "start_time": "2026-12-01T06:00:00Z", "end_time": "2026-12-01T16:00:00Z"}},
            {"type": "EARLY_TRADING", "interval": {
                "start_time": "2026-12-01T07:00:00+03:00", "end_time": "2026-12-01T06:00:00Z"}},
        ]}
        with patch.object(FinamBroker, "service", return_value=broker), \
                patch.object(broker, "_call", return_value=payload) as call:
            result = market_history_api.schedule(self.symbol, response)
        call.assert_called_once_with("GET", f"/v1/assets/{self.symbol}/schedule")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(result["checked_at"].tzinfo, dt.timezone.utc)
        self.assertEqual([session["type"] for session in result["sessions"]],
                         ["EARLY_TRADING", "CORE_TRADING"])
        self.assertEqual(result["sessions"][0]["start"].isoformat(), "2026-12-01T04:00:00+00:00")

    def test_schedule_handles_missing_invalid_and_empty_data(self):
        broker = FinamBroker(secret="test")
        with patch.object(FinamBroker, "service", return_value=broker) as service:
            with self.assertRaises(HTTPException) as unknown:
                market_history_api.schedule("OTHER@RTSX", Response())
            self.assertEqual(unknown.exception.status_code, 404)
            service.assert_not_called()
            with patch.object(broker, "_call", return_value={"symbol": "OTHER@RTSX"}):
                with self.assertLogs("web.market_history_api", level="WARNING"):
                    with self.assertRaises(HTTPException) as invalid:
                        market_history_api.schedule(self.symbol, Response())
                self.assertEqual(invalid.exception.status_code, 502)
            with patch.object(broker, "_call", return_value={"symbol": self.symbol}):
                self.assertEqual(market_history_api.schedule(self.symbol, Response())["sessions"], [])

    def test_history_does_not_move_recent_cursor_and_excludes_open_minute(self):
        market_history.collect(self, self.row(), self.now, recent=True)
        current = self.row()
        self.assertEqual(current["last_bar"], "2026-11-30 13:59:00")
        self.assertEqual(current["recent_until"], "2026-11-30 14:00:00")
        market_history.collect(self, current, self.now, recent=False)
        after = self.row()
        self.assertLess(after["history_before"], current["history_before"])
        self.assertEqual(after["recent_until"], current["recent_until"])
        self.assertEqual(after["last_bar"], current["last_bar"])
        rows = market_history.candles(self.symbol, "M5",
                                     self.now - dt.timedelta(hours=1), self.now)
        self.assertEqual(rows, [["30.11.2026 13:55", 12.1, 12.1, 12.1, 12.1]])

    def test_failed_range_retried_after_restart(self):
        with patch.object(self, "bars", side_effect=ConnectionError), self.assertLogs():
            market_history.collect(self, self.row(), self.now, recent=True)
        self.assertIsNone(self.row()["recent_until"])
        self.assertTrue(self.row()["recent_error"])
        market_history.collect(self, self.row(), self.now + dt.timedelta(minutes=1), recent=True)
        self.assertEqual(self.calls[-1][3], "2026-11-30T11:00:00+00:00")
        event = self.row()["collection_events"][0]
        self.assertEqual((event["failures"], event["inserted"]), (1, 1))
        self.assertTrue(event["resolved_at"])
        market_history.collect(self, self.row(), self.now + dt.timedelta(hours=1), recent=True)
        self.assertEqual(self.calls[-1][2], "2026-11-30T10:55:00+00:00")
        self.assertEqual(self.row()["recent_until"], "2026-11-30 15:00:00")
        self.assertFalse(self.row()["recent_error"])

    def test_minute_events_follow_rest_confirmation_and_keep_original_snapshot(self):
        def candles(minutes, prices):
            return pd.DataFrame(dict.fromkeys(store.COLS, prices),
                                index=pd.DatetimeIndex(minutes))

        old, first, late, third, current = [
            dt.datetime(2026, 11, 30, 13, 58) + dt.timedelta(minutes=offset)
            for offset in range(5)
        ]
        with patch.object(self, "bars", return_value=candles([old, first, late], [1, 2, 3])):
            market_history.collect(self, self.row(), self.now, recent=True)
            market_history.collect(self, self.row(), self.now, recent=False)
        events = market_events.read_since(self.symbol, 0)
        self.assertEqual([(event.minute, event.close) for event in events], [(first, 2)])
        observed_at = events[0].observed_at
        self.assertTrue(market_events.is_confirmed(self.symbol, first, as_of=observed_at))
        self.assertFalse(market_events.is_confirmed(
            self.symbol, first, as_of=observed_at - dt.timedelta(seconds=1)))
        self.assertFalse(market_events.is_confirmed(self.symbol, late, as_of=observed_at))
        self.assertFalse(market_events.is_confirmed("USDRUBF@RTSX", first, as_of=observed_at))
        cursor = market_events.latest_id(self.symbol)
        self.assertEqual(cursor, events[0].id)

        next_poll = self.now + dt.timedelta(minutes=2)
        with patch.object(self, "bars", return_value=candles([first, third, current], [4, 5, 6])):
            market_history.collect(self, self.row(), next_poll, recent=True)
        self.assertEqual(
            [event.minute for event in market_events.read_since(self.symbol, cursor)], [third]
        )
        with patch.object(self, "bars", return_value=candles([first, late, third], [4, 7, 5])):
            market_history.collect(self, self.row(), next_poll + dt.timedelta(minutes=1), recent=True)
        third_event, = market_events.read_since(self.symbol, cursor, limit=1)
        late_event, = market_events.read_since(self.symbol, third_event.id)
        self.assertEqual((third_event.minute, late_event.minute, late_event.volume), (third, late, 7))
        self.assertEqual(market_events.read_since(self.symbol, 0)[0], events[0])
        self.assertEqual(store.read(self.symbol, source=market_history.SOURCE).loc[first, "close"], 4)
        self.assertEqual(market_events.read_since("USDRUBF@RTSX", 0), [])

    def test_minute_events_recover_failed_request_and_commit_atomically(self):
        with patch.object(self, "bars", side_effect=ConnectionError), self.assertLogs():
            market_history.collect(self, self.row(), self.now, recent=True)
        self.assertEqual(market_events.latest_id(self.symbol), 0)
        self.assertIsNone(self.row()["recent_until"])

        def fail_after_publish(con, symbol, bars, observed_at):
            original_publish(con, symbol, bars, observed_at)
            raise RuntimeError("сбой записи")

        original_publish = market_events.publish
        retry = self.now + dt.timedelta(minutes=3)
        with patch.object(market_events, "publish", side_effect=fail_after_publish), self.assertLogs():
            market_history.collect(self, self.row(), retry, recent=True)
        self.assertEqual(market_events.latest_id(self.symbol), 0)
        self.assertIsNone(self.row()["last_bar"])
        self.assertIsNone(self.row()["recent_until"])

        market_history.collect(self, self.row(), retry, recent=True)
        cursor = market_events.latest_id(self.symbol)
        recovered, = market_events.read_since(self.symbol, 0)
        self.assertEqual(recovered.minute, dt.datetime(2026, 11, 30, 13, 59))
        self.assertEqual(self.row()["recent_until"], "2026-11-30 14:00:00")
        # Следующий запрос охватывает весь разрыв, включая минуты без предыдущего опроса.
        index = pd.DatetimeIndex(pd.date_range("2026-11-30 14:00", periods=4, freq="min"))
        with patch.object(self, "bars", return_value=pd.DataFrame(1.0, index=index, columns=store.COLS)):
            market_history.collect(self, self.row(), retry, recent=True)
        self.assertEqual(
            [event.minute for event in market_events.read_since(self.symbol, cursor)],
            index[:3].to_pydatetime().tolist(),
        )

    def test_rolling_audit_repairs_partial_success_and_keeps_unreturned_bars(self):
        index = pd.DatetimeIndex(["2026-11-30 11:00", "2026-11-30 11:01"])
        first = pd.DataFrame(1.0, index=index, columns=store.COLS)
        with patch.object(self, "bars", return_value=first):
            market_history.collect(self, self.row(), self.now, recent=True)

        index = pd.DatetimeIndex(["2026-11-30 11:00", "2026-11-30 11:02"])
        partial_repair = pd.DataFrame(2.0, index=index, columns=store.COLS)
        with patch.object(self, "bars", return_value=partial_repair) as bars:
            market_history.audit(self, self.row(), self.now)
            market_history.audit(self, self.row(), self.now + dt.timedelta(minutes=1))
            self.assertEqual(bars.call_count, 1)
        candles = store.read(self.symbol, source=market_history.SOURCE)
        self.assertEqual(candles["close"].tolist(), [2.0, 1.0, 2.0])
        self.assertEqual(market_events.read_since(self.symbol, 0), [])
        event = self.row()["collection_events"][0]
        self.assertEqual((event["phase"], event["inserted"], event["corrected"]), ("rolling", 1, 1))

    def test_archive_audit_resumes_from_persisted_cursor_even_on_empty_reply(self):
        with patch.object(self, "bars", return_value=pd.DataFrame()) as bars:
            market_history.collect(self, self.row(), self.now, recent=True)
            while self.row()["history_before"][:10] != self.row()["history_start"]:
                market_history.collect(self, self.row(), self.now, recent=False)
            market_history.audit(self, self.row(), self.now)
            first_end = bars.call_args.args[3]
            market_history.audit(self, self.row(), self.now)
            self.assertEqual(bars.call_args.args[2], first_end)
        self.assertEqual(self.row()["archive_checked_until"], "2026-11-15 00:00:00")
        self.assertEqual(self.row()["collection_events"], [])

    def test_earlier_date_extends_existing_instrument_without_reloading_recent_range(self):
        with patch.object(self, "bars", return_value=pd.DataFrame()) as bars:
            market_history.collect(self, self.row(), self.now, recent=True)
            while self.row()["history_before"][:10] != self.row()["history_start"]:
                market_history.collect(self, self.row(), self.now, recent=False)
            old = self.row()
            market_history.add(self.symbol, "Юань", dt.date(2026, 10, 30))
            market_history.collect(self, self.row(), self.now, recent=False)
            self.assertEqual(bars.call_args.args[2:], (
                "2026-10-29T21:00:00+00:00", "2026-10-31T21:00:00+00:00",
            ))
        self.assertEqual(self.row()["recent_until"], old["recent_until"])
        self.assertEqual(self.row()["history_before"], "2026-10-30 00:00:00")

    def test_running_collector_discovers_new_robot_contract(self):
        symbol = "SiZ6@RTSX"
        seen = []

        def seed(known):
            seen.append(known)
            if len(seen) == 1:
                return False
            market_history.add(symbol, "Доллар", dt.date(2026, 11, 1))
            return True

        with patch.object(market_history, "WAKE") as wake, patch.object(
            market_history.FinamBroker, "service", return_value=self,
        ):
            wake.wait.side_effect = [None, StopIteration]
            with self.assertRaises(StopIteration):
                market_history.run(seed)

        self.assertEqual(seen, [{self.symbol}, {self.symbol}])
        self.assertIn(symbol, {call[0] for call in self.calls})


if __name__ == "__main__":
    unittest.main()
