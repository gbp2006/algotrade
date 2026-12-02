import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import check_panel_health


class PanelHealthCheckTest(unittest.TestCase):
    url = "http://panel.test/api/health"

    def setUp(self):
        self.enterContext(patch.dict(check_panel_health.os.environ, {"ALGO_UI_TOKEN": "test-token"}))
        self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.sleep = self.enterContext(patch.object(check_panel_health.time, "sleep"))
        self.open_url = self.enterContext(patch.object(check_panel_health, "urlopen"))

    def test_requires_ok_status(self):
        response = self.open_url.return_value.__enter__.return_value
        response.status = 200
        response.read.side_effect = [b'{"status":"PROBLEMS"}', b'{"status":"OK"}']
        self.assertEqual(check_panel_health.main(self.url), 0)
        self.assertEqual(self.open_url.call_count, 2)
        self.assertEqual(
            self.open_url.call_args.args[0].get_header("Authorization"), "Bearer test-token"
        )

    def test_unauthorized_fails_without_retry(self):
        self.open_url.side_effect = HTTPError(self.url, 401, "", {}, None)
        self.assertEqual(check_panel_health.main(self.url), 1)
        self.open_url.assert_called_once()
        self.sleep.assert_not_called()

    def test_unavailable_fails_after_retries(self):
        self.open_url.side_effect = HTTPError(self.url, 503, "", {}, None)
        self.assertEqual(check_panel_health.main(self.url), 1)
        self.assertEqual(self.open_url.call_count, 5)

    def test_loads_local_token_if_environment_empty(self):
        with patch.dict(check_panel_health.os.environ, {"ALGO_UI_TOKEN": ""}):
            with patch.object(check_panel_health.Path, "read_text",
                              return_value='{"panel_ui_token":"local-token"}'):
                response = self.open_url.return_value.__enter__.return_value
                response.status = 200
                response.read.return_value = b'{"status":"OK"}'
                self.assertEqual(check_panel_health.main(self.url), 0)
        self.assertEqual(
            self.open_url.call_args.args[0].get_header("Authorization"), "Bearer local-token"
        )


if __name__ == "__main__":
    unittest.main()
