"""Реестр инструментов и возобновляемый сбор закрытых минуток Финама."""

from __future__ import annotations

import datetime as dt
import logging
import sqlite3
import threading

import pandas as pd

from . import store
from .broker.finam import FinamBroker

MSK = dt.timezone(dt.timedelta(hours=3))
DEFAULT_START = dt.date(2021, 1, 1)
SOURCE = "finam_m1"
CHUNK = dt.timedelta(days=7)
OVERLAP = dt.timedelta(minutes=5)
WAKE = threading.Event()
LOG = logging.getLogger(__name__)


def init() -> None:
    store.init_db()
    with store.connect() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS market_instruments (
                symbol TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                history_start TEXT NOT NULL,
                recent_until TEXT,
                history_before TEXT,
                recent_error TEXT,
                history_error TEXT
            ) WITHOUT ROWID
        """)


def add(symbol: str, name: str, start: dt.date = DEFAULT_START) -> None:
    if start > dt.datetime.now(MSK).date():
        raise ValueError("дата начала истории не может быть в будущем")
    init()
    with store.connect() as con:
        con.execute("""
            INSERT INTO market_instruments(symbol,name,history_start) VALUES(?,?,?)
            ON CONFLICT(symbol) DO UPDATE SET
                history_start=min(market_instruments.history_start,excluded.history_start)
        """, (symbol, name, start.isoformat()))
    WAKE.set()


def instruments() -> list[dict]:
    init()
    with store.connect() as con:
        con.row_factory = sqlite3.Row
        return [dict(row) for row in con.execute("""
            SELECT m.*,
               (SELECT dt FROM bars WHERE symbol=m.symbol AND tf='M1' AND source=?
                ORDER BY dt LIMIT 1) AS first_bar,
               (SELECT dt FROM bars WHERE symbol=m.symbol AND tf='M1' AND source=?
                ORDER BY dt DESC LIMIT 1) AS last_bar
            FROM market_instruments m ORDER BY m.symbol
        """, (SOURCE, SOURCE))]


def _fetch(broker, symbol: str, start: dt.datetime, end: dt.datetime) -> None:
    utc = dt.timezone.utc
    def stamp(value):
        return value.replace(tzinfo=MSK).astimezone(utc).isoformat(timespec="seconds")
    m1 = broker.bars(symbol, "TIME_FRAME_M1", stamp(start), stamp(end))
    if not m1.empty:
        # Метка Финама — начало минуты. Даже если API включает правую
        # границу, бар на ней запишется только на следующем проходе.
        m1 = m1[(m1.index >= start) & (m1.index < end)].sort_index()
        store.upsert(m1, symbol, "M1", SOURCE)


def collect(broker, row: dict, now: dt.datetime, *, recent: bool) -> None:
    """Проверить следующий интервал и сохранить курсор после записи данных."""
    symbol = row["symbol"]
    start_at = dt.datetime.fromisoformat(row["history_start"])
    until = (dt.datetime.fromisoformat(row["recent_until"])
             if row["recent_until"] else None)
    interval_end = now.replace(second=0, microsecond=0)
    if recent:
        if until is not None and until >= interval_end:
            return
        right = min(interval_end, until + CHUNK - OVERLAP) if until else interval_end
        left = max(start_at, until - OVERLAP if until else right - CHUNK)
    else:
        if until is None:
            return
        right = dt.datetime.fromisoformat(row["history_before"])
        left = max(start_at, right - CHUNK)
    if left >= right:
        return
    try:
        _fetch(broker, symbol, left, right)
    except Exception:
        LOG.exception("Не удалось загрузить M1 для %s", symbol)
        column = "recent_error" if recent else "history_error"
        with store.connect() as con:
            con.execute(f"UPDATE market_instruments SET {column}=? WHERE symbol=?",
                        ("Финам не вернул данные; следующий опрос повторит запрос", symbol))
        return
    with store.connect() as con:
        if recent:
            con.execute("""
                UPDATE market_instruments
                SET recent_until=?, history_before=coalesce(history_before,?), recent_error=NULL
                WHERE symbol=?
            """, (right.isoformat(" "), left.isoformat(" "), symbol))
        else:
            con.execute("""
                UPDATE market_instruments SET history_before=?, history_error=NULL WHERE symbol=?
            """, (left.isoformat(" "), symbol))


def run(seed) -> None:
    broker = None
    seeded = False
    while True:
        WAKE.clear()
        try:
            if not seeded:
                seed()
                seeded = True
            rows = instruments()
            if rows and broker is None:
                broker = FinamBroker.service()
            now = dt.datetime.now(MSK).replace(tzinfo=None)
            for recent in (True, False):
                for row in rows:
                    collect(broker, row, now, recent=recent)
        except Exception:
            LOG.exception("Сборщик M1 не завершил цикл")
        WAKE.wait(30)


def candles(symbol: str, tf: str, start: dt.datetime, end: dt.datetime) -> list[list]:
    """График точного контракта в МСК; источником служат сохранённые M1."""
    freq = {"M1": "1min", "M5": "5min", "M15": "15min", "M30": "30min",
            "H1": "1h", "D": "1D"}[tf]
    boundary = pd.Timestamp(start).floor(freq)
    frame = store.read(symbol, "M1", boundary, end, SOURCE)
    if frame.empty:
        return []
    if tf != "M1":
        frame = frame.resample(freq).agg(
            {"open": "first", "high": "max", "low": "min", "close": "last"}
        ).dropna()
    return [[ts.strftime("%d.%m.%Y %H:%M"), o, h, low, c]
            for ts, o, h, low, c in frame[["open", "high", "low", "close"]].itertuples()]
