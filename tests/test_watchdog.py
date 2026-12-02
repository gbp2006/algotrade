"""Тесты стража бумажного контура: свежесть данных и алерты. ./run.sh test"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location("watchdog", ROOT / "scripts" / "40_watchdog.py")
wd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wd)

class TestWatchdog(unittest.TestCase):
    def test_fund_reconciliation_works_without_futures_jobs(self):
        store = mock.Mock()
        store.list_accounts.return_value = [{"id": "1234", "key_ref": "read-reference"}]
        store.list_instances.return_value = [
            {"id": "fund", "spec_id": "money_market", "account": "1234", "status": "paused",
             "params": {"symbol": "FMMM@MISX"}},
        ]
        with mock.patch("algo.robot_store.RobotStore", return_value=store), \
             mock.patch("algo.broker.secrets.resolve_secret", return_value="fixture"), \
             mock.patch("algo.broker.finam.FinamBroker") as broker, \
             mock.patch("algo.trade_journal.fund_reconciliation_needed", return_value=True), \
             mock.patch("algo.trade_journal.reconcile_fund_trades", return_value={"filled": 1}) as sync:
            self.assertEqual(wd.fund_execution_warnings(), [])
            sync.assert_called_once_with(broker.return_value, "1234",
                                         {"money_market:fund", "close:fund:FMMM@MISX"})
            store.list_jobs.assert_not_called()

    def test_runs_as_script_without_pythonpath(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "scripts" / "40_watchdog.py"
            script.parent.mkdir()
            shutil.copyfile(ROOT / "scripts" / script.name, script)
            package = root / "algo"
            package.mkdir()
            (package / "__init__.py").touch()
            (package / "trade_journal.py").touch()
            (package / "robot_store.py").write_text(
                "class RobotStore:\n"
                "    def list_accounts(self):\n"
                "        return []\n"
                "    def list_instances(self, **kw):\n"
                "        return []\n", encoding="utf-8")
            (package / "market_history.py").write_text(
                "from datetime import datetime, timezone\n"
                "MSK = timezone.utc\n"
                "def instruments():\n"
                "    return [{'symbol': 'test', 'last_bar': '2026-11-20 23:49:00',\n"
                "             'recent_until': datetime.now(MSK).isoformat()[:19]}]\n",
                encoding="utf-8",
            )

            proc = subprocess.run(
                [sys.executable, "-I", str(script)], cwd=root,
                capture_output=True, text=True, timeout=60,
            )
            self.assertIn(proc.returncode, (0, 2), proc.stderr)
            report = json.loads((root / "results" / "health.json").read_text(encoding="utf-8"))
            self.assertEqual(report["data_date"], "2026-11-20")
            self.assertEqual(report["warnings"], [
                "бэкапы: нет сведений о последнем снимке (results/backup.json)",
            ])

    def test_finam_health_uses_poll_cursor_after_market_close(self):
        from algo.market_history import MSK

        now = datetime.now(MSK).replace(tzinfo=None)
        rows = [
            {"symbol": "fresh", "last_bar": "2026-11-20 23:49:00",
             "recent_until": now.isoformat()},
            {"symbol": "stale", "recent_until": (now - timedelta(minutes=10)).isoformat()},
            {"symbol": "failed", "recent_until": now.isoformat(), "recent_error": "timeout"},
            {"symbol": "new"},
            {"symbol": "invalid", "recent_until": "invalid"},
        ]
        with mock.patch("algo.market_history.instruments", return_value=rows):
            bar_date, warnings = wd.market_data_health()
        self.assertEqual(bar_date, "2026-11-20")
        self.assertEqual(warnings, [
            "FINAM stale: успешный опрос был 10 мин назад",
            "FINAM failed: ошибка опроса — timeout",
            "FINAM new: успешного опроса пока не было",
            "FINAM invalid: некорректное время последнего опроса",
        ])

    def test_check_reports_inactive_service(self):
        with mock.patch.object(wd, "market_data_health", return_value=("2026-11-20", [])), \
             mock.patch.object(wd, "systemd_active", side_effect=lambda name: name != wd.TIMERS[0]), \
             mock.patch.object(wd, "fund_parking_warnings", return_value=[]), \
             mock.patch.object(wd, "fund_execution_warnings", return_value=[]), \
             mock.patch.object(wd, "backup_age_hours", return_value=1):
            result = wd.check()
        self.assertFalse(result["ok"])
        self.assertEqual(result["data_date"], "2026-11-20")
        self.assertEqual(result["problems"], [f"{wd.TIMERS[0]}: не активен"])

    def test_backup_freshness_is_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "backup.json"
            with mock.patch.object(wd, "BACKUP_STATE", state), \
                 mock.patch.object(wd, "market_data_health", return_value=(None, [])), \
                 mock.patch.object(wd, "systemd_active", return_value=True), \
                 mock.patch.object(wd, "fund_execution_warnings", return_value=[]), \
                 mock.patch.object(wd, "fund_parking_warnings", return_value=[]):
                state.write_text(json.dumps({"at": datetime.now().isoformat()}), encoding="utf-8")
                self.assertEqual(wd.check()["warnings"], [])
                old = datetime.now() - timedelta(hours=48)
                state.write_text(json.dumps({"at": old.isoformat()}), encoding="utf-8")
                self.assertEqual(wd.check()["warnings"], ["бэкапы: последний снимок 48 ч назад"])

    def test_paused_fund_with_units_is_warning(self):
        st = mock.Mock()
        st.list_instances.return_value = [{
            "id": "mm-1", "spec_id": "money_market", "status": "paused",
            "account": "A1", "params": {"symbol": "FMMM@MISX"},
        }]
        st.list_jobs.return_value = [{"owner": "mm-1", "enabled": True}]
        with mock.patch("algo.robot_store.RobotStore", return_value=st), \
             mock.patch("algo.journal_positions.journal_positions",
                        return_value=({"FMMM@MISX": 12}, 0)):
            warnings = wd.fund_parking_warnings()
        self.assertTrue(any("12 паёв" in w for w in warnings), warnings)

    def test_active_fund_with_units_is_not_warning(self):
        st = mock.Mock()
        st.list_instances.return_value = [{
            "id": "mm-1", "spec_id": "money_market", "status": "active",
            "account": "A1", "params": {"symbol": "FMMM@MISX"},
        }]
        st.list_jobs.return_value = [{"owner": "mm-1", "enabled": True}]
        with mock.patch("algo.robot_store.RobotStore", return_value=st), \
             mock.patch("algo.journal_positions.journal_positions",
                        return_value=({"FMMM@MISX": 12}, 0)):
            self.assertEqual(wd.fund_parking_warnings(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
