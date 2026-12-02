"""Хранилище инстансов роботов, счетов и аудита (SQLite).

Сервис владеет этим состоянием; раннеры читают активные инстансы. Секретов здесь
нет — только названия адаптеров и ссылки на счета.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from .robot_library import get_spec, validate_params

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "infra" / "db" / "robots.db"
MSK = timezone(timedelta(hours=3))

STATUSES = ("draft", "active", "paused", "stopping", "stopped", "archived")
TRANSITIONS = {
    "draft": {"active", "archived"},
    "active": {"paused", "stopping", "archived"},
    "paused": {"active", "stopping", "archived"},
    "stopping": {"stopped", "archived"},
    "stopped": {"active", "archived"},
    "archived": set(),
}
PRICING = ("signal", "marketable", "market")


class StoreError(ValueError):
    pass


class ConflictError(StoreError):
    pass


def _now() -> str:
    """Время версий/событий пишем в МСК naive — как время решений в paper.csv.

    Раньше использовалось локальное время хоста: на машине вне МСК версия,
    созданная в 13:00 МСК, попадала в отчёт как 10:00 и применялась к решению
    12:00, которого ещё не было. На хостах в МСК формат строки не меняется.
    """
    return datetime.now(MSK).replace(tzinfo=None).isoformat(timespec="seconds")


def _dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


class RobotStore:
    def __init__(self, path: Path = DB_PATH):
        self.path = Path(path)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        # Панель и планировщик пишут/читают одну БД одновременно: ждём writer,
        # а не падаем «database is locked» через 5 с по умолчанию.
        conn.execute("PRAGMA busy_timeout=5000")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init_db(self) -> None:
        with self._conn() as c:
            # WAL: длинный reader панели не блокирует writer-планировщик. Режим
            # сохраняется в файле БД, повтор на уже WAL-базе — быстрый no-op.
            try:
                c.execute("PRAGMA journal_mode=WAL")
            except sqlite3.DatabaseError:
                pass  # БД занята — оставляем текущий режим, verbose в tests
            # max_daily_loss_pct — унаследованная колонка: дневной лимит удалён
            # (ADR 27.11), поле остаётся только для совместимости со старыми БД
            # и в раннерах/шлюзе не используется.
            c.executescript("""
                CREATE TABLE IF NOT EXISTS accounts (
                  id TEXT PRIMARY KEY, label TEXT NOT NULL, capital REAL NOT NULL,
                  max_exposure REAL NOT NULL DEFAULT 1.0,
                  max_daily_loss_pct REAL NOT NULL DEFAULT 0.03,
                  max_qty INTEGER NOT NULL DEFAULT 100,
                  comment TEXT DEFAULT '', key_ref TEXT DEFAULT '',
                  trading_code TEXT DEFAULT '', created_at TEXT, updated_at TEXT);
                CREATE TABLE IF NOT EXISTS instances (
                  id TEXT PRIMARY KEY, spec_id TEXT NOT NULL, instrument TEXT NOT NULL,
                  params_json TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL,
                  account TEXT, pricing TEXT, capital REAL, exposure REAL,
                  max_qty INTEGER, trade_on_expiry INTEGER NOT NULL DEFAULT 0,
                  version INTEGER NOT NULL DEFAULT 1, note TEXT DEFAULT '',
                  description TEXT DEFAULT '', key_ref TEXT DEFAULT '',
                  source_config TEXT DEFAULT '', template_id TEXT DEFAULT '',
                  created_at TEXT, updated_at TEXT);
                CREATE TABLE IF NOT EXISTS algorithm_descriptions (
                  spec_id TEXT PRIMARY KEY, description TEXT NOT NULL DEFAULT '',
                  updated_at TEXT);
                CREATE TABLE IF NOT EXISTS robot_templates (
                  id TEXT PRIMARY KEY, spec_id TEXT NOT NULL, name TEXT NOT NULL,
                  instrument TEXT NOT NULL, params_json TEXT NOT NULL,
                  description TEXT NOT NULL DEFAULT '',
                  mode TEXT NOT NULL DEFAULT 'paper',
                  pricing TEXT, capital REAL, exposure REAL, max_qty INTEGER,
                  trade_on_expiry INTEGER NOT NULL DEFAULT 0,
                  schedule_json TEXT NOT NULL DEFAULT '{}',
                  source_instance_id TEXT NOT NULL DEFAULT '',
                  origin_template_id TEXT NOT NULL DEFAULT '',
                  version INTEGER NOT NULL DEFAULT 1,
                  created_at TEXT, updated_at TEXT);
                CREATE TABLE IF NOT EXISTS param_versions (
                  id INTEGER PRIMARY KEY AUTOINCREMENT, instance_id TEXT NOT NULL,
                  version INTEGER NOT NULL, params_json TEXT NOT NULL,
                  reason TEXT DEFAULT '', actor TEXT DEFAULT '', created_at TEXT);
                CREATE TABLE IF NOT EXISTS instance_events (
                  id INTEGER PRIMARY KEY AUTOINCREMENT, instance_id TEXT NOT NULL,
                  action TEXT NOT NULL, before_json TEXT, after_json TEXT,
                  reason TEXT DEFAULT '', actor TEXT DEFAULT '', created_at TEXT);
                CREATE TABLE IF NOT EXISTS broker_links (
                  name TEXT PRIMARY KEY, account TEXT, status TEXT,
                  detail TEXT, last_check TEXT);
                CREATE TABLE IF NOT EXISTS broker_schedule (
                  broker TEXT PRIMARY KEY,
                  weekdays_json TEXT NOT NULL DEFAULT '[0,1,2,3,4]',
                  start_time TEXT NOT NULL DEFAULT '09:00',
                  end_time TEXT NOT NULL DEFAULT '23:30',
                  updated_at TEXT);
                CREATE TABLE IF NOT EXISTS broker_calendar_overrides (
                  broker TEXT NOT NULL,
                  day TEXT NOT NULL,
                  status TEXT NOT NULL,
                  start_time TEXT NOT NULL DEFAULT '',
                  end_time TEXT NOT NULL DEFAULT '',
                  reason TEXT NOT NULL DEFAULT '',
                  updated_at TEXT,
                  PRIMARY KEY (broker, day));
                CREATE TABLE IF NOT EXISTS runtime_state (
                  instance_id TEXT PRIMARY KEY, symbol TEXT, position INTEGER,
                  equity REAL, last_price REAL, last_decision TEXT,
                  updated_at TEXT, note TEXT);
                CREATE TABLE IF NOT EXISTS robot_decisions (
                  id INTEGER PRIMARY KEY AUTOINCREMENT, instance_id TEXT NOT NULL,
                  day TEXT NOT NULL, ts TEXT NOT NULL, symbol TEXT NOT NULL,
                  signal INTEGER NOT NULL, price REAL NOT NULL,
                  detail TEXT DEFAULT '', created_at TEXT NOT NULL,
                  signal_id TEXT DEFAULT '', client_id TEXT DEFAULT '',
                  params_version INTEGER, inputs_json TEXT DEFAULT '',
                  status TEXT DEFAULT 'noop', reason TEXT DEFAULT '',
                  UNIQUE(instance_id, day, ts, signal));
                CREATE TABLE IF NOT EXISTS scheduler_jobs (
                  id TEXT PRIMARY KEY, owner TEXT NOT NULL DEFAULT 'system',
                  command TEXT NOT NULL, times_json TEXT NOT NULL DEFAULT '[]',
                  weekdays_json TEXT NOT NULL DEFAULT '[0,1,2,3,4]',
                  interval_min INTEGER, hours_from INTEGER, hours_to INTEGER,
                  enabled INTEGER NOT NULL DEFAULT 1, timeout INTEGER NOT NULL DEFAULT 1800,
                  stop_aware INTEGER NOT NULL DEFAULT 1,
                  catchup_template TEXT NOT NULL DEFAULT '', note TEXT DEFAULT '');
                CREATE TABLE IF NOT EXISTS scheduler_runs (
                  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL,
                  slot TEXT NOT NULL, started TEXT, finished TEXT,
                  status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                  detail TEXT DEFAULT '', UNIQUE(job_id, slot));
                -- Индексы под реальные запросы панели/сторожа (иначе SCAN + TEMP B-TREE)
                CREATE UNIQUE INDEX IF NOT EXISTS ux_param_versions
                  ON param_versions(instance_id, version);
                CREATE INDEX IF NOT EXISTS idx_instance_events_inst
                  ON instance_events(instance_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_robot_decisions_inst
                  ON robot_decisions(instance_id, day, ts);
                CREATE INDEX IF NOT EXISTS idx_scheduler_runs_status
                  ON scheduler_runs(status, slot DESC);
                CREATE INDEX IF NOT EXISTS idx_runtime_updated
                  ON runtime_state(updated_at);
            """)
            c.execute("UPDATE scheduler_jobs SET enabled=0 WHERE enabled=1 AND owner IN "
                      "(SELECT id FROM instances WHERE status='archived')")
            # миграция существующих баз: ключ счёта и торговый код
            cols = {r[1] for r in c.execute("PRAGMA table_info(accounts)")}
            new_cols = {
                "key_ref": "TEXT DEFAULT ''", "trading_code": "TEXT DEFAULT ''",
                "mode": "TEXT DEFAULT 'LIVE'", "enabled": "INTEGER DEFAULT 1",
            }
            for name, ddl in new_cols.items():
                if name not in cols:
                    c.execute(f"ALTER TABLE accounts ADD COLUMN {name} {ddl}")
            icols = {r[1] for r in c.execute("PRAGMA table_info(instances)")}
            if "key_ref" not in icols:
                c.execute("ALTER TABLE instances ADD COLUMN key_ref TEXT DEFAULT ''")
            if "source_config" not in icols:
                c.execute("ALTER TABLE instances ADD COLUMN source_config TEXT DEFAULT ''")
            if "description" not in icols:
                c.execute("ALTER TABLE instances ADD COLUMN description TEXT DEFAULT ''")
            if "template_id" not in icols:
                c.execute("ALTER TABLE instances ADD COLUMN template_id TEXT DEFAULT ''")
            # 30.11: цепочка «сигнал → решение → заявка». Старые базы получают
            # колонки без пересборки таблицы; старые строки остаются пустыми.
            dcols = {r[1] for r in c.execute("PRAGMA table_info(robot_decisions)")}
            decision_cols = {
                "signal_id": "TEXT DEFAULT ''", "client_id": "TEXT DEFAULT ''",
                "params_version": "INTEGER", "inputs_json": "TEXT DEFAULT ''",
                "status": "TEXT DEFAULT 'noop'", "reason": "TEXT DEFAULT ''",
            }
            for name, ddl in decision_cols.items():
                if name not in dcols:
                    c.execute(f"ALTER TABLE robot_decisions ADD COLUMN {name} {ddl}")
    # ---------- чтение ----------
    def list_instances(self, mode: str | None = None,
                       status: str | None = None,
                       template_id: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM instances WHERE 1=1", []
        if mode:
            sql += " AND mode=?"
            args.append(mode)
        if status:
            sql += " AND status=?"
            args.append(status)
        if template_id is not None:
            sql += " AND template_id=?"
            args.append(template_id)
        sql += " ORDER BY id"
        with self._conn() as c:
            return [self._row(r) for r in c.execute(sql, args)]

    def get_instance(self, instance_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM instances WHERE id=?", (instance_id,)).fetchone()
        return self._row(row) if row else None

    # ---------- алгоритмы и шаблоны (Библиотека) ----------
    def get_algorithm_description(self, spec_id: str) -> str:
        """Пользовательское описание алгоритма; пустое — значит кодовое."""
        with self._conn() as c:
            row = c.execute(
                "SELECT description FROM algorithm_descriptions WHERE spec_id=?",
                (spec_id,)).fetchone()
        return str(row[0]) if row else ""

    def set_algorithm_description(self, spec_id: str, description: str) -> str:
        get_spec(spec_id)
        text = str(description or "")
        with self._conn() as c:
            c.execute(
                "INSERT INTO algorithm_descriptions(spec_id,description,updated_at) "
                "VALUES (?,?,?) ON CONFLICT(spec_id) DO UPDATE SET "
                "description=excluded.description, updated_at=excluded.updated_at",
                (spec_id, text, _now()))
        return text

    def list_templates(self) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM robot_templates ORDER BY name, id")
            return [self._template_row(r) for r in rows]

    def get_template(self, tid: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM robot_templates WHERE id=?", (tid,)).fetchone()
        return self._template_row(row) if row else None

    def create_template(self, data: dict, actor: str = "panel") -> dict:
        tid = str(data.get("id") or "").strip()
        spec_id = str(data.get("spec_id") or "")
        if not tid or not spec_id:
            raise StoreError("нужны id и spec_id шаблона")
        get_spec(spec_id)
        mode = data.get("mode", "paper")
        if mode not in ("paper", "live"):
            raise StoreError(f"неизвестный режим {mode!r}")
        params = validate_params(spec_id, data.get("params"))
        schedule = data.get("schedule") or {}
        if not isinstance(schedule, dict):
            raise StoreError("расписание шаблона должно быть объектом")
        now = _now()
        row = (
            tid, spec_id, str(data.get("name") or tid),
            str(data.get("instrument") or "CNY"), _dumps(params),
            str(data.get("description") or ""), mode,
            data.get("pricing"), data.get("capital"), data.get("exposure"),
            data.get("max_qty"), int(bool(data.get("trade_on_expiry", False))),
            _dumps(schedule), str(data.get("source_instance_id") or ""),
            str(data.get("origin_template_id") or ""), 1, now, now,
        )
        cols = ("id, spec_id, name, instrument, params_json, description, mode, "
                "pricing, capital, exposure, max_qty, trade_on_expiry, "
                "schedule_json, source_instance_id, origin_template_id, "
                "version, created_at, updated_at")
        with self._conn() as c:
            c.execute("INSERT INTO robot_templates (" + cols + ") VALUES (" +
                      ",".join("?" * len(row)) + ")", row)
        return self.get_template(tid)  # type: ignore[return-value]

    def update_template(self, tid: str, data: dict, expected_version: int,
                        reason: str = "", actor: str = "panel") -> dict:
        old = self.get_template(tid)
        if old is None:
            raise StoreError(f"нет шаблона {tid}")
        if old["version"] != expected_version:
            raise ConflictError(
                f"{tid}: версия {expected_version} устарела, сейчас {old['version']}")
        params = old["params"]
        if "params" in data:
            params = validate_params(old["spec_id"], data["params"])
        schedule = data.get("schedule", old["schedule"])
        if not isinstance(schedule, dict):
            raise StoreError("расписание шаблона должно быть объектом")
        fields = {
            "name": str(data.get("name", old["name"])),
            "instrument": str(data.get("instrument", old["instrument"])),
            "params_json": _dumps(params),
            "description": str(data.get("description", old["description"]) or ""),
            "mode": data.get("mode", old["mode"]),
            "pricing": data.get("pricing", old.get("pricing")),
            "capital": data.get("capital", old.get("capital")),
            "exposure": data.get("exposure", old.get("exposure")),
            "max_qty": data.get("max_qty", old.get("max_qty")),
            "trade_on_expiry": int(data.get("trade_on_expiry",
                                            old["trade_on_expiry"])),
            "schedule_json": _dumps(schedule),
        }
        if fields["mode"] not in ("paper", "live"):
            raise StoreError(f"неизвестный режим {fields['mode']!r}")
        now = _now()
        version = old["version"] + 1
        with self._conn() as c:
            c.execute(
                "UPDATE robot_templates SET name=?,instrument=?,params_json=?,"
                "description=?,mode=?,pricing=?,capital=?,exposure=?,max_qty=?,"
                "trade_on_expiry=?,schedule_json=?,version=?,updated_at=? "
                "WHERE id=? AND version=?",
                (*fields.values(), version, now, tid, expected_version))
        return self.get_template(tid)  # type: ignore[return-value]

    def delete_template(self, tid: str) -> dict:
        old = self.get_template(tid)
        if old is None:
            raise StoreError(f"нет шаблона {tid}")
        with self._conn() as c:
            used = c.execute(
                "SELECT COUNT(*) FROM instances WHERE template_id=?",
                (tid,)).fetchone()[0]
            if used:
                raise StoreError(
                    f"шаблон {tid} используется {used} роботами — удаление шаблона "
                    "возможно, только когда на нём нет развёрнутых роботов")
            c.execute("DELETE FROM robot_templates WHERE id=?", (tid,))
        return {"deleted": tid}

    @staticmethod
    def _template_row(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["params"] = json.loads(d.pop("params_json"))
        d["schedule"] = json.loads(d.pop("schedule_json") or "{}")
        d["trade_on_expiry"] = bool(d["trade_on_expiry"])
        return d

    def history(self, instance_id: str) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM instance_events WHERE instance_id=? ORDER BY id",
                (instance_id,)).fetchall()
        return [dict(r) for r in rows]

    def param_history(self, instance_id: str) -> list[dict]:
        """Версии параметров инстанса по порядку (для сверки «факт/ожидание»)."""
        with self._conn() as c:
            rows = c.execute(
                "SELECT version, params_json, reason, actor, created_at "
                "FROM param_versions WHERE instance_id=? ORDER BY version",
                (instance_id,)).fetchall()
        return [dict(r) for r in rows]

    def events_feed(self, limit: int = 100) -> list[dict]:
        """Последние события всех инстансов одним запросом (для лога панели)."""
        with self._conn() as c:
            rows = c.execute(
                "SELECT e.instance_id, e.action, e.reason, e.actor, e.created_at "
                "FROM instance_events e ORDER BY e.id DESC LIMIT ?",
                (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    def list_accounts(self) -> list[dict]:
        # capital не отдаётся: размер боевого счёта знает только брокер
        cols = ("id, label, mode, enabled, capital, max_exposure, "
                "max_daily_loss_pct, max_qty, comment, key_ref, trading_code, "
                "created_at, updated_at")
        with self._conn() as c:
            return [dict(r) for r in c.execute(f"SELECT {cols} FROM accounts ORDER BY id")]

    # ---------- запись ----------
    def create_account(self, data: dict) -> dict:
        acc_id = str(data.get("id", "")).strip()
        if not acc_id:
            raise StoreError("не задан id счёта")
        if self.get_account(acc_id) is not None:
            raise ConflictError(f"Счёт {acc_id} уже добавлен")
        # Капитал боевого счёта не хранится: размер берётся из equity брокера.
        # Колонка остаётся только для совместимости со старыми строками/бумагой.
        now = _now()
        with self._conn() as c:
            mode = str(data.get("mode") or "LIVE").upper()
            if mode not in ("TEST", "LIVE"):
                raise StoreError("режим счёта: TEST или LIVE")
            capital = float(data.get("capital") or 0) if mode == "TEST" else 0
            c.execute(
                "INSERT INTO accounts (id, label, capital, mode, enabled, "
                "max_exposure, max_daily_loss_pct, max_qty, comment, key_ref, "
                "trading_code, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (acc_id, data.get("label", acc_id), capital, mode,
                 int(bool(data.get("enabled", True))),
                 float(data.get("max_exposure", 1.0)),
                 float(data.get("max_daily_loss_pct", 0.03)),
                 int(data.get("max_qty", 100)), data.get("comment", ""),
                 str(data.get("key_ref") or ""), str(data.get("trading_code") or ""),
                 now, now),
            )
        return {"id": acc_id}

    def get_account(self, acc_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM accounts WHERE id=?", (acc_id,)).fetchone()
        return dict(row) if row else None

    def update_account(self, acc_id: str, data: dict) -> dict:
        old = self.get_account(acc_id)
        if old is None:
            raise StoreError(f"нет счёта {acc_id}")
        mode = str(data.get("mode") or old.get("mode") or "LIVE").upper()
        if mode not in ("TEST", "LIVE"):
            raise StoreError("режим счёта: TEST или LIVE")
        fields = {
            "label": str(data.get("label", old["label"])),
            "mode": mode,
            "enabled": int(bool(data.get("enabled", old.get("enabled", 1)))),
            "capital": (float(data.get("capital") or 0)
                        if mode == "TEST" else 0),
            "max_exposure": float(data.get("max_exposure", old["max_exposure"])),
            "max_daily_loss_pct": float(
                data.get("max_daily_loss_pct", old["max_daily_loss_pct"])),
            "max_qty": int(data.get("max_qty", old["max_qty"])),
            "comment": str(data.get("comment", old.get("comment") or "")),
            "key_ref": str(data.get("key_ref", old.get("key_ref") or "") or ""),
            "trading_code": str(data.get("trading_code", old.get("trading_code") or "") or ""),
        }
        if fields["max_exposure"] <= 0:
            raise StoreError("экспозиция счёта должна быть положительной")
        # Виртуальный/выключенный счёт не может обслуживать активного бойца:
        # иначе робот останется live, но выпадет из whitelist и из ARM-операций.
        if mode != "LIVE" or not fields["enabled"]:
            with self._conn() as c:
                used = c.execute(
                    "SELECT COUNT(*) FROM instances WHERE account=? AND mode='live' "
                    "AND status IN ('active','stopping')", (acc_id,)).fetchone()[0]
            if used:
                raise StoreError(
                    f"счёт {acc_id} используют {used} активных боевых роботов: "
                    "сначала остановите их")
        with self._conn() as c:
            c.execute(
                "UPDATE accounts SET label=?, mode=?, enabled=?, capital=?, "
                "max_exposure=?, max_daily_loss_pct=?, max_qty=?, comment=?, "
                "key_ref=?, trading_code=?, updated_at=? WHERE id=?",
                (*fields.values(), _now(), acc_id),
            )
        return next(a for a in self.list_accounts() if a["id"] == acc_id)

    def rename_account(self, old_id: str, new_id: str) -> dict:
        """Переименовать счёт, перенося все ссылки на него."""
        old, new = str(old_id or "").strip(), str(new_id or "").strip()
        if not old or not new:
            raise StoreError("нужны старый и новый ID счёта")
        if old == new:
            return self.get_account(old)  # type: ignore[return-value]
        if self.get_account(old) is None:
            raise StoreError(f"нет счёта {old}")
        if self.get_account(new) is not None:
            raise StoreError(f"счёт {new} уже существует")
        old_ref, new_ref = f"acc:{old}", f"acc:{new}"
        with self._conn() as c:
            c.execute("UPDATE accounts SET id=?, updated_at=? WHERE id=?",
                      (new, _now(), old))
            c.execute(
                "UPDATE instances SET account=?, "
                "key_ref=CASE WHEN key_ref=? THEN ? ELSE key_ref END WHERE account=?",
                (new, old_ref, new_ref, old))
            c.execute("UPDATE accounts SET key_ref=? WHERE id=? AND key_ref=?",
                      (new_ref, new, old_ref))
            tables = {r[0] for r in c.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            for table in ("cash_flows", "equity_snapshots"):
                if table in tables:
                    c.execute(f"UPDATE {table} SET account_id=? WHERE account_id=?",
                              (new, old))
        return self.get_account(new)  # type: ignore[return-value]

    def rename_instance(self, old_id: str, new_id: str,
                        note: str | None = None,
                        description: str | None = None,
                        actor: str = "panel") -> dict:
        """Переименовать робота, перенося все ссылки на его ID.

        Одна транзакция: при ошибке старый ID остаётся рабочим. Статус робота
        и включённость его заданий не меняются — переименование не останавливает
        торговлю (в отличие от правки параметров через ``update_instance``).
        """
        old, new = str(old_id or "").strip(), str(new_id or "").strip()
        if not old or not new:
            raise StoreError("нужны старый и новый ID робота")
        if old == new:
            inst = self.get_instance(old)
            if inst is None:
                raise StoreError(f"нет робота {old}")
            return inst
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", new):
            raise StoreError("новый ID: латиница, цифры, '-' и '_', до 64 символов")
        before = self.get_instance(old)
        if before is None:
            raise StoreError(f"нет робота {old}")
        if self.get_instance(new) is not None:
            raise StoreError(f"робот {new} уже существует")
        if before["status"] == "archived":
            raise StoreError("архивного робота переименовывать нельзя")
        now = _now()
        version = int(before["version"]) + 1
        note_value = (before.get("note") or "") if note is None else str(note)
        description_value = (before.get("description") or "") if description is None else str(description)
        after = dict(before)
        after.update(id=new, note=note_value, description=description_value,
                     version=version, updated_at=now)
        with self._conn() as c:
            tables = {r[0] for r in c.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            c.execute(
                "UPDATE instances SET id=?, note=?, description=?, version=?, "
                "updated_at=? WHERE id=?",
                (new, note_value, description_value, version, now, old))
            for table in ("param_versions", "instance_events", "runtime_state",
                          "robot_decisions", "cash_flow_lot_impacts",
                          "equity_snapshots"):
                if table in tables:
                    c.execute(f"UPDATE {table} SET instance_id=? WHERE instance_id=?",
                              (new, old))
            c.execute("UPDATE robot_templates SET source_instance_id=? "
                      "WHERE source_instance_id=?", (new, old))
            jobs = c.execute(
                "SELECT * FROM scheduler_jobs WHERE owner=? OR id LIKE ?",
                (old, f"inst:{old}:%")).fetchall()
            for job in jobs:
                jid = str(job["id"])
                new_jid = (jid.replace(f"inst:{old}", f"inst:{new}", 1)
                           if jid.startswith(f"inst:{old}") else jid)
                payload = {key: job[key] for key in job.keys()}
                payload.update(id=new_jid, owner=new)
                for field in ("command", "note", "catchup_template"):
                    payload[field] = str(payload.get(field) or "").replace(old, new)
                cols = ",".join(payload)
                c.execute("DELETE FROM scheduler_jobs WHERE id=?", (jid,))
                c.execute(
                    f"INSERT INTO scheduler_jobs ({cols}) "
                    f"VALUES ({','.join('?' for _ in payload)})", tuple(payload.values()))
                c.execute("DELETE FROM scheduler_runs WHERE job_id=?", (new_jid,))
                c.execute("UPDATE scheduler_runs SET job_id=? WHERE job_id=?",
                          (new_jid, jid))
            c.execute(
                "INSERT INTO param_versions(instance_id,version,params_json,reason,actor,created_at)"
                " VALUES (?,?,?,?,?,?)",
                (new, version, _dumps(before["params"]), "переименование", actor, now))
            self._event(c, new, "rename", before, after,
                        f"переименование {old} → {new}", actor, now)
        return self.get_instance(new)  # type: ignore[return-value]

    def delete_account(self, acc_id: str) -> bool:
        """Безопасное удаление: счёт не должен быть привязан к роботам."""
        with self._conn() as c:
            if c.execute("SELECT 1 FROM accounts WHERE id=?", (acc_id,)).fetchone() is None:
                raise StoreError(f"нет счёта {acc_id}")
            used = c.execute(
                "SELECT COUNT(*) FROM instances WHERE account=?", (acc_id,)).fetchone()[0]
            if used:
                raise StoreError(
                    f"счёт {acc_id} используют {used} робот(ов): сначала отвяжите их")
            c.execute("DELETE FROM accounts WHERE id=?", (acc_id,))
        return True

    def create_instance(self, data: dict, actor: str = "panel") -> dict:
        iid = str(data.get("id", "")).strip()
        spec_id = str(data.get("spec_id", ""))
        if not iid or not spec_id:
            raise StoreError("нужны id и spec_id")
        get_spec(spec_id)  # проверка существования
        mode = data.get("mode", "paper")
        if mode not in ("paper", "live"):
            raise StoreError(f"неизвестный режим {mode!r}")
        status = data.get("status", "draft")
        if status not in STATUSES:
            raise StoreError(f"неизвестный статус {status!r}")
        params = validate_params(spec_id, data.get("params"))
        self._check_live(mode, status, data)
        now = _now()
        row = (
            iid, spec_id, data.get("instrument", "CNY"), _dumps(params),
            mode, status, data.get("account"), data.get("pricing"),
            data.get("capital"), data.get("exposure"), data.get("max_qty"),
            int(bool(data.get("trade_on_expiry", False))), 1,
            data.get("note", ""), str(data.get("description") or ""),
            str(data.get("key_ref") or ""),
            str(data.get("source_config") or ""),
            str(data.get("template_id") or ""), now, now,
        )
        cols = ("id, spec_id, instrument, params_json, mode, status, account, "
                "pricing, capital, exposure, max_qty, trade_on_expiry, version, "
                "note, description, key_ref, source_config, template_id, "
                "created_at, updated_at")
        with self._conn() as c:
            c.execute("INSERT INTO instances (" + cols + ") VALUES (" +
                      ",".join("?" * len(row)) + ")", row)
            c.execute(
                "INSERT INTO param_versions(instance_id,version,params_json,reason,actor,created_at)"
                " VALUES (?,?,?,?,?,?)",
                (iid, 1, _dumps(params), "создание", actor, now),
            )
            self._event(c, iid, "create", None, row, "создание", actor, now)
        return self.get_instance(iid)  # type: ignore[return-value]

    def update_instance(self, iid: str, data: dict, expected_version: int,
                        reason: str = "", actor: str = "panel") -> dict:
        old = self.get_instance(iid)
        if old is None:
            raise StoreError(f"нет инстанса {iid}")
        if old["version"] != expected_version:
            raise ConflictError(f"{iid}: версия {expected_version} устарела, сейчас {old['version']}")
        if old["status"] == "archived":
            raise StoreError("архивный инстанс нельзя редактировать")

        params = old["params"]
        if "params" in data:
            params = validate_params(old["spec_id"], data["params"])
        fields = {
            "instrument": data.get("instrument", old["instrument"]),
            "params_json": _dumps(params),
            "mode": data.get("mode", old["mode"]),
            "account": data.get("account", old["account"]),
            "pricing": data.get("pricing", old["pricing"]),
            "capital": data.get("capital", old["capital"]),
            "exposure": data.get("exposure", old["exposure"]),
            "max_qty": data.get("max_qty", old["max_qty"]),
            "trade_on_expiry": int(data.get("trade_on_expiry", old["trade_on_expiry"])),
            "note": data.get("note", old["note"]),
            "description": str(data.get("description", old.get("description") or "") or ""),
            "key_ref": str(data.get("key_ref", old.get("key_ref") or "") or ""),
            "source_config": str(data.get("source_config",
                                         old.get("source_config") or "") or ""),
            "template_id": str(data.get("template_id",
                                        old.get("template_id") or "") or ""),
        }
        # правка активного робота автоматически ставит его на паузу
        status = "paused" if old["status"] == "active" else old["status"]
        self._check_live(fields["mode"], status, fields)
        now = _now()
        version = old["version"] + 1
        with self._conn() as c:
            c.execute(
                "UPDATE instances SET instrument=?,params_json=?,mode=?,account=?,pricing=?,"
                "capital=?,exposure=?,max_qty=?,trade_on_expiry=?,note=?,description=?,"
                "key_ref=?,source_config=?,template_id=?,status=?,"
                "version=?,updated_at=? WHERE id=? AND version=?",
                (*fields.values(), status, version, now, iid, expected_version),
            )
            c.execute(
                "INSERT INTO param_versions(instance_id,version,params_json,reason,actor,created_at)"
                " VALUES (?,?,?,?,?,?)",
                (iid, version, _dumps(params), reason, actor, now),
            )
            after = dict(old)
            after.update(fields)
            after.update(status=status, version=version, updated_at=now,
                         params=params)
            self._event(c, iid, "update", old, after,
                        reason or "правка параметров", actor, now)
        return self.get_instance(iid)  # type: ignore[return-value]

    def set_status(self, iid: str, status: str, reason: str = "",
                   actor: str = "panel") -> dict:
        old = self.get_instance(iid)
        if old is None:
            raise StoreError(f"нет инстанса {iid}")
        if status == old["status"]:
            # Повторный «Старт» у уже активного робота — не ошибка: таблица в UI
            # может быть на 30 с устаревшей. Ничего не меняем и событие не пишем.
            return old
        if status not in TRANSITIONS[old["status"]]:
            raise StoreError(
                f"переход {old['status']} → {status} запрещён")
        data = dict(old)
        pricing_fix = None
        # Панель может создать боевого робота без явного pricing (например,
        # сервисный money_market). При старте подставляем режим цены из параметров
        # робота — иначе «Старт» молча падал с 400 (ADR 26.11).
        if old["mode"] == "live" and status == "active" and not old.get("pricing"):
            candidate = str((old.get("params") or {}).get("pricing") or "marketable")
            pricing_fix = candidate if candidate in PRICING else "marketable"
            data["pricing"] = pricing_fix
        self._check_live(old["mode"], status, data)
        now = _now()
        with self._conn() as c:
            updated = c.execute(
                "UPDATE instances SET status=?,updated_at=? WHERE id=? AND status=?",
                (status, now, iid, old["status"]))
            if not updated.rowcount:
                raise ConflictError(f"{iid}: статус робота изменился, обновите карточку")
            if status == "archived":
                c.execute("UPDATE scheduler_jobs SET enabled=0 WHERE owner=?", (iid,))
            if pricing_fix:
                c.execute("UPDATE instances SET pricing=? WHERE id=?",
                          (pricing_fix, iid))
            self._event(c, iid, f"status:{status}", old, data, reason, actor, now)
        return self.get_instance(iid)  # type: ignore[return-value]

    def archive(self, iid: str, reason: str = "", actor: str = "panel") -> dict:
        old = self.get_instance(iid)
        if old and old["status"] != "archived":
            return self.set_status(iid, "archived", reason, actor)
        return old  # type: ignore[return-value]

    def delete_instance(self, iid: str, *, actor: str = "panel") -> dict:
        """Полное удаление только черновика или архивного бумажного робота.

        Активный/боевой инстанс удалить нельзя: его сначала надо остановить и
        затем архивировать. Журнал заявок и сделок не трогается — это история.
        """
        old = self.get_instance(iid)
        if old is None:
            raise StoreError(f"нет инстанса {iid}")
        if old["mode"] == "live":
            raise StoreError("боевого робота нельзя удалить — только архивировать")
        if old["status"] not in ("draft", "archived"):
            raise StoreError(
                f"сначала переведите робота в архив (сейчас {old['status']})")
        with self._conn() as c:
            for table in ("runtime_state", "param_versions", "instance_events"):
                c.execute(f"DELETE FROM {table} WHERE instance_id=?", (iid,))
            c.execute("DELETE FROM instances WHERE id=?", (iid,))
        return {"deleted": iid, "mode": old["mode"], "actor": actor}

    # ---------- расписание ----------
    def list_jobs(self, owner: str | None = None,
                  enabled_only: bool = False) -> list[dict]:
        sql, args = "SELECT * FROM scheduler_jobs WHERE 1=1", []
        if owner is not None:
            sql += " AND owner=?"
            args.append(owner)
        if enabled_only:
            sql += " AND enabled=1"
        sql += " ORDER BY id"
        with self._conn() as c:
            return [self._job_row(r) for r in c.execute(sql, args)]

    def upsert_job(self, data: dict) -> dict:
        jid = str(data.get("id", "")).strip()
        if not jid:
            raise StoreError("не задан id задания")
        command = str(data.get("command", "")).strip()
        if not command:
            raise StoreError(f"{jid}: пустая команда")
        row = (
            jid, str(data.get("owner", "system")), command,
            _dumps(list(data.get("times", []))),
            _dumps(list(data.get("weekdays", [0, 1, 2, 3, 4]))),
            data.get("interval_min"), data.get("hours_from"),
            data.get("hours_to"), int(bool(data.get("enabled", True))),
            int(data.get("timeout", 1800)),
            int(bool(data.get("stop_aware", True))),
            str(data.get("catchup_template", "")), data.get("note", ""),
        )
        with self._conn() as c:
            c.execute(
                "INSERT INTO scheduler_jobs VALUES (" + ",".join("?" * len(row)) + ")"
                " ON CONFLICT(id) DO UPDATE SET owner=excluded.owner,"
                "command=excluded.command,times_json=excluded.times_json,"
                "weekdays_json=excluded.weekdays_json,interval_min=excluded.interval_min,"
                "hours_from=excluded.hours_from,hours_to=excluded.hours_to,"
                "enabled=excluded.enabled,timeout=excluded.timeout,"
                "stop_aware=excluded.stop_aware,catchup_template=excluded.catchup_template,"
                "note=excluded.note", row)
            c.execute(
                "UPDATE scheduler_jobs SET enabled=0 WHERE id=? AND owner IN "
                "(SELECT id FROM instances WHERE status='archived')", (jid,))
        return next((j for j in self.list_jobs() if j["id"] == jid), {})

    def delete_job(self, job_id: str) -> bool:
        with self._conn() as c:
            cur = c.execute("DELETE FROM scheduler_jobs WHERE id=?", (job_id,))
        return cur.rowcount > 0

    def claim_run(self, job_id: str, slot: str) -> int | None:
        """Атомарно занять свободный слот включённого задания."""
        with self._conn() as c:
            cur = c.execute(
                "INSERT INTO scheduler_runs(job_id,slot,status,attempts) "
                "SELECT id,?,'claimed',0 FROM scheduler_jobs WHERE id=? AND enabled=1 "
                "ON CONFLICT(job_id,slot) DO NOTHING", (slot, job_id))
            return int(cur.lastrowid) if cur.rowcount else None

    def get_run(self, run_id: int) -> dict | None:
        """Одна запись журнала запусков (чтение)."""
        with self._conn() as c:
            row = c.execute("SELECT * FROM scheduler_runs WHERE id=?",
                            (int(run_id),)).fetchone()
            return dict(row) if row else None

    def finish_run(self, run_id: int, status: str, detail: str = "",
                   attempts: int = 0) -> None:
        with self._conn() as c:
            c.execute(
                "UPDATE scheduler_runs SET finished=?,status=?,detail=?,attempts=? "
                "WHERE id=?", (_now(), status, str(detail)[:500], attempts, run_id))

    def list_runs(self, limit: int = 50, job_id: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM scheduler_runs", []
        if job_id:
            sql += " WHERE job_id=?"
            args.append(job_id)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with self._conn() as c:
            return [dict(r) for r in c.execute(sql, args)]

    @staticmethod
    def _job_row(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["times"] = json.loads(d.pop("times_json"))
        d["weekdays"] = json.loads(d.pop("weekdays_json"))
        d["enabled"] = bool(d["enabled"])
        d["stop_aware"] = bool(d["stop_aware"])
        return d

    # ---------- рантайм-состояние ----------
    def set_runtime(self, instance_id: str, data: dict) -> dict:
        now = _now()
        row = (
            instance_id, data.get("symbol", ""), int(data.get("position", 0)),
            float(data.get("equity", 0) or 0), float(data.get("last_price", 0) or 0),
            data.get("last_decision", ""), now, data.get("note", ""),
        )
        with self._conn() as c:
            c.execute(
                "INSERT INTO runtime_state VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(instance_id) DO UPDATE SET symbol=excluded.symbol,"
                "position=excluded.position,equity=excluded.equity,"
                "last_price=excluded.last_price,last_decision=excluded.last_decision,"
                "updated_at=excluded.updated_at,note=excluded.note", row)
        return self.get_runtime(instance_id)  # type: ignore[return-value]

    def get_runtime(self, instance_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM runtime_state WHERE instance_id=?",
                            (instance_id,)).fetchone()
        return dict(row) if row else None

    def list_runtime(self) -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM runtime_state")]

    def add_decision(self, iid: str, day, ts: str, symbol: str,
                     signal: int, price: float, detail: str = "", *,
                     signal_id: str = "", client_id: str = "",
                     params_version: int | None = None,
                     inputs: dict | None = None,
                     status: str = "noop", reason: str = "") -> tuple[str, bool]:
        """Вернуть сохранённый ID решения и признак появления новой строки.

        `signal_id` — стабильный ключ решения, по которому раннер потом
        привязывает `client_id` и итоговый статус (ADR 30.11).
        """
        inputs_json = json.dumps(inputs or {}, ensure_ascii=False, sort_keys=True)
        key = (iid, str(day), str(ts)[:19], int(signal))
        with self._conn() as c:
            inserted = c.execute(
                "INSERT OR IGNORE INTO robot_decisions "
                "(instance_id, day, ts, symbol, signal, price, detail, created_at, "
                "signal_id, client_id, params_version, inputs_json, status, reason) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (iid, str(day), str(ts)[:19], symbol, int(signal), float(price),
                 detail[:300], _now(), str(signal_id), str(client_id),
                 params_version, inputs_json, str(status)[:40], str(reason)[:200]))
            if inserted.rowcount:
                return str(signal_id), True
            if signal_id:
                # Дать старым строкам без ID возможность принять связь с заявкой.
                c.execute(
                    "UPDATE robot_decisions SET signal_id=? "
                    "WHERE instance_id=? AND day=? AND ts=? AND signal=? AND signal_id=''",
                    (str(signal_id), *key),
                )
            row = c.execute(
                "SELECT signal_id FROM robot_decisions "
                "WHERE instance_id=? AND day=? AND ts=? AND signal=?", key,
            ).fetchone()
            return row["signal_id"], False

    def link_decision(self, signal_id: str, client_id: str = "",
                      status: str = "", reason: str = "") -> bool:
        """Привязать уже записанное решение к заявке и её статусу."""
        if not signal_id:
            return False
        with self._conn() as c:
            cur = c.execute(
                "UPDATE robot_decisions SET client_id=?, status=?, reason=? "
                "WHERE signal_id=? AND (client_id='' OR (?<>'' AND ?<>'duplicate'))",
                (str(client_id), str(status)[:40], str(reason)[:200], str(signal_id),
                 str(client_id), status))
            return cur.rowcount > 0

    def list_decisions(self, iid: str, limit: int = 100) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM robot_decisions WHERE instance_id=? "
                "ORDER BY day DESC, ts DESC LIMIT ?", (iid, int(limit))).fetchall()
        return [dict(r) for r in rows]

    # ---------- расписание и календарь брокера ----------
    def get_broker_schedule(self, broker: str = "finam") -> dict:
        with self._conn() as c:
            row = c.execute(
                "SELECT * FROM broker_schedule WHERE broker=?", (broker,),
            ).fetchone()
        if row is None:
            return {
                "broker": broker, "weekdays": [0, 1, 2, 3, 4],
                "start_time": "09:00", "end_time": "23:30", "updated_at": "",
            }
        return {
            "broker": row["broker"],
            "weekdays": json.loads(row["weekdays_json"]),
            "start_time": row["start_time"],
            "end_time": row["end_time"],
            "updated_at": row["updated_at"] or "",
        }

    def save_broker_schedule(self, broker: str, weekdays: list[int],
                             start_time: str, end_time: str) -> dict:
        now = _now()
        with self._conn() as c:
            c.execute(
                "INSERT INTO broker_schedule (broker, weekdays_json, start_time, end_time, updated_at) "
                "VALUES (?,?,?,?,?) ON CONFLICT(broker) DO UPDATE SET "
                "weekdays_json=excluded.weekdays_json, start_time=excluded.start_time, "
                "end_time=excluded.end_time, updated_at=excluded.updated_at",
                (broker, _dumps(list(weekdays)), start_time, end_time, now),
            )
        return self.get_broker_schedule(broker)

    def list_calendar_overrides(self, broker: str = "finam",
                                month: str | None = None) -> list[dict]:
        sql = "SELECT * FROM broker_calendar_overrides WHERE broker=?"
        args: list[Any] = [broker]
        if month:
            sql += " AND day LIKE ?"
            args.append(f"{month}-%")
        sql += " ORDER BY day"
        with self._conn() as c:
            rows = c.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    def upsert_calendar_override(self, broker: str, day: str, status: str,
                                 start_time: str = "", end_time: str = "",
                                 reason: str = "") -> dict:
        now = _now()
        with self._conn() as c:
            c.execute(
                "INSERT INTO broker_calendar_overrides "
                "(broker, day, status, start_time, end_time, reason, updated_at) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(broker, day) DO UPDATE SET "
                "status=excluded.status, start_time=excluded.start_time, "
                "end_time=excluded.end_time, reason=excluded.reason, "
                "updated_at=excluded.updated_at",
                (broker, day, status, start_time, end_time, reason, now),
            )
            row = c.execute(
                "SELECT * FROM broker_calendar_overrides WHERE broker=? AND day=?",
                (broker, day),
            ).fetchone()
        return dict(row)

    def delete_calendar_override(self, broker: str, day: str) -> bool:
        with self._conn() as c:
            cur = c.execute(
                "DELETE FROM broker_calendar_overrides WHERE broker=? AND day=?",
                (broker, day),
            )
            return cur.rowcount > 0

    # ---------- внутреннее ----------
    def _check_live(self, mode: str, status: str, data: dict) -> None:
        if mode != "live" or status not in ("active", "stopping"):
            return
        if not data.get("account"):
            raise StoreError("боевой инстанс требует счёт (account)")
        if not data.get("pricing") or data["pricing"] not in PRICING:
            raise StoreError(f"боевой инстанс требует режим цены из {PRICING}")
        acc = self.get_account(str(data["account"]))
        if acc is None:
            raise StoreError(f"счёт {data['account']} не описан в store")
        if str(acc.get("mode") or "LIVE").upper() != "LIVE" or not acc.get("enabled", 1):
            raise StoreError(
                f"счёт {data['account']} виртуальный или выключен: "
                "боевой робот требует включённый реальный счёт LIVE")

    @staticmethod
    def _event(c, iid, action, before, after, reason, actor, now) -> None:
        c.execute(
            "INSERT INTO instance_events(instance_id,action,before_json,after_json,reason,actor,created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (iid, action, _dumps(before) if before is not None else None,
             _dumps(after) if after is not None else None,
             reason, actor, now),
        )

    @staticmethod
    def _row(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["params"] = json.loads(d.pop("params_json"))
        d["trade_on_expiry"] = bool(d["trade_on_expiry"])
        return d
