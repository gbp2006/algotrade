import { describe, expect, it } from 'vitest';
import type { Analytics, Robot } from './types';
import {
  allocationRows, fundedSummary, isAlertAcked, portfolioAlerts, positionRows,
  recentTrades,
} from './portfolioView';

const analytics = {
  real: [
    { id: '1', label: 'Финансированный', mode: 'live', status: 'ok', equity: 100000,
      positions: [{ symbol: 'CNY', qty: 2, pnl: 1000, price: 12.338,
        avg_price: 12.2, daily_pnl: 50, value: 24676 }] },
    { id: '2', label: 'Пустой', mode: 'live', status: 'ok', equity: 0,
      positions: [{ symbol: 'FMMM', qty: 0, pnl: 0 }] },
  ],
  virtual: [],
} as unknown as Analytics;

const robot = (id: string, status: string) => ({ id, status, mode: 'live' }) as Robot;

describe('portfolioView', () => {
  it('counts only funded accounts and live robots', () => {
    const s = fundedSummary(analytics, [robot('a', 'active'), robot('b', 'paused')]);
    expect(s.equity).toBe(100000);
    expect(s.unfunded).toBe(1);
    expect(s.pnl).toBe(1000);
    expect(s.positions).toBe(1);
    expect(s.active).toBe(1);
  });

  it('computes share from pnl, not from lots, and keeps broker prices', () => {
    const row = positionRows(analytics)[0];
    expect(row?.share).toBe(100);
    expect(row?.price).toBe(12.338);
    expect(row?.avgPrice).toBe(12.2);
    expect(row?.dailyPnl).toBe(50);
    expect(row?.value).toBe(24676);
    const allocation = allocationRows(analytics);
    expect(allocation).toHaveLength(1);
    expect(allocation[0]?.share).toBe(100);
  });

  it('extracts recent filled trades from the live journal', () => {
    const trades = recentTrades([
      { ts: '2026-11-30 13:50:08', status: 'filled', symbol: 'CNY',
        side: 'buy', qty: 2, price: 12.338, account: '1', client_id: 'cid-1' },
      { ts: '2026-11-30 12:00:00', status: 'sent', symbol: 'CNY',
        side: 'sell', qty: 1, price: 12.3 },
    ]);
    expect(trades).toHaveLength(1);
    expect(trades[0]?.clientId).toBe('cid-1');
    expect(trades[0]?.qty).toBe(2);
  });

  it('collects alerts from health, runs, accounts and journal', () => {
    const alerts = portfolioAlerts({
      health: { problems: ['нет данных'], warnings: ['котировка устарела'] },
      runs: [{ job_id: 'inst:x:schedule', slot: '2026-11-30 10:05',
        status: 'failed', detail: 'exit 1' }],
      journal: [{ status: 'rejected', client_id: 'cid-2',
        symbol: 'CNY', reason: 'лимит' }],
      analytics,
      robots: [robot('b', 'paused')],
      logs: [{ ts: '2026-11-30 11:00:00', source: 'runner', text: 'x',
        details: { day: '2026-11-30', owner: 'r1', status: 'no_service_key',
          reason: 'нет ключа для баров' } }],
    });
    const titles = alerts.map((a) => a.title);
    expect(titles).toContain('Здоровье системы');
    expect(titles).toContain('Предупреждение');
    expect(titles.some((t) => t.includes('inst:x:schedule'))).toBe(true);
    expect(titles).toContain('Заявка rejected');
    expect(titles.some((t) => t.includes('Робот на паузе'))).toBe(true);
    expect(titles.some((t) => t.includes('Отказ прогона'))).toBe(true);
  });

  it('hides an acknowledged alert until its text changes', () => {
    const alert = { id: 'acc:1', severity: 'warning' as const,
      title: 'Счёт', detail: 'Брокер недоступен' };
    const acks = [{ id: 'acc:1', detail: 'Брокер недоступен',
      at: '2026-11-30T12:00:00' }];
    expect(isAlertAcked(alert, acks)).toBe(true);
    expect(isAlertAcked({ ...alert, detail: 'другая ошибка' }, acks)).toBe(false);
    expect(isAlertAcked({ ...alert, id: 'acc:2' }, acks)).toBe(false);
  });
});
