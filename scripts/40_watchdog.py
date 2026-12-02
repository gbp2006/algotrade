"""Проверки живого контура и источников данных для панели."""

from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
HEALTH = ROOT / "results" / "health.json"
BACKUP_STATE = ROOT / "results" / "backup.json"
BACKUP_MAX_AGE_HOURS = 36  # ежедневный бэкап в 03:00 + запас на один пропуск

def backup_age_hours(now: datetime | None = None) -> float | None:
    """Возраст последнего бэкапа из backup.json; None — нет достоверных сведений."""
    if not BACKUP_STATE.exists():
        return None
    try:
        data = json.loads(BACKUP_STATE.read_text(encoding="utf-8"))
        made = datetime.fromisoformat(str(data["at"])).replace(tzinfo=None)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return max(0.0, ((now or datetime.now()) - made).total_seconds() / 3600)


TIMERS = ["algotrading-web.service", "algotrading-scheduler.service",
          "algotrading-update-live.timer", "algotrading-backup.timer"]
def systemd_active(name: str) -> bool:
    """True, если юнит найден И активен. Юнит, которого нет в системе (локальная копия
    панели), не считаем проблемой — проверяем только там, где он может быть."""
    try:
        en = subprocess.run(["systemctl", "is-enabled", name], capture_output=True,
                             text=True, timeout=5)
        state = (en.stdout or "").strip()
        if en.returncode != 0 or not state or state == "disabled":
            return True
        r = subprocess.run(["systemctl", "is-active", name], capture_output=True,
                           text=True, timeout=5)
        return r.stdout.strip() == "active"
    except Exception:
        return True


def market_data_health() -> tuple[str | None, list[str]]:
    """Проверять доступность опроса FINAM, а не возраст последней свечи.

    Вне торговой сессии свежих баров нет по расписанию. `recent_until` отражает
    успешный ответ API и продвигается также при пустом ответе, поэтому годится
    для проверки связи и не даёт ложного ночного предупреждения.
    """
    from algo import market_history

    checked_at = datetime.now(market_history.MSK).replace(tzinfo=None)
    try:
        rows = market_history.instruments()
    except Exception as exc:  # noqa: BLE001 — передаём проблему в панель
        return None, [f"FINAM: не удалось прочитать состояние сбора данных ({exc})"]
    if not rows:
        return None, ["FINAM: реестр инструментов пуст"]

    warnings: list[str] = []
    last_bar_dates = [str(row["last_bar"])[:10] for row in rows if row.get("last_bar")]
    for row in rows:
        symbol = str(row.get("symbol") or "инструмент")
        error = row.get("recent_error")
        if error:
            warnings.append(f"FINAM {symbol}: ошибка опроса — {error}")
            continue
        cursor = row.get("recent_until")
        if not cursor:
            warnings.append(f"FINAM {symbol}: успешного опроса пока не было")
            continue
        try:
            polled_until = datetime.fromisoformat(str(cursor))
            age = max(0.0, (checked_at - polled_until).total_seconds())
        except (TypeError, ValueError):
            warnings.append(f"FINAM {symbol}: некорректное время последнего опроса")
            continue
        if age > 5 * 60:
            warnings.append(f"FINAM {symbol}: успешный опрос был {int(age // 60)} мин назад")
    return max(last_bar_dates, default=None), warnings


