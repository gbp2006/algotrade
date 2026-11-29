"""Перенос исторических ссылок при переименовании робота.

Основные ссылки (инстанс, версии, задания, runtime) переносятся транзакционно
в ``RobotStore.rename_instance``. Здесь — «хвост»: журналы заявок, CSV раннеров,
метрики и состояние планировщика. ID в ``client_id`` намеренно не трогается:
это исторический ключ идемпотентности уже отправленных заявок.
"""

from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIVE_CSV = ROOT / "results" / "live.csv"
PAPER_CSV = ROOT / "results" / "paper.csv"
TRADES_DB = ROOT / "infra" / "db" / "trades.db"
METRICS_DB = ROOT / "infra" / "db" / "paper_metrics.db"
SCHEDULER_STATE = ROOT / "results" / "scheduler_state.json"


def _rewrite_csv(path: Path, old: str, new: str) -> int:
    if not path.exists():
        return 0
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        fields = reader.fieldnames or []
    if "config" not in fields:
        return 0
    changed = 0
    for row in rows:
        if row.get("config") == old:
            row["config"] = new
            changed += 1
    if changed:
        tmp = path.with_name(path.name + ".tmp")
        with tmp.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        tmp.replace(path)
    return changed


def _rename_db_config(path: Path, tables: tuple[str, ...], old: str, new: str) -> int:
    if not path.exists():
        return 0
    total = 0
    with sqlite3.connect(path) as c:
        for table in tables:
            # PRIMARY KEY (day, config) в метриках: если новый config уже есть,
            # старые строки удаляем, чтобы не нарушить уникальность.
            exists = c.execute(
                f"SELECT 1 FROM {table} WHERE config=? LIMIT 1", (new,)).fetchone()
            if exists:
                cur = c.execute(f"DELETE FROM {table} WHERE config=?", (old,))
            else:
                cur = c.execute(
                    f"UPDATE {table} SET config=? WHERE config=?", (new, old))
            total += cur.rowcount
    return total


def _rename_scheduler_state(old: str, new: str) -> int:
    if not SCHEDULER_STATE.exists():
        return 0
    data = json.loads(SCHEDULER_STATE.read_text(encoding="utf-8"))
    prefix = f"inst:{old}"
    changed = {}
    for key, value in data.items():
        changed[key.replace(prefix, f"inst:{new}", 1)
                if key.startswith(prefix) else key] = value
    if changed == data:
        return 0
    tmp = SCHEDULER_STATE.with_name(SCHEDULER_STATE.name + ".tmp")
    tmp.write_text(json.dumps(changed, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(SCHEDULER_STATE)
    return len(changed)


def rename_history(old: str, new: str, *, paper: bool = False) -> dict:
    """Перенести журналы под новым ID. Идемпотентно, без STOP и заявок."""
    old, new = str(old), str(new)
    if old == new or not old or not new:
        return {"csv": 0, "db": 0, "state": 0}
    return {
        "csv": (_rewrite_csv(PAPER_CSV, old, new) if paper else 0)
               + _rewrite_csv(LIVE_CSV, old, new),
        "db": _rename_db_config(TRADES_DB, ("orders", "trades"), old, new)
              + _rename_db_config(METRICS_DB, ("snapshot", "equity"), old, new),
        "state": _rename_scheduler_state(old, new),
    }
