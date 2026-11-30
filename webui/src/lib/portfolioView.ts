// Чистые расчёты для «Портфель и обзор». Только живые счета и боевой журнал:
// бумажный контур убран 29.11, поэтому virtual/TEST в расчётах не участвуют.

import type { AlertAck, Analytics, Health, LogItem, Robot } from './types';

export interface PositionRow {
  symbol: string;
  account: string;
  accountId: string;
  qty: number;
  pnl: number;
  price: number;
  avgPrice: number;
  dailyPnl: number;
  value: number;
  share: number; // доля в суммарном |PnL|, а не «лоты / equity»
}

export interface AccountAllocation {
  id: string;
  label: string;
  equity: number;
  share: number;
  positions: number;
  status: string;
}

export interface PortfolioAlert {
  id: string;
  severity: 'critical' | 'warning' | 'info';
  title: string;
  detail: string;
}

export interface RecentTrade {
  ts: string;
  symbol: string;
  side: string;
  qty: number;
  price: number;
  account: string;
  status: string;
  clientId: string;
}

const num = (value: unknown): number => {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
};
const str = (value: unknown): string => (value == null ? '' : String(value));

export function fundedSummary(analytics: Analytics | undefined, robots: Robot[]) {
  const real = analytics?.real ?? [];
  const funded = real.filter((a) => num(a.equity) > 0);
  const equity = funded.reduce((s, a) => s + num(a.equity), 0);
  const pnl = real.flatMap((a) => a.positions).reduce((s, p) => s + num(p.pnl), 0);
  const positions = real.flatMap((a) => a.positions).filter((p) => num(p.qty) !== 0).length;
  const active = robots.filter((r) => r.mode === 'live' && r.status === 'active').length;
  return { funded, unfunded: real.length - funded.length, equity, pnl, positions, active };
}

export function positionRows(analytics: Analytics | undefined): PositionRow[] {
  const rows = (analytics?.real ?? []).flatMap((acc) =>
    (acc.positions ?? [])
      .filter((p) => num(p.qty) !== 0)
      .map((p) => ({ symbol: str(p.symbol), account: acc.label, accountId: acc.id,
        qty: num(p.qty), pnl: num(p.pnl), price: num(p.price),
        avgPrice: num(p.avg_price), dailyPnl: num(p.daily_pnl),
        value: num(p.value), share: 0 })));
  const total = rows.reduce((s, r) => s + Math.abs(r.pnl), 0);
  return rows
    .map((r) => ({ ...r, share: total ? Math.abs(r.pnl) / total * 100 : 0 }))
    .sort((a, b) => Math.abs(b.pnl) - Math.abs(a.pnl));
}

export function allocationRows(analytics: Analytics | undefined): AccountAllocation[] {
  const real = (analytics?.real ?? []).filter((a) => num(a.equity) > 0);
  const total = real.reduce((s, a) => s + num(a.equity), 0);
  return real.map((a) => ({
    id: a.id, label: a.label, equity: num(a.equity),
    share: total ? num(a.equity) / total * 100 : 0,
    positions: (a.positions ?? []).filter((p) => num(p.qty) !== 0).length,
    status: str(a.status),
  })).sort((a, b) => b.equity - a.equity);
}

export function recentTrades(journal: Record<string, unknown>[] | undefined): RecentTrade[] {
  return (journal ?? [])
    .filter((r) => ['filled', 'partial', 'uncertain'].includes(str(r.status)))
    .sort((a, b) => str(b.ts).localeCompare(str(a.ts)))
    .slice(0, 8)
    .map((r) => ({
      ts: str(r.ts), symbol: str(r.symbol), side: str(r.side),
      qty: num(r.qty), price: num(r.price), account: str(r.account),
      status: str(r.status), clientId: str(r.client_id),
    }));
}

export function portfolioAlerts(input: {
  health: Health | undefined;
  runs: Record<string, unknown>[] | undefined;
  journal: Record<string, unknown>[] | undefined;
  analytics: Analytics | undefined;
  robots: Robot[];
  logs?: LogItem[];
}): PortfolioAlert[] {
  const out: PortfolioAlert[] = [];
  const add = (alert: PortfolioAlert) => {
    if (!out.some((a) => a.id === alert.id)) out.push(alert);
  };
  for (const p of input.health?.problems ?? []) {
    add({ id: `health:${p}`, severity: 'critical', title: 'Здоровье системы', detail: p });
  }
  for (const w of input.health?.warnings ?? []) {
    add({ id: `warn:${w}`, severity: 'warning', title: 'Предупреждение', detail: w });
  }
  for (const a of input.analytics?.real ?? []) {
    if (a.status !== 'ok') {
      add({ id: `acc:${a.id}`, severity: 'warning', title: `Счёт ${a.label}`,
        detail: `Брокер недоступен: ${a.status}` });
    }
  }
  for (const r of (input.runs ?? []).filter((x) => x.status === 'failed').slice(0, 5)) {
    add({ id: `run:${str(r.job_id)}:${str(r.slot)}`, severity: 'warning',
      title: `Задание ${str(r.job_id)}`, detail: str(r.detail).slice(0, 160) });
  }
  for (const r of (input.journal ?? []).filter((x) =>
    ['rejected', 'error', 'uncertain'].includes(str(x.status))).slice(0, 5)) {
    add({ id: `order:${str(r.client_id)}`, severity: str(r.status) === 'uncertain' ? 'critical' : 'warning',
      title: `Заявка ${str(r.status)}`, detail: `${str(r.symbol)}: ${str(r.reason).slice(0, 140)}` });
  }
  for (const e of (input.logs ?? []).filter((x) => x.source === 'runner').slice(0, 5)) {
    const d = e.details ?? {};
    add({ id: `runner:${str(d.day)}:${str(d.owner)}:${str(d.status)}:${str(d.reason)}`,
      severity: 'warning', title: `Отказ прогона: ${str(d.status)}`,
      detail: str(d.reason).slice(0, 140) });
  }
  for (const robot of input.robots.filter((r) => r.status === 'paused' || r.status === 'stopping').slice(0, 5)) {
    add({ id: `robot:${robot.id}`, severity: 'info', title: `Робот на паузе: ${robot.id}`,
      detail: str(robot.note || robot.status) });
  }
  return out;
}

/** Прочитанный алерт скрываем, только если текст не изменился с момента прочтения. */
export function isAlertAcked(alert: PortfolioAlert, acks: AlertAck[]): boolean {
  const hit = acks.find((a) => a.id === alert.id);
  return !!hit && hit.detail === alert.detail;
}
