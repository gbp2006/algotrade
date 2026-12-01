"""Боевой сигнал считается по своим барам и пишется в персональный журнал."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo import live_signal as sig  # noqa: E402
from algo.instance_configs import live_settings_from_store  # noqa: E402
from algo.robot_store import RobotStore  # noqa: E402


class FakeBroker:
    def __init__(self, m5):
        self.m5 = m5
        self.calls = []

    def bars(self, symbol, timeframe, start=None, end=None):
        self.calls.append((symbol, timeframe))
        return self.m5


def rising_bars() -> pd.DataFrame:
    idx = pd.date_range("2026-11-25 00:00", "2026-11-27 14:00", freq="5min")
    close = 12.0 + (idx - idx[0]).total_seconds() / 3600 * 0.001
    return pd.DataFrame({"open": close, "high": close + 0.01,
                         "low": close - 0.01, "close": close, "vol": 1.0},
                        index=idx)


class TestLiveSignal(unittest.TestCase):
    def test_donchian_uses_closed_minutes_before_broker_window(self):
        days = pd.bdate_range(end="2026-11-27", periods=30)
        m1 = pd.DataFrame(
            {"open": 12.0, "high": 12.1, "low": 11.9, "close": 12.0, "vol": 1.0},
            index=days + pd.Timedelta(hours=13, minutes=55),
        )
        # Пробой до начала окна M5, затем удержание позиции.
        m1.loc[m1.index[-10:], ["open", "high", "low", "close"]] += 1.0
        broker = FakeBroker(m1.loc[days[-1] - pd.Timedelta(days=10):].copy())
        # Свеча текущего дня из другого ТФ не должна менять вчерашний сигнал.
        m1.loc[m1.index[-1], "close"] = 1.0
        day = days[-1].date()
        symbol = "CNYRUBF@RTSX"
        iid = "donchian-test"
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(sig.market, "DB_PATH", Path(tmp) / "market.db"):
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            store.create_account({"id": "acc-1", "mode": "LIVE"})
            store.create_instance({
                "id": iid, "spec_id": "donchian", "mode": "live",
                "status": "active", "account": "acc-1", "instrument": "CNY",
                "pricing": "marketable",
                "params": {"entry": 20, "exit": 10, "entry_time": "13:55"},
            })
            settings = live_settings_from_store(store)
            sig.market.init_db()
            sig.market.upsert(m1, "OTHER@RTSX", "M1", "finam_m1")
            sig.market.upsert(m1, symbol, "M1", "iss")
            sig.market.upsert(m1.iloc[-20:], symbol, "M1", "finam_m1")
            plans, notes, recorded = sig.collect(store, settings, day, broker)
            self.assertEqual((plans, recorded), ({}, []))
            self.assertIn("закрытых дневных баров: 19", notes[0])

            old = m1.iloc[:-20].copy()
            # В первой дате добавляем минуту, чтобы проверить HLC вместо выборки одного бара.
            first = old.iloc[[0]].copy()
            first.index -= pd.Timedelta(minutes=1)
            first.loc[:, ["high", "low", "close"]] = [12.5, 11.5, 12.4]
            sig.market.upsert(pd.concat([first, old]), symbol, "M1", "finam_m1")
            history = sig.closed_daily(symbol, day)
            self.assertEqual(list(history.iloc[0][["high", "low", "close"]]),
                             [12.5, 11.5, 12.0])
            plans, notes, recorded = sig.collect(store, settings, day, broker)
            self.assertEqual(notes, [])
            self.assertEqual(next(iter(plans.values()))[symbol]["target"], 1)
            self.assertEqual(recorded[0]["price"], 13.0)
            self.assertEqual(recorded[0]["inputs"]["history_days"], 29)
            self.assertEqual(recorded[0]["inputs"]["signal_day"], str(days[-2].date()))

            with sig.market.connect() as con:
                con.execute("DELETE FROM bars WHERE source='finam_m1' AND symbol=? AND dt=?",
                            (symbol, str(m1.index[-2])))
            plans, notes, recorded = sig.collect(store, settings, day, broker)
            self.assertEqual((plans, recorded), ({}, []))
            self.assertIn("M1 по CNYRUBF@RTSX отстают от M5", notes[0])

    def test_signal_without_paper_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            store.create_account({"id": "acc-1", "mode": "LIVE"})
            store.create_instance({
                "id": "live-1", "spec_id": "prostushka", "mode": "live",
                "status": "active", "account": "acc-1", "pricing": "marketable",
                "instrument": "CNY", "exposure": 1.0,
                "params": {"ma_window": 200, "entry": "13:50",
                           "filter_bars": 0, "timeframe": 5},
            })
            settings = live_settings_from_store(store)
            broker = FakeBroker(rising_bars())
            with mock.patch.object(sig.market, "init_db"), \
                 mock.patch.object(sig.market, "upsert") as upsert:
                plans, notes, recorded = sig.collect(
                    store, settings, date(2026, 11, 27), broker)
            self.assertTrue(notes or plans)
            self.assertGreaterEqual(upsert.call_count, 1)
            self.assertEqual(upsert.call_args_list[0].args[2], "M5")
            self.assertEqual(len(recorded), 1)
            plan = next(iter(plans.values()))["CNYRUBF@RTSX"]
            self.assertEqual(plan["target"], 1)
            self.assertEqual(plan["when"], "13:50")
            rows = store.list_decisions("live-1")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["signal"], 1)
            self.assertEqual(rows[0]["symbol"], "CNYRUBF@RTSX")
            sid = recorded[0]["signal_id"]
            self.assertTrue(sid)
            self.assertEqual(plan["signal_ids"]["live-1"], sid)
            self.assertEqual(rows[0]["signal_id"], sid)
            self.assertEqual(rows[0]["status"], "noop")
            self.assertEqual(json.loads(rows[0]["inputs_json"])["strategy"],
                             "prostushka")
            self.assertIn("ma", json.loads(rows[0]["inputs_json"]))

    def test_repeated_collect_does_not_duplicate_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            store.create_account({"id": "acc-1", "mode": "LIVE"})
            store.create_instance({
                "id": "live-1", "spec_id": "prostushka", "mode": "live",
                "status": "active", "account": "acc-1", "pricing": "marketable",
                "instrument": "CNY", "exposure": 1.0,
                "params": {"ma_window": 200, "entry": "13:50",
                           "filter_bars": 0, "timeframe": 5},
            })
            settings = live_settings_from_store(store)
            broker = FakeBroker(rising_bars())
            with mock.patch.object(sig.market, "init_db"), \
                 mock.patch.object(sig.market, "upsert"):
                first_plans, _, _ = sig.collect(store, settings, date(2026, 11, 27), broker)
                second_plans, _, second = sig.collect(store, settings,
                                                       date(2026, 11, 27), broker)
            self.assertEqual(second, [])
            rows = store.list_decisions("live-1")
            self.assertEqual(len(rows), 1)
            for plans in (first_plans, second_plans):
                self.assertEqual(next(iter(plans.values()))["CNYRUBF@RTSX"]
                                 ["signal_ids"]["live-1"], rows[0]["signal_id"])


    def test_fund_robot_does_not_fetch_bars(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            store.create_account({"id": "acc-1", "mode": "LIVE"})
            for iid, spec in (("live-1", "prostushka"), ("mm-1", "money_market")):
                store.create_instance({
                    "id": iid, "spec_id": spec, "mode": "live",
                    "status": "active", "account": "acc-1", "pricing": "marketable",
                    "instrument": "CNY", "exposure": 1.0,
                    "params": ({"ma_window": 200, "entry": "13:50",
                                "filter_bars": 0, "timeframe": 5}
                               if spec == "prostushka" else
                               {"symbol": "FMMM@MISX", "min_balance": 5000}),
                })
            settings = live_settings_from_store(store)
            broker = FakeBroker(rising_bars())
            with mock.patch.object(sig.market, "init_db"), \
                 mock.patch.object(sig.market, "upsert"):
                plans, _, recorded = sig.collect(
                    store, settings, date(2026, 11, 27), broker)
            # Только M5+D1 торгового робота; фонд заявки не генерирует.
            self.assertEqual(len(broker.calls), 2)
            self.assertEqual([r["instance_id"] for r in recorded], ["live-1"])
            self.assertEqual(len(plans), 1)

    def test_forming_m5_bar_is_filtered_until_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            store.create_account({"id": "acc-1", "mode": "LIVE"})
            store.create_instance({
                "id": "u-1", "spec_id": "universal", "mode": "live",
                "status": "active", "account": "acc-1", "pricing": "marketable",
                "instrument": "CNY", "exposure": 1.0,
                "params": {"ref": "10:05", "entry": "13:30", "long_off": 0.004,
                           "short_off": 0.002, "hold": "daily", "exit": "10:20",
                           "short_friday": False},
            })
            settings = live_settings_from_store(store)
            idx = pd.date_range("2026-11-27 10:00", "2026-11-27 13:35", freq="5min")
            bars = pd.DataFrame(
                {"open": 12.0, "high": 12.2, "low": 12.0, "close": 12.0, "vol": 1.0},
                index=idx,
            )
            bars.loc["2026-11-27 13:30":, "close"] = 12.2
            broker = FakeBroker(bars)
            msk = timezone(timedelta(hours=3))
            with mock.patch.object(sig.market, "init_db"), \
                 mock.patch.object(sig.market, "upsert") as upsert, \
                 mock.patch.object(sig.market_events, "is_confirmed", return_value=False) as confirmed:
                # В 13:30:10 свеча 13:30 ещё формируется -> пропускаем.
                plans_early, notes_early, _ = sig.collect(
                    store, settings, date(2026, 11, 27), broker,
                    now=datetime(2026, 11, 27, 13, 30, 10, tzinfo=msk),
                )
                self.assertEqual(plans_early, {})
                self.assertIn("решения на 2026-11-27 ещё нет", notes_early[0])
                upserted_m5 = upsert.call_args_list[0].args[0]
                self.assertEqual(upserted_m5.index.max(), pd.Timestamp("2026-11-27 13:25"))

                # Граница свечи по часам ещё не означает публикацию у брокера.
                scheduled = {"slot_time": "13:35",
                             "now": datetime(2026, 11, 27, 13, 35, 18, tzinfo=msk)}
                broker.calls.clear()
                plans_wait, notes_wait, recorded = sig.collect(
                    store, settings, date(2026, 11, 27), broker, **scheduled,
                )
                self.assertEqual((plans_wait, recorded), ({}, []))
                self.assertIn("закрытие M5 13:30 по CNYRUBF@RTSX не подтверждено", notes_wait[0])
                self.assertEqual(broker.calls, [])
                confirmed.assert_called_once_with(
                    "CNYRUBF@RTSX", datetime(2026, 11, 27, 13, 34),
                    as_of=datetime(2026, 11, 27, 13, 35, 18),
                )

                confirmed.return_value = True
                plans_missing, notes_missing, recorded = sig.collect(
                    store, settings, date(2026, 11, 27),
                    FakeBroker(bars.drop(pd.Timestamp("2026-11-27 13:30"))), **scheduled,
                )
                self.assertEqual((plans_missing, recorded), ({}, []))
                self.assertIn("Финам не вернул M5 13:30", notes_missing[0])

                # Подтверждение пришло, а в ответе Финама есть точная свеча входа.
                plans_ok, notes_ok, _ = sig.collect(
                    store, settings, date(2026, 11, 27), broker, **scheduled,
                )
                scheduled["now"] += timedelta(minutes=1)
                plans_late, notes_late, recorded = sig.collect(
                    store, settings, date(2026, 11, 27), broker, **scheduled,
                )
                self.assertEqual((plans_late, recorded), ({}, []))
                self.assertIn("не подтверждено в минуту слота", notes_late[0])
            self.assertEqual(notes_ok, [])
            self.assertEqual(next(iter(plans_ok.values()))["CNYRUBF@RTSX"]["target"], 1)

    def test_wait_for_entry_close_until_confirmation_or_end_of_slot(self):
        bar = pd.Timestamp("2026-11-27 13:30")
        symbol = "CNYRUBF@RTSX"
        with mock.patch.object(sig.time, "sleep") as sleep, \
             mock.patch.object(sig.market_events, "is_confirmed",
                               side_effect=[False, True]) as confirmed, \
             mock.patch.object(sig, "_now_msk", side_effect=[
                 datetime(2026, 11, 27, 13, 35, 15),
                 datetime(2026, 11, 27, 13, 35, 17),
             ]):
            self.assertTrue(sig._await_entry_close(symbol, bar, None))
            sleep.assert_called_once_with(2)
            self.assertEqual(confirmed.call_count, 2)

        with mock.patch.object(sig.time, "sleep") as sleep, \
             mock.patch.object(sig.market_events, "is_confirmed",
                               return_value=False) as confirmed, \
             mock.patch.object(sig, "_now_msk", side_effect=[
                 datetime(2026, 11, 27, 13, 35, 59),
                 datetime(2026, 11, 27, 13, 36),
             ]):
            self.assertFalse(sig._await_entry_close(symbol, bar, None))
            sleep.assert_called_once_with(1)
            self.assertEqual(confirmed.call_count, 1)

    def test_morning_and_friday_exits_work_in_live_signal(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            store.create_account({"id": "acc-1", "mode": "LIVE"})
            store.create_instance({
                "id": "u-morn", "spec_id": "universal", "mode": "live",
                "status": "active", "account": "acc-1", "pricing": "marketable",
                "instrument": "CNY", "exposure": 1.0,
                "params": {"ref": "10:05", "entry": "13:30", "long_off": 0.004,
                           "short_off": 0.002, "hold": "morning", "exit": "10:20",
                           "short_friday": False},
            })
            store.create_instance({
                "id": "p-fri", "spec_id": "prostushka", "mode": "live",
                "status": "active", "account": "acc-1", "pricing": "marketable",
                "instrument": "CNY", "exposure": 1.0,
                "params": {"ma_window": 200, "entry": "13:50", "filter_bars": 0,
                           "short_friday": False, "timeframe": 60, "close_friday": True},
            })
            settings = live_settings_from_store(store)
            idx = pd.date_range("2026-11-25 09:00", "2026-11-27 23:45", freq="5min")
            close = 12.0 + (idx - idx[0]).total_seconds() / 3600 * 0.001
            bars = pd.DataFrame({"open": close, "high": close + 0.01,
                                 "low": close - 0.01, "close": close, "vol": 1.0},
                                index=idx)
            broker = FakeBroker(bars)
            msk = timezone(timedelta(hours=3))
            with mock.patch.object(sig.market, "init_db"), \
                 mock.patch.object(sig.market, "upsert"):
                # Утро 27.11 10:20: утренний выход для hold="morning".
                s_morn = replace(settings, robots={"u-morn": settings.robots["u-morn"]})
                p1, n1, r1 = sig.collect(
                    store, s_morn, date(2026, 11, 27), broker,
                    now=datetime(2026, 11, 27, 10, 20, 5, tzinfo=msk),
                    slot_time="10:20",
                )
                self.assertEqual(n1, [])
                self.assertEqual(next(iter(p1.values()))["CNYRUBF@RTSX"]["target"], 0)
                self.assertIn("утренний выход", r1[0]["detail"])

                # Четверг 26.11 в слот 23:40: пятничное закрытие не запускается.
                s_fri = replace(settings, robots={"p-fri": settings.robots["p-fri"]})
                p_thu, n_thu, _ = sig.collect(
                    store, s_fri, date(2026, 11, 26), broker,
                    now=datetime(2026, 11, 26, 23, 40, 5, tzinfo=msk),
                    slot_time="23:40",
                )
                self.assertEqual(p_thu, {})
                self.assertIn("только по пятницам", n_thu[0])

                # Пятница 27.11 в слот 23:40: закрытие позиций на выходные.
                p_fri, n_fri, r_fri = sig.collect(
                    store, s_fri, date(2026, 11, 27), broker,
                    now=datetime(2026, 11, 27, 23, 40, 5, tzinfo=msk),
                    slot_time="23:40",
                )
                self.assertEqual(n_fri, [])
                self.assertEqual(next(iter(p_fri.values()))["CNYRUBF@RTSX"]["target"], 0)
                self.assertIn("пятничное закрытие", r_fri[0]["detail"])

    def test_channel_break_tracks_entry_day_in_collect(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            store.create_account({"id": "acc-1", "mode": "LIVE"})
            store.create_instance({
                "id": "cb-1", "spec_id": "channel_break", "mode": "live",
                "status": "active", "account": "acc-1", "pricing": "marketable",
                "instrument": "CNY", "exposure": 1.0,
                "params": {"start": "01:00", "switch": "13:00", "direction": "long",
                           "sl": 5.0, "mode": "day", "boundary": "first_bar"},
            })
            settings = live_settings_from_store(store)
            rows = []
            days = pd.bdate_range("2026-11-25", periods=4)
            for i, d in enumerate(days):
                base = 100.0 + i * 2.0
                for t in pd.date_range(d + pd.Timedelta(hours=9), d + pd.Timedelta(hours=16), freq="5min"):
                    c = base + (5.0 if t.hour >= 14 else 0.0)
                    rows.append((t, base, c + 0.5, c - 0.5, c, 10.0))
            bars = pd.DataFrame(rows, columns=["dt", "open", "high", "low", "close", "vol"]).set_index("dt")
            broker = FakeBroker(bars)
            msk = timezone(timedelta(hours=3))
            d_today = days[-1].date()
            store.set_runtime("cb-1", {"symbol": "CNYRUBF@RTSX", "position": 1, "last_price": 111.0})
            store.add_decision("cb-1", d_today, "14:05", "CNYRUBF@RTSX", 1, 111.0, "пробой HH",
                               signal_id="sig-entry", status="sent")
            with mock.patch.object(sig.market, "init_db"), \
                 mock.patch.object(sig.market, "upsert"):
                plans, _, _ = sig.collect(
                    store, settings, d_today, broker,
                    now=datetime(d_today.year, d_today.month, d_today.day, 15, 0, tzinfo=msk),
                )
            self.assertEqual(next(iter(plans.values()))["CNYRUBF@RTSX"]["target"], 1)


if __name__ == "__main__":
    unittest.main()
