"""Реестр адаптеров: зарегистрирован только рабочий брокер. ./run.sh test"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo.broker import registry  # noqa: E402
from algo.broker.finam_adapter import FinamAdapter  # noqa: E402


class TestBrokerAdapters(unittest.TestCase):
    def test_registry_has_finam_only(self):
        names = registry.available()
        self.assertIn("finam", names)
        self.assertNotIn("tinvest", names)
        with self.assertRaises(ValueError):
            registry.get_adapter("tinvest")

    def test_check_connection_uses_session_without_explicit_account(self):
        with mock.patch.dict(os.environ, {"FINAM_SECRET": "svc", "FINAM_ACCOUNT": "2102993"}):
            adapter = FinamAdapter()
        adapter.broker.session_details = mock.Mock(return_value={"account_ids": ["999"]})
        adapter.broker.account = mock.Mock(side_effect=AssertionError("не должен звать account()"))

        status = adapter.check_connection()
        self.assertTrue(status.ok)
        self.assertIn("session: OK", status.detail)
        self.assertIn("1", status.detail)
        adapter.broker.session_details.assert_called_once()

    def test_check_connection_checks_explicit_account(self):
        with mock.patch.dict(os.environ, {"FINAM_SECRET": "acc_secret"}):
            adapter = FinamAdapter(account="2102993")
        adapter.broker.account = mock.Mock(return_value={"account_id": "2102993"})
        adapter.broker.session_details = mock.Mock(side_effect=AssertionError("не должен звать session_details()"))

        status = adapter.check_connection()
        self.assertTrue(status.ok)
        self.assertEqual(status.detail, "account: OK")
        adapter.broker.account.assert_called_once()


if __name__ == "__main__":
    unittest.main()
