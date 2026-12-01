"""Реестр инструментов и возобновляемый сбор закрытых минуток Финама."""

from __future__ import annotations

import datetime as dt
import logging
import sqlite3
import threading

import pandas as pd

from . import market_events, store
from .broker.finam import FinamBroker

MSK = dt.timezone(dt.timedelta(hours=3))
DEFAULT_START = dt.date(2021, 1, 1)
SOURCE = "finam_m1"
CHUNK = dt.timedelta(days=7)
OVERLAP = dt.timedelta(minutes=5)
WAKE = threading.Event()
LOG = logging.getLogger(__name__)


def closed_daily(symbol: str, before: dt.date) -> pd.DataFrame:
    """Дневные HLC из закрытых M1 Финама до указанной даты МСК."""
    with store.connect() as con:
        return pd.read_sql_query("""
            WITH daily AS (
                SELECT substr(dt, 1, 10) AS day, MAX(h) AS high, MIN(l) AS low,
                       MAX(dt) AS last_minute
                FROM bars
                WHERE symbol=? AND tf='M1' AND source=? AND dt<?
                GROUP BY substr(dt, 1, 10)
            )
            SELECT daily.day, daily.high, daily.low, b.c AS close, daily.last_minute
            FROM daily JOIN bars AS b
                ON b.symbol=? AND b.tf='M1' AND b.source=? AND b.dt=daily.last_minute
            ORDER BY daily.day
        """, con, params=(symbol, SOURCE, before.isoformat(), symbol, SOURCE),
            index_col="day", parse_dates=["day", "last_minute"])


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

        con.execute("""
            CREATE TABLE IF NOT EXISTS market_audit (
                symbol TEXT NOT NULL, phase TEXT NOT NULL, checked_until TEXT NOT NULL,
                PRIMARY KEY(symbol, phase)
            ) WITHOUT ROWID
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS market_collection_events (
                id INTEGER PRIMARY KEY,
                symbol TEXT NOT NULL, phase TEXT NOT NULL,
                range_start TEXT NOT NULL, range_end TEXT NOT NULL,
                updated_at TEXT NOT NULL, error TEXT, failures INTEGER NOT NULL,
                inserted INTEGER NOT NULL DEFAULT 0, corrected INTEGER NOT NULL DEFAULT 0,
                resolved_at TEXT
            )
        """)
        con.execute("""
            CREATE INDEX IF NOT EXISTS market_events_symbol
            ON market_collection_events(symbol, id DESC)
        """)
        con.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS market_events_pending
            ON market_collection_events(symbol, phase) WHERE resolved_at IS NULL
        """)
        market_events.init(con)


def add(symbol: str, name: str, start: dt.date = DEFAULT_START) -> None:
    if start > dt.datetime.now(MSK).date():
        raise ValueError("дата начала истории не может быть в будущем")
    init()
    with store.connect() as con:
        con.execute("""
            DELETE FROM market_audit WHERE symbol=? AND phase='archive'
            AND EXISTS (SELECT 1 FROM market_instruments WHERE symbol=? AND history_start>?)
        """, (symbol, symbol, start.isoformat()))
        con.execute("""
            INSERT INTO market_instruments(symbol,name,history_start) VALUES(?,?,?)
            ON CONFLICT(symbol) DO UPDATE SET
                history_start=min(market_instruments.history_start,excluded.history_start)
        """, (symbol, name, start.isoformat()))
    WAKE.set()


def instruments(*, include_events: bool = True) -> list[dict]:
    init()
    with store.connect() as con:
        con.row_factory = sqlite3.Row
        rows = [dict(row) for row in con.execute("""
            SELECT m.*,
               (SELECT dt FROM bars WHERE symbol=m.symbol AND tf='M1' AND source=?
                ORDER BY dt LIMIT 1) AS first_bar,
               (SELECT dt FROM bars WHERE symbol=m.symbol AND tf='M1' AND source=?
                ORDER BY dt DESC LIMIT 1) AS last_bar,
               (SELECT checked_until FROM market_audit
                WHERE symbol=m.symbol AND phase='rolling') AS rolling_checked_until,
               (SELECT checked_until FROM market_audit
                WHERE symbol=m.symbol AND phase='archive') AS archive_checked_until
            FROM market_instruments m ORDER BY m.symbol
        """, (SOURCE, SOURCE))]

        if include_events:
            for row in rows:
                row["collection_events"] = [dict(event) for event in con.execute("""
                    SELECT id, phase, range_start, range_end, updated_at, error,
                           failures, inserted, corrected, resolved_at
                    FROM market_collection_events WHERE symbol=?
                    ORDER BY resolved_at IS NOT NULL, id DESC LIMIT 10
                """, (row["symbol"],))]
        return rows


def _fetch(broker, symbol: str, start: dt.datetime, end: dt.datetime) -> pd.DataFrame:
    utc = dt.timezone.utc
    def stamp(value):
        return value.replace(tzinfo=MSK).astimezone(utc).isoformat(timespec="seconds")
    m1 = broker.bars(symbol, "TIME_FRAME_M1", stamp(start), stamp(end))
    if not m1.empty:
        # Метка Финама — начало минуты. Даже если API включает правую
        # границу, бар на ней запишется только на следующем проходе.
        m1 = m1[(m1.index >= start) & (m1.index < end)]
        m1 = m1[~m1.index.duplicated(keep="last")].sort_index()
    return m1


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
    _collect_range(broker, symbol, "recent" if recent else "history", left, right, now)


def audit(broker, row: dict, now: dt.datetime) -> None:
    """Сверить последние сутки и пройти уже загруженный архив."""
    if not row["recent_until"] or not row["history_before"]:
        return
    symbol = row["symbol"]
    start_at = dt.datetime.fromisoformat(row["history_start"])
    loaded_from = dt.datetime.fromisoformat(row["history_before"])
    settled = min(now - dt.timedelta(minutes=15), dt.datetime.fromisoformat(row["recent_until"]))
    hour = settled.replace(minute=0, second=0, microsecond=0)
    midnight = hour.replace(hour=0)
    with store.connect() as con:
        cursors = dict(con.execute(
            "SELECT phase, checked_until FROM market_audit WHERE symbol=?", (symbol,)
        ))
    rolling_left = max(start_at, loaded_from, hour - dt.timedelta(days=1))
    if rolling_left < hour and cursors.get("rolling", "") < hour.isoformat(" "):
        _collect_range(broker, symbol, "rolling", rolling_left, hour, now)
    if loaded_from <= start_at:
        archive_left = dt.datetime.fromisoformat(cursors.get("archive", row["history_start"]))
        if archive_left < midnight:
            _collect_range(broker, symbol, "archive", archive_left,
                           min(archive_left + CHUNK, midnight), now,
                           history_start=row["history_start"])


def _collect_range(broker, symbol, phase, left, right, now, *, history_start=None) -> None:
    timestamp = now.isoformat(" ", timespec="seconds")
    error_column = {"recent": "recent_error", "history": "history_error"}.get(phase)
    bounds = left.isoformat(" "), right.isoformat(" ")
    with store.connect() as con:
        if phase == "recent":
            first_minute = now.replace(second=0, microsecond=0) - dt.timedelta(minutes=1)
            market_events.start(con, symbol, first_minute)
        pending = con.execute("""
            SELECT id, range_start, range_end FROM market_collection_events
            WHERE symbol=? AND phase=? AND resolved_at IS NULL
        """, (symbol, phase)).fetchone()
    requested_left = bounds[0]
    if pending:
        bounds = pending[1:]
        left, right = map(dt.datetime.fromisoformat, bounds)
    try:
        m1 = _fetch(broker, symbol, left, right)
        observed_at = dt.datetime.now(MSK).strftime("%Y-%m-%d %H:%M:%S")
        inserted = corrected = 0
        if not m1.empty and (not error_column or pending):
            saved = store.read(symbol, "M1", left, right, SOURCE)
            present = m1.index.isin(saved.index)
            inserted = int((~present).sum())
            existing = m1.loc[present, store.COLS]
            old = saved.reindex(existing.index)
            differences = existing.ne(old) & ~(existing.isna() & old.isna())
            changed = differences.any(axis=1)
            corrected = int(changed.sum())
            if not error_column:
                m1 = m1.drop(index=existing.index[~changed])
        with store.connect() as con:
            store.upsert(m1, symbol, "M1", SOURCE, connection=con)
            if phase == "recent":
                market_events.publish(con, symbol, m1, observed_at)
                con.execute("""
                    UPDATE market_instruments SET recent_until=?,
                        history_before=coalesce(history_before,?), recent_error=NULL WHERE symbol=?
                """, (bounds[1], bounds[0], symbol))
            elif phase == "history":
                con.execute("""
                    UPDATE market_instruments SET history_before=?, history_error=NULL WHERE symbol=?
                """, (bounds[0], symbol))
            elif phase != "archive" or (
                requested_left == bounds[0] and con.execute(
                    "SELECT history_start FROM market_instruments WHERE symbol=?", (symbol,)
                ).fetchone()[0] == history_start
            ):
                con.execute("""
                    INSERT INTO market_audit(symbol, phase, checked_until) VALUES(?,?,?)
                    ON CONFLICT(symbol, phase) DO UPDATE SET checked_until=excluded.checked_until
                """, (symbol, phase, bounds[1]))
            if pending:
                con.execute("""
                    UPDATE market_collection_events SET updated_at=?, resolved_at=?,
                        inserted=?, corrected=? WHERE id=?
                """, (timestamp, timestamp, inserted, corrected, pending[0]))
            elif inserted or corrected:
                con.execute("""
                    INSERT INTO market_collection_events(
                        symbol, phase, range_start, range_end, updated_at,
                        failures, inserted, corrected, resolved_at
                    ) VALUES(?,?,?,?,?,0,?,?,?)
                """, (symbol, phase, *bounds, timestamp, inserted, corrected, timestamp))
    except Exception as exc:
        LOG.warning("Сбой сбора M1 для %s (%s), %s — %s: %s",
                    symbol, phase, *bounds, type(exc).__name__)
        with store.connect() as con:
            con.execute("""
                INSERT INTO market_collection_events(
                    symbol, phase, range_start, range_end, updated_at, error, failures
                ) VALUES(?,?,?,?,?,?,1)
                ON CONFLICT(symbol, phase) WHERE resolved_at IS NULL DO UPDATE SET
                    updated_at=excluded.updated_at, error=excluded.error, failures=failures+1
            """, (symbol, phase, *bounds, timestamp, type(exc).__name__))
            if error_column:
                con.execute(f"UPDATE market_instruments SET {error_column}=? WHERE symbol=?",
                            ("Сбой загрузки M1. Следующий опрос повторит запрос", symbol))


def run(seed) -> None:
    broker = None
    while True:
        WAKE.clear()
        try:
            rows = instruments(include_events=False)
            if seed({row["symbol"] for row in rows}):
                rows = instruments(include_events=False)
            if rows and broker is None:
                broker = FinamBroker.service()
            now = dt.datetime.now(MSK).replace(tzinfo=None)
            for recent in (True, False):
                for row in rows:
                    collect(broker, row, now, recent=recent)
            for row in rows:
                audit(broker, row, now)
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
