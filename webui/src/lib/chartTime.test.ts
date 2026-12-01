import { describe, expect, it } from 'vitest';
import { chartViewportAnchor, executionBarTime } from './chartTime';

const axis = (date: string) => (Date.parse(date));
const open = axis('2026-11-30T13:55:00Z');

describe('видимый диапазон графика', () => {
  const bars = (...timestamps: number[]) => timestamps.map((timestamp) => ({ timestamp }));
  const previous = bars(10, 20, 30, 40, 50, 60);
  const next = bars(10, 40, 70);

  it('сохраняет правую границу истории при смене длительности свечи', () => {
    expect(chartViewportAnchor(previous, 3, next)).toBe(30);
  });

  it('оставляет график у правого края при просмотре последних свечей', () => {
    expect(chartViewportAnchor(previous, previous.length, next)).toBeUndefined();
  });

  it('открывает конец нового диапазона, когда старая дата за его пределами', () => {
    expect(chartViewportAnchor(previous, 3, bars(40, 70))).toBeUndefined();
    expect(chartViewportAnchor(previous, 3, [])).toBeUndefined();
    expect(chartViewportAnchor([], 0, next)).toBeUndefined();
  });
});

describe('маркер исполнения на графике', () => {
  it('привязывает UTC, явное смещение и локальную запись к одной свече МСК', () => {
    const bars = new Set([open]);
    for (const ts of ['2026-11-30T10:57:10Z', '2026-11-30T13:57:10+03:00', '2026-11-30 13:57:10']) {
      expect(executionBarTime(ts, 'M5', bars)).toBe(open);
    }
  });

  it('не переносит исполнение на предыдущую свечу при пропуске данных', () => {
    expect(executionBarTime('2026-11-30T11:00:00Z', 'M5', new Set([open]))).toBeNull();
    expect(executionBarTime('2026-11-30', 'M5', new Set([open]))).toBeNull();
  });

  it('относит исполнение после полуночи МСК к следующей дневной свече', () => {
    const nextDay = axis('2026-12-01T00:00:00Z');
    expect(executionBarTime('2026-11-30T21:05:00Z', 'D', new Set([nextDay]))).toBe(nextDay);
  });
});
