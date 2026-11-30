"""Торговые инструменты и общая история минуток для панели."""

import datetime as dt

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from algo import instruments_catalog, market_history
from algo.instruments import INSTRUMENTS
from algo.rollover_integration import front_symbol
from web.instances_api import get_store

router = APIRouter(prefix="/api/market-instruments")


def seed() -> None:
    """Перенести существующие привязки в реестр, не меняя карточки роботов."""
    known = {r["symbol"] for r in market_history.instruments()}
    day = dt.datetime.now(market_history.MSK).date()
    for row in get_store().list_instances(mode="live"):
        if row["status"] == "archived" or row["spec_id"] == "money_market":
            continue
        instrument = INSTRUMENTS.get(row["instrument"])
        if instrument is None:
            continue
        symbol = front_symbol(instrument, day)
        if symbol not in known:
            market_history.add(symbol, instrument.label)
            known.add(symbol)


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
