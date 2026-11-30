"""Журнал ранних отказов боевого прогона (только наблюдательная запись).

Сюда попадают причины, по которым раннер вообще не дошёл до заявки:
ошибка настроек, пустой store, неактивный робот, нет ключа для баров,
пропуск счёта. Заявки, статусы и лимиты этот модуль не трогает (ADR 30.11).
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
EVENTS = ROOT / "results" / "live_events.jsonl"


def record(day: Any, owner: str, status: str, reason: str, *,
           path: Path | None = None) -> dict:
    """Добавить одно событие; секреты и длинные traceback не сохраняем."""
    target = Path(path or EVENTS)
    target.parent.mkdir(parents=True, exist_ok=True)
    item = {"ts": datetime.now().isoformat(timespec="seconds"),
            "day": str(day), "owner": str(owner or ""),
            "status": str(status)[:40], "reason": str(reason)[:300]}
    with target.open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")
    return item


def recent(limit: int = 50, *, path: Path | None = None) -> list[dict]:
    """Последние события, новые сверху; повторы одного прогона схлопываются."""
    target = Path(path or EVENTS)
    if not target.exists():
        return []
    rows: list[dict] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        try:
            parsed = json.loads(line)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            rows.append(parsed)
    rows.reverse()
    seen: set[tuple] = set()
    out: list[dict] = []
    for r in rows:
        key = (r.get("day"), r.get("owner"), r.get("status"), r.get("reason"))
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
        if len(out) >= max(0, int(limit)):
            break
    return out
