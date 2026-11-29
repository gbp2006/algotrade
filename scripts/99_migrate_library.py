#!/usr/bin/env python3
"""Одноразовая идемпотентная миграция Библиотеки (ADR 28.11/29.11).

Шаблоны создавались из старых роботов (28.11), но двум исходным инстансам
не проставили `template_id`; параметры фонда хранят поля, удалённые из SPEC
29.11. Из-за этого в панели «Простушка база» показывает 0 счетов, у шаблона
фонда 15 вместо 16, а «Дублировать» падает на `max_exposure`.

Миграция только чинит данные: проставляет связи по `source_instance_id` и
приводит `params_json` к текущей схеме SPEC. Статусы, счета, версии и журналы
не трогаются; повторный прогон ничего не меняет.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo.robot_library import clean_params  # noqa: E402
from algo.robot_store import RobotStore  # noqa: E402


def migrate(db: Path) -> dict[str, int]:
    """Вернуть число исправленных параметров и связей."""
    if not db.exists():
        raise SystemExit(f"нет БД: {db}")
    store = RobotStore(db)
    templates = store.list_templates()
    instances = store.list_instances()
    sources: dict[str, str] = {}
    for template in templates:
        source = str(template.get("source_instance_id") or "")
        if source:
            sources[source] = template["id"]

    counts = {"params": 0, "links": 0}
    with sqlite3.connect(db) as conn:
        for table, rows in (("robot_templates", templates), ("instances", instances)):
            for row in rows:
                raw = dict(row.get("params") or {})
                clean = clean_params(row["spec_id"], raw)
                if clean != raw:
                    conn.execute(
                        f"UPDATE {table} SET params_json=? WHERE id=?",
                        (json.dumps(clean, sort_keys=True), row["id"]))
                    counts["params"] += 1
        for instance in instances:
            if instance.get("template_id"):
                continue
            match = (sources.get(instance["id"])
                     or sources.get(str(instance.get("source_config") or "")))
            if match:
                conn.execute(
                    "UPDATE instances SET template_id=? WHERE id=?",
                    (match, instance["id"]))
                counts["links"] += 1
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path,
                        default=ROOT / "infra" / "db" / "robots.db")
    args = parser.parse_args()
    counts = migrate(args.db)
    print(f"миграция: параметров {counts['params']}, связей {counts['links']}")


if __name__ == "__main__":
    main()
