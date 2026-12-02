"""Холодный `/api/state`: просроченные таймеры и прогрев всех символов. ./run.sh test"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo.configs import Config  # noqa: E402
from algo.instruments import Instrument  # noqa: E402
from web import app as web_app  # noqa: E402


class _Quote:
    bid = 1.0
    ask = 1.01
    last = 1.005
    timestamp = "2026-12-02T10:00:00Z"


class _Broker:
    """Фейковый брокер: считает синхронные сетевые вызовы, данные непустые."""

    calls: list[tuple[str, str]] = []

    def quote(self, sym):
        self.calls.append(("quote", sym))
        return _Quote()

    def bars(self, sym, tf, start, end):
        self.calls.append(("bars", sym))
        idx = pd.to_datetime([start])
        return pd.DataFrame({"open": [1.0], "high": [1.0], "low": [1.0],
                             "close": [1.0]}, index=idx)


class TestColdState(unittest.TestCase):
    def setUp(self):
        self.old_cache = dict(web_app._cache)
        web_app._cache.clear()
        self.addCleanup(self._restore_cache)
        _Broker.calls = []
        self.instruments = {
            code: Instrument(code, code, 1.0, 0.01, 2, symbol=f"{code}@RTSX")
            for code in ("TEST", "TEST2", "TEST3", "TEST4")
        }
        patch = mock.patch.dict(web_app.INSTRUMENTS, self.instruments)
        patch.start()
        self.addCleanup(patch.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _restore_cache(self):
        web_app._cache.clear()
        web_app._cache.update(self.old_cache)
        while not web_app._refresh_q.empty():
            web_app._refresh_q.get_nowait()
        web_app._refreshing.clear()

    def _patched_state(self, configs):
        return [
            mock.patch.object(web_app, "_configs", return_value=configs),
            mock.patch.object(web_app, "FinamBroker", _Broker),
            mock.patch.object(web_app, "read_paper", return_value=[]),
            mock.patch.object(web_app.metrics_store, "latest", return_value=[]),
            mock.patch.object(web_app, "read_health", return_value={}),
            mock.patch.object(web_app, "alerts_seen", return_value=""),
            mock.patch.object(web_app, "alerts_acked", return_value=[]),
            # Никаких чтений/записей results/alerts_seen.json из теста.
            mock.patch.object(web_app, "ALERTS",
                              Path(self.tmp.name) / "alerts_seen.json"),
            mock.patch.object(web_app, "_write_alerts_state"),
            mock.patch.object(web_app.subprocess, "run",
                              return_value=mock.Mock(stdout="inactive\n")),
        ]

    def _configs(self):
        return [Config(f"t{i}", "prostushka", instrument=code)
                for i, code in enumerate(self.instruments, start=1)]

    def test_expired_timer_returns_cached_value_without_subprocess(self):
        web_app._cache["timer:test.service"] = (time.time() - 60, "active")
        with mock.patch.object(web_app.subprocess, "run") as run:
            self.assertEqual(web_app.timer_state("test.service"), "active")
            run.assert_not_called()

    def test_cold_state_after_start_and_after_warm(self):
        patches = self._patched_state(self._configs())
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

        # Сразу после старта: 4 котировки + 1 серия свечей ждут сеть.
        cold = json.loads(web_app.state().body)
        self.assertEqual(len(_Broker.calls), 5, _Broker.calls)

        # После фонового прогрева с пустого кэша: те же данные, но без сети.
        web_app._cache.clear()
        _Broker.calls = []
        web_app._warm_cache()
        self.assertEqual(len(_Broker.calls), 5, _Broker.calls)
        calls_after_warm = len(_Broker.calls)
        warm = json.loads(web_app.state().body)
        self.assertEqual(len(_Broker.calls), calls_after_warm, _Broker.calls)
        self.assertTrue(warm["prices"], "прогретые свечи не должны быть пустыми")
        for item in warm["strategies"]:
            self.assertIsNotNone(item["quote"], item["id"])
            self.assertEqual(item["quote"]["last"], _Quote.last)
        self.assertEqual(warm["strategies"], cold["strategies"])

    def test_remote_paper_returns_stale_csv_without_blocking(self):
        old = "config,date,time\nc,2026-12-02,10:00\n"
        web_app._cache["paper:remote"] = (time.time() - 60, old)
        with mock.patch.object(web_app.urllib.request, "urlopen") as urlopen:
            self.assertEqual(web_app._remote_paper(), old)
            urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
