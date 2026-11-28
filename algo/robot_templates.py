"""Чистые операции Библиотеки: шаблон робота без счёта и его развёртывание.

Шаблон хранит все входные настройки инстанса (кроме счёта и ключа) и пользовательское
описание идеи. Развёртывание создаёт новые инстансы — шаблон при этом не меняется,
поэтому один шаблон можно поставить на несколько счетов. Команда расписания всегда
перегенерируется под id нового инстанса.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from .robot_library import get_spec
from .robot_naming import generated_id
from .robot_schedule import default_schedule, normalize, read_schedule

EDITABLE_SCHEDULE = ("times", "weekdays", "interval_min", "hours_from",
                     "hours_to", "timeout", "enabled", "stop_aware")


def template_from_spec(spec_id: str, name: str, description: str = "",
                       instrument: str = "", exists: Callable[[str], bool] | None = None
                       ) -> dict[str, Any]:
    """Шаблон из алгоритма: дефолты SPEC, первый допустимый инструмент."""
    spec = get_spec(spec_id)
    title = name or spec.description or spec.id
    tid = generated_id(title, f"{spec_id}-template", exists or (lambda _: False))
    return {
        "id": tid, "spec_id": spec_id, "name": title,
        "instrument": instrument or (spec.instruments[0] if spec.instruments else "CNY"),
        "params": dict(spec.defaults), "description": description,
        "mode": "paper", "pricing": None, "capital": None, "exposure": None,
        "max_qty": None, "trade_on_expiry": False, "schedule": {},
        "source_instance_id": "", "origin_template_id": "",
    }


def template_from_instance(instance: dict[str, Any], store: Any,
                           name: str = "") -> dict[str, Any]:
    """Снапшот работающего робота: все настройки и его расписание."""
    saved = read_schedule(store, instance)
    schedule = {key: saved[key] for key in EDITABLE_SCHEDULE if key in saved}
    # У исторических инстансов могут остаться параметры, которых больше нет в SPEC
    # (например, risk_vol после удаления ATR-сайзинга). В шаблон их не берём —
    # иначе валидация не даст сохранить снапшот.
    schema = get_spec(instance["spec_id"]).schema
    params = {key: value for key, value in (instance.get("params") or {}).items()
              if key in schema}
    return {
        "spec_id": instance["spec_id"],
        "name": name or str(instance.get("note") or instance["id"]),
        "instrument": instance["instrument"],
        "params": params,
        "description": str(instance.get("description") or ""),
        "mode": instance.get("mode") or "paper",
        "pricing": instance.get("pricing"),
        "capital": instance.get("capital"),
        "exposure": instance.get("exposure"),
        "max_qty": instance.get("max_qty"),
        "trade_on_expiry": bool(instance.get("trade_on_expiry")),
        "schedule": normalize({**default_schedule(instance), **schedule}),
        "source_instance_id": instance["id"],
        "origin_template_id": "",
    }


def clone_template(template: dict[str, Any], name: str,
                   exists: Callable[[str], bool]) -> dict[str, Any]:
    """«Сохранить как…»: копия шаблона со всеми настройками."""
    out = {key: template.get(key) for key in (
        "spec_id", "instrument", "params", "description", "mode", "pricing",
        "capital", "exposure", "max_qty", "trade_on_expiry", "schedule")}
    out["origin_template_id"] = template["id"]
    out["source_instance_id"] = ""
    out["name"] = name
    out["id"] = generated_id(name, f"{template['id']}-copy", exists)
    return out


def schedule_for_instance(template: dict[str, Any],
                          instance: dict[str, Any]) -> dict[str, Any]:
    """Расписание клона: пользовательские поля + команда под новый id."""
    base = default_schedule(instance)
    saved = template.get("schedule") or {}
    overlay = {key: saved[key] for key in EDITABLE_SCHEDULE if key in saved}
    return normalize({**base, **overlay})


def deploy_data(template: dict[str, Any], accounts: list[dict[str, Any]],
                store: Any) -> list[dict[str, Any]]:
    """Данные инстансов для развёртывания шаблона на списке счетов."""
    out: list[dict[str, Any]] = []
    for acc in accounts:
        acc_id = str(acc["id"])
        live = str(acc.get("mode") or "LIVE").upper() == "LIVE"
        name = f"{template['name']} · {acc.get('label') or acc_id}"
        out.append({
            "id": generated_id(name, f"{template['id']}-{acc_id}",
                               store.get_instance),
            "name": name,
            "note": name,
            "description": str(template.get("description") or ""),
            "spec_id": template["spec_id"],
            "instrument": template["instrument"],
            "params": dict(template.get("params") or {}),
            "mode": "live" if live else "paper",
            # Бой создаётся на паузе: заявки уйдут только после явного старта.
            "status": "paused" if live else "active",
            "account": acc_id,
            "pricing": template.get("pricing"),
            "capital": template.get("capital"),
            "exposure": template.get("exposure"),
            "max_qty": template.get("max_qty"),
            "trade_on_expiry": bool(template.get("trade_on_expiry")),
            "template_id": template["id"],
            "_account_mode": "LIVE" if live else "TEST",
        })
    return out


def params_match(template: dict[str, Any], instance: dict[str, Any]) -> bool:
    """Признак того, что инстанс не «дрейфовал» от шаблона."""
    left = json.dumps(template.get("params") or {}, sort_keys=True)
    right = json.dumps(instance.get("params") or {}, sort_keys=True)
    return left == right
