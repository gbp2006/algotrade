import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { api, keys } from '../lib/api';
import { money, percent, signed, time } from '../lib/format';
import { fundActionText } from '../lib/resultText';
import {
  allocationRows, fundedSummary, isAlertAcked, portfolioAlerts, positionRows,
  recentTrades,
} from '../lib/portfolioView';
import type { PositionRow } from '../lib/portfolioView';
import { useUi } from '../store/ui';
import { Card, DataTable, ErrorBox, Kpi, Loading, TabPanel, Tabs } from '../components/ui';
import { EquityChart } from '../components/EquityChart';

const tabs = [
  { id: 'summary', label: 'Сводка и кривая капитала' },
  { id: 'positions', label: 'Позиции' },
  { id: 'allocation', label: 'Аллокация' },
  { id: 'metrics', label: 'Метрики и статистика' },
];

const severityColor = { critical: '#f87171', warning: '#fbbf24', info: '#93c5fd' };

export function Portfolio() {
  const tab = useUi((s) => s.tab) || 'summary';
  const setTab = useUi((s) => s.setTab);
  const accountId = useUi((s) => s.accountId);
  const [chartMode, setChartMode] = useState<'money' | 'percent'>('money');
  const [fundNotice, setFundNotice] = useState('');
  const [alertNotice, setAlertNotice] = useState('');
  const queryClient = useQueryClient();

  const analytics = useQuery({ queryKey: keys.analytics, queryFn: api.analytics, refetchInterval: 30_000 });
  const equity = useQuery({
    queryKey: keys.equity(accountId),
    queryFn: () => api.equity(accountId),
    refetchInterval: 60_000,
  });
  const robots = useQuery({ queryKey: keys.robots, queryFn: () => api.robots() });
  const health = useQuery({ queryKey: keys.health, queryFn: api.health, refetchInterval: 60_000 });
  const runs = useQuery({ queryKey: keys.schedulerRuns, queryFn: api.schedulerRuns, refetchInterval: 60_000 });
  const journal = useQuery({ queryKey: keys.journal, queryFn: () => api.journal(100), refetchInterval: 30_000 });
  const executions = useQuery({ queryKey: keys.executions,
    queryFn: () => api.tradeExecutions(30), refetchInterval: 60_000 });
  const logs = useQuery({ queryKey: keys.logs,
    queryFn: () => api.logs(100), refetchInterval: 60_000 });
  const acks = useQuery({ queryKey: keys.alertsAck,
    queryFn: api.alertAcks, refetchInterval: 60_000 });

  const data = analytics.data;
  const metrics = data?.portfolio?.metrics;
  const summary = useMemo(
    () => fundedSummary(data, robots.data ?? []), [data, robots.data]);
  const allAlerts = useMemo(() => portfolioAlerts({
    health: health.data, runs: runs.data, journal: journal.data,
    analytics: data, robots: robots.data ?? [], logs: logs.data?.items,
  }), [health.data, runs.data, journal.data, data, robots.data, logs.data]);
  const ackItems = acks.data?.items ?? [];
  const unread = useMemo(
    () => allAlerts.filter((a) => !isAlertAcked(a, ackItems)),
    [allAlerts, ackItems]);
  const alerts = unread.slice(0, 12);
  const hidden = allAlerts.length - unread.length;
  const trades = useMemo(() => recentTrades(journal.data), [journal.data]);
  const positions = useMemo(() => positionRows(data), [data]);
  const allocation = useMemo(() => allocationRows(data), [data]);

  const fundedIds = useMemo(
    () => new Set(summary.funded.map((a) => a.id)), [summary.funded]);
  const fund = (robots.data ?? []).find((r) =>
    r.spec_id === 'money_market' && r.mode === 'live' &&
    (accountId ? r.account === accountId : fundedIds.has(String(r.account ?? ''))));
  const fundAction = useMutation({
    mutationFn: (action: 'rebalance' | 'close') => {
      const id = String(fund?.id ?? '');
      return action === 'close' ? api.mmClose(id) : api.mmRebalance(id);
    },
    onSuccess: (result, action) => {
      setFundNotice(fundActionText(action, result));
      void queryClient.invalidateQueries();
    },
    onError: (error, action) => {
      const label = action === 'close' ? 'Закрытие фонда' : 'Ребаланс фонда';
      setFundNotice(`${label}: ${error.message}`);
    },
  });

  const ackMutation = useMutation({
    mutationFn: (items: { id: string; detail: string }[]) =>
      api.ackAlerts(items, allAlerts.map((a) => a.id)),
    onSuccess: () => {
      setAlertNotice('');
      void queryClient.invalidateQueries({ queryKey: keys.alertsAck });
    },
    onError: (error) => setAlertNotice(`Прочитано: ${error.message}`),
  });
  const resetAcks = useMutation({
    mutationFn: api.resetAlertAcks,
    onSuccess: () => {
      setAlertNotice('');
      void queryClient.invalidateQueries({ queryKey: keys.alertsAck });
    },
    onError: (error) => setAlertNotice(`Возврат алертов: ${error.message}`),
  });

  if (analytics.isLoading) return <Loading />;
  if (analytics.error) return <ErrorBox error={analytics.error} />;
  if (!data) return <Loading />;

  const positionColumns: ColumnDef<PositionRow, unknown>[] = [
    { header: 'Инструмент', cell: ({ row }) => <b>{row.original.symbol}</b> },
    { header: 'Счёт', cell: ({ row }) => row.original.account },
    { header: 'Лоты', cell: ({ row }) => <span className="num">{row.original.qty}</span> },
    { header: 'Цена', cell: ({ row }) => <span className="num">{row.original.price || '—'}</span> },
    { header: 'Ср. цена', cell: ({ row }) => <span className="num">{row.original.avgPrice || '—'}</span> },
    { header: 'Стоимость', cell: ({ row }) => <span className="num">{money(row.original.value)} ₽</span> },
    { header: 'За день', cell: ({ row }) => <span className="num">{signed(row.original.dailyPnl)} ₽</span> },
    { header: 'PnL', cell: ({ row }) => <span className="num">{money(row.original.pnl)} ₽</span> },
    { header: 'Доля PnL', cell: ({ row }) => (
      <div className="w-24">
        <div className="h-1 rounded bg-elevated">
          <div className="h-1 rounded bg-accent" style={{ width: `${row.original.share}%` }} />
        </div>
        <span className="num text-[10px] text-muted">{percent(row.original.share, 1)}</span>
      </div>
    ) },
  ];

  return (
    <div>
      <div className="flex flex-wrap gap-3">
        <Kpi label="Equity реальных" value={`${money(summary.equity)} ₽`} />
        <Kpi label="PnL позиций" value={`${signed(summary.pnl)} ₽`} />
        <Kpi label="Работают роботы" value={String(summary.active)} />
        <Kpi label="Счета без средств" value={String(summary.unfunded)} />
        <Kpi label="Алерты" value={hidden ? `${unread.length} (+${hidden} прочитано)` : String(unread.length)} />
      </div>
      <Tabs tabs={tabs} value={tab} onChange={setTab}>
        <TabPanel value="summary">
          <Card title="Предупреждения и ошибки" action={
            <div className="flex items-center gap-2">
              {hidden > 0 && <span className="text-[11px] text-muted">Скрыто прочитанных: {hidden}</span>}
              {unread.length > 0 && (
                <button className="btn text-[11px]" disabled={ackMutation.isPending}
                  onClick={() => ackMutation.mutate(unread.map((a) => ({ id: a.id, detail: a.detail })))}>
                  Прочитать все
                </button>
              )}
              {ackItems.length > 0 && (
                <button className="btn text-[11px]" disabled={resetAcks.isPending}
                  onClick={() => resetAcks.mutate()}>
                  Вернуть все
                </button>
              )}
            </div>
          }>
            {alertNotice && <div className="mb-2 text-[11px] text-loss">{alertNotice}</div>}
            {alerts.length ? (
              <div className="grid gap-2">
                {alerts.map((a) => (
                  <div key={a.id} className="rounded-lg border-l-2 bg-elevated p-2"
                    style={{ borderColor: severityColor[a.severity] }}>
                    <div className="flex justify-between text-[11px]">
                      <span className="font-semibold" style={{ color: severityColor[a.severity] }}>
                        {a.severity === 'critical' ? 'КРИТИЧНО' :
                          a.severity === 'warning' ? 'ВНИМАНИЕ' : 'ИНФО'}
                      </span>
                      <span className="flex items-center gap-2">
                        <span className="text-muted">{a.title}</span>
                        <button className="btn text-[10px]" disabled={ackMutation.isPending}
                          onClick={() => ackMutation.mutate([{ id: a.id, detail: a.detail }])}>
                          Прочитано
                        </button>
                      </span>
                    </div>
                    <div className="mt-1 text-xs">{a.detail}</div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="empty">Предупреждений и ошибок нет · проверено {health.data?.checked ?? '—'}</div>
            )}
          </Card>
          <Card title="Кривая капитала" className="mt-4" action={
            <div className="flex gap-1">
              <button className={chartMode === 'money' ? 'btn-primary' : 'btn'} onClick={() => setChartMode('money')}>₽</button>
              <button className={chartMode === 'percent' ? 'btn-primary' : 'btn'} onClick={() => setChartMode('percent')}>%</button>
            </div>
          }>
            {equity.data ? <EquityChart data={equity.data} mode={chartMode} /> : <Loading />}
            <p className="mt-2 text-[11px] text-muted">Зелёная линия — результат без пополнений и снятий; жёлтые точки — денежные операции.</p>
          </Card>
          <Card title="Последние сделки" className="mt-4">
            <DataTable data={trades} columns={[
              { header: 'Время', cell: ({ row }) => time(row.original.ts) },
              { header: 'Инструмент', cell: ({ row }) => <b>{row.original.symbol}</b> },
              { header: 'Сторона', cell: ({ row }) => row.original.side },
              { header: 'Лоты', cell: ({ row }) => <span className="num">{row.original.qty}</span> },
              { header: 'Цена', cell: ({ row }) => <span className="num">{row.original.price}</span> },
              { header: 'Счёт', cell: ({ row }) => row.original.account },
              { header: 'Статус', cell: ({ row }) => row.original.status },
            ]} empty="Исполненных сделок в боевом журнале пока нет" />
          </Card>
          <Card title="Исполнения и комиссии (факт брокера)" className="mt-4">
            <DataTable data={executions.data ?? []} columns={[
              { header: 'Время', cell: ({ row }) => time(row.original.ts) },
              { header: 'Инструмент', cell: ({ row }) => <b>{row.original.symbol}</b> },
              { header: 'Сторона', cell: ({ row }) => row.original.side },
              { header: 'Лоты', cell: ({ row }) => <span className="num">{row.original.qty}</span> },
              { header: 'Цена заявки', cell: ({ row }) => <span className="num">{row.original.price}</span> },
              { header: 'Цена факта', cell: ({ row }) => <span className="num">{row.original.real_price || '—'}</span> },
              { header: 'Комиссия', cell: ({ row }) => <span className="num">{money(row.original.commission)} ₽</span> },
              { header: 'P&L', cell: ({ row }) => <span className="num">{signed(row.original.pnl)} ₽</span> },
            ]} empty="Фактических исполнений пока нет" />
            <p className="mt-2 text-[11px] text-muted">
              P&L — наблюдательный расчёт FIFO по журналу с вычетом комиссий; на лимиты и заявки не влияет.
            </p>
          </Card>
          <Card title="Операции по капиталу" className="mt-4">
            <DataTable
              data={equity.data?.markers ?? []}
              empty="Операций пока нет — они появятся после опроса брокера"
              columns={[
                { header: 'Дата', cell: ({ row }) => time(row.original.timestamp) },
                { header: 'Тип', cell: ({ row }) => row.original.type },
                { header: 'Сумма', cell: ({ row }) => `${money(row.original.amount)} ₽` },
                { header: 'Баланс', cell: ({ row }) => `${money(row.original.balance_before)} → ${money(row.original.balance_after)} ₽` },
              ]}
            />
          </Card>
        </TabPanel>
        <TabPanel value="positions">
          <Card title="Открытые позиции (только брокер)">
            <DataTable data={positions} columns={positionColumns} empty="Открытых позиций нет" />
          </Card>
        </TabPanel>
        <TabPanel value="allocation">
          <Card title="Аллокация капитала по счетам">
            <DataTable data={allocation} columns={[
              { header: 'Счёт', cell: ({ row }) => <b>{row.original.label}</b> },
              { header: 'Equity', cell: ({ row }) => `${money(row.original.equity)} ₽` },
              { header: 'Позиций', cell: ({ row }) => row.original.positions },
              { header: 'Доля', cell: ({ row }) => <span className="num">{percent(row.original.share, 1)}</span> },
              { header: 'Статус', cell: ({ row }) => row.original.status },
            ]} />
          </Card>
          {summary.unfunded ? (
            <p className="mt-2 text-[11px] text-muted">
              Счетов без средств: {summary.unfunded} — в аллокацию не входят.
            </p>
          ) : null}
          <Card title="Фонд денежного рынка" className="mt-4">
            {fund ? <>
              <p className="text-xs text-muted">
                Робот <strong>{fund.id}</strong> ребалансирует фонд по расписанию
                (23:00 — покупка, 10:05 — продажа). Кнопка ниже — только внеочередной прогон.
              </p>
              <div className="mt-2 flex flex-wrap gap-2">
                <button className="btn" disabled={fundAction.isPending}
                  onClick={() => {
                    if (window.confirm('Ребалансировать фонд сейчас вне расписания?'))
                      fundAction.mutate('rebalance');
                  }}>
                  Ребалансировать сейчас
                </button>
                <button className="btn-danger" disabled={fundAction.isPending}
                  onClick={() => {
                    if (window.confirm('Закрыть позицию фонда денежного рынка?'))
                      fundAction.mutate('close');
                  }}>
                  Закрыть фонд
                </button>
              </div>
              {fundNotice && <div className="mt-2 text-xs">{fundNotice}</div>}
              {fundAction.error && <ErrorBox error={fundAction.error} />}
            </> : <p className="text-xs text-muted">У выбранного счёта робот фонда не найден.</p>}
          </Card>
        </TabPanel>
        <TabPanel value="metrics">
          <Card title="Метрики портфеля">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {([
                ['TWR', percent(metrics?.twr)], ['MWR', percent(metrics?.mwr)],
                ['Чистый результат', `${money(metrics?.net_pnl)} ₽`],
                ['Sharpe', metrics?.sharpe?.toFixed(2) ?? 'н/д'],
                ['Sortino', metrics?.sortino?.toFixed(2) ?? 'н/д'],
                ['Profit Factor', metrics?.profit_factor?.toFixed(2) ?? 'н/д'],
                ['Winrate', percent(metrics?.winrate)],
                ['Expectancy', `${money(metrics?.expectancy)} ₽`],
                ['Дней в DD', String(metrics?.max_dd_days ?? 0)],
              ] as const).map(([label, value]) => (
                <div key={label} className="rounded-lg border border-line p-3">
                  <div className="panel-title">{label}</div>
                  <div className="num mt-1 text-base">{value}</div>
                </div>
              ))}
            </div>
            <p className="mt-2 text-[11px] text-muted">
              Источник снимков: {data.portfolio?.source ?? 'н/д'} · точек: {data.portfolio?.points ?? 0}
            </p>
          </Card>
        </TabPanel>
      </Tabs>
    </div>
  );
}
