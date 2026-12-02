"""Веб-дашборд бумажной торговли: тёмный интерфейс, активные инстансы из store.

Запуск: uvicorn web.app:app --host 0.0.0.0 --port 8080
Доступ: по логину/паролю (логин `admin`, хэш в auth.json); локальные вызовы
127.0.0.1 (планировщик/watchdog/health) авторизацию не требуют.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import queue
import subprocess
import threading
import time
import urllib.request
from datetime import date, datetime, time as day_time, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import (HTMLResponse, JSONResponse, PlainTextResponse,
                               RedirectResponse)
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent.parent
PAPER = ROOT / "results" / "paper.csv"
LOG = ROOT / "results" / "daily.log"
STOP = ROOT / "results" / "STOP"
HEALTH = ROOT / "results" / "health.json"
ALERTS = ROOT / "results" / "alerts_seen.json"
WEBUI_DIST = ROOT / "webui" / "dist"


def react_index() -> HTMLResponse:
    """Единая точка входа нового интерфейса; без кэша, чтобы не было старой сборки."""
    index = WEBUI_DIST / "index.html"
    if not index.exists():
        return HTMLResponse(
            "<h3>Сборка WebUI отсутствует</h3><p>cd webui && npm run build</p>",
            status_code=503)
    return HTMLResponse(index.read_text(encoding="utf-8"),
                        headers={"Cache-Control": "no-store"})
MSK = timezone(timedelta(hours=3))
MULT = 1000.0


def read_health() -> dict | None:
    """Битый health.json не должен ронять дашборд и ACK алертов."""
    if not HEALTH.exists():
        return None
    try:
        return json.loads(HEALTH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

try:
    from dotenv import load_dotenv  # type: ignore
    load_dotenv(ROOT / ".env")
except Exception:
    pass

import sys  # noqa: E402

sys.path.insert(0, str(ROOT))
from algo.broker.finam import FinamBroker  # noqa: E402
from algo import panel_auth  # noqa: E402
from algo.configs import Config  # noqa: E402
from algo.instance_configs import active_configs  # noqa: E402
from algo.instruments import DEFAULT, INSTRUMENTS, margin, symbol as inst_symbol  # noqa: E402
from algo.portfolio import (CAPITAL, account_card, drawdown_stats,  # noqa: E402
                            exposure_of, ledger)
from algo import metrics_store  # noqa: E402
from algo import store as market_store  # noqa: E402
from algo.account_poller import finam_report, sync_accounts  # noqa: E402
from algo.cash_flow_store import CashFlowStore  # noqa: E402
from web.instances_api import (get_store, invalidate_analytics,  # noqa: E402
                               router as instances_router)
from web.cash_flows_api import router as cash_flows_router  # noqa: E402
from web.trading_api import router as trading_router  # noqa: E402
from web.library_api import router as library_router  # noqa: E402
from web import market_history_api  # noqa: E402
from algo import market_history  # noqa: E402


def instrument_of(cfg):
    return INSTRUMENTS.get(cfg.instrument, DEFAULT)


def capital_of(cfg) -> float:
    return float(cfg.capital or CAPITAL)

app = FastAPI(title="Algo dashboard")
app.include_router(instances_router)
app.include_router(cash_flows_router)
app.include_router(trading_router)
app.include_router(library_router)
app.include_router(market_history_api.router)
app.mount("/static/img", StaticFiles(directory=str(Path(__file__).resolve().parent / "static" / "img")), name="static-img")
if (WEBUI_DIST / "assets").is_dir():
    app.mount("/ui/assets", StaticFiles(directory=str(WEBUI_DIST / "assets")), name="ui-assets")

# Вход в панель: всё, кроме страницы логина и локальных вызовов, требует cookie.
# 127.0.0.1 — планировщик, watchdog и health-проверки: они не должны просить пароль.
PUBLIC_PATHS = {"/login", "/api/login", "/api/logout", "/favicon.ico"}
LOCAL_IPS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}


@app.middleware("http")
async def panel_guard(request, call_next):
    client_ip = request.client.host if request.client else ""
    if client_ip in LOCAL_IPS:
        return await call_next(request)
    path = request.url.path
    if path in PUBLIC_PATHS or path.startswith(("/ui/assets/", "/static/img/")):
        return await call_next(request)
    if panel_auth.valid_token(request.cookies.get(panel_auth.COOKIE)):
        return await call_next(request)
    bearer = panel_auth.extract_bearer(request.headers.get("authorization"))
    if panel_auth.valid_api_token(bearer) or panel_auth.valid_token(bearer):
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"detail": "Нужно войти в панель"}, status_code=401)
    return RedirectResponse("/login", status_code=303)


def login_page() -> HTMLResponse:
    """Простая форма без внешних ассетов: доступна до авторизации."""
    return HTMLResponse("""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Вход в панель</title><style>
