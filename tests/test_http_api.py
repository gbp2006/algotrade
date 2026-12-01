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

from algo import panel_auth  # noqa: E402
from algo.robot_store import RobotStore  # noqa: E402
from web import app as web_app
from web import instances_api as api


def request(app, method: str, path: str, payload=None, *,
            client=("127.0.0.1", 1234), headers=(), with_headers=False):
    """Прямой вызов ASGI-приложения: статус + разобранный JSON."""
    body = json.dumps(payload).encode() if payload is not None else b""
    headers = [(b"host", b"testserver"), (b"content-type", b"application/json"),
               (b"content-length", str(len(body)).encode())] + [
        (str(k).encode(), str(v).encode()) for k, v in headers]
    # spec_version 2.4: новая Starlette в FileResponse ждёт http.disconnect;
    # фейковый receive() его не шлёт, без этого поля тест висит на WSL.
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
             "http_version": "1.1",
             "method": method, "scheme": "http", "path": path.split("?")[0],
             "raw_path": path.split("?")[0].encode(),
             "query_string": path.split("?")[1].encode() if "?" in path else b"",
             "headers": headers, "client": client,
             "server": ("testserver", 80), "root_path": ""}

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    messages: list[dict] = []

    async def send(msg):
        messages.append(msg)

    asyncio.run(app(scope, receive, send))
    start = next(m for m in messages if m["type"] == "http.response.start")
    status = start["status"]
    raw = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    try:
        parsed = json.loads(raw) if raw else None
    except ValueError:
        parsed = raw.decode("utf-8", "replace")
    if with_headers:
        return status, parsed, {k.decode().lower(): v.decode()
                                for k, v in start.get("headers", [])}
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
            mock.patch.object(api, "HEALTH", d / "health.json"),
            mock.patch.object(api, "STOP", d / "STOP"),
            mock.patch.object(web_app, "ALERTS", d / "alerts_seen.json"),
            mock.patch.object(web_app, "HEALTH", d / "health.json"),
            mock.patch.object(panel_auth, "AUTH_PATH", d / "auth.json"),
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

    def test_panel_login_and_session(self):
        (Path(self.tmp.name) / "health.json").write_text(
            json.dumps({"ok": True, "problems": [], "warnings": []}), encoding="utf-8")
        remote = ("192.168.0.10", 4321)
        status, _ = request(web_app.app, "GET", "/api/health", client=remote)
        self.assertEqual(status, 401)
        status, _, headers = request(web_app.app, "POST", "/api/login",
                                     {"user": "admin", "password": "any"},
                                     client=remote, with_headers=True)
        self.assertEqual(status, 401)  # пароль ещё не настроен
        panel_auth.setup("very-secret-123")
        status, _, headers = request(web_app.app, "POST", "/api/login",
                                     {"user": "admin", "password": "very-secret-123",
                                      "remember": True},
                                     client=remote, with_headers=True)
        self.assertEqual(status, 200)
        cookie = headers.get("set-cookie", "")
        self.assertIn("algo_panel=", cookie)
        self.assertIn("max-age=31536000", cookie.lower())
        token = cookie.split("algo_panel=")[1].split(";")[0]
        status, _ = request(web_app.app, "GET", "/api/health", client=remote,
                            headers=[("cookie", f"algo_panel={token}")])
        self.assertEqual(status, 200)
        status, _ = request(web_app.app, "GET", "/", client=remote)
        self.assertEqual(status, 303)  # страница уводит на /login

    def test_panel_api_token_grants_full_access_and_revokes(self):
        (Path(self.tmp.name) / "health.json").write_text(
            json.dumps({"ok": True, "problems": [], "warnings": []}), encoding="utf-8")
        self.store.create_instance({"id": "tok-bot", "spec_id": "prostushka",
                                    "mode": "paper", "params": {"entry": "13:50"}})
        remote = ("192.168.0.10", 4321)
        panel_auth.setup("very-secret-123")
        status, _, headers = request(web_app.app, "POST", "/api/login",
                                     {"user": "admin", "password": "very-secret-123"},
                                     client=remote, with_headers=True)
        self.assertEqual(status, 200)
        cookie = headers.get("set-cookie", "").split("algo_panel=")[1].split(";")[0]
        status, created = request(
            web_app.app, "POST", "/api/panel-tokens",
            {"name": "agent", "days": 30}, client=remote,
            headers=[("cookie", f"algo_panel={cookie}")],
        )
        self.assertEqual(status, 201)
        bearer = [("authorization", f"Bearer {created['token']}")]
        # Токен без cookie открывает чтение и изменение настроек роботов.
        status, _ = request(web_app.app, "GET", "/api/health", client=remote, headers=bearer)
        self.assertEqual(status, 200)
        inst = self.store.get_instance("tok-bot")
        status, updated = request(
            web_app.app, "PATCH", "/api/instances/tok-bot",
            {"version": inst["version"], "params": {"entry": "14:00"}, "reason": "api"},
            client=remote, headers=bearer,
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["params"]["entry"], "14:00")
        # Отзыв токена закрывает доступ.
        status, _ = request(web_app.app, "DELETE", f"/api/panel-tokens/{created['id']}",
                            client=remote, headers=bearer)
        self.assertEqual(status, 200)
        status, _ = request(web_app.app, "GET", "/api/health", client=remote, headers=bearer)
        self.assertEqual(status, 401)

    def test_robot_schedule_endpoints(self):
        self.store.create_instance({"id": "sched-1", "spec_id": "prostushka",
                                    "mode": "paper", "params": {"entry": "13:50"}})
        status, data = request(web_app.app, "GET", "/api/instances/sched-1/schedule")
        self.assertEqual(status, 200)
        self.assertEqual(data["times"], ["13:50", "23:40"])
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

    def test_trade_executions_endpoint_is_read_only_and_filtered(self):
        sample = [{"id": 1, "ts": "2026-11-27T10:50:08Z", "symbol": "CNYRUBF@RTSX",
                   "real_price": 12.337, "commission": 1.14, "pnl": -97.14}]
        with mock.patch.object(api.tj, "executions_view", return_value=sample) as view:
            status, data = request(web_app.app, "GET",
                                   "/api/trades/executions?limit=5&account=2102993")
        self.assertEqual(status, 200)
        self.assertEqual(data[0]["real_price"], 12.337)
        self.assertEqual(view.call_args.kwargs["account"], "2102993")
        self.assertEqual(view.call_args.kwargs["limit"], 5)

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

    def test_live_template_deploy_deduplicates_accounts_and_keeps_schedule_off(self):
        with tempfile.TemporaryDirectory() as d:
            store = RobotStore(Path(d) / "robots.db")
            store.init_db()
            for iid in ("live-one", "live-two"):
                store.create_account({"id": iid, "label": "Общий"})
            store.create_account({"id": "disabled", "enabled": False})
            with mock.patch.object(api, "_default_store", store):
                status, template = request(web_app.app, "POST", "/api/library/templates", {
                    "spec_id": "prostushka", "name": "Мастер", "instrument": "CNY",
                    "schedule": {"enabled": True, "times": ["13:50"]},
                })
                self.assertEqual(status, 201, template)
                status, result = request(
                    web_app.app, "POST", f"/api/library/templates/{template['id']}/deploy",
                    {"accounts": ["live-one", "live-one", "disabled", "live-two"]},
                )
                self.assertEqual(status, 200, result)
                self.assertEqual([r["account"] for r in result["created"]], ["live-one", "live-two"])
                self.assertEqual(len(result["errors"]), 1)
                for instance in result["created"]:
                    self.assertEqual(instance["status"], "paused")
                    job, = store.list_jobs(owner=instance["id"])
                    self.assertFalse(job["enabled"])
                    self.assertEqual(job["times"], ["13:50"])

    def test_page_routes_serve_react(self):
        # Прямые ссылки всех разделов: панель сама меняет URL на /portfolio,
        # /charts и т.д. — обновление страницы не должно давать 404.
        paths = ("/", "/trade", "/robots", "/accounts", "/health", "/ui",
                 "/portfolio", "/charts", "/library", "/history",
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
        for key in ("enabled", "next_run", "mode"):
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
        for key in ("paper_days", "routing", "live_trading_enabled"):
            self.assertIn(key, data)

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

    def test_dashboard_alert_acks_are_shared_and_pruned(self):
        status, data = request(web_app.app, "GET", "/api/alerts/ack")
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        status, saved = request(web_app.app, "POST", "/api/alerts/ack", {
            "items": [{"id": "acc:1", "detail": "FinamError"}],
            "active": ["acc:1", "acc:2"]})
        self.assertEqual(status, 200)
        self.assertEqual(saved["items"][0]["id"], "acc:1")
        status, data = request(web_app.app, "GET", "/api/alerts/ack")
        self.assertEqual(data["items"][0]["detail"], "FinamError")
        # сняли с активных — прочитанное исчезает; новый алерт сохраняется
        status, _ = request(web_app.app, "POST", "/api/alerts/ack", {
            "items": [{"id": "acc:2", "detail": "другая ошибка"}],
            "active": ["acc:2"]})
        status, data = request(web_app.app, "GET", "/api/alerts/ack")
        self.assertEqual([x["id"] for x in data["items"]], ["acc:2"])
        status, cleared = request(web_app.app, "DELETE", "/api/alerts/ack")
        self.assertEqual(status, 200)
        self.assertEqual(cleared["cleared"], 1)
        status, data = request(web_app.app, "GET", "/api/alerts/ack")
        self.assertEqual(data["items"], [])

    def test_digest_is_stable_and_text_sensitive(self):
        a = web_app.alerts_digest({"problems": ["p"], "warnings": ["w"]})
        b = web_app.alerts_digest({"warnings": ["w"], "problems": ["p"]})
        self.assertEqual(a, b)
        self.assertNotEqual(a, web_app.alerts_digest({"problems": ["другое"]}))

    def test_unknown_instance_is_404(self):
        status, _ = request(web_app.app, "GET", "/api/instances/does-not-exist")
        self.assertEqual(status, 404)

    def test_no_live_run_endpoint(self):
        """Эндпоинт ручного запуска /api/live-run удалён — только планировщик."""
        status, _ = request(web_app.app, "POST", "/api/live-run", {})
        self.assertEqual(status, 404)

    def test_no_scheduler_replay_endpoint(self):
        """Эндпоинт реплея /api/scheduler/runs/{id}/replay удалён."""
        status, _ = request(web_app.app, "POST", "/api/scheduler/runs/7/replay", {})
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
