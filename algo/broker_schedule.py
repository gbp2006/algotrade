"""Общее расписание торгов и визуальный календарь разрешённых дней брокера.

Задаёт базовую неделю (по умолчанию Пн–Пт, 09:00–23:30 МСК) и точечные
исключения по датам (`blocked` / `allowed`, опционально особое окно времени и
причина). Используется планировщиком (`algo.scheduler`), боевыми раннерами
(`scripts/34_live_execute.py`, `scripts/36_mm_rebalance.py`) и валидацией
личных расписаний роботов (`algo.robot_schedule`).
"""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .robot_store import RobotStore

MSK = timezone(timedelta(hours=3))
DEFAULT_BROKER = "finam"
DEFAULT_WEEKDAYS = [0, 1, 2, 3, 4]
DEFAULT_START = "09:00"
DEFAULT_END = "23:30"
WEEKDAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
VALID_STATUSES = ("blocked", "allowed")


def _to_msk(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=MSK)
    return dt.astimezone(MSK)


def normalize_time(value: Any, label: str = "время") -> str:
    text = str(value or "").strip()
    if not TIME_RE.match(text):
        raise ValueError(f"неверное {label} {text!r} — нужно HH:MM")
    return text


def normalize_schedule(payload: dict[str, Any]) -> dict[str, Any]:
    weekdays = payload.get("weekdays", DEFAULT_WEEKDAYS)
    if isinstance(weekdays, str):
        weekdays = [int(x) for x in weekdays.split(",") if x.strip()]
    if not isinstance(weekdays, list):
        raise ValueError("дни недели должны быть списком")
    clean_days: list[int] = []
    for raw in weekdays:
        day = int(raw)
        if day < 0 or day > 6:
            raise ValueError("день недели должен быть от 0 (Пн) до 6 (Вс)")
        if day not in clean_days:
            clean_days.append(day)
    start_time = normalize_time(payload.get("start_time", DEFAULT_START), "время начала")
    end_time = normalize_time(payload.get("end_time", DEFAULT_END), "время окончания")
    if start_time >= end_time:
        raise ValueError("время начала должно быть строго меньше времени окончания")
    return {
        "weekdays": sorted(clean_days),
        "start_time": start_time,
        "end_time": end_time,
    }


def normalize_override(day: str, payload: dict[str, Any]) -> dict[str, Any]:
    day_str = str(day or "").strip()
    if not DAY_RE.match(day_str):
        raise ValueError(f"неверная дата {day_str!r} — нужно YYYY-MM-DD")
    date.fromisoformat(day_str)  # проверка существования даты (например 2026-02-30)
    status = str(payload.get("status") or "").strip().lower()
    if status not in VALID_STATUSES:
        raise ValueError(f"неверный статус {status!r} — допустимо {VALID_STATUSES}")
    raw_start = str(payload.get("start_time") or "").strip()
    raw_end = str(payload.get("end_time") or "").strip()
    start_time = normalize_time(raw_start, "время начала") if raw_start else ""
    end_time = normalize_time(raw_end, "время окончания") if raw_end else ""
    if bool(start_time) != bool(end_time):
        raise ValueError("укажите оба времени (начала и окончания) или оставьте оба пустыми")
    if start_time and end_time and start_time >= end_time:
        raise ValueError("время начала должно быть строго меньше времени окончания")
    if status == "blocked":
        start_time, end_time = "", ""
    reason = str(payload.get("reason") or "").strip()[:200]
    return {
        "day": day_str,
        "status": status,
        "start_time": start_time,
        "end_time": end_time,
        "reason": reason,
    }


def _override_map(store: RobotStore, broker: str, month: str | None = None) -> dict[str, dict]:
    return {r["day"]: r for r in store.list_calendar_overrides(broker, month=month)}


def evaluate_moment(dt: datetime, store: RobotStore | None = None,
                    broker: str = DEFAULT_BROKER) -> tuple[bool, str]:
    """Проверить, разрешены ли торги у брокера в момент `dt` (МСК)."""
    st = store or RobotStore()
    dt_msk = _to_msk(dt)
    cfg = st.get_broker_schedule(broker)
    day_str = dt_msk.strftime("%Y-%m-%d")
    overrides = _override_map(st, broker, month=day_str[:7])
    ov = overrides.get(day_str)

    if ov is not None:
        if ov["status"] == "blocked":
            why = ov["reason"] or "запрещённый день"
            return False, f"запрет брокера ({day_str}): {why}"
        win_start = ov["start_time"] or cfg["start_time"]
        win_end = ov["end_time"] or cfg["end_time"]
    else:
        if dt_msk.weekday() not in cfg["weekdays"]:
            return False, f"выходной день брокера ({WEEKDAYS[dt_msk.weekday()]})"
        win_start = cfg["start_time"]
        win_end = cfg["end_time"]

    hhmm = dt_msk.strftime("%H:%M")
    if hhmm < win_start or hhmm > win_end:
        return False, f"вне торгового окна брокера ({win_start}–{win_end})"
    return True, ""


