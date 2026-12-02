"""Долгосрочный журнал заявок и сделок: SQLite как источник правды.

CSV ``results/live.csv`` остаётся человекочитаемым зеркалом для панели,
но authoritative-хранение — ``infra/db/trades.db``:

* ``client_order_id UNIQUE`` — идемпотентность на уровне БД, а не линейный
  поиск по всему файлу;
* ``order_events`` — история смены статусов (в старых журналах planned → sent → filled …);
* ``trades`` — фактические исполнения брокера, если они доступны;
* WAL-режим — журнал можно читать, пока раннер пишет;
* ``backup()`` — консистентная копия на диском за годы, без простоя.

Файл БД в git не попадает (``infra/db/*.db`` в .gitignore).
"""

from __future__ import annotations

import csv
import json
import sqlite3
from collections import defaultdict, deque
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .instruments import INSTRUMENTS

ROOT = Path(__file__).resolve().parent.parent
TRADES_DB = ROOT / "infra" / "db" / "trades.db"
FIELDS = ["ts", "client_id", "client_order_id", "order_id", "config", "symbol",
          "side", "qty", "price", "multiplier", "status", "reason", "response",
          "account", "pricing", "order_type"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  client_id TEXT NOT NULL,
  client_order_id TEXT NOT NULL UNIQUE,
  order_id TEXT DEFAULT '',
  config TEXT DEFAULT '', symbol TEXT DEFAULT '', side TEXT DEFAULT '',
  qty INTEGER DEFAULT 0, price REAL DEFAULT 0, multiplier REAL DEFAULT 1,
  status TEXT NOT NULL, reason TEXT DEFAULT '', response TEXT DEFAULT '',
  account TEXT DEFAULT '', pricing TEXT DEFAULT '', order_type TEXT DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS order_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  client_order_id TEXT NOT NULL, ts TEXT NOT NULL,
  status TEXT NOT NULL, detail TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS trades (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  client_order_id TEXT DEFAULT '', order_id TEXT DEFAULT '',
  ts TEXT NOT NULL, symbol TEXT NOT NULL, side TEXT NOT NULL,
  qty INTEGER NOT NULL, price REAL NOT NULL,
  account TEXT DEFAULT '', config TEXT DEFAULT '',
  trade_id TEXT DEFAULT '', real_price REAL DEFAULT 0,
  commission REAL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_orders_ts ON orders(ts);
CREATE INDEX IF NOT EXISTS idx_orders_account ON orders(account, ts);
CREATE TABLE IF NOT EXISTS order_responses (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  client_order_id TEXT NOT NULL,
  response_json TEXT NOT NULL,
  received_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_responses_cid ON order_responses(client_order_id);
CREATE INDEX IF NOT EXISTS idx_events_ts ON order_events(ts);
CREATE INDEX IF NOT EXISTS idx_trades_cid ON trades(client_order_id, ts);
"""


@contextmanager
def connect(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    target = Path(path or TRADES_DB)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        # 30.11: старые базы получают поля фактического исполнения без пересборки.
        tcols = {r[1] for r in conn.execute("PRAGMA table_info(trades)")}
        for name, ddl in (("trade_id", "TEXT DEFAULT ''"),
                          ("real_price", "REAL DEFAULT 0"),
                          ("commission", "REAL DEFAULT 0")):
            if name not in tcols:
                conn.execute(f"ALTER TABLE trades ADD COLUMN {name} {ddl}")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_trades_trade_id "
                     "ON trades(trade_id) WHERE trade_id<>''")
        yield conn
        conn.commit()
    finally:
        conn.close()


# Статусы, при которых заявка могла уйти брокеру: повторная отправка с тем же
# client_id запрещена. `pending` — резервация ключа до вызова брокера (ADR 29.11);
# `planned` осталось только в старых записях; `rejected`, `blocked` и `error`
# означают, что заявки на бирже нет — повтор разрешён.
ACTIVE_STATUSES = ("pending", "sent", "filled", "partial", "uncertain")
PENDING_TTL_SEC = 300


def exists(client_order_id: str, path: Path | None = None) -> bool:
    """Была ли когда-либо запись с таким ключом (включая старые черновики)."""
    with connect(path) as c:
        return c.execute("SELECT 1 FROM orders WHERE client_order_id=?",
                         (client_order_id,)).fetchone() is not None


def exists_active(client_order_id: str, path: Path | None = None) -> bool:
    """Могла ли заявка с таким ключом уйти брокеру — только реальные статусы."""
    marks = ",".join("?" * len(ACTIVE_STATUSES))
    with connect(path) as c:
        return c.execute(
            f"SELECT 1 FROM orders WHERE client_order_id=? AND status IN ({marks})",
            (client_order_id, *ACTIVE_STATUSES),
        ).fetchone() is not None


def append(row: dict[str, Any], path: Path | None = None, *,
           allow_pending: bool = False) -> bool:
    """Записать статус заявки. False = ключ уже занят активной заявкой.

    UNIQUE по `client_order_id` сохраняет одну строку на решение. Если решение
    уже записано как `rejected`/`blocked`/`error` (или `planned` в старом
    журнале), повторный проход ОБНОВЛЯЕТ строку до нового статуса. Переход из
    активного статуса запрещён; `allow_pending=True` разрешает только перевод
    нашей резервации `pending` в окончательный статус.
    """
    cid = str(row.get("client_order_id") or "")
    if not cid:
        raise ValueError("нет client_order_id")
    now = datetime.now().isoformat(timespec="seconds")
    ts = str(row.get("ts") or now)
    values = (
        ts, str(row.get("client_id") or ""), cid,
        str(row.get("order_id") or ""), str(row.get("config") or ""),
        str(row.get("symbol") or ""), str(row.get("side") or ""),
        int(float(row.get("qty") or 0)), float(row.get("price") or 0),
        float(row.get("multiplier") or 1), str(row.get("status") or ""),
        str(row.get("reason") or "")[:200],
        str(row.get("response") or "")[:300], str(row.get("account") or ""),
        str(row.get("pricing") or ""), str(row.get("order_type") or ""),
    )
    with connect(path) as c:
        old = c.execute("SELECT status FROM orders WHERE client_order_id=?",
                        (cid,)).fetchone()
        if old is not None:
            status = str(old["status"])
            if status in ACTIVE_STATUSES:
                if status != "pending" or not allow_pending:
                    return False
                # Финализируем резервацию только если её ещё не закрыл
                # параллельный процесс: условие WHERE делает перевод атомарным.
                cur = c.execute(
                    "UPDATE orders SET ts=?, client_id=?, order_id=?, config=?, "
                    "symbol=?, side=?, qty=?, price=?, multiplier=?, status=?, "
                    "reason=?, response=?, account=?, pricing=?, order_type=? "
                    "WHERE client_order_id=? AND status='pending'",
                    (*values[:2], *values[3:], cid),  # client_order_id — в WHERE
                )
                if cur.rowcount == 0:
                    return False
            else:
                c.execute(
                    "UPDATE orders SET ts=?, client_id=?, order_id=?, config=?, "
                    "symbol=?, side=?, qty=?, price=?, multiplier=?, status=?, "
                    "reason=?, response=?, account=?, pricing=?, order_type=? "
                    "WHERE client_order_id=?",
                    (*values[:2], *values[3:], cid),
                )
        else:
            c.execute(
                "INSERT INTO orders (ts, client_id, client_order_id, order_id, "
                "config, symbol, side, qty, price, multiplier, status, reason, "
                "response, account, pricing, order_type, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (*values, now),
            )
        c.execute(
            "INSERT INTO order_events (client_order_id, ts, status, detail) "
            "VALUES (?,?,?,?)",
            (cid, str(row.get("ts") or now), str(row.get("status") or ""),
             str(row.get("reason") or "")[:200]),
        )
    return True


def reserve(row: dict[str, Any], path: Path | None = None) -> bool:
    """Атомарно занять `client_id` до вызова брокера (только в БД, без CSV).

    UNIQUE и активный статус `pending` не дают двум прогонам отправить одну
    заявку: второй получит False и шлюз вернёт `duplicate` ещё до сети.
    """
    return append({**row, "status": "pending", "reason": "резервация client_id"}, path)


def records(limit: int = 100, *, account: str | None = None,
            path: Path | None = None) -> list[dict]:
    sql, args = "SELECT * FROM orders", []
    if account:
        sql += " WHERE account=?"
        args.append(account)
    sql += " ORDER BY seq DESC LIMIT ?"
    args.append(int(limit))
    with connect(path) as c:
        return [dict(r) for r in c.execute(sql, args)]


def migrate_csv(csv_path: Path, path: Path | None = None) -> int:
    """Перенести старые строки live.csv в БД (идемпотентно)."""
    if not csv_path.exists():
        return 0
    count = 0
    with csv_path.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            cid = str(row.get("client_order_id") or "")
            if cid and not exists(cid, path) and append(row, path):
                count += 1
    return count


def store_response(client_order_id: str, response: Any,
                   path: Path | None = None) -> bool:
    """Сохранить полный ответ брокера (поле `response` в orders обрезано до 300).

    Идемпотентно по содержимому: повтор той же сериализации строки не дублирует.
    """
    if response is None:
        return False
    try:
        text = json.dumps(response, sort_keys=True, default=str, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(response)
    with connect(path) as c:
        exists = c.execute(
            "SELECT 1 FROM order_responses WHERE client_order_id=? "
            "AND response_json=?", (str(client_order_id), text)).fetchone()
        if exists is not None:
            return False
        c.execute("INSERT INTO order_responses(client_order_id,response_json,received_at) "
                  "VALUES (?,?,?)", (str(client_order_id), text,
                                     datetime.now().isoformat(timespec="seconds")))
    return True


def full_response(client_order_id: str, path: Path | None = None) -> list[Any]:
    """Все сохранённые ответы брокера по заявке (в порядке получения)."""
    with connect(path) as c:
        rows = c.execute(
            "SELECT response_json FROM order_responses WHERE client_order_id=? "
            "ORDER BY seq", (str(client_order_id),)).fetchall()
    out = []
    for r in rows:
        try:
            out.append(json.loads(r["response_json"]))
        except ValueError:
            out.append(r["response_json"])
    return out


def executed_qty(client_order_id: str, path: Path | None = None) -> int:
    """Фактически исполненное количество по заявке (из таблицы `trades`).

    Сделки с идентификатором суммируются. Строки без него содержат накопительное
    количество, поэтому берём максимум двух независимо полученных итогов.
    """
    with connect(path) as c:
        row = c.execute(
            "SELECT MAX(COALESCE(MAX(CASE WHEN trade_id='' THEN qty END),0), "
            "COALESCE(SUM(CASE WHEN trade_id<>'' THEN qty END),0)) AS q "
            "FROM trades WHERE client_order_id=?", (str(client_order_id),)).fetchone()
    return int(row["q"] if row else 0)


def _scalar(value: Any) -> float:
    if isinstance(value, dict):
        value = value.get("value", 0)
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def mark_execution(client_order_id: str, *, status: str, executed_qty: float,
                   price: float = 0.0, ts: str = "", detail: str = "",
                   path: Path | None = None,
                   csv_path: Path | None = None) -> bool:
    """Записать исполнение заявки: смена статуса, событие и строка в `trades`.

    Идемпотентно: повтор с тем же статусом и количеством ничего не меняет.
    """
    cid = str(client_order_id)
    csv_path = Path(csv_path) if csv_path else None
    with connect(path) as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT * FROM orders WHERE client_order_id=?", (cid,)).fetchone()
        if row is None or (row["status"] == "filled" and status != "filled"):
            return False
        qty = int(round(executed_qty))
        fill_price = price or float(row["price"] or 0)
        marker = f"{status}:{qty}"
        done = c.execute(
            "SELECT ts FROM order_events WHERE client_order_id=? AND status=? "
            "AND detail LIKE ? ORDER BY id DESC LIMIT 1",
            (cid, status, f"{marker}%")).fetchone()
        if done is not None:
            # Тот же статус и количество, но уточнённая цена: обновляем цену
            # существующей сделки, не создавая вторую (иначе MAX(qty)/P&L
            # останутся корректными, а отчёт покажет свежую цену).
            if qty > 0 and fill_price > 0:
                c.execute(
                    "UPDATE trades SET price=? WHERE client_order_id=? AND qty=? "
                    "AND ts=?", (fill_price, cid, qty, str(done["ts"] or "")))
            return False
        now = ts or datetime.now().isoformat(timespec="seconds")
        note = detail or marker
        c.execute("UPDATE orders SET status=?, reason=? WHERE client_order_id=?",
                  (status, note[:200], cid))
        c.execute(
            "INSERT INTO order_events (client_order_id, ts, status, detail) "
            "VALUES (?,?,?,?)", (cid, now, status, note[:200]))
        if qty > 0 and fill_price > 0:
            real_qty = c.execute(
                "SELECT COALESCE(SUM(qty),0) FROM trades "
                "WHERE client_order_id=? AND trade_id<>''", (cid,)).fetchone()[0]
            if real_qty < qty:
                c.execute(
                    "INSERT INTO trades (client_order_id, order_id, ts, symbol, side, "
                    "qty, price, account, config) VALUES (?,?,?,?,?,?,?,?,?)",
                    (cid, str(row["order_id"] or ""), now, str(row["symbol"] or ""),
                     str(row["side"] or ""), qty, fill_price,
                     str(row["account"] or ""), str(row["config"] or "")))
    if csv_path is not None:
        mirror = Path(csv_path)
        changed = False
        rows: list[dict] = []
        if mirror.exists():
            with mirror.open(encoding="utf-8", newline="") as f:
                rows = list(csv.DictReader(f))
            for r in rows:
                if r.get("client_order_id") == cid:
                    r["status"] = status
                    r["reason"] = note[:200]
                    changed = True
            if changed:
                with mirror.open("w", encoding="utf-8", newline="") as f:
                    w = csv.DictWriter(f, fieldnames=FIELDS)
                    w.writeheader()
                    w.writerows(rows)
        if not changed:
            # Резервация пишется только в БД; если заявка упала между резервацией
            # и отправкой, итог надо дописать в зеркало, иначе модель позиций
            # (которая читает CSV) не увидит исполнение.
            row_out = {
                "ts": now, "client_id": row["client_id"], "client_order_id": cid,
                "order_id": row["order_id"], "config": row["config"],
                "symbol": row["symbol"], "side": row["side"], "qty": row["qty"],
                "price": f"{float(row['price'] or 0):.6f}",
                "multiplier": row["multiplier"], "status": status,
                "reason": note[:200], "response": "", "account": row["account"],
                "pricing": row["pricing"], "order_type": row["order_type"],
            }
            new = not mirror.exists()
            mirror.parent.mkdir(parents=True, exist_ok=True)
            with mirror.open("a", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=FIELDS)
                if new:
                    w.writeheader()
                w.writerow(row_out)
    return True


_STATUS_MAP = {
    "ORDER_STATUS_FILLED": "filled",
    "ORDER_STATUS_PARTIALLY_FILLED": "partial",
    "ORDER_STATUS_CANCELLED": "cancelled",
    "ORDER_STATUS_REJECTED": "rejected",
}


def _age_sec(ts: str) -> float:
    try:
        return (datetime.now() - datetime.fromisoformat(str(ts))).total_seconds()
    except (TypeError, ValueError):
        return 0.0


def refresh_executions(broker: Any, account: str, *, path: Path | None = None,
                       csv_path: Path | None = None) -> dict:
    """Сверить заявки с брокером, включая зависшие резервации `pending`."""
    sent = [r for r in records(limit=500, account=account, path=path)
            if r["status"] in ("pending", "sent", "partial", "uncertain")]
    if not sent:
        return {"checked": 0, "updated": 0, "details": {}}
    by_cid: dict[str, dict] = {}
    for item in broker.orders(account):
        order = item.get("order", item)
        cid = str(order.get("client_order_id") or "")
        if cid:
            by_cid[cid] = item
    updated = 0
    details: dict[str, dict] = {}
    open_sent: list[dict] = []
    for r in sent:
        item = by_cid.get(r["client_order_id"])
        if item is None:
            # Резервация без заявки у брокера: если прошло больше TTL, ключ
            # освобождается — иначе упавший до отправки прогон блокировал бы
            # символ навсегда. CSV-зеркала у резервации нет, правим только БД.
            if r["status"] == "pending" and _age_sec(r["ts"]) > PENDING_TTL_SEC:
                if mark_execution(r["client_order_id"], status="error",
                                  executed_qty=0, detail="резервация без заявки у брокера",
                                  path=path):
                    updated += 1
            continue
        broker_status = str(item.get("status") or "")
        status = _STATUS_MAP.get(broker_status, "")
        if not status:
            if r["status"] == "sent" and broker_status == "ORDER_STATUS_NEW":
                open_sent.append({
                    "client_order_id": r["client_order_id"],
                    "symbol": r["symbol"],
                    "side": r["side"],
                    "qty": float(r["qty"] or 0),
                })
            if r["status"] != "pending":
                continue
            # Заявка у брокера есть, но статус незнакомый — консервативно
            # uncertain, чтобы следующий прогон не отправил дубль.
            status = "uncertain"
        order = item.get("order", item)
        qty = _scalar(item.get("executed_quantity") or 0)
        qty = qty or (float(r["qty"]) if status == "filled" else 0.0)
        price = _scalar(order.get("limit_price") or 0) or float(r["price"] or 0)
        detail = (f"{status}:{int(round(qty))}@{price:g}; "
                  f"{item.get('transact_at') or ''}").strip()
        details[r["client_order_id"]] = {
            "status": status, "qty": qty, "price": price,
            "signal_price": float(r["price"] or 0), "side": r["side"],
            "ts": str(item.get("transact_at") or ""),
        }
        if mark_execution(r["client_order_id"], status=status, executed_qty=qty,
                          price=price, ts=str(item.get("transact_at") or ""),
                          detail=detail, path=path, csv_path=csv_path):
            updated += 1
    return {"checked": len(sent), "updated": updated,
            "details": details, "open_sent": open_sent}


def sync_trades(broker: Any, account: str, *, path: Path | None = None,
                limit: int = 50) -> dict:
    """Сверить исполнения с брокером: реальная цена, id трейда, комиссия.

    Только чтение брокера и запись в `trades`; статусы заявок, лимиты и
    идемпотентность `client_id` не меняются (ADR 30.11). Старая строка,
    созданная `mark_execution()` по цене лимитки, обогащается на месте.
    """
    return _sync_trades(broker, account, path=path, limit=limit)


def reconcile_fund_trades(broker: Any, account: str, configs: set[str], *,
                          path: Path | None = None) -> dict:
    """Записать сделки фонда и подтвердить полное исполнение по истории Финама."""
    return _sync_trades(broker, account, path=path, limit=50, fund_configs=configs)


def fund_reconciliation_needed(account: str, configs: set[str], since: str, *,
                               path: Path | None = None) -> bool:
    with connect(path) as c:
        return any(r["config"] in configs for r in c.execute(
            "SELECT config FROM orders WHERE account=? AND ts>=? AND order_id<>'' "
            "AND status IN ('sent','partial')", (account, since)))


def _sync_trades(broker: Any, account: str, *, path: Path | None, limit: int,
                 fund_configs: set[str] | None = None) -> dict:
    try:
        rows = broker.trades(account, limit=limit)
    except Exception as exc:  # noqa: BLE001 — аналитика не должна ронять прогон
        return {"checked": 0, "added": 0, "enriched": 0,
                "error": f"{type(exc).__name__}: {exc}"[:200]}
    added = enriched = filled = 0
    with connect(path) as c:
        c.execute("BEGIN IMMEDIATE")
        observed: dict[str, sqlite3.Row] = {}
        for t in rows:
            trade_id = str(t.get("trade_id") or "")
            order_id = str(t.get("order_id") or "")
            if not trade_id or str(t.get("account_id") or account) != account:
                continue
            row = c.execute("SELECT * FROM orders WHERE account=? AND order_id=? "
                            "AND order_id<>''", (account, order_id)).fetchone()
            cid = str(row["client_order_id"] or "") if row else ""
            config = str(row["config"] or "") if row else ""
            price = _scalar(t.get("price"))
            qty = int(round(_scalar(t.get("size"))))
            side = str(t.get("side") or "").replace("SIDE_", "").lower()
            symbol = str(t.get("symbol") or "")
            if fund_configs is not None:
                if (config not in fund_configs or not row or side != row["side"]
                        or symbol != row["symbol"] or qty <= 0 or price <= 0):
                    continue
                observed[cid] = row
                c.execute(
                    "UPDATE trades SET client_order_id=?, config=? WHERE trade_id=? "
                    "AND client_order_id='' AND account=? AND order_id=?",
                    (cid, config, trade_id, account, order_id))
            if c.execute("SELECT 1 FROM trades WHERE trade_id=?",
                         (trade_id,)).fetchone():
                continue
            commission_raw = t.get("commission") or {}
            commission = (_scalar(commission_raw.get("value"))
                          if isinstance(commission_raw, dict)
                          else _scalar(commission_raw))
            values = (cid, order_id, str(t.get("timestamp") or ""),
                      symbol, side, qty, price, account, config, trade_id, price, commission)
            old = c.execute(
                "SELECT id FROM trades WHERE account=? AND order_id=? AND order_id<>'' "
                "AND trade_id='' AND ABS(qty-?) < 0.01 LIMIT 1",
                (account, order_id, qty)).fetchone()
            if old and fund_configs is None:
                c.execute(
                    "UPDATE trades SET client_order_id=?, trade_id=?, "
                    "real_price=?, commission=? WHERE id=?",
                    (cid, trade_id, price, commission, old["id"]))
                enriched += 1
                continue
            c.execute(
                "INSERT INTO trades (client_order_id, order_id, ts, symbol, side, "
                "qty, price, account, config, trade_id, real_price, commission) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", values)
            added += 1
        for cid, order in observed.items():
            qty, ts = c.execute(
                "SELECT COALESCE(SUM(qty),0), MAX(ts) FROM trades WHERE account=? "
                "AND order_id=? AND symbol=? AND side=? AND trade_id<>''",
                (account, order["order_id"], order["symbol"], order["side"])).fetchone()
            c.execute("DELETE FROM trades WHERE client_order_id=? AND trade_id='' AND qty<=?",
                      (cid, qty))
            if qty != order["qty"] or order["status"] not in ("sent", "partial"):
                continue
            detail = f"filled:{qty} · подтверждено историей сделок Финама"
            c.execute("UPDATE orders SET status='filled', reason=? "
                      "WHERE client_order_id=?", (detail, cid))
            c.execute("INSERT INTO order_events (client_order_id, ts, status, detail) "
                      "VALUES (?,?,'filled',?)", (cid, ts, detail))
            filled += 1
    result = {"checked": len(rows), "added": added, "enriched": enriched}
    if fund_configs is not None:
        result["filled"] = filled
    return result


def _trade_multiplier(symbol: str) -> float:
    for spec in INSTRUMENTS.values():
        if spec.symbol == symbol or symbol.startswith(spec.code):
            return spec.mult
    return 1.0


def _fifo_pnl(rows: list[dict]) -> dict[int, float]:
    """Реализованный P&L по журналу: закрытие позиции против oldest лота.

    Наблюдательный расчёт: не влияет на лимиты, сайзинг и отправку заявок.
    Комиссия вычитается в строке сделки; открывающие сделки показывают её минус.
    """
    lots: dict[tuple[str, str], deque] = defaultdict(deque)
    pnl: dict[int, float] = {}
    for r in rows:
        symbol = str(r.get("symbol") or "")
        key = (str(r.get("account") or ""), symbol)
        qty = abs(float(r.get("qty") or 0))
        signed = qty if str(r.get("side") or "") == "buy" else -qty
        price = float(r.get("real_price") or 0) or float(r.get("price") or 0)
        commission = float(r.get("commission") or 0)
        mult = _trade_multiplier(symbol)
        gross = 0.0
        if lots[key] and signed * lots[key][0][0] < 0:
            left = qty
            while left > 1e-9 and lots[key]:
                lot_qty, lot_price = lots[key][0]
                direction = 1 if lot_qty > 0 else -1
                closed = min(left, abs(lot_qty))
                gross += ((price - lot_price) if direction > 0
                          else (lot_price - price)) * closed * mult
                rest = abs(lot_qty) - closed
                if rest < 1e-9:
                    lots[key].popleft()
                else:
                    lots[key][0][0] = direction * rest
                left -= closed
        else:
            lots[key].append([signed, price])
        pnl[int(r["id"])] = round(gross - commission, 2)
    return pnl


def executions_view(limit: int = 50, *, account: str | None = None,
                    path: Path | None = None) -> list[dict]:
    """Исполнения брокера с реальной ценой, комиссией и P&L по журналу."""
    with connect(path) as c:
        sql = "SELECT * FROM trades"
        args: list[Any] = []
        if account:
            sql += " WHERE account=?"
            args.append(account)
        sql += " ORDER BY ts DESC, id DESC"
        all_rows = [dict(r) for r in c.execute(sql, args)]
    pnl = _fifo_pnl(list(reversed(all_rows)))
    out = []
    for r in all_rows[:max(0, int(limit))]:
        out.append({
            "id": r["id"], "trade_id": r["trade_id"], "ts": r["ts"],
            "symbol": r["symbol"], "side": r["side"], "qty": r["qty"],
            "price": r["price"], "real_price": r["real_price"],
            "commission": r["commission"], "pnl": pnl.get(r["id"], 0.0),
            "account": r["account"], "config": r["config"],
            "client_order_id": r["client_order_id"], "order_id": r["order_id"],
        })
    return out


def chart_executions(start: str, end: str, *, symbol: str | None = None,
                     config: str | None = None, account: str | None = None,
                     path: Path | None = None) -> list[dict]:
    """Подтверждённые исполнения за календарный диапазон МСК."""
    # Локальные записи журнала уже в МСК, timestamps брокера содержат часовой пояс.
    day = """CASE WHEN upper(substr(ts, -1)) = 'Z' OR
                    instr(substr(ts, 12), '+') > 0 OR instr(substr(ts, 12), '-') > 0
                 THEN date(ts, '+3 hours') ELSE substr(ts, 1, 10) END"""
    filters = ["trade_id != ''", f"({day}) BETWEEN ? AND ?"]
    args = [start, end]
    for column, value in (("symbol", symbol), ("config", config), ("account", account)):
        if value:
            filters.append(f"{column} = ?")
            args.append(value)
    with connect(path) as c:
        sql = "SELECT * FROM trades WHERE " + " AND ".join(filters)
        return [dict(row) for row in c.execute(sql + " ORDER BY ts DESC, id DESC", args)]


def backup(destination: Path | None = None, path: Path | None = None) -> Path:
    """Консистентная копия БД (sqlite backup API), не копия файла на ходу."""
    src = Path(path or TRADES_DB)
    dst = Path(destination or (
        src.parent / f"trades_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"))
    dst.parent.mkdir(parents=True, exist_ok=True)
    with connect(src) as c:
        with sqlite3.connect(dst) as out:
            c.backup(out)
    return dst
