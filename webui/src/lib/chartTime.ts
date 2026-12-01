const periodMinutes: Record<string, number> = { M1: 1, M5: 5, M15: 15, M30: 30, H1: 60, D: 1440 };
const moscowOffset = 3 * 3600_000;

export function executionBarTime(
  timestamp: string, period: string, available: ReadonlySet<number>,
): number | null {
  const minutes = periodMinutes[period];
  if (!minutes || !/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}/.test(timestamp)) return null;
  const iso = timestamp.replace(' ', 'T');
  const local = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(iso) ? iso : iso + '+03:00';
  const time = Date.parse(local);
  if (!Number.isFinite(time)) return null;
  // На оси графика время открытия МСК представлено как UTC без смещения.
  const interval = minutes * 60_000;
  const start = Math.floor((time + moscowOffset) / interval) * interval;
  return available.has(start) ? start : null;
}
