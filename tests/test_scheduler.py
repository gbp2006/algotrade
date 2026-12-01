"""Тесты расписания внутреннего планировщика (без запуска задач). ./run.sh test"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from algo import scheduler as sch  # noqa: E402
from algo.robot_store import RobotStore  # noqa: E402


class TestScheduler(unittest.TestCase):
    def test_due_times(self):
        task = sch.Job(id="daily", command="echo", times=("13:55",))
        wed = datetime(2026, 11, 25, 13, 55)
        self.assertTrue(sch.due(task, wed, {}))
        self.assertFalse(sch.due(task, datetime(2026, 11, 25, 13, 54), {}))
        self.assertFalse(sch.due(task, datetime(2026, 11, 28, 13, 55), {}))  # суббота
        self.assertFalse(sch.due(
            task, wed, {"daily": wed.strftime("%Y-%m-%d %H:%M")}))

    def test_every_ten_minutes(self):
        task = sch.Job(id="update_live", command="echo", interval_min=10)
        self.assertTrue(sch.due(task, datetime(2026, 11, 25, 10, 10), {}))
        self.assertFalse(sch.due(task, datetime(2026, 11, 25, 10, 11), {}))

    def test_mode_default_and_legacy_flags(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(sch.mode(), "off")
        with mock.patch.dict("os.environ", {"ALGO_SCHEDULER_MODE": "robots"}, clear=True):
            self.assertEqual(sch.mode(), "robots")
        with mock.patch.dict("os.environ", {"ALGO_SCHEDULER_MODE": "all"}, clear=True):
            self.assertEqual(sch.mode(), "all")
        # старый drop-in WSL продолжает работать до обновления юнита
        with mock.patch.dict("os.environ", {
            "ALGO_SCHEDULER_SHADOW": "0", "ALGO_SCHEDULER_ONLY_ROBOTS": "1",
        }, clear=True):
            self.assertEqual(sch.mode(), "robots")
        with mock.patch.dict("os.environ", {"ALGO_SCHEDULER_SHADOW": "0"}, clear=True):
            self.assertEqual(sch.mode(), "all")

    def test_command_placeholders(self):
        slot = datetime(2026, 11, 27, 14, 0)
        self.assertEqual(
            sch.format_command("./run.sh live --day {date} # {time}", slot),
            "./run.sh live --day 2026-11-27 # 14:00")
        self.assertEqual(sch.format_command("echo {unknown}", slot), "echo {unknown}")

    def test_only_robot_jobs_execute(self):
        robot_job = sch.Job(id="inst:x:schedule", command="echo", owner="x")
        system_job = sch.Job(id="daily", command="echo", owner="system")
        with mock.patch.dict("os.environ", {"ALGO_SCHEDULER_MODE": "robots"}, clear=True):
            self.assertTrue(sch.is_real(robot_job))
            self.assertFalse(sch.is_real(system_job))
        with mock.patch.dict("os.environ", {"ALGO_SCHEDULER_MODE": "off"}, clear=True):
            self.assertFalse(sch.is_real(robot_job))
        with mock.patch.dict("os.environ", {"ALGO_SCHEDULER_MODE": "all"}, clear=True):
            self.assertTrue(sch.is_real(system_job))

    def test_system_slots_are_only_logged(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, log = Path(tmp) / "state.json", Path(tmp) / "scheduler.log"
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            store.upsert_job({"id": "daily", "owner": "system", "command": "echo",
                              "times": ["13:55"]})
            with mock.patch.multiple(sch, STATE=state, LOG=log):
                fired = sch.run_once(datetime(2026, 11, 25, 13, 55),
                                     execute=False, store=store)
            self.assertIn("daily", fired)
            text = log.read_text(encoding="utf-8")
            self.assertIn("SKIP-SYSTEM daily", text)
            self.assertNotIn("RUN ", text)
            self.assertEqual(json.loads(state.read_text())["daily"],
                             "2026-11-25 13:55")
            runs = store.list_runs()
            self.assertTrue(any(r["status"] == "log_only" for r in runs))

    def test_multiple_jobs_and_dedupe(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            store.upsert_job({"id": "inst:x:schedule", "owner": "x",
                              "command": "echo", "times": ["13:55"]})
            store.upsert_job({"id": "custom-system", "owner": "system",
                              "command": "echo", "times": ["13:55"]})
            self.assertEqual(len(store.list_jobs()), 2)
            now = datetime(2026, 11, 25, 13, 55)
            first = sch.run_once(now, execute=False, store=store)
            second = sch.run_once(now, execute=False, store=store)
            self.assertIn("custom-system", first)
            self.assertEqual(second, [])  # слоты уже заняты

    def test_drop_legacy_system_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            for jid in ("daily", "channel", "custom-system"):
                store.upsert_job({"id": jid, "owner": "system", "command": "echo",
                                  "times": ["13:55"]})
            self.assertEqual(sch.drop_system_jobs(store), 2)
            self.assertEqual([j["id"] for j in store.list_jobs()], ["custom-system"])

    def test_instance_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            store.create_instance({
                "id": "p-test", "spec_id": "prostushka", "mode": "paper",
                "status": "active", "params": {"entry": "13:40"},
            })
            store.create_instance({
                "id": "c-test", "spec_id": "channel_break", "mode": "paper",
                "status": "active", "params": {"start": "01:00", "switch": "13:00"},
            })
            jobs = sch.instance_jobs(store)
            ids = {j.id for j in jobs}
            self.assertIn("inst:p-test:entry", ids)
            self.assertIn("inst:c-test:channel", ids)
            entry = next(j for j in jobs if j.id == "inst:p-test:entry")
            self.assertEqual(entry.times, ("13:40",))
            self.assertIn("--date {date}", entry.catchup_template)
            self.assertEqual(sch.sync_instance_jobs(store), len(jobs))
            self.assertEqual(sch.sync_instance_jobs(store), 0)

    def test_custom_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            store.upsert_job({"id": "p-base-entry", "owner": "p-base",
                              "command": "./run.sh paper-live --config p-base",
                              "times": ["13:50"]})
            jobs = sch.load_jobs(store)
            self.assertEqual([j.id for j in jobs], ["p-base-entry"])
            self.assertTrue(sch.due(jobs[0], datetime(2026, 11, 25, 13, 50), {}))


    def test_funds_skip_without_equity(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RobotStore(Path(tmp) / "robots.db")
            store.init_db()
            store.create_account({"id": "211", "mode": "LIVE", "key_ref": "acc:211"})
            store.create_instance({"id": "r1", "spec_id": "prostushka",
                                   "mode": "live", "status": "active",
                                   "account": "211", "pricing": "marketable"})
            job = sch.Job(id="inst:r1:schedule", command="echo", owner="r1")
            from algo.broker import finam as finam_mod  # noqa: PLC0415
            from algo.broker import live_guard as guard_mod  # noqa: PLC0415
            with mock.patch("algo.broker.secrets.resolve_secret", return_value="s"), \
                 mock.patch.object(finam_mod, "FinamBroker"), \
                 mock.patch.object(guard_mod, "account_equity") as equity:
                equity.return_value = 0.0
                self.assertEqual(sch.funds_skip(job, store),
                                 sch.FundsSkip("211: пустой счёт", empty_account=True))
                equity.return_value = None
                self.assertEqual(sch.funds_skip(job, store),
                                 sch.FundsSkip("211: брокер не подтвердил капитал"))

    def test_zero_equity_slot_is_not_executed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            store = RobotStore(tmp / "robots.db")
            store.init_db()
            store.upsert_job({"id": "inst:r1:schedule", "owner": "r1",
                              "command": "echo", "times": ["13:55"]})
            with mock.patch.multiple(sch, STATE=tmp / "state.json",
                                     LOG=tmp / "scheduler.log"), \
                 mock.patch.dict("os.environ", {"ALGO_SCHEDULER_MODE": "robots"},
                                 clear=True), \
                 mock.patch.object(sch, "funds_skip",
                                   side_effect=[sch.FundsSkip("211: пустой счёт", empty_account=True),
                                                sch.FundsSkip("211: брокер не подтвердил капитал")]), \
                 mock.patch.object(sch.subprocess, "run") as run:
                fired = sch.run_once(datetime(2026, 11, 25, 13, 55),
                                     execute=True, store=store)
                self.assertFalse((tmp / "scheduler.log").exists())
                sch.run_once(datetime(2026, 11, 26, 13, 55),
                             execute=True, store=store)
            self.assertIn("inst:r1:schedule", fired)
            self.assertEqual(run.call_count, 0)
            runs = store.list_runs()
            self.assertEqual([r["status"] for r in runs], ["skipped", "skipped"])
            self.assertIn("пустой счёт", runs[1]["detail"])
            self.assertIn("брокер не подтвердил капитал", (tmp / "scheduler.log").read_text())

    def test_job_owner_is_passed_to_runner(self):
        job = sch.Job(id="inst:r1:schedule", command="./run.sh live-run", owner="r1")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            store = mock.Mock()
            # Устаревший файловый STOP больше не блокирует живое задание.
            (tmp / "STOP").write_text("1", encoding="utf-8")
            with mock.patch.multiple(sch, STATE=tmp / "state.json",
                                     LOG=tmp / "scheduler.log"), \
                 mock.patch.object(sch.subprocess, "run", return_value=mock.Mock(
                     returncode=0, stdout="ok", stderr="")) as run:
                sch._execute(job, datetime(2026, 11, 27, 13, 50), 1, store)
                self.assertEqual(run.call_count, 1)
        env = run.call_args.kwargs["env"]
        self.assertEqual(env["ALGO_JOB_OWNER"], "r1")

    def test_no_manual_replay_or_catchup_for_live(self):
        """Пропущенные слоты реальной торговли не повторяются ни автоматически, ни вручную.

        Автоматический catch-up запрещён (нет catchup_template или игнорируется),
        функции replay_run/reclaim_run удалены. Только следующий слот по расписанию.
        """
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            store = RobotStore(tmp / "robots.db")
            store.init_db()
            store.upsert_job({"id": "inst:r1:schedule", "owner": "r1",
                              "command": "./run.sh live-run"})
            rid = store.claim_run("inst:r1:schedule", "2026-11-30 18:10")
            store.finish_run(rid, "skipped", "нет catchup_template")
            # replay_run функция удалена — проверяем, что её нет
            self.assertFalse(hasattr(sch, "replay_run"))
            # reclaim_run метод удалён из RobotStore
            self.assertFalse(hasattr(store, "reclaim_run"))
            # Слот остаётся skipped, повторного запуска нет
            run_row = store.get_run(rid)
            self.assertEqual(run_row["status"], "skipped")


if __name__ == "__main__":
    unittest.main()
