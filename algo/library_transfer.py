"""Перенос готовых идей между панелями: шаблоны роботов и описания алгоритмов.

Файл — только данные идеи: никаких счетов, ключей, инстансов и заявок. Шаблон не
торгует, поэтому импорт меняет только Библиотеку; рабочие роботы не затрагиваются.
Чтение файла и валидация отделены от записи: предпросмотр в UI показывает, что
именно будет создано, до вызова API.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from .robot_library import SPECS, clean_params, list_specs
from .robot_templates import EDITABLE_SCHEDULE

FORMAT = "algo-ideas"
VERSION = 1
ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
TEMPLATE_FIELDS = (
    "id", "spec_id", "name", "instrument", "params", "description", "mode",
    "pricing", "capital", "exposure", "max_qty", "trade_on_expiry",
    "schedule", "source_instance_id", "origin_template_id",
)


def export_bundle(store: Any) -> dict[str, Any]:
    """Собрать переносимый файл из текущей Библиотеки."""
    specs = []
    for spec in list_specs():
        specs.append({
            "id": spec.id,
            "description": store.get_algorithm_description(spec.id) or spec.description,
        })
    templates = []
    for row in store.list_templates():
        item = {key: row.get(key) for key in TEMPLATE_FIELDS}
        item["params"] = clean_params(row["spec_id"], row.get("params"))
        item["schedule"] = {key: value for key, value in (row.get("schedule") or {}).items()
                            if key in EDITABLE_SCHEDULE}
        templates.append(item)
    return {
        "format": FORMAT,
        "version": VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "specs": specs,
        "templates": templates,
    }


def _number(value: Any, field: str) -> int | float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field}: ожидалось число")
    return value


def normalize_template(item: Any) -> dict[str, Any]:
    """Привести один шаблон файла к данным, которые примет RobotStore."""
    if not isinstance(item, dict):
        raise ValueError("ожидался объект шаблона")
    tid = str(item.get("id") or "").strip()
    if tid and not ID_PATTERN.fullmatch(tid):
        raise ValueError(f"некорректный id {tid!r}")
    spec_id = str(item.get("spec_id") or "").strip()
    name = str(item.get("name") or "").strip()
    if not name:
        raise ValueError("нет названия шаблона")
    params = clean_params(spec_id, item.get("params"))  # проверит и spec, и типы
    schedule = item.get("schedule") or {}
    if not isinstance(schedule, dict):
        raise ValueError("расписание должно быть объектом")
    clean_schedule: dict[str, Any] = {}
    for key in EDITABLE_SCHEDULE:
        if key not in schedule:
            continue
        value = schedule[key]
        if key in ("times", "weekdays") and not isinstance(value, list):
            raise ValueError(f"расписание.{key}: ожидался список")
        if key in ("enabled", "stop_aware") and not isinstance(value, bool):
            raise ValueError(f"расписание.{key}: ожидался bool")
        clean_schedule[key] = value
    mode = item.get("mode", "live")
    if mode not in ("paper", "live"):
        raise ValueError(f"неизвестный режим {mode!r}")
    return {
        "id": tid,
        "spec_id": spec_id,
        "name": name,
        "instrument": str(item.get("instrument") or "CNY"),
        "params": params,
        "description": str(item.get("description") or ""),
        "mode": mode,
        "pricing": None if item.get("pricing") in (None, "") else str(item["pricing"]),
        "capital": _number(item.get("capital"), "capital"),
        "exposure": _number(item.get("exposure"), "exposure"),
        "max_qty": _number(item.get("max_qty"), "max_qty"),
        "trade_on_expiry": bool(item.get("trade_on_expiry", False)),
        "schedule": clean_schedule,
        "source_instance_id": str(item.get("source_instance_id") or ""),
        "origin_template_id": str(item.get("origin_template_id") or ""),
    }


def parse_bundle(payload: Any) -> tuple[list[dict[str, Any]], list[dict[str, str]], list[str]]:
    """Разобрать файл: (шаблоны, описания, ошибки). Ошибки не останавливают остальное."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return [], [], ["ожидался JSON-объект"]
    if payload.get("format") != FORMAT:
        errors.append(f"ожидался формат {FORMAT}")
    if payload.get("version") != VERSION:
        errors.append(f"ожидалась версия {VERSION}")
    if errors:
        return [], [], errors

    raw_specs = payload.get("specs") or []
    raw_templates = payload.get("templates") or []
    if not isinstance(raw_specs, list) or not isinstance(raw_templates, list):
        return [], [], ["specs и templates должны быть списками"]

    descriptions: list[dict[str, str]] = []
    for item in raw_specs:
        if not isinstance(item, dict):
            errors.append("описание: ожидался объект")
            continue
        spec_id = str(item.get("id") or "").strip()
        if spec_id not in SPECS:
            errors.append(f"описание: неизвестный алгоритм {spec_id!r}")
            continue
        descriptions.append({"id": spec_id, "description": str(item.get("description") or "")})

    templates: list[dict[str, Any]] = []
    for index, item in enumerate(raw_templates, start=1):
        try:
            templates.append(normalize_template(item))
        except ValueError as exc:
            errors.append(f"шаблон {index}: {exc}")
    return templates, descriptions, errors