def fund_parking_warnings() -> list[str]:
    """Паи без работающего робота фонда не будут проданы автоматически.

    Данные — свой журнал заявок и store; обращений к брокеру нет, поэтому
    проверка дешёвая и безопасна для частого опроса `/api/health`.
    """
    try:
        from algo.journal_positions import journal_positions
        from algo.robot_store import RobotStore
        st = RobotStore()
        funds = [i for i in st.list_instances()
                 if str(i.get("spec_id") or "") == "money_market"]
        if not funds:
            return []
        jobs = {str(j.get("owner")): j for j in st.list_jobs()}
    except Exception:  # noqa: BLE001 — недоступный store не ломает health
        return []
    out: list[str] = []
    journal = ROOT / "results" / "live.csv"
    for inst in funds:
        iid = str(inst["id"])
        job = jobs.get(iid) or {}
        if str(inst.get("status")) == "active" and job.get("enabled"):
            continue
        symbol = str((inst.get("params") or {}).get("symbol") or "FMMM@MISX")
        try:
            model, _ = journal_positions(str(inst.get("account") or ""), journal)
            qty = int(model.get(symbol) or 0)
        except Exception:  # noqa: BLE001 — журнал может отсутствовать
            continue
        if qty > 0:
            out.append(f"фонд {iid}: {qty} паёв {symbol} без активного "
                       f"расписания — проверьте «Ребалансировать сейчас»")
    return out


def fund_execution_warnings() -> list[str]:
    """Фоновая сверка фонда, в том числе на счетах без фьючерсных запусков."""
    from algo import trade_journal
    from algo.robot_store import RobotStore

    st = RobotStore()
    accounts = {a["id"]: a for a in st.list_accounts()}
    configs: dict[str, set[str]] = {}
    for inst in st.list_instances(mode="live"):
        account = inst.get("account")
        if inst.get("spec_id") != "money_market" or account not in accounts:
            continue
        iid = inst["id"]
        symbol = (inst.get("params") or {}).get("symbol") or "FMMM@MISX"
        configs.setdefault(account, set()).update(
            (f"money_market:{iid}", f"close:{iid}:{symbol}"))
    since = (datetime.now().date() - timedelta(days=7)).isoformat()

    def reconcile(account: str) -> str | None:
        from algo.broker.finam import FinamBroker
        from algo.broker.secrets import resolve_secret

        try:
            if not trade_journal.fund_reconciliation_needed(account, configs[account], since):
                return None
            ref = accounts[account].get("key_ref") or "{env:FINAM_SECRET}"
            broker = FinamBroker(secret=resolve_secret(ref), account=account, timeout=5)
            result = trade_journal.reconcile_fund_trades(broker, account, configs[account])
            if "error" not in result:
                return None
        except Exception:  # noqa: BLE001 — сбой одного счёта не прерывает сверку
            pass
        return f"фонд: не удалось сверить исполнения на счёте …{account[-4:]}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        return [warning for warning in pool.map(reconcile, configs) if warning]


def check() -> dict:
    problems: list[str] = []
    warnings: list[str] = []
    now = datetime.now()
    data_date, market_warnings = market_data_health()
    warnings.extend(market_warnings)

    for t in TIMERS:
        if not systemd_active(t):
            problems.append(f"{t}: не активен")

    warnings.extend(fund_parking_warnings())
    try:
        warnings.extend(fund_execution_warnings())
    except Exception:  # noqa: BLE001 — здоровье сервисов видно и при сбое журнала
        warnings.append("фонд: не удалось запустить сверку исполнений")

    backup_age = backup_age_hours(now)
    if backup_age is None:
        warnings.append("бэкапы: нет сведений о последнем снимке (results/backup.json)")
    elif backup_age > BACKUP_MAX_AGE_HOURS:
        warnings.append(f"бэкапы: последний снимок {backup_age:.0f} ч назад")

    return {
        "checked": now.strftime("%Y-%m-%d %H:%M:%S"),
        "ok": not problems,
        "problems": problems,
        "warnings": warnings,
        "data_date": data_date,
        "rows": 0,
    }


def main() -> int:
    res = check()
    HEALTH.parent.mkdir(parents=True, exist_ok=True)
    HEALTH.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    state = "OK" if res["ok"] else "ПРОБЛЕМЫ"
    print(f"сторож: {state}, записей {res['rows']}, данные до {res['data_date']}")
    for p in res["problems"]:
        print(f"  проблема: {p}")
    for w in res["warnings"]:
        print(f"  замечание: {w}")
    return 0 if res["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
