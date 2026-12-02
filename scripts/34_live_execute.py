"""Боевой раннер: заявки уходят по активному заданию робота на счёте LIVE.

Отдельных замков `--arm` и `FINAM_ALLOW_TRADING` больше нет (ADR 27.11):
управление — СТАРТ/СТОП робота, «Торговля ВКЛ/ВЫКЛ» и «Закрыть всё» в панели.
Файлового STOP_REAL нет: при неопределённой заявке или расхождении раннер ставит на паузу только
роботов проблемного счёта (ADR 29.11). Остаются лимиты, экспирация и
идемпотентность. Ошибка ключа/equity одного счёта пропускает только его.
`--arm` принят для совместимости со старыми командами заданий и ничего не меняет.

Запуск:
    ./run.sh live-run --day 2026-11-27   # реальные заявки
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv  # type: ignore
    load_dotenv(ROOT / ".env")
except Exception:
    pass

from algo.broker.execution import (  # noqa: E402
    ExecutionError, Order, OrderGateway, positions_from_response,
)
from algo.broker.finam import FinamBroker  # noqa: E402
from algo.broker.order_cancel import cancel_account_orders  # noqa: E402
from algo.broker.secrets import resolve_secret  # noqa: E402
from algo.broker.live_guard import (  # noqa: E402
    account_equity, battle_limits, decision_client_id, expiry_allows,
    parse_pricing, price_for, quote_age_sec, reconcile_guard,
)
from algo import broker_schedule  # noqa: E402
from algo import live_events  # noqa: E402
from algo import trade_journal as tj  # noqa: E402
from algo.journal_positions import journal_positions as shared_journal_positions  # noqa: E402
from algo.portfolio import exposure_of, size_contracts  # noqa: E402
from algo.instance_configs import all_configs, live_settings_from_store  # noqa: E402
from algo.instruments import DEFAULT, INSTRUMENTS, instrument_for_symbol  # noqa: E402
from algo.live_config import SettingsError  # noqa: E402
from algo.live_signal import collect as collect_signals  # noqa: E402
from algo.robot_store import RobotStore  # noqa: E402
from algo import robot_trade  # noqa: E402

PAPER = ROOT / "results" / "paper.csv"
LIVE = ROOT / "results" / "live.csv"
SUMMARY = ROOT / "results" / "live_run.json"
MSK = timezone(timedelta(hours=3))


def summary_path(instance: str = "") -> Path:
    """Сводка своего задания не затирает отчёт ручного прогона из панели."""
    name = f"live_run_{instance}.json" if instance else SUMMARY.name
    return SUMMARY.with_name(name)


def link_decisions(store: RobotStore, symbols: dict, client_id: str = "",
                   status: str = "noop", reason: str = "") -> None:
    """Закрыть цепочку сигнал → заявка для всех роботов плана (ADR 30.11)."""
    for plan in symbols.values():
        for signal_id in (plan.get("signal_ids") or {}).values():
            store.link_decision(signal_id, client_id, status or "noop", reason)


def read_paper(day: date) -> list[dict]:
    if not PAPER.exists():
        return []
    with PAPER.open(encoding="utf-8") as f:
        return [r for r in csv.DictReader(f)
                if "config" in r and r.get("date") == str(day)]


def plan_targets(rows: list[dict], settings, day: date) -> dict:
    """Целевые позиции по счёту и символу. Одна строка на пару (счёт, символ)."""
    plans: dict[str, dict[str, dict]] = {}
    by_id = {c.id: c for c in all_configs()}
    for cfg_id, rs in settings.robots.items():
        # живой инстанс может повторять решение бумажного конфига с другим id
        src = rs.source_config or cfg_id
        cfg = by_id.get(src)
        exposure = rs.exposure
        if cfg is not None:
            exposure = cfg.exposure or exposure or exposure_of(cfg)
        if not exposure:
            print(f"ВНИМАНИЕ: {src} нет в реестре и экспозиция не задана — пропущен")
            continue
        mine = [r for r in rows if r["config"] == src]
        if not mine:
            continue
        last = mine[-1]
        sym = last["symbol"]
        plan = plans.setdefault((rs.account, rs.key_ref), {}).setdefault(sym, {
            "target": 0, "price": float(last["price"]), "robots": [],
            "pricings": set(), "expiry": True, "exposures": [],
            # детерминированное время решения из paper.csv, а не время запуска:
            # повторный --arm того же дня не должен создавать вторую заявку (F01)
            "when": last.get("time", ""),
        })
        plan["target"] += int(last["target"])
        plan["exposures"].append(exposure)
        plan["robots"].append(cfg_id)
        plan["pricings"].add(rs.pricing)
        plan["expiry"] = plan["expiry"] and rs.trade_on_expiry
    return plans


def expiry_ok(day: date, sym: str, delta: int, trade_on_expiry: bool,
              run_day: date | None = None, current_pos: int = 0) -> bool:
    """Экспирация проверяется по дню исполнения, не по дню бумажного решения."""
    return expiry_allows(run_day or day, sym, delta, trade_on_expiry,
                         current_pos=current_pos)


def journal_positions(account: str) -> tuple[dict[str, int], int]:
    """Модель позиций счёта по журналу раннера (общая с перекладкой)."""
    return shared_journal_positions(account, LIVE)


def broker_positions(broker, account: str) -> dict[str, int]:
    response = broker.account(account)
    return positions_from_response(response.get("positions", response))


def sync_live_runtime(store, updates: list[dict]) -> list[str]:
    """Отразить в панели фактическую позицию счёта у живых роботов.

    Только наблюдение: заявки, STOP и настройки не меняются. `set_runtime`
    перезаписывает всю строку, поэтому недостающие поля берём из прежнего
    состояния. Ошибка одного инстанса не срывает боевой прогон.
    """
    notes: list[str] = []
    try:
        store.init_db()
    except Exception as exc:  # noqa: BLE001 — панель не должна ронять бой
        return [f"рантайм недоступен: {type(exc).__name__}"]
    for u in updates:
        iid = str(u["instance_id"])
        try:
            prev = store.get_runtime(iid) or {}
            store.set_runtime(iid, {
                "symbol": u.get("symbol") or prev.get("symbol") or "",
                "position": int(u.get("position") or 0),
                "equity": float(u.get("equity") or prev.get("equity") or 0),
                "last_price": float(u.get("last_price") or prev.get("last_price") or 0),
                "last_decision": u.get("last_decision") or prev.get("last_decision") or "",
                "note": u.get("note") or prev.get("note") or "",
            })
        except Exception as exc:  # noqa: BLE001 — процедура наблюдательная
            notes.append(f"{iid}: рантайм не обновлён ({type(exc).__name__})")
    return notes


def auto_pause_account(store: RobotStore, account: str, reason: str,
                       notes: list[str], broker: object | None = None) -> None:
    """Авария счёта: пауза его роботов и отмена их активных заявок.

    Файлового STOP нет: причина видна в events робота и в сводке прогона,
    снять паузу пользователь может обычным «Старт» после сверки (ADR 29.11).
    Отмена заявок (ADR 30.11) не трогает фонд, чужие счета и резервации.
    """
    paused: set[str] = set()
    try:
        for inst in store.list_instances(mode="live", status="active"):
            if str(inst.get("account") or "") != str(account):
                continue
            if str(inst.get("spec_id") or "") == "money_market":
                continue  # продажа паёв уменьшает риск — её не выключаем
            robot_trade.stop(store, str(inst["id"]), reason=reason, actor="runner")
            paused.add(str(inst["id"]))
            notes.append(f"{inst['id']}: авто-пауза — {reason}")
    except Exception as exc:  # noqa: BLE001 — авария не должна ронять прогон
        notes.append(f"{account}: авто-пауза недоступна ({type(exc).__name__})")
    if broker is None or not paused:
        return
    try:
        out = cancel_account_orders(broker, account, paused, csv_path=LIVE)
        if out["cancelled"]:
            notes.append(f"{account}: отменено заявок: {len(out['cancelled'])}")
        for detail in out["failed"] + out["skipped"]:
            notes.append(f"{account}: отмена заявки: {detail}")
    except Exception as exc:  # noqa: BLE001 — отмена не должна ронять паузу
        notes.append(f"{account}: отмена заявок недоступна ({type(exc).__name__})")


def tick_for(symbol: str) -> float:
    return instrument_for_symbol(symbol).tick


def mult_for(symbol: str) -> float:
    return instrument_for_symbol(symbol).mult


def write_summary(day, args, counts, settings, plans, notes, fills,
                  path: Path | None = None, paused: list[str] | None = None) -> None:
    """Сводка прогона пишется и при аварии — панель не видит старый JSON."""
    target = path or summary_path(str(getattr(args, "instance", "") or ""))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({
        "date": str(day), "armed": True,
        "counts": counts,
        "robots": sorted(settings.robots),
        "accounts": sorted({acc for acc, _ in plans}),
        "paused": paused or [],
        "fills": fills,
        "notes": notes[:40],
    }, ensure_ascii=False, indent=1), encoding="utf-8")


def sync_executions(settings, notes: list[str]) -> None:
    """Подтянуть факты брокера по счетам роботов даже на слоте без сигналов.

    Только observability: `sync_trades()` обогащает журнал реальной ценой и
    комиссией, заявки и статусы не пересчитываются (ADR 30.11).
    """
    for acc_id in sorted({r.account for r in settings.robots.values()}):
        acc = settings.accounts.get(acc_id)
        if acc is None:
            continue
        try:
            broker = FinamBroker(secret=resolve_secret(acc.key_ref),
                                 account=acc_id)
            synced = tj.sync_trades(broker, acc_id)
        except Exception as exc:  # noqa: BLE001 — журнал наблюдения, не торговля
            notes.append(f"{acc_id}: не удалось обновить исполнения: "
                         f"{type(exc).__name__}")
            continue
        if synced.get("added") or synced.get("enriched"):
            notes.append(f"{acc_id}: факты брокера в журнале: "
                         f"+{synced['added']}, обновлено {synced['enriched']}")


def early_exit(args, status: str, reason: str, *,
               robots: list[str] | None = None) -> int:
    """Записать отказ в журнал событий и свежую сводку, вернуть код прогона."""
    live_events.record(args.day, str(getattr(args, "instance", "") or ""),
                       status, reason)
    write_summary(
        args.day, args, {status: 1},
        SimpleNamespace(robots={iid: None for iid in (robots or [])}),
        {}, [reason], [])
    print(reason)
    return 2 if status in ("settings_error", "no_service_key") else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="боевой контур (заявки уходят по заданию LIVE-робота)")
    ap.add_argument("--arm", action="store_true",
                    help="устаревший флаг, принят для совместимости и ничего не меняет")
    ap.add_argument("--day", default=date.today().isoformat(),
                    help="дата решений из paper.csv (по умолчанию сегодня)")
    ap.add_argument("--instance", default=os.environ.get("ALGO_JOB_OWNER", ""),
                    help="id робота своего задания (по умолчанию ALGO_JOB_OWNER)")
    ap.add_argument("--ignore-schedule", action="store_true",
                    help="игнорировать общее расписание брокера (ручная отладка)")
    args = ap.parse_args(argv)

    if not args.ignore_schedule:
        allowed, reason = broker_schedule.evaluate_moment(datetime.now(MSK))
        if not allowed:
            return early_exit(args, "broker_schedule_closed",
                              f"торги у брокера запрещены: {reason}")

    # Локов и файлового STOP больше нет: повторный прогон ловит client_id
    # в журнале, а авария ставит робота на паузу (ADR 27.11/29.11).
    try:
        try:
            settings = live_settings_from_store()
        except SettingsError as exc:
            return early_exit(args, "settings_error",
                              f"настройки не прошли проверку: {exc}")
        if settings.empty:
            return early_exit(args, "no_active_robots",
                              "нет активных live-роботов в store — заявок нет")

        owner_id = str(args.instance or "").strip()
        if owner_id:
            mine = settings.robots.get(owner_id)
            if mine is None:
                return early_exit(args, "robot_inactive",
                                  f"{owner_id}: робот не активен в живом контуре — заявок нет",
                                  robots=[owner_id])
            # Один прогон = один робот: параллельные задания не строят
            # одинаковые планы и не спорят за один client_id (ADR 29.11).
            settings = replace(settings, robots={owner_id: mine})

        day = date.fromisoformat(args.day)
        # Экспирация проверяется на дату Actual исполнения, а не на дату
        # бумажного решения: догоняющий --day=вчера не должен уйти в экспирацию.
        run_day = datetime.now(MSK).date()
        counts: dict[str, int] = {}
        notes: list[str] = []
        fills: list[dict] = []
        paper_signals: dict[str, dict] = {}
        decisions: dict[tuple[str, str], str] = {}
        runtime_updates: list[dict] = []
        paused_accounts: list[str] = []

        #_signal: бой сам считает сигнал по свежим барам и пишет его в свой журнал;
        # paper.csv больше не участвует в отправке заявок (ADR 27.11).
        try:
            price_broker = FinamBroker.service()
        except Exception as exc:  # noqa: BLE001 — без данных заявок не будет
            return early_exit(args, "no_service_key",
                              f"нет сервисного ключа для баров — {exc}",
                              robots=sorted(settings.robots))
        store = RobotStore()
        plans, signal_notes, recorded = collect_signals(
            store, settings, day, price_broker)
        notes.extend(signal_notes)
        if recorded:
            notes.append(f"персональный журнал: решений {len(recorded)}")
        if not plans:
            sync_executions(settings, notes)
            write_summary(day, args, {"noop": 1}, settings, plans, notes, fills)
            print(f"{day}: решений для боевых роботов нет")
            return 0

        for (acc_id, key_ref), symbols in plans.items():
            acc = settings.accounts[acc_id]
            try:
                broker = FinamBroker(secret=resolve_secret(key_ref or acc.key_ref),
                                     account=acc_id)
            except Exception as exc:  # noqa: BLE001 — без ключа счёт не трогаем
                note = f"{acc_id}: ключ счёта недоступен — {exc}"
                notes.append(note)
                print(note)
                live_events.record(day, owner_id or acc_id, "account_skip", note)
                link_decisions(store, symbols, status="skipped", reason=note)
                continue
            equity = account_equity(broker, acc_id)
            if equity == 0:
                note = f"{acc_id}: пустой счёт"
                notes.append(note)
                link_decisions(store, symbols, status="skipped", reason=note)
                continue
            if equity is None or equity <= 0:
                reason = "брокер не подтвердил капитал" if equity is None else "отрицательный капитал"
                note = f"{acc_id}: {reason} — заявок нет"
                notes.append(note)
                print(note)
                live_events.record(day, owner_id or acc_id, "account_skip", note)
                link_decisions(store, symbols, status="skipped", reason=note)
                continue
            notes.append(f"{acc_id}: equity {equity:.0f} ₽, экспозиции "
                         f"{sorted(set().union(*(p['exposures'] for p in symbols.values())))}")
            # Обновляем статусы открытых заявок (sent/partial/uncertain) до сверки:
            # другой робот на том же счёте (например, money_market) мог только что
            # отправить заявку, которая ещё не полностью исполнилась на бирже.
            refreshed_pre: dict = {}
            try:
                refreshed_pre = tj.refresh_executions(
                    broker, acc_id, csv_path=LIVE) or {}
            except Exception as exc:  # noqa: BLE001 — при недоступности API сверяем по журналу
                print(f"{acc_id}: обновление исполнений недоступно — {exc}")
            model, uncertain = journal_positions(acc_id)
            for item in refreshed_pre.get("open_sent", ()):
                sym = item["symbol"]
                signed = int(round(float(item["qty"]))) * (
                    1 if item["side"] == "buy" else -1)
                model[sym] = model.get(sym, 0) - signed
                if model[sym] == 0:
                    model.pop(sym, None)
            if uncertain:
                note = f"{acc_id}: {uncertain} неопределённых заявок — ручная сверка"
                notes.append(note)
                print(note)
                live_events.record(day, owner_id or acc_id, "account_skip", note)
                link_decisions(store, symbols, status="skipped", reason=note)
                auto_pause_account(RobotStore(), acc_id, note, notes, broker=broker)
                paused_accounts.append(acc_id)
                continue
            try:
                issues = reconcile_guard(
                    broker, model, account=acc_id, enforce=True)
            except Exception as exc:  # noqa: BLE001 — расхождение: пауза только этого счёта
                note = f"{acc_id}: сверка не прошла — {exc}"
                notes.append(note)
                print(note)
                live_events.record(day, owner_id or acc_id, "account_skip", note)
                link_decisions(store, symbols, status="skipped", reason=note)
                auto_pause_account(RobotStore(), acc_id, note, notes, broker=broker)
                paused_accounts.append(acc_id)
                continue
            if issues:
                notes.append(f"{acc_id}: сверка: {'; '.join(issues)}")

            actual = broker_positions(broker, acc_id)
            gateway = OrderGateway(
                broker,
                limits=battle_limits(
                    equity, max_exposure=acc.max_exposure,
                    max_qty=acc.max_qty,
                ).as_limits(),
                journal=LIVE,
            )

            for sym, plan in symbols.items():
                ids = "+".join(plan["robots"])
                direction = (plan["target"] > 0) - (plan["target"] < 0)
                exposure = min(plan["exposures"]) if plan["exposures"] else 1.0
                exposure = min(exposure, acc.max_exposure)  # потолок счёта (консервативно)
                # сайзинг Силаева: лот = equity × экспозиция / (цена × множитель)
                lots = size_contracts(equity, plan["price"], mult_for(sym), exposure)
                target = direction * lots  # бумага даёт направление, счёт — размер
                cur_pos = actual.get(sym, 0)
                delta = target - cur_pos
                side = "buy" if delta > 0 else "sell"
                # ADR 28.11: ключ от остатка, а не от target — иначе после partial
                # тот же client_id даёт duplicate и разница не уходит.
                client_id = decision_client_id(
                    ids, day, side, plan["when"], abs(delta))
                status = reason = note = ""
                order = None

                if len(plan["pricings"]) > 1:
                    status, reason = "rejected", "конфликт режимов цены на счёте/символе"
                else:
                    if delta != 0:
                        if (target * cur_pos > 0
                                and abs(cur_pos) < abs(target)):
                            notes.append(
                                f"{acc_id}/{sym}: догон после частичного исполнения — "
                                f"остаток {abs(delta)} из {abs(target)}")
                        if not expiry_ok(day, sym, delta, plan["expiry"],
                                         run_day, current_pos=cur_pos):
                            status, reason = "skipped", "день экспирации"
                        else:
                            # collect_signals кладёт строку (rs.pricing.value),
                            # price_for() ждёт PricingMode — приводим явно.
                            pricing = parse_pricing(
                                str(next(iter(plan["pricings"]))), sym)
                            quote = broker.quote(sym)
                            age = quote_age_sec(quote)
                            if age is None or age > settings.max_quote_age_sec:
                                status, reason = "rejected", "котировка устарела"
                            if not status:
                                price, order_type, note = price_for(
                                    pricing, plan["price"], side, quote, tick_for(sym))
                                order = Order(
                                    client_id=client_id, config=ids, symbol=sym,
                                    side=side, qty=abs(delta), price=price,
                                    multiplier=mult_for(sym), min_step=tick_for(sym),
                                    order_type=order_type, account=acc_id,
                                    pricing=pricing.value, result_qty=target,
                                )

                if order is not None and not status:
                    result = gateway.submit(order, account=acc_id)
                    status, reason = result.status, result.reason
                    if result.sent and result.client_order_id:
                        paper_signals[result.client_order_id] = {
                            "price": plan["price"], "side": side, "symbol": sym}
                elif status in ("skipped", "rejected"):
                    # чтобы пропуск был виден в журнале, а не только в сводке
                    stub = Order(client_id=client_id, config=ids, symbol=sym,
                                 side="buy" if delta > 0 else "sell",
                                 qty=abs(delta), price=plan["price"],
                                 multiplier=mult_for(sym), min_step=tick_for(sym),
                                 account=acc_id, result_qty=target)
                    gateway.log_decision(stub, status, reason)

                link_decisions(store, {sym: plan},
                               client_id if status else "", status or "noop", reason)
                counts[status or "noop"] = counts.get(status or "noop", 0) + 1
                decisions[(acc_id, sym)] = status or "noop"
                if reason:
                    decisions[(acc_id, sym)] += f": {reason}"
                if reason or note:
                    notes.append(f"{acc_id}/{sym}: {reason or note}")
            # Заявка может исполниться за секунды: дописать filled/partial в журнал.
            # Делаем после reconcile — иначе модель position из sent-заявок
            # перестанет совпадать с брокером и сверка поставит STOP.
            try:
                refreshed = tj.refresh_executions(
                    broker, acc_id, csv_path=LIVE)
                if refreshed["updated"]:
                    notes.append(f"{acc_id}: исполнений в журнале: "
                                 f"{refreshed['updated']}/{refreshed['checked']}")
                for cid, detail in refreshed.get("details", {}).items():
                    sig = paper_signals.get(cid)
                    if sig is None:
                        continue
                    side = detail["side"]
                    adverse = ((detail["price"] - sig["price"]) if side == "buy"
                               else (sig["price"] - detail["price"]))
                    tick = tick_for(sig["symbol"])
                    fills.append({
                        "client_order_id": cid, "symbol": sig["symbol"],
                        "side": side, "qty": detail["qty"],
                        "signal_price": sig["price"], "fill_price": detail["price"],
                        "adverse_ticks": round(adverse / tick, 2) if tick else None,
                        "adverse_rub": round(adverse * detail["qty"]
                                             * mult_for(sig["symbol"]), 2),
                        "status": detail["status"], "ts": detail["ts"],
                    })
                # Фактическая цена/комиссия из брокера — только запись в журнал,
                # статусы заявок и лимиты не пересчитываются (ADR 30.11).
                synced = tj.sync_trades(broker, acc_id)
                if synced.get("added") or synced.get("enriched"):
                    notes.append(
                        f"{acc_id}: факты брокера в журнале: "
                        f"+{synced['added']}, обновлено {synced['enriched']}")
            except Exception as exc:  # noqa: BLE001 — отсутствие брокера не роняет прогон
                notes.append(f"{acc_id}: не удалось обновить исполнения: "
                             f"{type(exc).__name__}")

            # Позиция в панели — факт счёта после прогона, а не намерение.
            # При недоступности API остаёмся на прежней позиции; ошибка
            # наблюдения не должна рушить сводку.
            try:
                actual_now = broker_positions(broker, acc_id)
            except Exception:  # noqa: BLE001 — панель наблюдательная
                actual_now = None
            for sym, plan in symbols.items():
                pos = actual_now.get(sym, 0) if actual_now is not None \
                    else actual.get(sym, 0)
                for iid in plan["robots"]:
                    runtime_updates.append({
                        "instance_id": iid, "symbol": sym, "position": pos,
                        "equity": equity, "last_price": plan["price"],
                        "last_decision": f"{day} {plan['when']} "
                                         f"{decisions.get((acc_id, sym), 'noop')}",
                        "note": "факт позиции счёта (общая для роботов счёта)",
                    })

        notes.extend(sync_live_runtime(store, runtime_updates))
        write_summary(day, args, counts, settings, plans, notes, fills,
                      paused=paused_accounts)
        print(f"live {day} [{owner_id or 'все'}]: {sum(counts.values())} решений, "
              f"статусы {counts}, реальные заявки"
              f"{'; авто-пауза: ' + ', '.join(paused_accounts) if paused_accounts else ''}")
        return 0
    finally:
        pass  # лок прогона держит панель; дубли заявок отсекает журнал по статусу


if __name__ == "__main__":
    raise SystemExit(main())
