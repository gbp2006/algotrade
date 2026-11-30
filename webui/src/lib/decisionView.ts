// Человекочитаемое представление журнала решений робота.
// API отдаёт все поля строки БД; панель показывает статус, версию параметров,
// привязку к заявке и снимок входных данных сигнала.

export type DecisionRow = Record<string, unknown>;

export function decisionLabel(row: DecisionRow): string {
  const status = String(row.status || 'noop');
  const version = row.params_version == null ? '' : ` · v${row.params_version}`;
  const client = String(row.client_id || '');
  const link = client ? ` · ${client.slice(0, 12)}${client.length > 12 ? '…' : ''}` : '';
  return `сигнал ${row.signal ?? ''} · ${row.price ?? ''}${version} · ${status}${link}`;
}

export function decisionInputs(row: DecisionRow): string {
  const raw = String(row.inputs_json || '');
  if (!raw) return '';
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object') return '';
    return Object.entries(parsed)
      .map(([key, value]) => `${key}=${typeof value === 'object' ? JSON.stringify(value) : String(value)}`)
      .join(' · ');
  } catch {
    return '';
  }
}
