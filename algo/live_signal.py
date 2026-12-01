"""Сигнал боевого контура считается по свежим барам, а не читается из paper.csv.

Данные: свежие Finam M5 (+ дневные бары) → `market.db` для панели.
Donchian восстанавливает дневную историю из закрытых M1 Финама в `market.db`.
Решение: те же функции `algo.live.decision` / `algo.channel_live.channel_decision`,
что и в бумажном контуре, но параметры берутся из карточки самого робота.
Каждое решение пишется в персональный журнал `RobotStore.robot_decisions`
вместе со снимком входных данных, версией параметров и `signal_id`, по которому
раннер привязывает решение к `client_id` заявки (ADR 30.11).
Размер позиции по-прежнему считает боевой раннер от equity реального счёта.
"""

from __future__ import annotations

import datetime as dt
import os
import time
import uuid
from typing import Any

import pandas as pd

from . import market_events
from . import store as market
from .channel_live import channel_decision
from .configs import Config
from .instruments import DEFAULT, INSTRUMENTS
from .live import Decision, _first_at, _last_closed_at, decision
from .live_config import LiveSettings
from .market_history import closed_daily
from .robot_library import get_spec
from .robot_store import RobotStore
from .rollover_integration import front_symbol

MSK = dt.timezone(dt.timedelta(hours=3))
FRIDAY_EXIT_TIME = "23:40"


def _config(iid: str, inst: dict[str, Any]) -> Config:
    spec_id = str(inst.get("spec_id") or "")
    strategy = get_spec(spec_id).strategy if spec_id else ""
    return Config(
        id=iid,
        strategy=strategy,
        params=dict(inst.get("params") or {}),
        instrument=str(inst.get("instrument") or "CNY"),
        exposure=inst.get("exposure"),
        capital=inst.get("capital"),
    )


def _now_msk(now: dt.datetime | None = None) -> dt.datetime:
    if now is None:
        return dt.datetime.now(MSK).replace(tzinfo=None)
    if now.tzinfo is None:
        return now
    return now.astimezone(MSK).replace(tzinfo=None)


def _entry_bar(cfg: Config, day: dt.date, slot: str) -> pd.Timestamp | None:
    """Метка свечи, если слот входа назначен на минуту её закрытия."""
    params = cfg.params
    if not slot or (params.get("close_friday") and slot == FRIDAY_EXIT_TIME):
        return None
    if params.get("hold") == "morning" and slot == str(params.get("exit") or "10:20"):
        return None
    if cfg.strategy == "donchian":
        entry = params.get("entry_time", "13:55")
    elif cfg.strategy == "universal" or (cfg.strategy == "prostushka"
                                         and int(params.get("timeframe", 5)) == 5):
        entry = params.get("entry")
    else:
        return None
    if not entry:
        return None
    bar = pd.Timestamp(f"{day} {entry}").ceil("5min")
    ending = bar + pd.Timedelta(minutes=5)
    if ending.date() == day and ending.strftime("%H:%M") == slot:
        return bar
    return None


def _await_entry_close(symbol: str, bar: pd.Timestamp, now: dt.datetime | None) -> bool:
    last_minute = (bar + pd.Timedelta(minutes=4)).to_pydatetime()
    close = last_minute + dt.timedelta(minutes=1)
    deadline = close + dt.timedelta(minutes=1)
    while True:
        current = _now_msk(now)
        if not close <= current < deadline:
            return False
        if market_events.is_confirmed(symbol, last_minute, as_of=current):
            return True
        if now is not None:
            return False
        time.sleep(min(2, (deadline - current).total_seconds()))


