import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Card, ErrorBox } from './ui';
import { api, type BrokerCalendarDay } from '../lib/api';

const WEEKDAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
const MONTHS = [
  'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
  'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь',
];

function currentMonthKey(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
}

function shiftMonth(monthKey: string, delta: number): string {
  const [y = 2026, m = 1] = monthKey.split('-').map(Number);
  const d = new Date(y, m - 1 + delta, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

function dayCellStyle(day: BrokerCalendarDay, selected: boolean): string {
  const ring = selected ? 'ring-2 ring-accent' : '';
  if (day.source === 'blocked') {
    return `border-rose-500/50 bg-rose-500/15 text-rose-200 ${ring}`;
  }
  if (day.source === 'allowed') {
    return `border-emerald-400 bg-emerald-500/20 text-emerald-100 ${ring}`;
  }
  if (day.allowed) {
    return `border-emerald-500/30 bg-emerald-500/10 text-ink ${ring}`;
  }
  return `border-line bg-elevated/50 text-muted ${ring}`;
}

export function BrokerCalendar({ broker = 'finam' }: { broker?: string }) {
  const qc = useQueryClient();
  const [month, setMonth] = useState(currentMonthKey);
  const [weekdays, setWeekdays] = useState<number[]>([0, 1, 2, 3, 4]);
  const [startTime, setStartTime] = useState('09:00');
  const [endTime, setEndTime] = useState('23:30');
  const [selectedDay, setSelectedDay] = useState<BrokerCalendarDay | null>(null);
  const [ovStatus, setOvStatus] = useState<'blocked' | 'allowed'>('blocked');
  const [ovReason, setOvReason] = useState('');
  const [ovStart, setOvStart] = useState('');
  const [ovEnd, setOvEnd] = useState('');

  const query = useQuery({
    queryKey: ['broker-schedule', broker, month],
    queryFn: () => api.brokerSchedule(broker, month),
  });

  useEffect(() => {
    const sched = query.data?.schedule;
    if (!sched) return;
    setWeekdays(sched.weekdays);
    setStartTime(sched.start_time);
    setEndTime(sched.end_time);
  }, [query.data?.schedule]);

  useEffect(() => {
    if (!selectedDay || !query.data?.calendar.days) return;
    const fresh = query.data.calendar.days.find((d) => d.day === selectedDay.day);
    if (fresh) setSelectedDay(fresh);
  }, [query.data?.calendar.days, selectedDay?.day]);

  const invalidate = () => qc.invalidateQueries({ queryKey: ['broker-schedule', broker] });

  const saveBase = useMutation({
    mutationFn: () => api.brokerScheduleSave(broker, {
      weekdays, start_time: startTime, end_time: endTime,
    }),
    onSuccess: invalidate,
  });

  const saveDay = useMutation({
    mutationFn: (day: string) => api.brokerCalendarSet(broker, day, {
      status: ovStatus,
      reason: ovReason.trim(),
      start_time: ovStatus === 'allowed' ? ovStart.trim() : '',
      end_time: ovStatus === 'allowed' ? ovEnd.trim() : '',
    }),
    onSuccess: invalidate,
  });

  const resetDay = useMutation({
    mutationFn: (day: string) => api.brokerCalendarDelete(broker, day),
    onSuccess: invalidate,
  });

  const toggleWeekday = (wd: number) => {
    setWeekdays((prev) => (
      prev.includes(wd) ? prev.filter((x) => x !== wd) : [...prev, wd].sort((a, b) => a - b)
    ));
  };

  const selectDay = (day: BrokerCalendarDay) => {
    setSelectedDay(day);
    if (day.source === 'blocked' || day.source === 'allowed') {
      setOvStatus(day.source);
      setOvReason(day.reason);
      setOvStart(day.custom_hours ? day.start_time : '');
      setOvEnd(day.custom_hours ? day.end_time : '');
    } else {
      setOvStatus(day.allowed ? 'blocked' : 'allowed');
      setOvReason('');
      setOvStart('');
      setOvEnd('');
    }
  };

  const cal = query.data?.calendar;
  const conflicts = query.data?.robot_conflicts ?? [];
  const monthTitle = cal ? `${MONTHS[cal.month_num - 1]} ${cal.year}` : month;

  return (
    <Card title={`Общее расписание и календарь торгов (${broker})`} className="mt-4">
      <p className="text-[11px] text-muted">
        Задаёт единое разрешённое окно МСК и исключения по датам для всех роботов.
        Роботы не запускаются и не отправляют заявки в запрещённые дни и вне окна.
      </p>

      {query.error && <div className="mt-2"><ErrorBox error={query.error} /></div>}
      {saveBase.error && <div className="mt-2"><ErrorBox error={saveBase.error} /></div>}

      <div className="mt-3 flex flex-wrap items-end gap-3 rounded-lg border border-line p-3">
        <div>
          <div className="mb-1 text-[11px] text-muted">Рабочие дни недели</div>
          <div className="flex flex-wrap gap-1">
            {WEEKDAYS.map((label, idx) => {
              const active = weekdays.includes(idx);
              return (
                <button
                  key={label}
                  type="button"
                  onClick={() => toggleWeekday(idx)}
                  className={`rounded px-2 py-1 text-xs font-medium border ${
                    active
                      ? 'border-emerald-500/60 bg-emerald-500/20 text-emerald-100'
                      : 'border-line bg-elevated text-muted'
                  }`}
                >
                  {label}
                </button>
              );
            })}
          </div>
        </div>

        <label className="text-[11px] text-muted">
          Начало (МСК)
          <input
            type="time"
            className="input mt-1 block w-28"
            value={startTime}
            onChange={(e) => setStartTime(e.target.value)}
          />
        </label>

        <label className="text-[11px] text-muted">
          Конец (МСК)
          <input
            type="time"
            className="input mt-1 block w-28"
            value={endTime}
            onChange={(e) => setEndTime(e.target.value)}
          />
        </label>

        <button
          type="button"
          className="btn"
          disabled={saveBase.isPending}
          onClick={() => saveBase.mutate()}
        >
          {saveBase.isPending ? 'Сохраняю…' : 'Сохранить расписание'}
        </button>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-[2fr,1fr]">
        <div className="rounded-lg border border-line p-3">
          <div className="mb-3 flex items-center justify-between gap-2">
            <button
              type="button"
              className="btn"
              onClick={() => setMonth((m) => shiftMonth(m, -1))}
            >
              ← Пред.
            </button>
            <b className="text-sm">{monthTitle}</b>
            <button
              type="button"
              className="btn"
              onClick={() => setMonth((m) => shiftMonth(m, 1))}
            >
              След. →
            </button>
          </div>

          <div className="grid grid-cols-7 gap-1 text-center text-[11px] text-muted mb-1">
            {WEEKDAYS.map((w) => <div key={w} className="py-1 font-medium">{w}</div>)}
          </div>

          <div className="grid grid-cols-7 gap-1">
            {Array.from({ length: cal?.first_weekday ?? 0 }).map((_, i) => (
              <div key={`pad-${i}`} className="h-14 rounded bg-transparent" />
            ))}
            {(cal?.days ?? []).map((day) => (
              <button
                key={day.day}
                type="button"
                onClick={() => selectDay(day)}
                title={day.reason || (day.allowed ? `${day.start_time}–${day.end_time}` : 'Неторговый день')}
                className={`flex h-14 flex-col justify-between rounded border p-1.5 text-left transition ${dayCellStyle(day, selectedDay?.day === day.day)}`}
              >
                <div className="flex items-center justify-between w-full">
                  <span className="text-xs font-semibold">{day.date_num}</span>
                  {(day.source === 'blocked' || day.source === 'allowed') && (
                    <span className="text-[9px] uppercase opacity-80">
                      {day.source === 'blocked' ? 'стоп' : 'вкл'}
                    </span>
                  )}
                </div>
                <div className="truncate text-[10px] opacity-85">
                  {day.allowed
                    ? `${day.start_time}–${day.end_time}`
                    : (day.reason || 'выходной')}
                </div>
              </button>
            ))}
          </div>

          <div className="mt-3 flex flex-wrap gap-3 text-[11px] text-muted">
            <span className="inline-flex items-center gap-1">
              <span className="inline-block h-2.5 w-2.5 rounded bg-emerald-500/30 border border-emerald-500/50" />
              Торговый день
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="inline-block h-2.5 w-2.5 rounded bg-elevated border border-line" />
              Выходной по неделе
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="inline-block h-2.5 w-2.5 rounded bg-rose-500/30 border border-rose-500/60" />
              Запрещён вручную
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="inline-block h-2.5 w-2.5 rounded bg-emerald-500/40 border border-emerald-400" />
              Разрешён вручную
            </span>
          </div>
        </div>

        <div className="space-y-3">
          <div className="rounded-lg border border-line p-3">
            <b className="text-xs">Исключение на дату</b>
            {!selectedDay ? (
              <p className="mt-2 text-[11px] text-muted">
                Нажмите на любой день в календаре, чтобы запретить торги (праздник, волатильность),
                включить выходной день или задать особое время.
              </p>
            ) : (
              <div className="mt-2 space-y-2 text-xs">
                <div>
                  Дата: <b>{selectedDay.day}</b>{' '}
                  <span className="text-muted">({WEEKDAYS[selectedDay.weekday]})</span>
                </div>
                {(saveDay.error || resetDay.error) && (
                  <ErrorBox error={saveDay.error ?? resetDay.error} />
                )}
                <label className="block text-[11px] text-muted">
                  Режим дня
                  <select
                    className="input mt-1 block w-full"
                    value={ovStatus}
                    onChange={(e) => setOvStatus(e.target.value as 'blocked' | 'allowed')}
                  >
                    <option value="blocked">Запретить торги</option>
                    <option value="allowed">Разрешить торги</option>
                  </select>
                </label>
                <label className="block text-[11px] text-muted">
                  Причина / заметка
                  <input
                    className="input mt-1 block w-full"
                    placeholder="Праздник, экспирация, высокая волатильность..."
                    value={ovReason}
                    onChange={(e) => setOvReason(e.target.value)}
                  />
                </label>
                {ovStatus === 'allowed' && (
                  <div className="grid grid-cols-2 gap-2">
                    <label className="text-[11px] text-muted">
                      С (необяз.)
                      <input
                        type="time"
                        className="input mt-1 block w-full"
                        value={ovStart}
                        onChange={(e) => setOvStart(e.target.value)}
                      />
                    </label>
                    <label className="text-[11px] text-muted">
                      До (необяз.)
                      <input
                        type="time"
                        className="input mt-1 block w-full"
                        value={ovEnd}
                        onChange={(e) => setOvEnd(e.target.value)}
                      />
                    </label>
                  </div>
                )}
                <div className="flex flex-wrap gap-2 pt-1">
                  <button
                    type="button"
                    className="btn"
                    disabled={saveDay.isPending}
                    onClick={() => saveDay.mutate(selectedDay.day)}
                  >
                    Применить
                  </button>
                  {(selectedDay.source === 'blocked' || selectedDay.source === 'allowed') && (
                    <button
                      type="button"
                      className="btn"
                      disabled={resetDay.isPending}
                      onClick={() => resetDay.mutate(selectedDay.day)}
                    >
                      Сбросить к неделе
                    </button>
                  )}
                </div>
              </div>
            )}
          </div>

          <div className="rounded-lg border border-line p-3">
            <b className="text-xs">Согласованность расписаний роботов</b>
            {conflicts.length === 0 ? (
              <p className="mt-1 text-[11px] text-emerald-300">
                Все роботы укладываются в текущее окно брокера.
              </p>
            ) : (
              <ul className="mt-2 space-y-1.5 text-[11px]">
                {conflicts.map((c) => (
                  <li key={c.instance_id} className="rounded bg-amber-500/10 border border-amber-500/30 p-1.5">
                    <b>{c.name}</b>: {c.issues.join('; ')}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </div>
    </Card>
  );
}
