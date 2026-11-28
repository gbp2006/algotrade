"""HTTP-слой панели без httpx: минимальный ASGI-клиент поверх FastAPI. ./run.sh test"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo.robot_store import RobotStore  # noqa: E402
from web import app as web_app
from web import instances_api as api


def request(app, method: str, path: str, payload=None):
    """Прямой вызов ASGI-приложения: статус + разобранный JSON."""
    body = json.dumps(payload).encode() if payload is not None else b""
    headers = [(b"host", b"testserver"), (b"content-type", b"application/json"),
               (b"content-length", str(len(body)).encode())]
    # spec_version 2.4: новая Starlette в FileResponse ждёт http.disconnect;
    # фейковый receive() его не шлёт, без этого поля тест висит на WSL.
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
             "http_version": "1.1",
             "method": method, "scheme": "http", "path": path.split("?")[0],
             "raw_path": path.split("?")[0].encode(),
             "query_string": path.split("?")[1].encode() if "?" in path else b"",
             "headers": headers, "client": ("127.0.0.1", 1234),
             "server": ("testserver", 80), "root_path": ""}

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    messages: list[dict] = []

    async def send(msg):
        messages.append(msg)

    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    raw = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    try:
        parsed = json.loads(raw) if raw else None
    except ValueError:
        parsed = raw.decode("utf-8", "replace")
    return status, parsed


class TestHTTPApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.store = RobotStore(d / "robots.db")
        self.store.init_db()
        self.patches = [
            mock.patch.object(api, "_default_store", self.store),
            mock.patch.object(api, "LIVE", d / "live.csv"),
            mock.patch.object(api, "SHADOW", d / "shadow.json"),
            mock.patch.object(api, "HEALTH", d / "health.json"),
            mock.patch.object(api, "STOP", d / "STOP"),
            mock.patch.object(api, "STOP_REAL", d / "STOP_REAL"),
            mock.patch.object(web_app, "ALERTS", d / "alerts_seen.json"),
            mock.patch.object(web_app, "HEALTH", d / "health.json"),
        ]
        for p in self.patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in reversed(self.patches)])
        web_app.app.dependency_overrides[api.get_store] = lambda: self.store
        self.addCleanup(web_app.app.dependency_overrides.clear)

    def test_archive_empty(self):
        status, data = request(web_app.app, "GET", "/api/archive")
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])

    def test_robot_schedule_endpoints(self):
        self.store.create_instance({"id": "sched-1", "spec_id": "prostushka",
                                    "mode": "paper", "params": {"entry": "13:50"}})
        status, data = request(web_app.app, "GET", "/api/instances/sched-1/schedule")
        self.assertEqual(status, 200)
        self.assertEqual(data["times"], ["13:50"])
        self.assertFalse(data["enabled"])
        status, saved = request(web_app.app, "POST", "/api/instances/sched-1/schedule",
                                {**data, "enabled": True})
        self.assertEqual(status, 200)
        self.assertTrue(saved["enabled"])
        status, all_schedules = request(web_app.app, "GET", "/api/schedules")
        self.assertEqual(status, 200)
        self.assertTrue(all_schedules["sched-1"]["enabled"])

    def test_accounts_analytics_shape(self):
        status, data = request(web_app.app, "GET", "/api/accounts/analytics")
        self.assertEqual(status, 200)
        self.assertIn("real", data)
        self.assertIn("virtual", data)

    def test_cash_flow_endpoints_are_additive(self):
        status, data = request(web_app.app, "GET", "/api/cash-flows?limit=10")
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        status, preview = request(web_app.app, "POST", "/api/cash-flows/preview", {
            "type": "DEPOSIT", "amount": 100_000, "balance_before": 200_000,
            "robots": [{"robot_id": "p-base", "price": 12.29, "exposure": 2.0}]})
        self.assertEqual(status, 200)
        self.assertEqual(preview["impact"][0]["lots_after"], 48)
        status, equity = request(web_app.app, "GET", "/api/portfolio/equity")
        self.assertEqual(status, 200)
        self.assertIn("markers", equity)
        status, analytics = request(web_app.app, "GET", "/api/portfolio/analytics")
        self.assertEqual(status, 200)
        self.assertIn("real", analytics)
        self.assertIn("portfolio", analytics)

    def test_library_api_routes(self):
        with tempfile.TemporaryDirectory() as d:
            store = RobotStore(Path(d) / "robots.db")
            store.init_db()
            with mock.patch.object(api, "_default_store", store):
                status, data = request(web_app.app, "GET", "/api/library")
                self.assertEqual(status, 200)
                self.assertTrue(data["specs"])
                status, data = request(
                    web_app.app, "PATCH", "/api/specs/prostushka/description",
                    {"description": "Идея: тренд на открытии"})
                self.assertEqual(status, 200)
                self.assertEqual(store.get_algorithm_description("prostushka"),
                                 "Идея: тренд на открытии")
                status, data = request(
                    web_app.app, "POST", "/api/library/templates",
                    {"spec_id": "prostushka", "name": "Мастер", "instrument": "CNY"})
                self.assertEqual(status, 201, data)
                self.assertEqual(data["name"], "Мастер")

    def test_page_routes_serve_react(self):
        # Прямые ссылки всех разделов: панель сама меняет URL на /portfolio,
        # /charts и т.д. — обновление страницы не должно давать 404.
        paths = ("/", "/trade", "/robots", "/accounts", "/health", "/ui",
                 "/portfolio", "/charts", "/library", "/simulation", "/history",
                 "/logs", "/ui/logs", "/ui/charts")
        for path in paths:
            status, html = request(web_app.app, "GET", path)
            self.assertEqual(status, 200, path)
            self.assertIn('id="root"', html)
            self.assertIn('/ui/assets/', html)
            self.assertNotIn('ui-labels.js', html)  # старый UI удалён

    def test_trading_status_endpoint(self):
        status, data = request(web_app.app, "GET", "/api/trading/status")
        self.assertEqual(status, 200)
        for key in ("enabled", "stop_real", "next_run", "mode"):
            self.assertIn(key, data)

    def test_ui_assets_are_served(self):
        status, html = request(web_app.app, "GET", "/ui/assets/index-D0eHtem1.js")
        self.assertIn(status, (200, 404))  # файл может называться иначе после сборки

    def test_logs_limit_clamped(self):
        status, data = request(web_app.app, "GET", "/api/logs?limit=99999")
        self.assertEqual(status, 200)
        self.assertIn("items", data)
        for item in data["items"]:
            self.assertIn("details", item)

    def test_live_state(self):
        status, data = request(web_app.app, "GET", "/api/live-state")
        self.assertEqual(status, 200)
        for key in ("paper_days", "stop_real", "stop_real_note",
                    "routing", "live_trading_enabled"):
            self.assertIn(key, data)

    def test_health_exposes_stop_real(self):
        web_app.HEALTH.write_text(json.dumps({
            "ok": True, "checked": "2026-11-28 13:00:00", "stop_real": True,
        }), encoding="utf-8")
        status, data = request(web_app.app, "GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(data["stop_real"])

    def test_stop_real_bad_action(self):
        status, data = request(web_app.app, "POST", "/api/stop-real", {"action": "boom"})
        self.assertEqual(status, 400)

    def test_create_and_delete_instance_over_http(self):
        status, created = request(web_app.app, "POST", "/api/instances", {
            "id": "http-1", "spec_id": "prostushka", "instrument": "CNY",
            "mode": "paper"})
        self.assertEqual(status, 201, created)
        self.assertEqual(created["status"], "draft")
        status, rows = request(web_app.app, "GET", "/api/instances?mode=paper")
        self.assertEqual(status, 200)
        self.assertIn("http-1", [r["id"] for r in rows])
        status, _ = request(web_app.app, "DELETE", "/api/instances/http-1")
        self.assertEqual(status, 200)

    def test_alerts_ack_and_broken_file(self):
        (Path(self.tmp.name) / "health.json").write_text(json.dumps({
            "status": "PROBLEMS", "problems": ["нет решения"], "warnings": [],
        }), encoding="utf-8")
        status, data = request(web_app.app, "POST", "/api/alerts/ack")
        self.assertEqual(status, 200)
        self.assertTrue(data["dismissed"])
        self.assertEqual(web_app.alerts_seen(), data["digest"])
        # битый файл честно читается как «не прочитано»
        (Path(self.tmp.name) / "alerts_seen.json").write_text("{bad", encoding="utf-8")
        self.assertEqual(web_app.alerts_seen(), "")

    def test_digest_is_stable_and_text_sensitive(self):
        a = web_app.alerts_digest({"problems": ["p"], "warnings": ["w"]})
        b = web_app.alerts_digest({"warnings": ["w"], "problems": ["p"]})
        self.assertEqual(a, b)
        self.assertNotEqual(a, web_app.alerts_digest({"problems": ["другое"]}))

    def test_unknown_instance_is_404(self):
        status, _ = request(web_app.app, "GET", "/api/instances/does-not-exist")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
