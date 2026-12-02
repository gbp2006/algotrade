"""KZ-09: пробой Bollinger(20,2) с выходом на середине — train 2023–25 → holdout 2026.

Правило взято из `reports/koval-zaytsev-strategy-search.md` (KZ-09) без подбора:
close > BBup → long, close < BBdown → short, выход при возврате к середине.
Параметры (20, 2.0) зафиксированы до просмотра результатов.

Запуск из корня worktree:
  .venv/bin/python archive/research/99_bb_breakout_holdout.py

Офлайн: только локальные data/ через algo.data.load_cached, без брокера и сервисов.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, ".")

from algo import engine  # noqa: E402
from algo.data import load_cached  # noqa: E402
from algo.results import record  # noqa: E402
from algo.strategies import candidates as C  # noqa: E402
from algo.strategies import prostushka  # noqa: E402

WARMUP_DAYS = 420
PERIODS = [("train", "2023-01-01", "2026-01-01"),
           ("holdout", "2026-01-01", "2026-11-01")]
SPECS = {
    "CNY": dict(path="2026-11/CNYRUBF.txt",
                costs=engine.Costs(tick=0.001, multiplier=1000.0)),
    "Si": dict(path="2026-11/Si.txt",
               costs=engine.Costs(tick=1.0, multiplier=1.0)),
}


def bollinger_breakout_signal(d: pd.DataFrame, period: int = 20,
                              k: float = 2.0) -> pd.Series:
    """Дневной сигнал KZ-09: пробой полос → удержание → выход на средней."""
    c = d["close"]
    ma = c.rolling(period).mean()
    sd = c.rolling(period).std()
    up, lo = ma + k * sd, ma - k * sd
    pos, out = 0, np.zeros(len(d), dtype=int)
    for i in range(len(d)):
        if not np.isfinite(ma.iloc[i]):
            out[i] = 0
            continue
        if pos == 0:
            if c.iloc[i] > up.iloc[i]:
                pos = 1
            elif c.iloc[i] < lo.iloc[i]:
                pos = -1
        elif pos == 1 and c.iloc[i] < ma.iloc[i]:
            pos = 0
        elif pos == -1 and c.iloc[i] > ma.iloc[i]:
            pos = 0
        out[i] = pos
    return pd.Series(out, index=d.index, name="bb_breakout_signal")


def bollinger_breakout(df: pd.DataFrame, period: int = 20, k: float = 2.0,
                       at: str = C.DECIDE_TIME) -> pd.Series:
    return C.to_intraday(bollinger_breakout_signal(C.daily_bars(df), period, k), df, at)


def stats_from_trades(trades: list, targets: pd.Series, start: str, end: str) -> dict:
    lo, hi = pd.Timestamp(start), pd.Timestamp(end)
    tr = [t for t in trades if lo <= t.exit_time < hi]
    if not tr:
        return {"trades": 0, "net_profit": 0.0, "profit_factor": 0.0,
                "avg_trade": 0.0, "max_drawdown": 0.0, "win_rate": 0.0,
                "in_market_pct": 0.0}
    pnl = np.array([t.net for t in tr], dtype=float)
    cum = np.cumsum(pnl)
    dd = cum - np.maximum.accumulate(np.concatenate([[0.0], cum]))[1:]
    wins, losses = pnl[pnl > 0], pnl[pnl < 0]
    gw, gl = wins.sum(), -losses.sum()
    seg = targets.loc[(targets.index >= lo) & (targets.index < hi)]
    return {
        "trades": len(tr),
        "net_profit": round(float(pnl.sum()), 2),
        "profit_factor": round(float(gw / gl), 2) if gl else float("inf"),
        "avg_trade": round(float(pnl.mean()), 2),
        "max_drawdown": round(float(dd.min()), 2),
        "win_rate": round(100 * len(wins) / len(tr), 1),
        "in_market_pct": round(100 * float((seg != 0).mean()), 1) if len(seg) else 0.0,
    }


def run_one(df: pd.DataFrame, spec: dict, start: str, end: str, builder) -> dict:
    warm = pd.Timestamp(start) - pd.Timedelta(days=WARMUP_DAYS)
    d = df.loc[(df.index >= warm) & (df.index < end)]
    tg = builder(d)
    res = engine.run(d, tg, spec["costs"])
    return stats_from_trades(res.trades, tg, start, end)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", action="store_true", help="Добавить результаты в общий журнал прогонов")
    args = parser.parse_args()
    builders = [
        ("KZ-09 BB(20,2) breakout", bollinger_breakout),
        ("control Donchian 20/10", lambda d: C.donchian(d, 20, 10)),
        ("control Prostushka MA48", lambda d: prostushka.targets(
            d, ma_period=48, entry_time="13:50", filter_bars=3,
            allow_short_friday=False)),
    ]
    rows = []
    for name, spec in SPECS.items():
        df = load_cached(spec["path"], minutes=5)
        for period, start, end in PERIODS:
            for label, builder in builders:
                st = run_one(df, spec, start, end, builder)
                rows.append(dict(instrument=name, strategy=label,
                                 period=period, **st))
                if args.record:
                    record(label, name, f"{start}…{end}", st, note="КЗ-09, историческая проверка")
                print(f"{name:3} {period:7} {label:26} "
                      f"trades={st['trades']:3} net={st['net_profit']:10.0f} "
                      f"PF={st['profit_factor']:5.2f} DD={st['max_drawdown']:9.0f} "
                      f"win={st['win_rate']:5.1f}% in={st['in_market_pct']:5.1f}%")

    out = Path("reports/bb-breakout-holdout.csv")
    pd.DataFrame(rows).to_csv(out, index=False)
    print(f"csv: {out}")


if __name__ == "__main__":
    main()
