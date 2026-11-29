/* Чистые расчёты информационных панелей панели: полоса KPI «Торговли» и
   сравнение портфеля с депозитом в «Счетах». Тестируются без React/DOM. */

import { money, signed } from './format';

export interface InfoCell {
  label: string;
  value: string;
}

export interface TradeStripInput {
  tradingEnabled: boolean | null;
  activeRobots: number;
  orders: number;
  positions: number;
  fills: number;
  flows: number;
}

/** Четыре числа в полосе, остальное — короткой подстрокой, чтобы не шуметь. */
export function tradeStrip(input: TradeStripInput): { cells: InfoCell[]; sub: string } {
  const trading = input.tradingEnabled === null
    ? 'н/д' : input.tradingEnabled ? 'ВКЛ' : 'ВЫКЛ';
  return {
    cells: [
      { label: 'Торговля', value: trading },
      { label: 'Роботов в бою', value: String(input.activeRobots) },
      { label: 'Заявок в журнале', value: String(input.orders) },
      { label: 'Открытых позиций', value: String(input.positions) },
    ],
    sub: `Сделок в журнале: ${input.fills} · денежных потоков: ${input.flows}`,
  };
}

export interface DepositCompareInput {
  equity: number | null;
  flows: number | null;
  positions: number;
  pnl: number | null;
}

const rub = (value: number | null): string =>
  value === null || !Number.isFinite(value) ? 'н/д' : `${money(value)} ₽`;

const rubDelta = (value: number | null): string =>
  value === null || !Number.isFinite(value) ? 'н/д' : `${signed(value)} ₽`;

/** Сравнение портфеля и денег брокера без бумажного капитала (контур убран 29.11). */
export function depositCompare(input: DepositCompareInput): { cells: InfoCell[]; note: string } {
  return {
    cells: [
      { label: 'Депозит брокера', value: rub(input.equity) },
      { label: 'Пополнения и снятия', value: rubDelta(input.flows) },
      { label: 'Открытых позиций', value: String(input.positions) },
      { label: 'Нереализованный P&L', value: rubDelta(input.pnl) },
    ],
    note: 'Equity — деньги на счёте у брокера; пополнения и снятия приходят из операций. '
      + 'Бумажного капитала в панели нет: учебный контур убран 29.11.',
  };
}
