"""Полное моделирование портфеля (2020–2026) с тарифом «Единый дневной»,
динамическим лотом, плечом, ГО, фондом денежного рынка и подбором экспозиции под DD ~30%.

Исключены RTS и GOLD. Депозит на каждый счёт: 100 000 ₽.
Запуск: ./.venv/bin/python scripts/100_portfolio_max_return.py
Отчёт: reports/portfolio-max-return-2020-2026.md
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo import results  # noqa: E402
from algo.data import load_cached, to_timeframe  # noqa: E402
from algo.instance_configs import active_configs  # noqa: E402
from algo.portfolio import size_contracts  # noqa: E402
from algo.strategies import candidates as C  # noqa: E402
from algo.strategies import channel_break, prostushka, universal  # noqa: E402

REPORT = ROOT / "reports" / "portfolio-max-return-2020-2026.md"
START_DATE = "2020-01-01"
WARMUP_START = "2019-01-01"
INITIAL_CAPITAL = 100_000.0
EXPOSURE_GRID = [0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.25, 2.5, 3.0, 3.5]

# Тариф Финам «Единый дневной» (валютные фьючерсы CNY, Si):
# брокер 0.45 ₽/контракт + биржа MOEX тейкер (~0.0055% с запасом под НДС/округления)
BROKER_FEE_PER_CONTRACT = 0.45
EXCHANGE_FEE_PCT = 0.000055
MONTHLY_SUB_FEE = 177.0  # ₽/мес на договор (учитывается в портфельной сводке)

# ГО в долях от номинала (по данным ISS: CNY ~989/12300 ≈ 8%, Si ~12606/81500 ≈ 15.5%)
GO_PCT = {"CNY": 0.08, "Si": 0.16}
TICK_SIZE = {"CNY": 0.001, "Si": 1.0}
MULT = {"CNY": 1000.0, "Si": 1.0}
FILES = {"CNY": "2026-11/CNYRUBF.txt", "Si": "2026-11/Si.txt"}

# Ключевая ставка ЦБ РФ (ступенчатая история 2020–2026, % годовых)
CBR_KEY_RATE = [
    ("2020-01-01", 6.25), ("2020-02-10", 6.00), ("2020-04-27", 5.50),
    ("2020-06-22", 4.50), ("2020-07-27", 4.25),
    ("2021-03-22", 4.50), ("2021-04-26", 5.00), ("2021-06-15", 5.50),
    ("2021-07-26", 6.50), ("2021-09-13", 6.75), ("2021-10-25", 7.50),
    ("2021-12-20", 8.50),
    ("2022-02-14", 9.50), ("2022-02-28", 20.00), ("2022-04-11", 17.00),
    ("2022-05-04", 14.00), ("2022-05-27", 11.00), ("2022-06-14", 9.50),
    ("2022-07-25", 8.00), ("2022-09-19", 7.50),
    ("2023-07-24", 8.50), ("2023-08-15", 12.00), ("2023-09-18", 13.00),
    ("2023-10-30", 15.00), ("2023-12-18", 16.00),
    ("2024-07-29", 18.00), ("2024-09-16", 19.00), ("2024-10-28", 21.00),
    ("2025-06-09", 20.00), ("2025-07-28", 18.00), ("2025-09-15", 17.00),
    ("2025-10-27", 16.50), ("2026-02-16", 15.50), ("2026-04-27", 14.50),
    ("2026-07-27", 13.50),
]


def load_fmmm_rates() -> dict[str, float]:
    p = ROOT / "reports" / "fmmm-rate.csv"
    if not p.exists():
        return {}
    df = pd.read_csv(p)
    return dict(zip(df["date"].astype(str), df["rate"].astype(float)))


def key_rate_on(date_str: str) -> float:
    rate = 6.25
    for d, r in CBR_KEY_RATE:
        if date_str >= d:
            rate = r
        else:
            break
    return rate


def fund_rate_on(date_str: str, fmmm: dict[str, float]) -> float:
    if date_str in fmmm:
        return max(0.0, float(fmmm[date_str]))
    # До запуска FMMM (10.2024) — денежный рынок ~ КС ЦБ - 0.5%
    return max(0.0, key_rate_on(date_str) - 0.5)


def build_targets(cfg, df: pd.DataFrame) -> pd.Series:
    p = cfg.params
    if cfg.strategy == "prostushka":
        tf = int(p.get("timeframe", 5))
        d = df if tf == 5 else to_timeframe(df, tf)
        bars = max(3, round(p["ma_window"] / tf))
        tg = prostushka.targets(
            d, ma_period=bars, entry_time=p["entry"],
            filter_bars=p["filter_bars"], use_filter_long=True,
            allow_short_friday=p.get("short_friday", False),
            skip_weekend=True,
        )
        out = tg.reindex(df.index).ffill().fillna(0).astype(int)
    elif cfg.strategy == "universal":
        kw = dict(
            ref_time=p["ref"], entry_time=p["entry"],
            long_offset=p["long_off"], short_offset=p["short_off"],
            hold=p["hold"], allow_short_friday=p.get("short_friday", False),
            skip_weekend=True,
        )
        if p.get("exit"):
            kw["exit_time"] = p["exit"]
        out = universal.targets(df, **kw)
    elif cfg.strategy == "donchian":
        out = C.donchian(
            df, entry=p["entry"], exit_=p["exit"],
            at=p.get("entry_time", "13:55"),
            allow_short=p.get("allow_short", True),
        )
    elif cfg.strategy == "channel_break":
        out = channel_break.targets(
            df, start_time=p["start"], switch_time=p["switch"],
            channel_mode=p.get("mode", "day"),
            direction=p.get("direction", "long"),
            sl=p.get("sl"), boundary_mode=p.get("boundary", "first_bar"),
            tick=p.get("tick", 0.0), skip_weekend=True,
        )
    else:
        raise ValueError(f"Неизвестная стратегия: {cfg.strategy}")

    # Фикс 01.12: закрытие в пятницу в 23:40 при close_friday=True
    if p.get("close_friday") and cfg.strategy != "channel_break":
        fri_exit = (out.index.day_of_week == 4) & (
            (out.index.hour > 23) | ((out.index.hour == 23) & (out.index.minute >= 40))
        )
        out = out.copy()
        out[fri_exit] = 0
    return out


def simulate_account(
    df: pd.DataFrame,
    targets: pd.Series,
    instrument: str,
    exposure: float,
    fmmm: dict[str, float],
    initial_capital: float = INITIAL_CAPITAL,
    use_fund: bool = True,
) -> dict:
    """Пошаговая симуляция счёта на M5 с динамическим лотом, тарифом «Единый дневной»,
    ГО, переносом непокрытой позиции и фондом денежного рынка.
    """
    opens = df["open"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    idx = df.index
    dates_str = idx.strftime("%Y-%m-%d").to_numpy()
    months = idx.month.to_numpy()
    days = idx.day.to_numpy()
    tg_arr = targets.to_numpy(dtype=np.int64)

    mult = MULT[instrument]
    tick = TICK_SIZE[instrument]
    go_pct = GO_PCT[instrument]

    cash = float(initial_capital)  # свободные рубли + заблокированное ГО (общая денежная база)
    fund_val = 0.0                 # стоимость паёв фонда денежного рынка
    pos = 0
    entry_price = 0.0

    total_comm = 0.0
    total_margin_fee = 0.0
    total_fund_income = 0.0
    margin_fee_days = 0
    rollover_count = 0

    daily_dates: list[str] = []
    daily_equity: list[float] = []
    prev_date = dates_str[0]
    last_roll_ym = (idx[0].year, idx[0].month)

    n_bars = len(df)
    for i in range(1, n_bars):
        d_cur = dates_str[i]
        # Переход на новый торговый день: клиринг по предыдущему дню
        if d_cur != prev_date:
            mtm = (closes[i - 1] - entry_price) * mult * pos if pos != 0 else 0.0
            eq_prev = cash + fund_val + mtm
            margin_req = abs(pos) * closes[i - 1] * mult * go_pct

            # Календарных дней между prev_date и d_cur
            cal_days = (pd.Timestamp(d_cur) - pd.Timestamp(prev_date)).days
            if cal_days < 1:
                cal_days = 1

            # 1. Начисление дохода фонда за прошедшие календарные дни
            if use_fund and fund_val > 0:
                r_fund = fund_rate_on(prev_date, fmmm) / 100.0
                inc = fund_val * r_fund * (cal_days / 365.0)
                fund_val += inc
                total_fund_income += inc

            # 2. Проверка дефицита свободных рублей (комиссия за плечо / перенос)
            # На ЕДП фонды ликвидности принимаются с дисконтом ~15% (85% в обеспечение)
            free_rub_after_go = (cash + fund_val * 0.85 + mtm) - margin_req
            # Если чистый кэш < margin_req * 0.5 (из-за ВМ или фонда) -> технический заём
            rub_shortfall = max(0.0, margin_req - (cash + mtm))
            if rub_shortfall > 0 and pos != 0:
                # Если весь кэш в фонде, дисконт 15% требует закрыть дефицит займом
                r_margin = (key_rate_on(prev_date) + 4.0) / 100.0
                mfee = rub_shortfall * r_margin * (cal_days / 365.0)
                cash -= mfee
                total_margin_fee += mfee
                margin_fee_days += 1

            # 3. Ребалансировка фонда на конец дня: оставляем буфер 1.2 * ГО + 5 000 ₽ в рублях
            if use_fund:
                eq_now = cash + fund_val + mtm
                target_fund = max(0.0, eq_now - margin_req * 1.2 - 5000.0)
                delta = target_fund - fund_val
                if delta > 0:
                    buy = min(delta, max(0.0, cash))
                    fund_val += buy
                    cash -= buy
                elif delta < 0:
                    sell = min(-delta, fund_val)
                    fund_val -= sell
                    cash += sell

            daily_dates.append(prev_date)
            daily_equity.append(cash + fund_val + mtm)
            prev_date = d_cur

        # Квартальный ролловер для Si (15-е числа 3, 6, 9, 12 месяцев)
        if (instrument == "Si" and pos != 0
                and months[i] in (3, 6, 9, 12) and days[i] >= 15
                and (idx[i].year, months[i]) != last_roll_ym):
            last_roll_ym = (idx[i].year, months[i])
            p_roll = opens[i]
            qty = abs(pos)
            # Закрытие старого + открытие нового: 2 стороны комиссии + 2 тика
            com = 2.0 * (qty * BROKER_FEE_PER_CONTRACT + p_roll * mult * qty * EXCHANGE_FEE_PCT)
            slip = 2.0 * tick * mult * qty
            cash -= (com + slip)
            total_comm += com
            rollover_count += 1

        # Исполнение сигнала с закрытия бара i-1 по открытию бара i
        desired_dir = tg_arr[i - 1]
        cur_dir = 1 if pos > 0 else (-1 if pos < 0 else 0)
        if desired_dir != cur_dir:
            exec_p = opens[i]
            # 1. Закрываем старую позицию, если была
            if pos != 0:
                exit_p = exec_p - tick if pos > 0 else exec_p + tick
                realized = (exit_p - entry_price) * mult * pos
                qty = abs(pos)
                com = qty * BROKER_FEE_PER_CONTRACT + exit_p * mult * qty * EXCHANGE_FEE_PCT
                cash += realized - com
                total_comm += com
                pos = 0
                entry_price = 0.0

            # 2. Открываем новую, если desired_dir != 0
            if desired_dir != 0:
                eq_now = cash + fund_val
                # Если часть денег в фонде, при открытии большого ГО продаём часть фонда
                n = size_contracts(eq_now, exec_p, mult=mult, exposure=exposure)
                # Лимит по ГО (не более 90% equity)
                go_per = exec_p * mult * go_pct
                max_by_go = int((eq_now * 0.90) // go_per) if go_per > 0 else n
                n = min(n, max_by_go)
                if n > 0:
                    ent_p = exec_p + tick if desired_dir > 0 else exec_p - tick
                    com = n * BROKER_FEE_PER_CONTRACT + ent_p * mult * n * EXCHANGE_FEE_PCT
                    cash -= com
                    total_comm += com
                    pos = desired_dir * n
                    entry_price = ent_p

    # Финальный день
    mtm_last = (closes[-1] - entry_price) * mult * pos if pos != 0 else 0.0
    daily_dates.append(prev_date)
    daily_equity.append(cash + fund_val + mtm_last)

    eq_series = pd.Series(daily_equity, index=pd.to_datetime(daily_dates), dtype=float)
    eq_series = eq_series[~eq_series.index.duplicated(keep="last")]

    peak = eq_series.cummax()
    dd = (eq_series - peak) / peak * 100.0
    max_dd = float(dd.min())

    final_eq = float(eq_series.iloc[-1])
    years = max(0.01, (eq_series.index[-1] - eq_series.index[0]).days / 365.25)
    cagr = ((final_eq / initial_capital) ** (1.0 / years) - 1.0) * 100.0 if final_eq > 0 else -100.0
    tot_ret = (final_eq / initial_capital - 1.0) * 100.0

    # Годовая разбивка
    yearly = {}
    prev_end = initial_capital
    for y, grp in eq_series.groupby(eq_series.index.year):
        y_end = float(grp.iloc[-1])
        y_ret = (y_end / prev_end - 1.0) * 100.0 if prev_end > 0 else 0.0
        y_peak = grp.cummax()
        # Для первого бара года учитываем пик с начала года или предыдущий конец
        y_dd = float(((grp - y_peak) / y_peak * 100.0).min())
        yearly[int(y)] = (y_ret, y_dd, y_end)
        prev_end = y_end

    return {
        "equity_curve": eq_series,
        "final_eq": final_eq,
        "total_ret_pct": tot_ret,
        "cagr_pct": cagr,
        "max_dd_pct": max_dd,
        "total_comm": total_comm,
        "total_margin_fee": total_margin_fee,
        "margin_fee_days": margin_fee_days,
        "total_fund_income": total_fund_income,
        "rollovers": rollover_count,
        "yearly": yearly,
        "start": str(eq_series.index[0].date()),
        "end": str(eq_series.index[-1].date()),
    }


def main() -> None:
    fmmm = load_fmmm_rates()
    configs = [c for c in active_configs() if c.instrument in ("CNY", "Si")]
    print(f"Активных роботов (без RTS/GOLD): {len(configs)}")

    data_cache: dict[str, pd.DataFrame] = {}
    for inst, rel in FILES.items():
        df = load_cached(rel)
        df = df[df.index >= WARMUP_START]
        data_cache[inst] = df

    # Предрасчёт сигналов на всём окне + срез с START_DATE
    targets_cache: dict[str, tuple[pd.DataFrame, pd.Series]] = {}
    for cfg in configs:
        df_full = data_cache[cfg.instrument]
        tg_full = build_targets(cfg, df_full)
        mask = df_full.index >= START_DATE
        targets_cache[cfg.id] = (df_full[mask], tg_full[mask])

    # 1. Прогон сетки экспозиций
    grid_rows = []
    best_by_robot: dict[str, tuple[float, dict]] = {}

    for cfg in configs:
        df_w, tg_w = targets_cache[cfg.id]
        chosen_exp = None
        chosen_res = None
        for exp in EXPOSURE_GRID:
            res = simulate_account(df_w, tg_w, cfg.instrument, exp, fmmm, use_fund=True)
            grid_rows.append({
                "id": cfg.id, "inst": cfg.instrument, "exp": exp,
                "final": res["final_eq"], "ret": res["total_ret_pct"],
                "cagr": res["cagr_pct"], "dd": res["max_dd_pct"],
                "comm": res["total_comm"], "mfee": res["total_margin_fee"],
                "fund": res["total_fund_income"],
            })
            # Ищем максимальную экспозицию с DD >= -30.0% (т.е. просадка не глубже 30%)
            if res["max_dd_pct"] >= -30.0:
                chosen_exp = exp
                chosen_res = res
        if chosen_exp is None:
            # Если даже 0.5x глубже -30%, берём 0.5x
            chosen_exp = EXPOSURE_GRID[0]
            chosen_res = simulate_account(df_w, tg_w, cfg.instrument, chosen_exp, fmmm, use_fund=True)
        best_by_robot[cfg.id] = (chosen_exp, chosen_res)

    # 2. Совместная кривая портфеля (15 счетов по 100 000 ₽ = 1 500 000 ₽)
    # Выравниваем по объединению торговых дат (до старта CNY деньги лежат на счетах в фонде?
    # Честнее: каждый счёт стартует 100 000 ₽ в дату своего инструмента, а до старта CNY на счёте Si уже идёт,
    # на счёте CNY — 100 000 ₽ кэша/фонда или учитываем как активный капитал с момента запуска CNY.
    # Посчитаем оба варианта: "полный портфель 2020-2026 (до старта CNY в 04.2022 кэш в FMMM)"
    # и "чистая торговля всех 15 роботов с 2022-04-26".)
    all_dates = sorted(set().union(*(res["equity_curve"].index for _, res in best_by_robot.values())))
    port_idx = pd.DatetimeIndex(all_dates)

    def build_portfolio_curve(robot_results: dict[str, tuple[float, dict]], idle_in_fund: bool) -> pd.Series:
        total = pd.Series(0.0, index=port_idx)
        for rid, (_, res) in robot_results.items():
            s = res["equity_curve"].reindex(port_idx)
            first_valid = s.first_valid_index()
            if idle_in_fund and first_valid is not None:
                # До старта CNY 100 000 ₽ лежат в фонде денежного рынка
                pre_mask = port_idx < first_valid
                if pre_mask.any():
                    pre_dates = port_idx[pre_mask]
                    val = INITIAL_CAPITAL
                    vals = [val]
                    for k in range(1, len(pre_dates)):
                        cal = (pre_dates[k] - pre_dates[k - 1]).days
                        r = fund_rate_on(str(pre_dates[k - 1].date()), fmmm) / 100.0
                        val *= (1.0 + r * cal / 365.0)
                        vals.append(val)
                    # Масштабируем кривую робота пропорционально накопленному до старта CNY капиталу
                    scale = val / INITIAL_CAPITAL
                    s = s * scale
                    s.iloc[:len(vals)] = vals
            total = total.add(s.ffill().fillna(INITIAL_CAPITAL), fill_value=0.0)
        return total

    port_solo = build_portfolio_curve(best_by_robot, idle_in_fund=True)
    p_peak = port_solo.cummax()
    p_dd_solo = float(((port_solo - p_peak) / p_peak * 100.0).min())

    # Вариант Б: дожатие экспозиций портфеля, чтобы совместная просадка была ~28-30%
    boost_factor = 1.0
    best_boosted = best_by_robot
    best_port_curve = port_solo
    best_port_dd = p_dd_solo
    for factor in [1.1, 1.2, 1.25, 1.3, 1.4, 1.5, 1.6, 1.75, 2.0]:
        cand_res = {}
        for cfg in configs:
            df_w, tg_w = targets_cache[cfg.id]
            e_base = best_by_robot[cfg.id][0]
            e_new = round(e_base * factor, 2)
            cand_res[cfg.id] = (e_new, simulate_account(df_w, tg_w, cfg.instrument, e_new, fmmm, use_fund=True))
        pc = build_portfolio_curve(cand_res, idle_in_fund=True)
        dd_pc = float(((pc - pc.cummax()) / pc.cummax() * 100.0).min())
        if dd_pc >= -30.0:
            boost_factor = factor
            best_boosted = cand_res
            best_port_curve = pc
            best_port_dd = dd_pc
        else:
            break

    # 3. Запись отчёта
    init_port = INITIAL_CAPITAL * len(configs)
    lines = [
        "# Максимизация доходности портфеля 2020–2026 (тариф «Единый дневной», FMMM, DD ~30%)",
        "",
        f"Дата расчёта: 02.12.2026. Скрипт: `scripts/100_portfolio_max_return.py`.",
        f"Роботы: **{len(configs)}** актуальных инстансов из панели (`RobotStore`), **RTS и GOLD исключены**.",
        f"Начальный депозит: **{INITIAL_CAPITAL:,.0f} ₽** на каждый счёт (итого **{init_port:,.0f} ₽**).",
        "",
        "## Учтённые факторы модели",
        "- **Свежие версии роботов и фиксы 01.12**: включая `close_friday=True` (выход в пятницу 23:40) и H1 `timeframe=60`.",
        "- **Динамический лот**: `size_contracts(equity, price, mult, exposure)` с ограничением по ГО (≤ 90% equity).",
        "- **Тариф Финам «Единый дневной»**: брокер `0.45 ₽/контракт` + биржевой сбор MOEX тейкер (`0.0055%`) + `1 тик` проскальзывание за сторону. Для `Si` учтены 4 квартальных ролловера в год. Абонплата `177 ₽/мес` показана отдельно в сводке портфеля.",
        "- **Фонд денежного рынка (`FMMM` / `LQDT`)**: свободный остаток сверх `1.2×ГО + 5 000 ₽` размещается в фонд (с 10.2024 — реальная серия `fmmm-rate.csv`, ранее — `КС ЦБ − 0.5%`).",
        "- **Комиссия за плечо (перенос непокрытой позиции)**: при нехватке свободных рублей под ГО (просадка ВМ / дисконт фонда) начисляется ставка `КС ЦБ + 4%` годовых по календарным дням.",
        "- **Честный старт по истории**: `Si` торгуется с `2020-01-01`, `CNY` — с `2022-04-26` (до старта `CNY` капитал на этих 13 счетах учитывается в фонде денежного рынка).",
        "",
        "## 1. Картина всего портфеля (2020–2026)",
        "",
        "| Режим портфеля | Старт ₽ | Итог ₽ | Доходность | CAGR | MaxDD портфеля | Абонплата 177₽/мес (83 мес) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]

    for label, curve, dd_val in [
        ("Соло-лимит (каждый робот ≤ 30% DD)", port_solo, p_dd_solo),
        (f"Портфельный оптимум (×{boost_factor:.2f}, общий DD ≤ 30%)", best_port_curve, best_port_dd),
    ]:
        f_val = float(curve.iloc[-1])
        yrs = (curve.index[-1] - curve.index[0]).days / 365.25
        cagr_p = ((f_val / init_port) ** (1.0 / yrs) - 1.0) * 100.0
        tot_p = (f_val / init_port - 1.0) * 100.0
        sub_fee = MONTHLY_SUB_FEE * 83
        lines.append(
            f"| {label} | {init_port:,.0f} | {f_val:,.0f} | +{tot_p:.1f}% | {cagr_p:.1f}% | {dd_val:.1f}% | −{sub_fee:,.0f} ₽ (1 договор) |"
        )

    # Годовая разбивка портфеля (для Портфельного оптимума)
    lines += [
        "",
        "### Разбивка портфеля по годам (режим «Портфельный оптимум»)",
        "",
        "| Год | Начало ₽ | Конец ₽ | Доходность за год | MaxDD внутри года |",
        "|---|---:|---:|---:|---:|",
    ]
    prev_p = init_port
    for y, grp in best_port_curve.groupby(best_port_curve.index.year):
        y_end = float(grp.iloc[-1])
        y_ret = (y_end / prev_p - 1.0) * 100.0
        y_dd = float(((grp - grp.cummax()) / grp.cummax() * 100.0).min())
        tag = " (YTD)" if y == 2026 else ""
        lines.append(f"| {y}{tag} | {prev_p:,.0f} | {y_end:,.0f} | {y_ret:+.1f}% | {y_dd:.1f}% |")
        prev_p = y_end

    # 2. Сводка по каждому счёту отдельно
    lines += [
        "",
        "## 2. По счетам отдельно (депозит 100 000 ₽ на каждый)",
        "",
        "| Робот | Инстр. | Тек. эксп. | Соло эксп. (DD≤30%) | Опт. эксп. | Итог ₽ (Опт.) | CAGR | MaxDD | 2026 YTD | Комиссии ₽ | Фонд ₽ | Плечо ₽ |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for cfg in configs:
        cur_e = cfg.exposure if cfg.exposure is not None else 1.0
        solo_e = best_by_robot[cfg.id][0]
        opt_e, res = best_boosted[cfg.id]
        ytd_ret, ytd_dd, _ = res["yearly"].get(2026, (0.0, 0.0, res["final_eq"]))
        lines.append(
            f"| {cfg.id} | {cfg.instrument} | {cur_e:.2f} | {solo_e:.2f} | **{opt_e:.2f}** | "
            f"{res['final_eq']:,.0f} | {res['cagr_pct']:.1f}% | {res['max_dd_pct']:.1f}% | "
            f"**{ytd_ret:+.1f}%** | {res['total_comm']:,.0f} | {res['total_fund_income']:,.0f} | {res['total_margin_fee']:,.0f} |"
        )

    # 3. Разбивка по годам по каждому роботу
    years_list = [2020, 2021, 2022, 2023, 2024, 2025, 2026]
    lines += [
        "",
        "## 3. Доходность по годам по каждому счёту (Оптимальная экспозиция)",
        "",
        "| Робот | Эксп. | " + " | ".join(str(y) if y != 2026 else "2026 YTD" for y in years_list) + " |",
        "|---|---:|" + "|".join(["---:"] * len(years_list)) + "|",
    ]
    for cfg in configs:
        opt_e, res = best_boosted[cfg.id]
        cols = []
        for y in years_list:
            if y in res["yearly"]:
                r_y, dd_y, _ = res["yearly"][y]
                cols.append(f"{r_y:+.1f}%")
            else:
                cols.append("—")
        lines.append(f"| {cfg.id} | {opt_e:.2f} | " + " | ".join(cols) + " |")

    # 4. Сетка экспозиций (ключевые уровни 1.0, 1.5, 2.0, 2.5, 3.0)
    lines += [
        "",
        "## 4. Сетка экспозиций: зависимость CAGR / MaxDD от плеча",
        "",
        "| Робот | 1.0× (CAGR/DD) | 1.5× (CAGR/DD) | 2.0× (CAGR/DD) | 2.5× (CAGR/DD) | 3.0× (CAGR/DD) |",
        "|---|---|---|---|---|---|",
    ]
    df_grid = pd.DataFrame(grid_rows)
    for cfg in configs:
        sub = df_grid[df_grid["id"] == cfg.id].set_index("exp")
        cells = []
        for e in [1.0, 1.5, 2.0, 2.5, 3.0]:
            if e in sub.index:
                r = sub.loc[e]
                cells.append(f"{r['cagr']:.1f}% / {r['dd']:.1f}%")
            else:
                cells.append("—")
        lines.append(f"| {cfg.id} | " + " | ".join(cells) + " |")

    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Готово: {REPORT}")
    print(f"Портфель (Соло): итог {port_solo.iloc[-1]:,.0f} ₽, DD {p_dd_solo:.1f}%")
    print(f"Портфель (Опт ×{boost_factor:.2f}): итог {best_port_curve.iloc[-1]:,.0f} ₽, DD {best_port_dd:.1f}%")


if __name__ == "__main__":
    main()
