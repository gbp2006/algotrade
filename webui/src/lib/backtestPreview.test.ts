import { describe, expect, it } from 'vitest';
import { previewCells, previewSummary } from './backtestPreview';

describe('backtestPreview', () => {
  it('собирает сводку успешного предпросмотра', () => {
    const data = {
      ok: true, bars: 1440, from: '2026-11-01T10:00:00', to: '2026-11-30T23:55:00',
      trades: 12, net_profit: 1234.56, profit_factor: 1.432,
      max_drawdown: -560.5, win_rate: 58.333,
    };
    expect(previewSummary(data)).toBe('12 сделок · 2026-11-01 — 2026-11-30');
    const cells = previewCells(data);
    expect(cells.find((c) => c.label === 'PF')?.value).toBe('1,43');
    expect(cells.find((c) => c.label === 'Max DD')?.value).toContain('560,50 ₽');
    expect(cells.find((c) => c.label === 'Прибыльных')?.value).toBe('58,3 %');
  });

  it('показывает причину отказа и не рисует метрики', () => {
    const data = { ok: false, reason: 'нет данных M5 для RTS' };
    expect(previewSummary(data)).toBe('Предпросмотр недоступен: нет данных M5 для RTS');
    expect(previewCells(data)).toEqual([]);
  });

  it('бесконечный PF без убытков показывает как ∞, пропуски — н/д', () => {
    const cells = previewCells({ ok: true, trades: 1, profit_factor: null, net_profit: null });
    expect(cells.find((c) => c.label === 'PF')?.value).toBe('∞');
    expect(cells.find((c) => c.label === 'Net')?.value).toBe('н/д ₽');
    expect(cells.find((c) => c.label === 'Прибыльных')?.value).toBe('н/д');
  });
});
