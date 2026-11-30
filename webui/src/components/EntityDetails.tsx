import * as Dialog from '@radix-ui/react-dialog';
import { useQuery } from '@tanstack/react-query';
import { useState, useSyncExternalStore, type ReactNode } from 'react';
import { api, keys } from '../lib/api';
import { money, time } from '../lib/format';
import { accountLabelsForRobot, robotLabel } from '../lib/robotLinks';
import { scheduleRunStatus, scheduleTime } from '../lib/scheduleView';
import { EquityChart } from './EquityChart';
import { Badge, ErrorBox, Loading } from './ui';

type Entity = 'accounts' | 'robots';

function subscribe(listener: () => void) {
  window.addEventListener('popstate', listener);
  return () => window.removeEventListener('popstate', listener);
}

export function EntityLink({ section, id, children }: { section: Entity; id: string; children: ReactNode }) {
  const prefix = /^\/ui(?:\/|$)/.test(window.location.pathname) ? '/ui' : '';
  const href = `${prefix}/${section}?detail=${encodeURIComponent(id)}`;
  return <a className="font-semibold text-ink underline decoration-line underline-offset-4 hover:text-accent"
    href={href} onClick={(event) => {
      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      if (window.location.pathname + window.location.search === href) return;
      const back = window.location.pathname === `${prefix}/${section}` && !window.location.search;
      window.history.pushState({ detailBack: back }, '', href);
      window.dispatchEvent(new PopStateEvent('popstate'));
    }}>{children}</a>;
}

const rubles = (value: number | null | undefined) => value == null ? 'Нет данных' : `${money(value, 2)} ₽`;

function Facts({ items }: { items: [string, ReactNode][] }) {
  return <dl className="grid gap-2 sm:grid-cols-3">
    {items.map(([label, value]) => <div key={label} className="min-w-0 rounded-lg border border-line bg-elevated p-3">
      <dt className="text-[11px] text-muted">{label}</dt>
      <dd className="mt-1 break-words text-sm font-semibold">{value}</dd>
    </div>)}
  </dl>;
}