def _bars(broker: Any, symbol: str, day: dt.date,
          *, now: dt.datetime | None = None) -> Any:
    """Закрытые свежие M5 и дневные бары; всё укладывается в market.db."""
    start = (dt.datetime.combine(day, dt.time.min, MSK) - dt.timedelta(days=10)
             ).strftime("%Y-%m-%dT00:00:00Z")
    end = (dt.datetime.combine(day, dt.time.min, MSK) + dt.timedelta(days=1)
           ).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    m5 = broker.bars(symbol, "TIME_FRAME_M5", start, end)
    if m5 is None or m5.empty:
        return None
    # Метка Финама — начало 5-минутки; ещё формирующуюся свечу отсекаем.
    now_msk = _now_msk(now)
    m5 = m5[m5.index + pd.Timedelta(minutes=5) <= now_msk]
    if m5.empty:
        return None
    market.init_db()
    market.upsert(m5, symbol, "M5", "finam_live")
    try:
        daily = broker.bars(symbol, "TIME_FRAME_D", start, end)
        if daily is not None and not daily.empty:
            market.upsert(daily, symbol, "D1", "finam_live")
    except Exception:  # noqa: BLE001 — дневные бары нужны только для графика
        pass
    return m5


def _channel_entry_ts(store: RobotStore, iid: str,
                      position: int) -> pd.Timestamp | None:
    """Время начала текущей открытой серии решений для канала."""
    if position == 0 or not hasattr(store, "list_decisions"):
        return None
    sign = 1 if position > 0 else -1
    entry_ts: pd.Timestamp | None = None
    for row in store.list_decisions(iid, limit=100):
        status = str(row.get("status") or "")
        if status in ("rejected", "skipped"):
            continue
        sig = int(row.get("signal") or 0)
        if sig == sign:
            entry_ts = pd.Timestamp(f"{row['day']} {row['ts']}")
        else:
            break
    return entry_ts


def _time_exit_decision(cfg: Config, m5: pd.DataFrame, day: dt.date,
                        *, slot_time: str = ""
                        ) -> tuple[Decision | None, str | None]:
    """Временные выходы боевого контура: утренний (`hold='morning'`) и пятничный."""
    params = cfg.params
    today = m5[m5.index.date == day]
    if today.empty:
        return None, None

    if params.get("close_friday"):
        if slot_time == FRIDAY_EXIT_TIME and day.weekday() != 4:
            return None, "пятничное закрытие только по пятницам"
        if day.weekday() == 4 and slot_time in ("", FRIDAY_EXIT_TIME):
            ts = _first_at(today, FRIDAY_EXIT_TIME)
            if ts is None and slot_time == FRIDAY_EXIT_TIME:
                ts = _last_closed_at(today, FRIDAY_EXIT_TIME, 5)
            if ts is not None:
                close = float(today.loc[ts, "close"])
                return Decision(
                    0, close, ts, f"пятничное закрытие {FRIDAY_EXIT_TIME}",
                    {"strategy": cfg.strategy, "reason": "пятничное закрытие",
                     "exit": FRIDAY_EXIT_TIME, "close": close},
                ), None
            if slot_time == FRIDAY_EXIT_TIME:
                return None, f"пятничное закрытие {FRIDAY_EXIT_TIME}: закрытой свечи ещё нет"

    if params.get("hold") == "morning":
        exit_time = str(params.get("exit") or "10:20")
        entry_time = str(params.get("entry") or params.get("entry_time") or "13:30")
        if slot_time == exit_time or (not slot_time and _first_at(today, entry_time) is None):
            ts = _first_at(today, exit_time)
            if ts is None and slot_time == exit_time:
                ts = _last_closed_at(today, exit_time, 5)
            if ts is not None:
                close = float(today.loc[ts, "close"])
                return Decision(
                    0, close, ts, f"утренний выход {exit_time}",
                    {"strategy": cfg.strategy, "reason": "утренний выход",
                     "exit": exit_time, "close": close},
                ), None
            if slot_time == exit_time:
                return None, f"утренний выход {exit_time}: закрытой свечи ещё нет"
    return None, None


