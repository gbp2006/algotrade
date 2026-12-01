"""Подписка по курсору на подтверждённые REST закрытия минуток Финама."""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime

from . import store


@dataclass(frozen=True)
class MinuteClosed:
    id: int
    symbol: str
    minute: datetime
    observed_at: datetime
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    volume: float | None


def init(con) -> None:
    con.execute("""
        CREATE TABLE IF NOT EXISTS market_minute_streams (
            symbol TEXT PRIMARY KEY, first_minute TEXT NOT NULL
        ) WITHOUT ROWID
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS market_minute_events (
            id INTEGER PRIMARY KEY,
            symbol TEXT NOT NULL, minute TEXT NOT NULL, observed_at TEXT NOT NULL,
            o REAL, h REAL, l REAL, c REAL, v REAL,
            UNIQUE(symbol, minute)
        )
    """)
    con.execute("""
        CREATE INDEX IF NOT EXISTS market_minute_events_cursor
        ON market_minute_events(symbol, id)
    """)


def start(con, symbol: str, first_minute: datetime) -> None:
    con.execute("""
        INSERT INTO market_minute_streams(symbol, first_minute) VALUES(?, ?)
        ON CONFLICT(symbol) DO NOTHING
    """, (symbol, first_minute.isoformat(" ")))


def publish(con, symbol: str, bars, observed_at: str) -> None:
    """Записать события в транзакции сборщика вместе со свечами и курсором."""
    if bars.empty:
        return
    first_minute, = con.execute("""
        SELECT first_minute FROM market_minute_streams WHERE symbol=?
    """, (symbol,)).fetchone()
    confirmed = bars.loc[datetime.fromisoformat(first_minute):, store.COLS]
    con.executemany("""
        INSERT INTO market_minute_events(symbol, minute, observed_at, o, h, l, c, v)
        VALUES(?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(symbol, minute) DO NOTHING
    """, (
        (symbol, minute.isoformat(" "), observed_at, *map(float, prices))
        for minute, *prices in confirmed.itertuples(name=None)
    ))


def latest_id(symbol: str) -> int:
    """Начальный курсор для подписчика, которому нужны только новые события."""
    with closing(store.connect()) as con:
        return con.execute("""
            SELECT coalesce(max(id), 0) FROM market_minute_events WHERE symbol=?
        """, (symbol,)).fetchone()[0]


def is_confirmed(symbol: str, minute: datetime, *, as_of: datetime) -> bool:
    """Проверить событие точного символа и минуты на момент МСК."""
    with closing(store.connect()) as con:
        return con.execute("""
            SELECT 1 FROM market_minute_events
            WHERE symbol=? AND minute=? AND observed_at<=?
        """, (symbol, minute.isoformat(" "), as_of.isoformat(" "))).fetchone() is not None


def read_since(symbol: str, after_id: int, *, limit: int = 100) -> list[MinuteClosed]:
    """Прочитать страницу событий после курсора в порядке сохранения."""
    if limit < 1:
        raise ValueError("Размер страницы должен быть положительным")
    with closing(store.connect()) as con:
        rows = con.execute("""
            SELECT id, symbol, minute, observed_at, o, h, l, c, v
            FROM market_minute_events WHERE symbol=? AND id>?
            ORDER BY id LIMIT ?
        """, (symbol, after_id, limit)).fetchall()
    return [
        MinuteClosed(event_id, event_symbol, datetime.fromisoformat(minute),
                     datetime.fromisoformat(observed_at), *prices)
        for event_id, event_symbol, minute, observed_at, *prices in rows
    ]
