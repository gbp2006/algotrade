"""Журнал ранних отказов боевого прогона. ./run.sh test"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo import live_events  # noqa: E402


class TestLiveEvents(unittest.TestCase):
    def test_record_and_recent_dedupe(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "live_events.jsonl"
            live_events.record("2026-11-30", "r1", "no_service_key",
                               "нет ключа для баров", path=path)
            live_events.record("2026-11-30", "r1", "no_service_key",
                               "нет ключа для баров", path=path)
            live_events.record("2026-11-30", "r2", "account_skip",
                               "211: нет equity счёта", path=path)
            rows = live_events.recent(limit=10, path=path)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["owner"], "r2")
            self.assertEqual(rows[1]["status"], "no_service_key")
            self.assertEqual(len(json.loads(path.read_text().splitlines()[0])), 5)

    def test_recent_without_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(live_events.recent(path=Path(tmp) / "none.jsonl"), [])


if __name__ == "__main__":
    unittest.main()