def window_for_day(day_str: str, store: RobotStore | None = None,
                   broker: str = DEFAULT_BROKER) -> tuple[bool, str, str, str, str]:
    """Вернуть `(allowed, source, start_time, end_time, reason)` для даты `YYYY-MM-DD`."""
    st = store or RobotStore()
    cfg = st.get_broker_schedule(broker)
    d = date.fromisoformat(day_str)
    overrides = _override_map(st, broker, month=day_str[:7])
    ov = overrides.get(day_str)
    if ov is not None:
        if ov["status"] == "blocked":
            return False, "blocked", "", "", ov["reason"]
        return (True, "allowed",
                ov["start_time"] or cfg["start_time"],
                ov["end_time"] or cfg["end_time"],
                ov["reason"])
    if d.weekday() in cfg["weekdays"]:
        return True, "weekday", cfg["start_time"], cfg["end_time"], ""
    return False, "weekend", "", "", ""


def month_calendar(year: int, month: int, store: RobotStore | None = None,
                   broker: str = DEFAULT_BROKER) -> dict[str, Any]:
    """Сформировать данные визуального календаря на месяц `YYYY-MM`."""
    st = store or RobotStore()
    cfg = st.get_broker_schedule(broker)
    month_key = f"{year:04d}-{month:02d}"
    overrides = _override_map(st, broker, month=month_key)
    _, num_days = calendar.monthrange(year, month)
    days: list[dict[str, Any]] = []
    for d_num in range(1, num_days + 1):
        day_str = f"{year:04d}-{month:02d}-{d_num:02d}"
        wd = date(year, month, d_num).weekday()
        ov = overrides.get(day_str)
        if ov is not None:
            allowed = ov["status"] == "allowed"
            source = ov["status"]
            start_time = (ov["start_time"] or cfg["start_time"]) if allowed else ""
            end_time = (ov["end_time"] or cfg["end_time"]) if allowed else ""
            reason = ov["reason"]
            custom_hours = bool(ov["start_time"] and ov["end_time"])
        else:
            allowed = wd in cfg["weekdays"]
            source = "weekday" if allowed else "weekend"
            start_time = cfg["start_time"] if allowed else ""
            end_time = cfg["end_time"] if allowed else ""
            reason = ""
            custom_hours = False
        days.append({
            "day": day_str,
            "date_num": d_num,
            "weekday": wd,
            "allowed": allowed,
            "source": source,
            "start_time": start_time,
            "end_time": end_time,
            "reason": reason,
            "custom_hours": custom_hours,
        })
    return {
        "broker": broker,
        "month": month_key,
        "year": year,
        "month_num": month,
        "first_weekday": date(year, month, 1).weekday(),
        "days": days,
    }


def schedule_issues_for_robot(schedule: dict[str, Any],
                              broker_cfg: dict[str, Any]) -> list[str]:
    """Проверить, укладывается ли личное расписание робота в окно брокера."""
    issues: list[str] = []
    b_start = str(broker_cfg.get("start_time") or DEFAULT_START)
    b_end = str(broker_cfg.get("end_time") or DEFAULT_END)
    b_days = set(broker_cfg.get("weekdays") or DEFAULT_WEEKDAYS)

    for wd in schedule.get("weekdays") or []:
        if wd not in b_days:
            issues.append(f"день {WEEKDAYS[wd]} отключён у брокера")

    for t in schedule.get("times") or []:
        if t < b_start or t > b_end:
            issues.append(f"время {t} вне окна брокера ({b_start}–{b_end})")

    interval_min = schedule.get("interval_min")
    h_from = schedule.get("hours_from")
    h_to = schedule.get("hours_to")
    if interval_min and h_from is not None and h_to is not None:
        b_start_h = int(b_start.split(":")[0])
        b_end_h = int(b_end.split(":")[0])
        b_end_m = int(b_end.split(":")[1])
        if int(h_from) < b_start_h:
            issues.append(f"старт интервала {int(h_from):02d}:00 раньше {b_start}")
        if int(h_to) > b_end_h or (int(h_to) == b_end_h and b_end_m < 50):
            # При hours_to=23 и шаге 10 мин слоты идут до 23:50; планировщик
            # отрежет их по границе брокера, но лучше подсветить или поправить.
            if int(h_to) > b_end_h:
                issues.append(f"конец интервала {int(h_to):02d}:59 позже {b_end}")
    return issues


def check_robot_schedules(store: RobotStore | None = None,
                          broker: str = DEFAULT_BROKER) -> list[dict[str, Any]]:
    """Список роботов, чьи личные расписания выходят за пределы окна брокера."""
    from . import robot_schedule  # локальный импорт во избежание циклов

    st = store or RobotStore()
    cfg = st.get_broker_schedule(broker)
    conflicts: list[dict[str, Any]] = []
    for inst in st.list_instances():
        sched = robot_schedule.read_schedule(st, inst)
        issues = schedule_issues_for_robot(sched, cfg)
        if issues:
            conflicts.append({
                "instance_id": inst["id"],
                "name": inst.get("name") or inst["id"],
                "enabled": bool(sched.get("enabled")),
                "issues": issues,
            })
    return conflicts
