"""Гибкий планировщик заданий для бумажной и реальной торговли.

Каждое задание — это отдельная запись в `scheduler_jobs`: своё время, свои дни,
свой интервал, свой таймаут и своя команда. Задания загружаются из store
на каждом цикле, поэтому новые роботы и их расписания
появляются без перезапуска сервиса.

Важно: режим задаётся одной переменной `ALGO_SCHEDULER_MODE`:
`off` (по умолчанию) — только лог, `robots` — реально исполняются задания
`inst:*`, системные слоты пишутся как `SKIP-SYSTEM`, `all` — исполняются все
(дублирует systemd-таймеры, включать только отдельным решением).
Системных заданий в планировщике нет: их исполняют systemd-таймеры.

Устойчивость:
- каждый запуск занимает свой слот в БД (UNIQUE job_id+slot) — нет дублей;
- задания выполняются в пуле потоков — один зависший робот не блокирует остальных;
- при сбое — повторы с задержкой, результат пишется в `scheduler_runs`;
- пропущенные слоты не догоняются автоматически: автоматический catch-up
  для реальной торговли запрещён (ADR 30.11), ручной повтор не предусмотрен;
- слот робота без доступного капитала получает статус `skipped` без ретраев;
  подтверждённый ноль остаётся только в журнале запусков — ADR 30.11.
Останов торговли — только через панель (`live_control`, «Стоп» робота);
файловый STOP убран из боевого контура (ADR 29.11).
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import broker_schedule
from .robot_store import RobotStore

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "results" / "scheduler_state.json"
LOG = ROOT / "results" / "scheduler.log"
LOCK = ROOT / "results" / "scheduler.lock"
MSK = timezone(timedelta(hours=3))

MAX_WORKERS = 4
CATCHUP_MINUTES = 360
MAX_SLOTS_PER_JOB = 12
RETRIES = (0, 60, 300)


@dataclass(frozen=True)
class Job:
    id: str
    command: str
    owner: str = "system"
    times: tuple[str, ...] = ()
    weekdays: tuple[int, ...] = (0, 1, 2, 3, 4)
    interval_min: int | None = None
    hours: tuple[int, int] | None = None
    enabled: bool = True
    timeout: int = 1800
    stop_aware: bool = True
    catchup_template: str = ""
    note: str = ""

    @property
    def name(self) -> str:
        """Прежнее имя поля — оставлено для совместимости тестов и API."""
        return self.id


Task = Job  # обратная совместимость с прежними тестами


def _job(id: str, command: str, **kwargs) -> Job:
    return Job(id=id, command=command, **kwargs)


# Системные расписания целиком живут в systemd-таймерах. Планировщик создаёт
# только задания роботов (`inst:*`) через sync_instance_jobs().
DEFAULT_JOBS: tuple[Job, ...] = ()
LEGACY_SYSTEM_JOBS = ("morning", "daily", "friday", "update_live", "channel")
TASKS = DEFAULT_JOBS

MODES = ("off", "robots", "all")


def mode() -> str:
    """Единственный переключатель планировщика.

    Старые флаги `ALGO_SCHEDULER_SHADOW`/`ALGO_SCHEDULER_ONLY_ROBOTS` читаются
    только если `ALGO_SCHEDULER_MODE` не задан — для совместимости с drop-in
    на WSL, который пока не лежит в репозитории.
    """
    value = os.environ.get("ALGO_SCHEDULER_MODE", "").strip().lower()
    if value in MODES:
        return value
    if os.environ.get("ALGO_SCHEDULER_SHADOW", "1") == "0":
        return "robots" if os.environ.get("ALGO_SCHEDULER_ONLY_ROBOTS", "0") == "1" else "all"
    return "off"


def robots_only() -> bool:
    """Устаревший алиас для обратной совместимости API."""
    return mode() == "robots"


def is_real(job: Job, execute: bool | None = None) -> bool:
    """Исполнять ли задание. `execute` перекрывает env (используется тестами)."""
    if execute is not None:
        return execute and (mode() != "robots" or str(job.id).startswith("inst:"))
    m = mode()
    return m != "off" and (m == "all" or str(job.id).startswith("inst:"))


def _slots_for(job: Job, now: datetime,
               lookback=CATCHUP_MINUTES) -> list[datetime]:
    """Все слоты задания в окне [now-lookback, now], включая текущий."""
    out: list[datetime] = []
    first = now - timedelta(minutes=lookback)
    if job.interval_min:
        cursor = first.replace(second=0, microsecond=0)
        cursor -= timedelta(minutes=cursor.minute % job.interval_min)
        while cursor <= now:
            if (cursor.weekday() in job.weekdays
                    and (not job.hours or job.hours[0] <= cursor.hour <= job.hours[1])):
                out.append(cursor)
            cursor += timedelta(minutes=job.interval_min)
    else:
        for day_offset in (0, 1):
            day = (now - timedelta(days=day_offset)).date()
            if day.weekday() not in job.weekdays:
                continue
            for value in job.times:
                hour, minute = (int(x) for x in value.split(":"))
                slot = datetime(day.year, day.month, day.day, hour, minute,
                                tzinfo=now.tzinfo)
                if first <= slot <= now:
                    out.append(slot)
    return sorted(set(out))[-MAX_SLOTS_PER_JOB:]


def due(job: Job, now: datetime, last: dict[str, str]) -> bool:
    """Есть ли у задания слот сейчас и не выполнялся ли он уже в нём."""
    slots = _slots_for(job, now, lookback=0)
    if not slots:
        return False
    minute = now.replace(second=0, microsecond=0)
    if job.interval_min and minute.minute % job.interval_min != 0:
        return False
    if not any(s == minute for s in slots):
        return False
    slot = minute.strftime("%Y-%m-%d %H:%M")
    return last.get(job.id) != slot and job.enabled


def _store() -> RobotStore:
    return RobotStore()


@dataclass(frozen=True)
class FundsSkip:
    reason: str
    empty_account: bool = False


def funds_skip(job: Job, st: RobotStore) -> FundsSkip | None:
    """Причина пропуска слота и признак подтверждённого пустого счёта.

    Проверка только читает equity через брокера и не меняет состояние роботов.
    При недоступном ответе слот тоже пропускается: заявки без подтверждённых
    денег не отправляются (ADR 30.11). Системные задания не проверяются.
    """
    if not str(job.id).startswith("inst:") or not job.owner or job.owner == "system":
        return None
    inst = st.get_instance(str(job.owner))
    if not inst:
        return None
    acc_id = str(inst.get("account") or "")
    if not acc_id:
        return None
    acc = next((a for a in st.list_accounts() if str(a.get("id")) == acc_id), None)
    if acc is None:
        return FundsSkip(f"{acc_id}: счёт не описан в store")
    if str(acc.get("mode") or "LIVE").upper() != "LIVE" or not acc.get("enabled", 1):
        return FundsSkip(f"{acc_id}: счёт выключен или не LIVE")
    try:
        from .broker.finam import FinamBroker
        from .broker.live_guard import account_equity
        from .broker.secrets import resolve_secret

        key_ref = str(inst.get("key_ref") or acc.get("key_ref") or "")
        broker = FinamBroker(secret=resolve_secret(key_ref), account=acc_id)
        equity = account_equity(broker, acc_id)
    except Exception as exc:  # noqa: BLE001 — нет ответа = нет подтверждённых денег
        return FundsSkip(f"{acc_id}: не удалось проверить капитал ({type(exc).__name__})")
    if equity is None:
        return FundsSkip(f"{acc_id}: брокер не подтвердил капитал")
    if equity == 0:
        return FundsSkip(f"{acc_id}: пустой счёт", empty_account=True)
    if equity < 0:
        return FundsSkip(f"{acc_id}: отрицательный капитал")
    return None


def load_jobs(store: RobotStore | None = None) -> list[Job]:
    """Задания из store; если БД пуста — встроенные (для первых запусков)."""
    st = store or _store()
    try:
        rows = st.list_jobs(enabled_only=True)
    except Exception:  # noqa: BLE001 — нет таблиц → работаем по встроенным
        rows = []
    if rows:
        return [Job(
            id=r["id"], command=r["command"], owner=r["owner"],
            times=tuple(r["times"]), weekdays=tuple(r["weekdays"]),
            interval_min=r["interval_min"],
            hours=(r["hours_from"], r["hours_to"])
            if r["hours_from"] is not None and r["hours_to"] is not None else None,
            enabled=r["enabled"], timeout=r["timeout"],
            stop_aware=r["stop_aware"], catchup_template=r["catchup_template"],
            note=r.get("note", ""),
        ) for r in rows]
    # Пустая БД — это нормальное состояние: системные задачи запускают systemd-таймеры.
    return []


def seed_default_jobs(store: RobotStore | None = None) -> int:
    st = store or _store()
    st.init_db()
    have = {j["id"] for j in st.list_jobs()}
    added = 0
    for job in DEFAULT_JOBS:
        if job.id in have:
            continue
        st.upsert_job({
            "id": job.id, "owner": job.owner, "command": job.command,
            "times": list(job.times), "weekdays": list(job.weekdays),
            "interval_min": job.interval_min,
            "hours_from": job.hours[0] if job.hours else None,
            "hours_to": job.hours[1] if job.hours else None,
            "timeout": job.timeout, "stop_aware": int(job.stop_aware),
            "note": "встроенное расписание",
        })
        added += 1
    return added


def drop_system_jobs(store: RobotStore | None = None) -> int:
    """Убрать старые системные задания из БД (их исполняют systemd-таймеры).

    История запусков остаётся в `scheduler_runs`; пользовательские задания
    с другими id не трогаются. Вызывается при каждом старте сервиса.
    """
    st = store or _store()
    removed = 0
    for jid in LEGACY_SYSTEM_JOBS:
        if st.delete_job(jid):
            removed += 1
    return removed


def instance_jobs(store: RobotStore | None = None) -> list[Job]:
    """Расписания активных инстансов. У робота может быть свой вход/выход.

    Системные задания остаются общими: они гарантируют, что ни один день не
    будет пропущен даже если персональное задание не сработало. Per-instance
    задания добавляют к ним точные времена этого робота.
    """
    from .instance_configs import active_configs

    st = store or _store()
    out: list[Job] = []
    for cfg in active_configs("paper", st):
        params = cfg.params
        if cfg.strategy == "channel_break":
            out.append(Job(
                id=f"inst:{cfg.id}:channel", owner=cfg.id,
                command=f"./run.sh paper-live --channel --config {cfg.id}",
                interval_min=10, hours=(9, 23),
                note="внутридневной пробой канала"))
        entry = params.get("entry") or params.get("entry_time")
        if isinstance(entry, str) and ":" in entry:
            out.append(Job(
                id=f"inst:{cfg.id}:entry", owner=cfg.id,
                command=f"./run.sh paper-live --config {cfg.id}",
                times=(entry,), catchup_template=(
                    f"./run.sh paper-live --config {cfg.id} "
                    "--date {date} --time {time}"),
                note="своё время входа"))
        if params.get("hold") == "morning" and isinstance(params.get("exit"), str):
            out.append(Job(
                id=f"inst:{cfg.id}:exit", owner=cfg.id,
                command=f"./run.sh paper-live --config {cfg.id}",
                times=(params["exit"],),
                note="утренний выход"))
    return out


def sync_instance_jobs(store: RobotStore | None = None) -> int:
    """Добавить недостающие per-instance задания, не перетирая правки юзера."""
    st = store or _store()
    st.init_db()
    have = {j["id"] for j in st.list_jobs()}
    added = 0
    for job in instance_jobs(st):
        if job.id in have:
            continue
        st.upsert_job({
            "id": job.id, "owner": job.owner, "command": job.command,
            "times": list(job.times), "weekdays": list(job.weekdays),
            "interval_min": job.interval_min,
            "hours_from": job.hours[0] if job.hours else None,
            "hours_to": job.hours[1] if job.hours else None,
            "catchup_template": job.catchup_template, "note": job.note,
        })
        added += 1
    return added


def _log(line: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now(MSK):%Y-%m-%d %H:%M:%S} {line}\n")


def format_command(command: str, slot: datetime) -> str:
    """Подставить дату/время слота в команду задания (если есть плейсхолдеры)."""
    try:
        return command.format(date=slot.date().isoformat(),
                              time=slot.strftime("%H:%M"))
    except (KeyError, IndexError, ValueError):
        return command


def _execute(job: Job, slot: datetime, run_id: int, st: RobotStore) -> None:
    # Поле stop_aware оставлено в контракте заданий, но файловый STOP больше
    # не проверяется: останов — только кнопками панели (ADR 29.11).
    command = job.command
    if slot.date() != datetime.now(MSK).date() and job.catchup_template:
        command = job.catchup_template
    # Плейсхолдеры даты/времени работают и в обычном задании, а не только в
    # catchup: пользователь задаёт `--day {date}` в расписании робота.
    command = format_command(command, slot)
    # Раннер одного задания обрабатывает только своего робота: иначе параллельные
    # прогоны строят одинаковые планы и спорят за один client_id (ADR 29.11).
    env = dict(os.environ)
    if job.owner and job.owner != "system":
        env["ALGO_JOB_OWNER"] = str(job.owner)
        env["ALGO_SLOT_TIME"] = slot.strftime("%H:%M")
    last = ""
    for attempt, delay in enumerate(RETRIES, start=1):
        if delay:
            time.sleep(delay)
        try:
            res = subprocess.run(command, shell=True, cwd=ROOT, env=env,
                                 timeout=job.timeout, capture_output=True, text=True)
            last = (res.stdout + res.stderr).strip().splitlines()[-3:]
            if res.returncode == 0:
                st.finish_run(run_id, "ok", " | ".join(last), attempt)
                _log(f"OK {job.id} attempts={attempt}")
                return
            detail = f"exit {res.returncode}: {' | '.join(last)[:250]}"
        except subprocess.TimeoutExpired:
            detail = "timeout"
        except Exception as exc:  # noqa: BLE001
            detail = f"{type(exc).__name__}: {exc}"[:250]
        _log(f"RETRY {job.id} attempt={attempt}: {detail}")
    st.finish_run(run_id, "failed", detail, len(RETRIES))


def run_once(now: datetime | None = None, execute: bool | None = None,
             store: RobotStore | None = None) -> list[str]:
    """Разобрать слоты, занять их в БД и выполнить/залогировать."""
    now = now or datetime.now(MSK)
    st = store or _store()
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    jobs = load_jobs(st)
    fired: list[str] = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        for job in jobs:
            is_robot = str(job.id).startswith("inst:")
            for slot in _slots_for(job, now):
                if is_robot and job.interval_min:
                    allowed, _ = broker_schedule.evaluate_moment(slot, st)
                    if not allowed:
                        continue
                stamp = slot.strftime("%Y-%m-%d %H:%M")
                run_id = st.claim_run(job.id, stamp)
                if run_id is None:
                    continue  # слот занят или задание выключено после загрузки списка
                fired.append(job.id)
                state[job.id] = stamp
                if not is_real(job, execute):
                    _log(f"SKIP-SYSTEM {job.id}: {job.command} (slot {stamp})")
                    st.finish_run(run_id, "log_only", "системное задание: дублирует systemd-таймер")
                    continue
                catchup = slot.date() != now.date() or stamp != now.strftime("%Y-%m-%d %H:%M")
                if catchup and not job.catchup_template:
                    _log(f"SKIP {job.id}: пропущенный слот {stamp} без реплея")
                    st.finish_run(run_id, "skipped", "нет catchup_template")
                    continue
                if is_robot:
                    allowed, reason = broker_schedule.evaluate_moment(slot, st)
                    if not allowed:
                        _log(f"SKIP-BROKER {job.id}: {reason}")
                        st.finish_run(run_id, "skipped", reason)
                        continue
                no_funds = funds_skip(job, st)
                if no_funds:
                    if not no_funds.empty_account:
                        _log(f"SKIP-FUNDS {job.id}: {no_funds.reason}")
                    st.finish_run(run_id, "skipped", no_funds.reason)
                    continue
                _log(f"RUN {job.id}: {job.command} (slot {stamp})")
                pool.submit(_execute, job, slot, run_id, st)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    return fired


def _stale_lock() -> bool:
    """Lock от упавшего процесса не должен блокировать сервис после рестарта."""
    if not LOCK.exists():
        return False
    try:
        pid = int(LOCK.read_text(encoding="utf-8").strip())
        os.kill(pid, 0)  # живой ли процесс
    except (ValueError, ProcessLookupError, OSError):
        return True
    return False


def loop(interval: int = 10) -> None:
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    if _stale_lock():
        LOCK.unlink(missing_ok=True)
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        _log("уже запущен (scheduler.lock)")
        return
    os.write(fd, str(os.getpid()).encode())
    st = _store()
    seed_default_jobs(st)
    removed = drop_system_jobs(st)
    # Бумажные per-instance задания больше не создаются: тестовый контур
    # перенесён на десктоп, а задания роботов хранятся в robots.db через API.
    _log(f"старт, mode={mode()}, jobs={len(load_jobs(st))}, "
         f"удалено системных={removed}")
    try:
        while True:
            try:
                run_once(store=st)
            except Exception as exc:  # noqa: BLE001 — цикл не должен падать
                _log(f"ERROR {type(exc).__name__}: {exc}")
            time.sleep(interval)
    finally:
        os.close(fd)
        LOCK.unlink(missing_ok=True)


if __name__ == "__main__":
    loop()