def collect(store: RobotStore, settings: LiveSettings, day: dt.date,
            broker: Any, *, now: dt.datetime | None = None,
            slot_time: str | None = None) -> tuple[dict, list[str], list[dict]]:
    """Планы по (счёт, ключ) + заметки + записанные решения роботов."""
    plans: dict[tuple[str, str], dict[str, dict]] = {}
    notes: list[str] = []
    recorded: list[dict] = []
    slot = str(slot_time if slot_time is not None
               else os.environ.get("ALGO_SLOT_TIME", "")).strip()[:5]
    for iid, rs in settings.robots.items():
        inst = store.get_instance(iid) or {}
        # Сервисный фонд не даёт сигналов: его заявки идут через
        # /api/money-market/... по расписанию. Бары за него не запрашиваем.
        if str(inst.get("spec_id") or "") == "money_market":
            continue
        cfg = _config(iid, inst)
        instrument = INSTRUMENTS.get(cfg.instrument, DEFAULT)
        try:
            symbol = front_symbol(instrument, day)
        except Exception as exc:  # noqa: BLE001 — без символа робот пропускается
            notes.append(f"{iid}: нет символа ({type(exc).__name__})")
            continue
        expected = _entry_bar(cfg, day, slot)
        if expected is not None and not _await_entry_close(symbol, expected, now):
            notes.append(f"{iid}: закрытие M5 {expected:%H:%M} по {symbol} "
                         "не подтверждено в минуту слота")
            continue
        m5 = _bars(broker, symbol, day, now=now)
        if expected is not None:
            if m5 is None or expected not in m5.index:
                notes.append(f"{iid}: Финам не вернул M5 {expected:%H:%M} по {symbol}")
                continue
            if _now_msk(now) >= expected + pd.Timedelta(minutes=6):
                notes.append(f"{iid}: истекла минута входа по M5 {expected:%H:%M}")
                continue
            m5 = m5.loc[:expected]
        if m5 is None:
            notes.append(f"{iid}: нет баров по {symbol}")
            continue

        dec = None
        if cfg.strategy == "channel_break":
            runtime = store.get_runtime(iid) or {}
            pos = int(runtime.get("position") or 0)
            dec = channel_decision(
                cfg.params, m5, pos, float(runtime.get("last_price") or 0.0),
                entry_ts=_channel_entry_ts(store, iid, pos))
        elif cfg.strategy in ("donchian", "prostushka", "universal"):
            dec, skip_note = _time_exit_decision(cfg, m5, day, slot_time=slot)
            if skip_note:
                notes.append(f"{iid}: {skip_note}")
                continue
            if dec is None and cfg.strategy == "donchian":
                history = closed_daily(symbol, day)
                previous = m5.index[m5.index < pd.Timestamp(day)].to_series()
                last_m5 = previous.groupby(previous.index.normalize()).max()
                last_m1 = history["last_minute"].reindex(last_m5.index)
                if last_m1.isna().any() or (last_m1 < last_m5).any():
                    notes.append(f"{iid}: M1 по {symbol} отстают от M5 за прошедшие дни")
                    continue
                dec = decision(cfg, m5, day, daily_history=history)
                if dec is None:
                    notes.append(f"{iid}: решения на {day} ещё нет "
                                 f"(закрытых дневных баров: {len(history)})")
                    continue
            elif dec is None:
                dec = decision(cfg, m5, day)
        if dec is None:
            notes.append(f"{iid}: решения на {day} ещё нет")
            continue

        when = dec.ts.strftime("%H:%M")
        signal_id, inserted = store.add_decision(
            iid, day, when, symbol, dec.target, dec.price, dec.detail,
            signal_id=uuid.uuid4().hex, params_version=inst.get("version"),
            inputs=dict(dec.inputs or {}), status="noop",
        )
        row = {"instance_id": iid, "day": str(day), "ts": when,
               "symbol": symbol, "signal": int(dec.target),
               "price": float(dec.price), "detail": dec.detail,
               "signal_id": signal_id, "params_version": inst.get("version"),
               "inputs": dict(dec.inputs or {}), "status": "noop"}
        if inserted:
            recorded.append(row)

        plan = plans.setdefault((rs.account, rs.key_ref), {}).setdefault(symbol, {
            "target": 0, "price": float(dec.price), "robots": [],
            "signal_ids": {}, "pricings": set(), "expiry": True,
            "exposures": [], "when": when,
        })
        plan["target"] += int(dec.target)
        plan["robots"].append(iid)
        plan["signal_ids"][iid] = signal_id
        plan["pricings"].add(rs.pricing.value if hasattr(rs.pricing, "value") else str(rs.pricing))
        plan["exposures"].append(float(cfg.exposure or rs.exposure or 1.0))
    return plans, notes, recorded
