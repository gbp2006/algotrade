"""Тесты общего расписания торгов и визуального календаря брокера."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo import broker_schedule, robot_schedule, scheduler  # noqa: E402
from algo.robot_store import RobotStore
from tests.test_http_api import request
from web import app as web_app, instances_api as api

MSK = timezone(timedelta(hours=3))


class BrokerScheduleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test.db"
        self.store = RobotStore(self.db_path)
        self.store.init_db()

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults_and_window_bounds(self):
        cfg = self.store.get_broker_schedule("finam")
        self.assertEqual(cfg["weekdays"], [0, 1, 2, 3, 4])
        self.assertEqual(cfg["start_time"], "09:00")
        self.assertEqual(cfg["end_time"], "23:30")

        # 2026-12-02 — среда
        self.assertTrue(broker_schedule.evaluate_moment(
            datetime(2026, 12, 2, 9, 0, tzinfo=MSK), self.store)[0])
        self.assertTrue(broker_schedule.evaluate_moment(
            datetime(2026, 12, 2, 23, 30, tzinfo=MSK), self.store)[0])
        ok, reason = broker_schedule.evaluate_moment(
            datetime(2026, 12, 2, 23, 40, tzinfo=MSK), self.store)
        self.assertFalse(ok)
        self.assertIn("09:00–23:30", reason)

        # 2026-12-05 — суббота (выходной по умолчанию)
        ok, _ = broker_schedule.evaluate_moment(
            datetime(2026, 12, 5, 12, 0, tzinfo=MSK), self.store)
        self.assertFalse(ok)

    def test_calendar_overrides_block_and_allow(self):
        # Блокируем среду 2026-12-02 (праздник / высокая волатильность)
        self.store.upsert_calendar_override(
            "finam", "2026-12-02", "blocked", reason="Высокая волатильность")
        ok, reason = broker_schedule.evaluate_moment(
            datetime(2026, 12, 2, 13, 50, tzinfo=MSK), self.store)
        self.assertFalse(ok)
        self.assertIn("Высокая волатильность", reason)

        # Разрешаем субботу 2026-12-05 с особым окном 10:00-18:00
        self.store.upsert_calendar_override(
            "finam", "2026-12-05", "allowed",
            start_time="10:00", end_time="18:00", reason="Рабочая суббота")
        self.assertTrue(broker_schedule.evaluate_moment(
            datetime(2026, 12, 5, 11, 0, tzinfo=MSK), self.store)[0])
        self.assertFalse(broker_schedule.evaluate_moment(
            datetime(2026, 12, 5, 19, 0, tzinfo=MSK), self.store)[0])

        cal = broker_schedule.month_calendar(2026, 12, self.store)
        by_day = {d["day"]: d for d in cal["days"]}
        self.assertFalse(by_day["2026-12-02"]["allowed"])
        self.assertEqual(by_day["2026-12-02"]["source"], "blocked")
        self.assertTrue(by_day["2026-12-05"]["allowed"])
        self.assertEqual(by_day["2026-12-05"]["source"], "allowed")
        self.assertTrue(by_day["2026-12-05"]["custom_hours"])

        # Удаление переопределения возвращает к правилу недели
        self.assertTrue(self.store.delete_calendar_override("finam", "2026-12-02"))
        self.assertTrue(broker_schedule.evaluate_moment(
            datetime(2026, 12, 2, 13, 50, tzinfo=MSK), self.store)[0])

    def test_robot_schedule_must_fit_broker_window(self):
        inst = self.store.create_instance({
            "id": "test-bot", "name": "Test Bot", "spec_id": "prostushka",
            "mode": "paper", "params": {"entry": "13:50"},
        })
        with self.assertRaises(ValueError):
            robot_schedule.save_schedule(self.store, inst, {
                "times": ["23:40"], "weekdays": [0, 1, 2, 3, 4],
                "command": "./run.sh paper-live --config test-bot",
            })
        with self.assertRaises(ValueError):
            robot_schedule.save_schedule(self.store, inst, {
                "times": ["13:50"], "weekdays": [0, 5],
                "command": "./run.sh paper-live --config test-bot",
            })

        # Валидное расписание сохраняется, а при сужении окна брокера появляется конфликт
        robot_schedule.save_schedule(self.store, inst, {
            "times": ["13:50"], "weekdays": [0, 1, 2, 3, 4],
            "timeout": 1800,
            "command": "./run.sh paper-live --config test-bot",
        })
        self.assertEqual(broker_schedule.check_robot_schedules(self.store), [])
        self.store.save_broker_schedule("finam", [0, 1, 2, 3, 4], "09:00", "13:00")
        conflicts = broker_schedule.check_robot_schedules(self.store)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["instance_id"], "test-bot")

    def test_scheduler_skips_blocked_day_and_after_2330_interval(self):
        self.store.upsert_job({
            "id": "inst:fixed-bot:schedule", "owner": "fixed-bot",
            "command": "echo fixed", "times": ["13:50"],
            "weekdays": [0, 1, 2, 3, 4], "enabled": True,
        })
        self.store.upsert_job({
            "id": "inst:interval-bot:schedule", "owner": "interval-bot",
            "command": "echo interval", "times": [],
            "weekdays": [0, 1, 2, 3, 4], "interval_min": 10,
            "hours_from": 9, "hours_to": 23, "enabled": True,
        })
        self.store.upsert_calendar_override(
            "finam", "2026-12-02", "blocked", reason="Праздник")

        old_mode = os.environ.get("ALGO_SCHEDULER_MODE")
        os.environ["ALGO_SCHEDULER_MODE"] = "robots"
        try:
            # 13:50 в заблокированный день: fixed-bot -> skipped в scheduler_runs
            scheduler.run_once(
                now=datetime(2026, 12, 2, 13, 50, tzinfo=MSK),
                execute=True, store=self.store,
            )
            runs = self.store.list_runs(job_id="inst:fixed-bot:schedule", limit=5)
            self.assertEqual(runs[0]["status"], "skipped")
            self.assertIn("Праздник", runs[0]["detail"])

            # 23:40 в рабочий день: слот 23:40 не должен запускаться (за 23:30)
            scheduler.run_once(
                now=datetime(2026, 12, 3, 23, 40, tzinfo=MSK),
                execute=True, store=self.store,
            )
            iruns = self.store.list_runs(job_id="inst:interval-bot:schedule", limit=50)
            self.assertNotIn("2026-12-03 23:40", {r["slot"] for r in iruns})
        finally:
            if old_mode is None:
                os.environ.pop("ALGO_SCHEDULER_MODE", None)
            else:
                os.environ["ALGO_SCHEDULER_MODE"] = old_mode

    def test_http_api_broker_schedule_and_calendar(self):
        old_store = api._default_store
        api._default_store = self.store
        try:
            st, data = request(web_app.app, "GET", "/api/brokers/finam/schedule?month=2026-12")
            self.assertEqual(st, 200)
            self.assertEqual(data["schedule"]["start_time"], "09:00")
            self.assertEqual(data["schedule"]["end_time"], "23:30")
            self.assertEqual(len(data["calendar"]["days"]), 31)

            st2, data2 = request(web_app.app, "PUT", "/api/brokers/finam/calendar/2026-12-31", {
                "status": "blocked", "reason": "Новый год",
            })
            self.assertEqual(st2, 200)
            self.assertEqual(data2["reason"], "Новый год")

            st3, _ = request(web_app.app, "PUT", "/api/brokers/finam/schedule", {
                "weekdays": [0, 1, 2, 3, 4],
                "start_time": "09:00",
                "end_time": "23:30",
            })
            self.assertEqual(st3, 200)

            st4, data4 = request(web_app.app, "DELETE", "/api/brokers/finam/calendar/2026-12-31")
            self.assertEqual(st4, 200)
            self.assertTrue(data4["removed"])
        finally:
            api._default_store = old_store


if __name__ == "__main__":
    unittest.main()