body{background:#10131a;color:#dbe3f0;font:14px system-ui,sans-serif;
 display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}
form{background:#1a1f2b;padding:28px;border-radius:14px;width:320px}
h1{font-size:18px;margin:0 0 18px}label{display:block;margin:12px 0 4px;color:#93a0b8;font-size:12px}
input[type=text],input[type=password]{width:100%;box-sizing:border-box;padding:9px;border-radius:8px;
 border:1px solid #33405a;background:#111722;color:inherit}
button{margin-top:18px;width:100%;padding:10px;border:0;border-radius:8px;background:#3b82f6;color:#fff;cursor:pointer}
.checkbox{display:flex;gap:8px;align-items:center;margin-top:12px;font-size:12px;color:#93a0b8}
#msg{margin-top:12px;color:#f87171;min-height:16px;font-size:12px}
</style></head><body><form id="f">
<h1>Вход в панель торговли</h1>
<label for="u">Логин</label><input id="u" type="text" value="admin" autocomplete="username">
<label for="p">Пароль</label><input id="p" type="password" autocomplete="current-password">
<label class="checkbox"><input id="r" type="checkbox" checked> Запомнить меня на этом ПК (1 год)</label>
<div id="msg"></div><button type="submit">Войти</button></form>
<script>
document.getElementById('f').addEventListener('submit', async (e) => {
  e.preventDefault();
  const msg = document.getElementById('msg');
  msg.textContent = '';
  try {
    const r = await fetch('/api/login', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({user: document.getElementById('u').value,
        password: document.getElementById('p').value,
        remember: document.getElementById('r').checked})});
    if (!r.ok) { const d = await r.json().catch(()=>({})); msg.textContent = d.detail || 'Ошибка входа'; return; }
    location.href = '/';
  } catch (err) { msg.textContent = 'Нет связи с сервером'; }
});
</script></body></html>""")


@app.get("/login", response_class=HTMLResponse)
def login():
    return login_page()


@app.post("/api/login")
def api_login(payload: dict):
    user = str(payload.get("user") or "")
    if not panel_auth.verify(user, str(payload.get("password") or "")):
        raise HTTPException(401, "Неверный логин или пароль")
    response = JSONResponse({"ok": True, "user": user})
    response.set_cookie(
        panel_auth.COOKIE, panel_auth.issue_token(user, bool(payload.get("remember", True))),
        max_age=panel_auth.REMEMBER_SECONDS if payload.get("remember", True) else None,
        httponly=True, samesite="lax", path="/")
    return response


@app.post("/api/logout")
def api_logout():
    response = JSONResponse({"ok": True})
    response.delete_cookie(panel_auth.COOKIE, path="/")
    return response


@app.get("/api/panel-tokens")
def api_list_panel_tokens():
    return {"items": panel_auth.list_api_tokens()}


@app.post("/api/panel-tokens", status_code=201)
def api_create_panel_token(payload: dict | None = None):
    body = payload or {}
    name = str(body.get("name") or "api-token")
    raw_days = body.get("days")
    days: int | None = None
    if raw_days not in (None, "", 0, "0"):
        try:
            days = int(raw_days)
        except (ValueError, TypeError):
            raise HTTPException(400, "Некорректный срок действия (дни)")
    try:
        return panel_auth.create_api_token(name=name, days=days)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(400, str(exc))


@app.delete("/api/panel-tokens/{token_id}")
def api_revoke_panel_token(token_id: str):
    if not panel_auth.revoke_api_token(token_id):
        raise HTTPException(404, f"Токен {token_id} не найден")
    return {"ok": True, "id": token_id}


_cache: dict[str, tuple[float, object]] = {}
_refresh_q: queue.Queue = queue.Queue()
_refreshing: set[str] = set()


def _cached(key: str, ttl: int, fn, *, stale: bool = False):
    """TTL-кэш с stale-while-revalidate для сетевых вызовов.

    `stale=True`: если значение есть, но TTL истёк — отдаём его сразу, а
    обновление ставим в фоновую очередь (без блокировки запроса и без шторма
    параллельных рефрешей по одному ключу).
    """
    now = time.time()
    hit = _cache.get(key)
    if hit is not None and now - hit[0] < ttl:
        return hit[1]
    if stale and hit is not None:
        if key not in _refreshing:
            _refreshing.add(key)
            _refresh_q.put((key, ttl, fn))
        return hit[1]
    val = fn()
    _cache[key] = (now, val)
    return val


def _refresh_worker() -> None:
    while True:
        key, ttl, fn = _refresh_q.get()
        try:
            _cache[key] = (time.time(), fn())
        except Exception:  # noqa: BLE001 — сеть не должна ронять панель
            pass
        finally:
            _refreshing.discard(key)
            _refresh_q.task_done()


def _cache_refresh_loop() -> None:
    """Раз в 20 с греем котировки/свечи — «первый клик» не ждёт Finam."""
    while True:
        time.sleep(20)
        try:
            _warm_cache()
        except Exception:  # noqa: BLE001
            pass


def _health_refresh_loop() -> None:
    """Каждые 5 мин пересчитывает results/health.json через scripts/40_watchdog.py."""
    script = str(ROOT / "scripts" / "40_watchdog.py")
    while True:
        try:
            subprocess.run([sys.executable, script], capture_output=True, text=True, timeout=120)
        except Exception:  # noqa: BLE001 — обновление не должно ронять панель
            pass
        time.sleep(300)

def _cash_flow_poll_loop() -> None:
    """Фоновый опрос всех счетов: снимки equity, потоки — только из отчёта.

    Один владелец цикла — процесс панели (ADR 24.11). При недоступном API
    старый снимок остаётся, сайзинг перед сделкой проверяется раннером отдельно.
    """
    if os.environ.get("ALGO_CASH_POLL", "1") != "1":
        return
    interval = max(30, int(os.environ.get("ALGO_CASH_POLL_SEC", "60")))
    every = max(1, int(os.environ.get("ALGO_CASH_REPORT_EVERY", "15")))
    cycle = 0
    while True:
        try:
            cycle += 1
            store = get_store()
            flow_store = CashFlowStore(store)
            flow_store.init_db()
            # Периодическая сверка страхует поток, маскированный PnL.
            sync_accounts(store.list_accounts(), flow_store,
                          reporter=finam_report(),
                          force_report=cycle % every == 0)
            invalidate_analytics()
        except Exception:  # noqa: BLE001 — опрос не должен ронять панель
            pass
        time.sleep(interval)


def _warm_cache() -> None:
    """Подогреть тяжёлые вызовы `/api/state`, чтобы первый запрос не ждал сеть.

    Котировки нужны для каждого инструмента активных бумажных конфигов,
    свечи — для основного инструмента.
    """
    jobs = [lambda: timer_state("algotrading-scheduler.service"),
            lambda: timer_state("algotrading-update-live.timer"),
            lambda: timer_state("algotrading-backup.timer"),
            lambda: timer_state("algotrading-web.service")]
    if REMOTE:
        jobs.append(_remote_paper)
    seen: set[str] = set()
    for cfg in _configs():
        try:
            inst = instrument_of(cfg)
            sym = inst_symbol(inst)
        except Exception:  # noqa: BLE001 — нет контракта: греем остальные
            continue
        if sym in seen:
            continue
        seen.add(sym)
        jobs.append(lambda inst=inst: quote_for(inst))
    # `/api/state` отдаёт свечи только по default-инструменту.
    jobs.append(price_series)
    if not seen:
        jobs.append(quote)
    for job in jobs:
        try:
            job()
        except Exception:  # noqa: BLE001 — панель должна подняться без сети
            pass


@app.on_event("startup")
def _startup_health() -> None:
    threading.Thread(target=_health_refresh_loop, daemon=True).start()
    threading.Thread(target=_refresh_worker, daemon=True).start()
    threading.Thread(target=_warm_cache, daemon=True).start()
    threading.Thread(target=_cache_refresh_loop, daemon=True).start()
    threading.Thread(target=_cash_flow_poll_loop, daemon=True).start()
    threading.Thread(target=market_history.run,
                     args=(lambda known: market_history_api.seed(get_store(), known),),
                     daemon=True).start()

REMOTE = os.environ.get("ALGO_PANEL_REMOTE", "").rstrip("/")


def _remote_paper() -> str | None:
    """Журнал с боевой панели: локальная копия смотрит на сервер, иначе пусто."""
    def fetch():
        try:
            with urllib.request.urlopen(f"{REMOTE}/api/paper.csv", timeout=3) as r:
                return r.read().decode("utf-8")
        except Exception:  # noqa: BLE001 — сервер недоступен: читаем локальный файл
            return None
    return _cached("paper:remote", 5, fetch, stale=True)


def read_paper() -> list[dict]:
    text = _remote_paper() if REMOTE else None
    if text is None:
        if not PAPER.exists():
            return []
        text = PAPER.read_text(encoding="utf-8")
    return [r for r in csv.DictReader(text.splitlines()) if "config" in r]


def alerts_digest(wd: dict | None) -> str:
    """Отпечаток набора алертов сторожа.

    Меняется только когда меняется сам текст проблем/замечаний, а не время
    проверки — иначе «прочитано» не дожило бы до следующего прогона.
    """
    if not wd:
        return ""
    items = list(wd.get("problems") or []) + list(wd.get("warnings") or [])
    if not items:
        return ""
    return hashlib.sha1("\n".join(items).encode("utf-8")).hexdigest()[:16]


def _alerts_state() -> dict:
    """Общее состояние прочитанных алертов; битый файл = пустое состояние."""
    if not ALERTS.exists():
        return {}
    try:
        value = json.loads(ALERTS.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except Exception:  # noqa: BLE001 — битый файл не должен ронять панель
        return {}


def _write_alerts_state(digest: str, items: list[dict]) -> None:
    ALERTS.parent.mkdir(parents=True, exist_ok=True)
    ALERTS.write_text(json.dumps({"digest": str(digest or ""), "items": items,
                                  "at": datetime.now(MSK).isoformat()},
                                 ensure_ascii=False), encoding="utf-8")


def alerts_seen() -> str:
    """Отпечаток, который пользователь отметил прочитанным."""
    return str(_alerts_state().get("digest") or "")


def alerts_acked() -> list[dict]:
    """Прочитанные алерты дашборда: id + текст на момент прочтения."""
    items = _alerts_state().get("items") or []
    return [x for x in items if isinstance(x, dict) and str(x.get("id") or "")]


def quote_for(inst, day=None) -> dict:
    """Котировка инструмента (символ резолвится на дату) — кэш 10 с."""
    sym = inst_symbol(inst, day)

    def fetch():
        b = FinamBroker()
        q = b.quote(sym)
        return {"symbol": sym, "bid": q.bid, "ask": q.ask, "last": q.last,
                "spread_ticks": round((q.ask - q.bid) / inst.tick), "ts": q.timestamp}
    return _cached(f"quote:{sym}", 15, fetch, stale=True)


def _configs():
    """Legacy-эндпоинты читают активные инстансы store, а не статический реестр."""
    try:
        return active_configs("paper")
    except Exception:  # noqa: BLE001 — БД недоступна: конфигураций нет
        return []


def _by_id():
    return {c.id: c for c in _configs()}


def _default_cfg():
    cfgs = _configs()
    return cfgs[0] if cfgs else Config("default", "prostushka", instrument="CNY")


def quote(config_id: str | None = None) -> dict:
    cfg = _by_id().get(config_id) if config_id else _default_cfg()
    return quote_for(instrument_of(cfg or _default_cfg()))


def price_series(inst=None) -> list[list]:
    inst = inst or instrument_of(_default_cfg())

    def fetch():
        b = FinamBroker()
        sym = inst_symbol(inst)
        now = datetime.now(timezone.utc)
        start = (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        end = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        df = b.bars(sym, "TIME_FRAME_M5", start, end)
        return [[d.strftime("%H:%M"), round(float(v), inst.digits)] for d, v in
                zip(df.index, df["close"])]
    return _cached(f"price:{inst.code}", 60, fetch, stale=True)


TF_MAP = {
    "M1": "TIME_FRAME_M1", "M5": "TIME_FRAME_M5", "M15": "TIME_FRAME_M15",
    "M30": "TIME_FRAME_M30", "H1": "TIME_FRAME_H1", "D": "TIME_FRAME_D",
}


def candles(tf: str = "M5", days: int = 2, config_id: str | None = None,
            full_date: bool = False, end_date: date | None = None) -> tuple[str, list[list]]:
    """Свечи [метка, open, high, low, close] по таймфрейму."""
    cfg = _by_id().get(config_id) if config_id else _default_cfg()
    inst = instrument_of(cfg or _default_cfg())

    def fetch():
        now = datetime.now(timezone.utc)
        if full_date and end_date:
            now = min(now, datetime.combine(end_date, day_time.max, MSK))
        sym = inst_symbol(inst, now.astimezone(MSK).date()) if full_date else inst_symbol(inst)
        db_tf = {"M1": "M1", "M5": "M5", "M15": "M15", "M30": "M30",
                 "H1": "H1", "D": "D1"}.get(tf, "M5")
        # Сначала сохранённая история из market.db (её пишет боевой раннер),
        # брокер — только fallback, если в баре ещё ничего нет.
        store_end = now.astimezone(MSK).replace(tzinfo=None) if full_date else now
        df = market_store.read(sym, db_tf, store_end - timedelta(days=days), store_end)
        if df.empty:
            b = FinamBroker()
            utc_end = now.astimezone(timezone.utc)
            start = (utc_end - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            end = utc_end.strftime("%Y-%m-%dT%H:%M:%SZ")
            df = b.bars(sym, TF_MAP.get(tf, "TIME_FRAME_M5"), start, end)
        fmt = "%d.%m %H:%M" if tf != "D" else "%d.%m"
        if full_date:
            fmt = "%d.%m.%Y %H:%M" if tf != "D" else "%d.%m.%Y"
        return sym, [[d.strftime(fmt), float(o), float(h), float(l), float(c)]
                for d, o, h, l, c in zip(df.index, df["open"], df["high"],
                                         df["low"], df["close"])]
    return _cached(f"candles:{inst.code}:{tf}:{days}:{full_date}:{end_date}", 20, fetch)


def timer_state(name: str) -> str:
    """Состояние systemd-юнита с фоновым обновлением после истечения кэша."""
    def fetch():
        try:
            r = subprocess.run(["systemctl", "is-active", name],
                               capture_output=True, text=True, timeout=3)
            return r.stdout.strip() or "unknown"
        except Exception:
            return "n/a"
    return _cached(f"timer:{name}", 10, fetch, stale=True)


def config_stats(cfg, rows: list[dict], price: float | None = None) -> dict:
    inst = instrument_of(cfg)
    mult, capital, go = inst.mult, capital_of(cfg), margin(inst)
    state = ledger(rows, cfg.id, mult, capital)
    card = account_card(state, price, mult, go, capital) if price else {
        "capital": capital, "equity": round(state["equity"]), "realized": 0,
        "unrealized": 0, "contracts": state["position"], "notional": 0, "margin": 0,
        "free": round(state["equity"]), "exposure_pct": 0.0,
        "pnl_pct": 0.0, "trades": state["trades"]}
    mine = [r for r in rows if r["config"] == cfg.id]
    last = mine[-1] if mine else None
    equity_pts, dd_points = [], []
    acc, pos, entry = capital, 0, 0.0
    for r in mine:
        target = int(r["target"])
        px_ = float(r["price"])
        if target != pos:
            if pos != 0:
                acc += (px_ - entry) * mult * pos
                dd_points.append((r["date"], acc))
                equity_pts.append([r["date"][5:] + " " + r["time"], round(acc)])
            if target != 0:
                entry = px_
            pos = target
    dd = drawdown_stats(dd_points)
    return {
        "id": cfg.id,
        "name": cfg.display or cfg.id,
        "title": cfg.display or cfg.id,
        "desc": cfg.comment,
        "params": dict(cfg.params),
        "instrument": inst.code,
        "instrument_label": inst.label,
        "digits": inst.digits,
        "position": card["contracts"],
        "entry_price": round(state["entry"], inst.digits),
        "entry_time": last["date"][5:] + " " + last["time"] if last else "",
        "pnl": card["realized"],
        "unrealized": card["unrealized"],
        "trades": card["trades"],
        "equity": equity_pts,
        "card": {**card, **dd},
        "last": last,
        "status": "live" if card["contracts"] != 0 else ("waiting" if mine else "offline"),
    }


@app.get("/", response_class=HTMLResponse)
@app.get("/trade", response_class=HTMLResponse)
@app.get("/robots", response_class=HTMLResponse)
@app.get("/accounts", response_class=HTMLResponse)
@app.get("/health", response_class=HTMLResponse)
# Все семь разделов панели меняют URL через history.pushState; обновление
# страницы или прямая ссылка должна открывать тот же раздел, а не 404.
@app.get("/portfolio", response_class=HTMLResponse)
@app.get("/charts", response_class=HTMLResponse)
@app.get("/library", response_class=HTMLResponse)
@app.get("/history", response_class=HTMLResponse)
@app.get("/logs", response_class=HTMLResponse)
@app.get("/ui", response_class=HTMLResponse)
@app.get("/ui/{path:path}", response_class=HTMLResponse)
def index(path: str = ""):
    """Адреса страниц панели отдают новый React-интерфейс."""
    return react_index()


@app.get("/favicon.ico")
def favicon():
    return RedirectResponse("/static/img/favicon.ico")


@app.get("/api/paper.csv")
def paper_csv():
    """Сырой журнал: локальная панель тянет его с боевой (ALGO_PANEL_REMOTE)."""
    if not PAPER.exists():
        return PlainTextResponse("", media_type="text/plain")
    return PlainTextResponse(PAPER.read_text(encoding="utf-8"), media_type="text/plain")


@app.get("/api/state")
def state():
    rows = read_paper()
    q = None
    try:
        q = quote()
    except Exception as e:  # noqa: BLE001
        q = {"error": str(e)[:120]}
    try:
        prices = price_series()
    except Exception:
        prices = []
    log = []
    if LOG.exists():
        log = LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-20:]

    price = q.get("last") if q and "last" in q else None
    snap = {r["config"]: r for r in metrics_store.latest()}
    strategies = []
    for cfg in _configs():
        try:
            qc = quote_for(instrument_of(cfg))
            px_c = qc.get("last")
        except Exception:  # noqa: BLE001 — один инструмент не должен ронять панель
            qc, px_c = None, None
        item = config_stats(cfg, rows, px_c)
        item["quote"] = qc
        item["metrics"] = snap.get(cfg.id)
        strategies.append(item)
    del price
    portfolio = {
        "capital": sum(x["card"]["capital"] for x in strategies),
        "equity": sum(x["card"]["equity"] for x in strategies),
        "pnl": sum(x["card"]["realized"] + x["card"]["unrealized"] for x in strategies),
        "notional": sum(x["card"]["notional"] for x in strategies),
        "margin": sum(x["card"]["margin"] for x in strategies),
        "contracts": sum(abs(x["card"]["contracts"]) for x in strategies),
        "accounts": len(strategies),
    }
    portfolio["pnl_pct"] = (round(100 * portfolio["pnl"] / portfolio["capital"], 2)
                            if portfolio["capital"] else 0.0)
    portfolio["exposure_pct"] = (round(100 * portfolio["notional"] / portfolio["equity"], 1)
                                 if portfolio["equity"] else 0.0)

    wd = read_health()
    ok = bool(wd and wd.get("ok"))
    digest = alerts_digest(wd)
    if not digest and ALERTS.exists():
        # алертов сторожа нет — снимаем только их отметку, сохраняя «Прочитано» дашборда
        items = alerts_acked()
        if _alerts_state().get("digest"):
            _write_alerts_state("", items)
    seen = alerts_seen()

    return JSONResponse({
        "generated": datetime.now(MSK).strftime("%Y-%m-%d %H:%M:%S"),
        "quote": q,
        "prices": prices,
        "strategies": strategies,
        "portfolio": portfolio,
        "health": {
            "status": "OK" if ok else "PROBLEMS",
            "timers": {"scheduler": timer_state("algotrading-scheduler.service"),
                       "update_live": timer_state("algotrading-update-live.timer"),
                       "backup": timer_state("algotrading-backup.timer"),
                       "web": timer_state("algotrading-web.service")},
            "watchdog": wd,
            "alerts": {"digest": digest, "seen": seen,
                       "dismissed": bool(digest) and digest == seen},
            "log": log,
        },
        "ok": ok,
    })


def config_detail(cfg_id: str) -> dict:
    """Сделки, эквити и сравнение с бэктестом по одной конфигурации."""
    cfg = _by_id().get(cfg_id)
    if cfg is None:
        raise HTTPException(status_code=404, detail="нет такой конфигурации")
    rows = [r for r in read_paper() if r["config"] == cfg_id]
    inst = instrument_of(cfg)
    mult, capital = inst.mult, capital_of(cfg)

    trades = []
    pos = 0
    entry = 0.0
    opened = None
    realized = 0.0
    equity = []
    dd_points = []
    peak = 0.0
    max_dd = 0.0

    for r in rows:
        target = int(r["target"])
        price = float(r["price"])
        if target == pos:
            continue
        if pos != 0 and opened is not None:
            pnl = (price - entry) * mult * pos
            realized += pnl
            peak = max(peak, realized)
            max_dd = min(max_dd, realized - peak)
            trades.append({
                "open_date": opened[0], "open_time": opened[1],
                "close_date": r["date"], "close_time": r["time"],
                "dir": "LONG" if pos > 0 else "SHORT",
                "entry": round(entry, inst.digits), "exit": round(price, inst.digits),
                "pnl": round(pnl, 0),
            })
            equity.append([r["date"][5:] + " " + r["time"], round(realized, 0)])
            dd_points.append((r["date"], capital + realized))
        if target != 0:
            entry = price
            opened = (r["date"], r["time"])
        pos = target

    unrealized = 0.0
    if pos != 0 and opened is not None:
        try:
            q = quote_for(inst)
            unrealized = (q["last"] - entry) * mult * pos
        except Exception:
            pass

    wins = [t for t in trades if t["pnl"] > 0]
    stats = {
        "trades": len(trades),
        "net": round(realized, 0),
        "unrealized": round(unrealized, 0),
        "winrate": round(100 * len(wins) / len(trades), 1) if trades else 0.0,
        "avg": round(realized / len(trades), 0) if trades else 0.0,
        "dd": round(max_dd, 0),
        "dd_days": drawdown_stats(dd_points)["max_dd_days"],
        "position": pos,
    }

    return {"id": cfg.id, "title": cfg.display or cfg.id, "desc": cfg.comment,
            "params": dict(cfg.params), "instrument": inst.code,
            "instrument_label": inst.label, "digits": inst.digits,
            "stats": stats, "trades": trades,
            "open_trade": ({"dir": "LONG" if pos > 0 else "SHORT",
                            "entry": round(entry, inst.digits),
                            "opened": opened[0] + " " + opened[1] if opened else "",
                            "tip": ""} if pos != 0 and opened else None),
            "equity": equity}


@app.get("/api/config/{cfg_id}")
def api_config(cfg_id: str):
    try:
        return JSONResponse(config_detail(cfg_id))
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"error": str(e)[:200]})


@app.get("/api/metrics")
def api_metrics(config: str | None = None):
    """История состояния счёта и метрик из SQLite (для графиков и анализа)."""
    metrics_store.init_db()
    return JSONResponse({
        "latest": metrics_store.latest(config),
        "history": metrics_store.history(config) if config else [],
        "equity": metrics_store.equity_curve(config) if config else [],
    })


@app.get("/api/trades")
def api_trades(config: str | None = None):
    """Сделки для mark-ов на графике (вход/выход/открытая позиция)."""
    cfg = _by_id().get(config) if config else _default_cfg()
    if cfg is None:
        return JSONResponse({"error": "нет конфигурации"})
    rows = [r for r in read_paper() if r["config"] == cfg.id]
    inst = instrument_of(cfg)
    mult = inst.mult
    trades = []
    pos, entry, opened = 0, 0.0, None
    for r in rows:
        target = int(r["target"])
        price = float(r["price"])
        if target == pos:
            continue
        if pos != 0 and opened:
            trades.append({
                "dir": "LONG" if pos > 0 else "SHORT",
                "in": opened[0][5:] + " " + opened[1], "in_px": round(entry, inst.digits),
                "out": r["date"][5:] + " " + r["time"], "out_px": round(price, inst.digits),
                "pnl": round((price - entry) * mult * pos, 0),
            })
        if target != 0:
            entry, opened = price, (r["date"], r["time"])
        pos = target
    open_trade = None
    if pos != 0 and opened:
        open_trade = {
            "dir": "LONG" if pos > 0 else "SHORT",
            "in": opened[0][5:] + " " + opened[1], "in_px": round(entry, inst.digits),
        }
    return JSONResponse({"config": cfg.id, "trades": trades, "open": open_trade})


@app.get("/api/health")
def api_health():
    """Состояние живых служб и источников данных для панели.

    Для внешних мониторов: 200, если ok, иначе 503 (проблемы — в теле).
    """
    wd = read_health()
    ok = bool(wd and wd.get("ok"))
    return JSONResponse({
        "status": "OK" if ok else "PROBLEMS",
        "checked": (wd or {}).get("checked"),
        "problems": (wd or {}).get("problems") or [],
        "warnings": (wd or {}).get("warnings") or [],
        "data_date": (wd or {}).get("data_date"),
        "rows": (wd or {}).get("rows") or 0,
    }, status_code=200 if ok else 503)


@app.get("/api/candles")
def api_candles(tf: str = "M5", days: int = 2, config: str | None = None,
                full_date: bool = False, end_date: date | None = None):
    try:
        symbol, bars = candles(tf, min(max(days, 1), 366) if full_date else days,
                               config, full_date, end_date)
        result = {"tf": tf, "config": config, "candles": bars}
        if full_date:
            result["symbol"] = symbol
        return JSONResponse(result)
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"tf": tf, "candles": [], "error": str(e)[:160]})


@app.get("/api/quote")
def api_quote(config: str | None = None):
    try:
        key = f"quote_fast:{config or 'default'}"
        return JSONResponse(_cached(key, 2, lambda: {
            **quote(config), "ts_now": datetime.now(MSK).strftime("%H:%M:%S")}))
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"error": str(e)[:160]})


@app.get("/api/alerts/ack")
def get_alerts_ack():
    """Прочитанные алерты дашборда (общее состояние для всех браузеров)."""
    return {"digest": alerts_seen(), "items": alerts_acked()}


@app.post("/api/alerts/ack")
def ack_alerts(payload: dict | None = None):
    """Отметить алерты прочитанными; без тела — старый вызов для сторожа."""
    wd = read_health()
    digest = alerts_digest(wd)
    items_in = (payload or {}).get("items") or []
    if not items_in:
        if not digest:
            ALERTS.unlink(missing_ok=True)
            return {"digest": "", "dismissed": False, "items": []}
        _write_alerts_state(digest, alerts_acked())
        return {"digest": digest, "dismissed": True, "items": alerts_acked()}

    now = datetime.now(MSK).isoformat()
    acked = {str(x["id"]): x for x in alerts_acked()}
    for raw in items_in:
        if not isinstance(raw, dict):
            continue
        iid = str(raw.get("id") or "").strip()
        if not iid:
            continue
        acked[iid] = {"id": iid, "detail": str(raw.get("detail") or "")[:300],
                      "at": now}
    # снимаем отметки с алертов, которых больше нет в текущем наборе
    active = {str(x) for x in ((payload or {}).get("active") or [])}
    if active:
        acked = {k: v for k, v in acked.items() if k in active}
    items = sorted(acked.values(), key=lambda x: str(x["id"]))
    _write_alerts_state(digest, items)
    return {"digest": digest, "dismissed": True, "items": items}


@app.delete("/api/alerts/ack")
def reset_alerts_ack():
    """Вернуть все прочитанные алерты на дашборд."""
    cleared = len(alerts_acked())
    _write_alerts_state(alerts_seen(), [])
    return {"cleared": cleared}
