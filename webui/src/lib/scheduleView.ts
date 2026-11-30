export function scheduleTime(job: Record<string, unknown>): string {
  const parts: string[] = [];
  if (Array.isArray(job.times) && job.times.length) parts.push(job.times.join(', '));
  if (typeof job.interval_min === 'number' && job.interval_min > 0) {
    const from = job.hours_from;
    const to = job.hours_to;
    const window = typeof from === 'number' && typeof to === 'number'
      ? ` (${String(from).padStart(2, '0')}:00–${String(to).padStart(2, '0')}:59)`
      : '';
    parts.push(`Интервал ${job.interval_min} мин${window}`);
  }
  return parts.join(' · ') || '—';
}

const runLabels = new Map([
  ['claimed', 'Принят к запуску'],
  ['ok', 'Завершён'],
  ['skipped', 'Пропущен'],
  ['failed', 'Ошибка'],
  ['log_only', 'Только журнал'],
]);

export function scheduleRunStatus(status: unknown): string {
  const code = String(status ?? '');
  return runLabels.get(code) ?? (code || '—');
}
