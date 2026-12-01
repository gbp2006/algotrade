"""Торговые инструменты и общая история минуток для панели."""

import datetime as dt
import logging

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel

from algo import instruments_catalog, market_history
from algo.broker.finam import FinamBroker
from algo.instruments import INSTRUMENTS
from algo.rollover_integration import front_symbol
from algo.robot_store import RobotStore

router = APIRouter(prefix="/api/market-instruments")
LOG = logging.getLogger(__name__)
_robot_symbols: tuple[dt.date | None, dict[str, str]] = (None, {})


def robot_instrument(row: dict) -> str:
    if row["mode"] == "live" and row["status"] != "archived" and row["spec_id"] != "money_market":
        return row["instrument"]
    return ""


def robot_symbols() -> dict[str, str]:
    """Контракты, которые сборщик уже сверил с реестром на дату МСК."""
    day, symbols = _robot_symbols
    return symbols if day == dt.datetime.now(market_history.MSK).date() else {}


def seed(store: RobotStore, known: set[str]) -> bool:
    """Добавить контракты боевых роботов и обновить их привязку к реестру."""
    global _robot_symbols
    added = False
    day = dt.datetime.now(market_history.MSK).date()
    codes = {robot_instrument(row) for row in store.list_instances(mode="live")}
    symbols = {}
    for code in sorted(codes & INSTRUMENTS.keys()):
        instrument = INSTRUMENTS[code]
        try:
            symbol = front_symbol(instrument, day)
        except (OSError, RuntimeError, ValueError):
            LOG.exception("Не удалось определить контракт роботов для %s", code)
            continue
        if symbol not in known:
            market_history.add(symbol, instrument.label)
            known.add(symbol)
            added = True
        symbols[code] = symbol
    _robot_symbols = day, symbols
    return added


class InstrumentForm(BaseModel):
    symbol: str
    history_start: dt.date = market_history.DEFAULT_START


@router.get("")
def instruments():
    return market_history.instruments()


@router.post("")
def add(payload: InstrumentForm):
    row = instruments_catalog.get(payload.symbol)
    if row is None and not any(item["symbol"] == payload.symbol for item in instruments()):
        raise HTTPException(400, "выберите инструмент из каталога")
    try:
        market_history.add(payload.symbol, (row or {}).get("name") or payload.symbol,
                           payload.history_start)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"symbol": payload.symbol}


@router.get("/candles")
def candles(symbol: str, tf: str = "M5", days: int = Query(2, ge=1, le=366),
            end_date: dt.date | None = None):
    limits = {"M1": 7, "M5": 30, "M15": 90, "M30": 90, "H1": 366, "D": 366}
    if tf not in limits:
        raise HTTPException(400, "неизвестный таймфрейм")
    days = min(days, limits[tf])
    if not any(row["symbol"] == symbol for row in instruments()):
        raise HTTPException(404, "инструмент не добавлен")
    now = dt.datetime.now(market_history.MSK).replace(tzinfo=None)
    end = (min(now, dt.datetime.combine(end_date, dt.time.max)) if end_date else now)
    return {"candles": market_history.candles(symbol, tf, end - dt.timedelta(days=days), end)}


@router.get("/schedule")
def schedule(symbol: str, response: Response):
    if not any(row["symbol"] == symbol for row in market_history.instruments(include_events=False)):
        raise HTTPException(404, "инструмент не добавлен")
    try:
        sessions = FinamBroker.service(timeout=5).schedule(symbol)
    except (OSError, RuntimeError, KeyError, ValueError) as exc:
        LOG.warning("Не удалось получить расписание для %s (%s)", symbol, type(exc).__name__)
        raise HTTPException(502, "Не удалось получить расписание Финама. Повторите запрос.") from exc
    response.headers["Cache-Control"] = "no-store"
    return {"checked_at": dt.datetime.now(dt.timezone.utc), "sessions": sessions}
