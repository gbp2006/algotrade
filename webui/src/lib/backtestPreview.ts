/* Отображение быстрого предпросмотра стратегии на истории.
   Расчёт и данные — на сервере (`POST /api/backtest-preview`), здесь только
   подписи и форматирование, поэтому функции чистые и тестируются без DOM. */

export interface BacktestPreviewData {
  ok: boolean;
  reason?: string;
  bars?: number;
  from?: string;
  to?: string;
  trades?: number;
  net_profit?: number | null;
  profit_factor?: number | null;
  max_drawdown?: number | null;
  win_rate?: number | null;
}

export interface PreviewCell {
  label: string;
  value: string;
}

const day = (value?: string): string => (value ? value.slice(0, 10) : '—');

const num = (value: number | null | undefined, digits = 0): string =>
  value === null || value === undefined || !Number.isFinite(value)
    ? 'н/д'
    : value.toLocaleString('ru-RU', {
        minimumFractionDigits: digits, maximumFractionDigits: digits,
      });

/** PF = null значит «нет убыточных сделок», а не «нет данных». */
const profitFactor = (value: number | null | undefined): string => (
  value === null || value === undefined ? '∞' : num(value, 2)
);

export function previewSummary(data: BacktestPreviewData): string {
  if (!data.ok) return `Предпросмотр недоступен: ${data.reason || 'нет данных'}`;
  return `${num(data.trades)} сделок · ${day(data.from)} — ${day(data.to)}`;
}

export function previewCells(data: BacktestPreviewData): PreviewCell[] {
  if (!data.ok) return [];
  return [
    { label: 'Сделок', value: num(data.trades) },
    { label: 'Net', value: `${num(data.net_profit, 2)} ₽` },
    { label: 'PF', value: profitFactor(data.profit_factor) },
    { label: 'Max DD', value: `${num(data.max_drawdown, 2)} ₽` },
    { label: 'Прибыльных', value: data.win_rate == null ? 'н/д' : `${num(data.win_rate, 1)} %` },
    { label: 'Баров', value: num(data.bars) },
  ];
}
