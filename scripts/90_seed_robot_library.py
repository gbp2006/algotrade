#!/usr/bin/env python3
"""Однократное наполнение Библиотеки текущими роботами (идемпотентно).

Запуск: ./.venv/bin/python scripts/90_seed_robot_library.py
Повторный прогон не создаёт дубли: шаблон ищется по `source_instance_id`.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo import robot_templates as rt  # noqa: E402
from algo.robot_naming import generated_id  # noqa: E402
from algo.robot_store import RobotStore  # noqa: E402


def main() -> int:
    store = RobotStore()
    store.init_db()
    existing = {t.get("source_instance_id") for t in store.list_templates()}
    created, already, failed = 0, 0, 0
    for instance in store.list_instances():
        iid = instance["id"]
        if iid in existing:
            already += 1
            continue
        data = rt.template_from_instance(instance, store)
        data["id"] = generated_id(
            data["name"], f"{data['spec_id']}-{iid}",
            lambda value: store.get_template(value) is not None)
        try:
            store.create_template(data)
            created += 1
        except ValueError as exc:
            print(f"пропущен {iid}: {exc}", file=sys.stderr)
            failed += 1
    print(f"шаблоны: создано {created}, уже было {already}, ошибок {failed}, "
          f"всего {len(store.list_templates())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
