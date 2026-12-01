"""Вход в панель: хэш пароля и подписанная cookie. ./run.sh test"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo import panel_auth  # noqa: E402


class TestPanelAuth(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "auth.json"
        patcher = mock.patch.object(panel_auth, "AUTH_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_setup_hashes_password_and_verifies(self):
        self.assertFalse(panel_auth.configured())
        panel_auth.setup("very-secret-123")
        self.assertTrue(panel_auth.configured())
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("very-secret-123", raw)
        self.assertTrue(panel_auth.verify("admin", "very-secret-123"))
        self.assertFalse(panel_auth.verify("admin", "wrong"))
        self.assertFalse(panel_auth.verify("root", "very-secret-123"))

    def test_token_is_signed_and_expires(self):
        panel_auth.setup("very-secret-123")
        token = panel_auth.issue_token("admin", remember=True)
        self.assertTrue(panel_auth.valid_token(token))
        self.assertFalse(panel_auth.valid_token(token[:-2] + "xx"))
        self.assertFalse(panel_auth.valid_token(None))
        with mock.patch.object(panel_auth.time, "time", return_value=2_000_000_000):
            self.assertFalse(panel_auth.valid_token(token))

    def test_token_of_other_user_is_rejected(self):
        panel_auth.setup("very-secret-123")
        self.assertFalse(panel_auth.valid_token(panel_auth.issue_token("root")))

    def test_api_token_create_verify_expire_and_revoke(self):
        with self.assertRaises(RuntimeError):
            panel_auth.create_api_token("agent")
        panel_auth.setup("very-secret-123")
        created = panel_auth.create_api_token("agent", days=7)
        token = created["token"]
        self.assertTrue(token.startswith(panel_auth.TOKEN_PREFIX))
        self.assertNotIn(token, self.path.read_text(encoding="utf-8"))
        self.assertTrue(panel_auth.valid_api_token(token))
        self.assertFalse(panel_auth.valid_api_token(token + "x"))
        self.assertEqual(panel_auth.extract_bearer(f"Bearer {token}"), token)
        self.assertIsNone(panel_auth.extract_bearer("Basic abc"))
        listed = panel_auth.list_api_tokens()
        self.assertEqual(len(listed), 1)
        self.assertNotIn("hash", listed[0])
        self.assertNotIn("token", listed[0])
        with mock.patch.object(panel_auth.time, "time",
                               return_value=int(created["expires_at"]) + 10):
            self.assertFalse(panel_auth.valid_api_token(token))
        self.assertTrue(panel_auth.revoke_api_token(created["id"]))
        self.assertFalse(panel_auth.revoke_api_token(created["id"]))
        self.assertFalse(panel_auth.valid_api_token(token))


if __name__ == "__main__":
    unittest.main()