export function EntityDetails() {
  const location = useSyncExternalStore(subscribe, () => window.location.pathname + window.location.search);
  const [path = '', search] = location.split('?');
  const section = path.replace(/^\/(?:ui\/)?/, '');
  const id = new URLSearchParams(search).get('detail') ?? '';
  const accountOpen = id !== '' && section === 'accounts';
  const robotOpen = id !== '' && section === 'robots';
  const accounts = useQuery({ queryKey: keys.accounts, queryFn: api.accounts, enabled: accountOpen || robotOpen });
  const robots = useQuery({ queryKey: keys.robots, queryFn: () => api.robots(), enabled: accountOpen || robotOpen,
    refetchInterval: accountOpen || robotOpen ? 30_000 : false });
  const analytics = useQuery({ queryKey: keys.analytics, queryFn: api.analytics, enabled: accountOpen, refetchInterval: accountOpen ? 30_000 : false });
  const runtime = useQuery({ queryKey: keys.runtime, queryFn: api.runtime, enabled: robotOpen, refetchInterval: robotOpen ? 30_000 : false });
  const schedule = useQuery({ queryKey: ['robot-schedule', id], queryFn: () => api.schedule(id), enabled: robotOpen, refetchInterval: robotOpen ? 30_000 : false });

  const jobId = robotOpen ? String(schedule.data?.id ?? '') : '';
  const latestRun = useQuery({
    queryKey: [...keys.schedulerRuns, jobId], queryFn: () => api.latestJobRun(jobId),
    enabled: Boolean(jobId), refetchInterval: jobId ? 30_000 : false,
  });

  if (!accountOpen && !robotOpen) return null;
  const account = accounts.data?.find((item) => String(item.id) === id);
  const robot = robots.data?.find((item) => item.id === id);
  const balance = analytics.data?.real.find((item) => String(item.id) === id);
  const attached = robots.data?.filter((item) => String(item.account ?? '') === id) ?? [];
  const siblings = robot?.template_id ? robots.data?.filter((item) =>
    item.id !== robot.id && item.template_id === robot.template_id && item.account !== robot.account) ?? [] : [];
  const state = runtime.data?.find((item) => item.instance_id === id);
  const title = accountOpen ? String(account?.label || id) : robot ? robotLabel(robot) : id;
  const primary = accountOpen ? accounts : robots;
  const run = latestRun.data?.[0];
  const robotAccountLabel = robot ? accountLabelsForRobot(robot, accounts.data ?? [])[0] : undefined;

  const close = () => {
    if (window.history.state?.detailBack) {
      window.history.back();
      return;
    }
    const url = new URL(window.location.href);
    url.searchParams.delete('detail');
    window.history.replaceState(null, '', url);
    window.dispatchEvent(new PopStateEvent('popstate'));
  };

  return <Dialog.Root open onOpenChange={(open) => { if (!open) close(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-40 bg-black/60" />
      <Dialog.Content key={`${section}:${id}`} className="fixed left-1/2 top-1/2 z-50 max-h-[90dvh] w-[min(760px,94vw)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-card border border-line bg-surface shadow-2xl">
        <header className="sticky top-0 z-10 flex items-start gap-3 border-b border-line bg-surface p-4">
          <span aria-hidden="true" className="grid h-10 w-10 shrink-0 place-items-center rounded-lg border border-line bg-elevated text-xl text-accent">{accountOpen ? '▣' : '⛭'}</span>
          <div className="min-w-0 flex-1">
            <Dialog.Description className="text-xs text-muted">{accountOpen ? 'Брокерский счёт' : 'Экземпляр робота'}</Dialog.Description>
            <Dialog.Title className="break-words text-lg font-semibold">{title}</Dialog.Title>
          </div>
          <Dialog.Close className="btn shrink-0">Закрыть</Dialog.Close>
        </header>
        <div className="grid gap-4 p-4">
          {primary.error && <ErrorBox error={primary.error} />}
          {primary.isPending && <Loading />}
          {primary.isSuccess && !(accountOpen ? account : robot) && <p className="text-sm text-muted">Запись не найдена.</p>}
          {accountOpen && account && <>
            <Facts items={[
              ['ID счёта', id], ['Брокер', String(account.broker || 'Финам')],
              ['Состояние', account.enabled === 0 || account.enabled === false ? 'Отключён' :
                balance?.status === 'ok' ? 'Подключён' : balance?.status || 'Нет данных'],
              ['Стоимость портфеля', rubles(balance?.equity)],
              ['Денежный остаток', rubles(balance?.cash)],
              ['Нереализованный результат', rubles(balance?.unrealized_profit)],
            ]} />
            {analytics.error && <ErrorBox error={analytics.error} />}
            {analytics.isPending && <Loading />}
            {balance?.status === 'ok' && <p className="text-xs text-muted">
              Данные получены панелью в {new Date(analytics.dataUpdatedAt).toLocaleTimeString('ru-RU', { timeZone: 'Europe/Moscow' })} МСК
            </p>}
            <AccountHistory key={id} id={id} />
            <section>
              <h3 className="mb-2 text-sm font-semibold">Позиции</h3>
              {balance?.status === 'ok' && balance.positions.length > 0
                ? <ul className="divide-y divide-line rounded-lg border border-line">
                  {balance.positions.map((position, index) => <li key={`${position.symbol}:${index}`} className="flex flex-wrap justify-between gap-2 p-2 text-xs">
                    <b>{position.symbol}</b><span>Количество {position.qty ?? '—'}</span><span>Результат {rubles(position.pnl)}</span>
                  </li>)}
                </ul> : <p className="text-xs text-muted">{balance?.status === 'ok' ? 'Открытых позиций нет' : 'Нет данных'}</p>}
            </section>
            <section>
              <h3 className="mb-2 text-sm font-semibold">Привязанные роботы</h3>
              {robots.error && <ErrorBox error={robots.error} />}
              {robots.isPending && <Loading />}
              {robots.isSuccess && (attached.length ? <ul className="divide-y divide-line rounded-lg border border-line">
                {attached.map((item) => <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 p-2 text-xs">
                  <EntityLink section="robots" id={item.id}>{robotLabel(item)}</EntityLink>
                  <span><Badge live={item.mode === 'live'} /> <RobotStatus status={item.status} /></span>
                </li>)}
              </ul> : <p className="text-xs text-muted">Роботы не привязаны</p>)}
            </section>
          </>}
          {robotOpen && robot && <>
            <Facts items={[
              ['Счёт', robot.account ? <EntityLink section="accounts" id={robot.account}>
                {robotAccountLabel === robot.account ? robot.account : `${robotAccountLabel} · ${robot.account}`}
              </EntityLink> : 'Без счёта'],
              ['Режим', <Badge live={robot.mode === 'live'} />], ['Статус', <RobotStatus status={robot.status} />],
              ['Стратегия', robot.strategy_name || robot.strategy], ['Инструмент', robot.instrument || '—'],
              ['Максимальный лот', robot.max_qty ?? '—'], ['Капитал в настройках', rubles(robot.capital)],
              ['Позиция робота', state?.position ?? 'Нет данных'],
              ['Расписание, МСК', schedule.data ? `${schedule.data.enabled ? 'Включено' : 'Выключено'} · ${scheduleTime(schedule.data)}` : 'Нет данных'],
            ]} />
            {accounts.error && <ErrorBox error={accounts.error} />}
            {schedule.error && <ErrorBox error={schedule.error} />}
            {runtime.error && <ErrorBox error={runtime.error} />}
            {latestRun.error && <ErrorBox error={latestRun.error} />}
            <div className="rounded-lg border border-line p-3 text-xs">
              <b>Последний запуск по основному расписанию</b>
              <p className="mt-1 text-muted">{run
                ? `${time(String(run.slot ?? ''))} МСК · ${scheduleRunStatus(run.status)}`
                : latestRun.isSuccess ? 'Запусков пока нет' : 'Нет данных'}</p>
              {Boolean(run?.detail) && <p className="mt-1 break-words text-muted">{String(run?.detail)}</p>}
            </div>
            <p className="text-xs text-muted">Последнее решение: {state?.last_decision || 'Нет данных'}</p>
            {robot.description && <p className="whitespace-pre-wrap break-words text-sm text-muted">{robot.description}</p>}
            {robot.template_id && <section>
              <h3 className="mb-2 text-sm font-semibold">Экземпляры шаблона на других счетах</h3>
              {siblings.length ? <ul className="divide-y divide-line rounded-lg border border-line">
                {siblings.map((item) => <li key={item.id} className="flex flex-wrap justify-between gap-2 p-2 text-xs">
                  <EntityLink section="robots" id={item.id}>{robotLabel(item)}</EntityLink>
                  <span>{accountLabelsForRobot(item, accounts.data ?? [])[0] || 'Без счёта'} · <RobotStatus status={item.status} /></span>
                </li>)}
              </ul> : <p className="text-xs text-muted">Других экземпляров нет</p>}
            </section>}
          </>}
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}

const statusLabels: Record<string, string> = {
  active: 'Активен', paused: 'На паузе', stopped: 'Остановлен', archived: 'В архиве',
};

export function RobotStatus({ status }: { status: string }) {
  return <span className={status === 'active' ? 'text-gain' : 'text-muted'}>
    <span aria-hidden="true">{status === 'active' ? '● ' : '○ '}</span>{statusLabels[status] ?? status}
  </span>;
}

function AccountHistory({ id }: { id: string }) {
  const [days, setDays] = useState(30);
  const since = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Europe/Moscow' })
    .format(new Date(Date.now() - (days - 1) * 86_400_000));
  const equity = useQuery({
    queryKey: [...keys.equity(id), since], queryFn: () => api.equity(id, since),
  });
  const snapshots = equity.data?.snapshots ?? [];
  const first = snapshots[0];
  const last = snapshots.at(-1);
  return <section className="rounded-lg border border-line p-3">
    <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
      <h3 className="text-sm font-semibold">История стоимости портфеля</h3>
      <select className="input w-auto text-xs" aria-label="Период истории счёта"
        value={days} onChange={(event) => setDays(Number(event.target.value))}>
        <option value={7}>7 дней</option><option value={30}>30 дней</option><option value={90}>90 дней</option>
      </select>
    </div>
    {equity.error && <ErrorBox error={equity.error} />}
    {equity.isPending && <Loading />}
    {equity.data && first && last ? <>
      <EquityChart data={equity.data} mode="money" height={180} showFlows={false} />
      <p className="mt-2 text-xs text-muted">
        {first.timestamp.slice(0, 10)} — {last.timestamp.slice(0, 10)} · снимков: {snapshots.length}
      </p>
    </> : equity.isSuccess && <p className="text-xs text-muted">За выбранный период снимков нет</p>}
  </section>;
}
