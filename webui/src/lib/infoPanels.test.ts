import { describe, expect, it } from 'vitest';
import { depositCompare, tradeStrip } from './infoPanels';

describe('tradeStrip', () => {
  it('показывает четыре числа и подстроку', () => {
    const result = tradeStrip({
      tradingEnabled: true, activeRobots: 17, orders: 42,
      positions: 3, fills: 11, flows: 4,
    });
    expect(result.cells).toEqual([
      { label: 'Торговля', value: 'ВКЛ' },
      { label: 'Роботов в бою', value: '17' },
      { label: 'Заявок в журнале', value: '42' },
      { label: 'Открытых позиций', value: '3' },
    ]);
    expect(result.sub).toBe('Сделок в журнале: 11 · денежных потоков: 4');
  });

  it('выключенную и неизвестную торговлю не путает', () => {
    const base = { activeRobots: 0, orders: 0, positions: 0, fills: 0, flows: 0 };
    expect(tradeStrip({ ...base, tradingEnabled: false }).cells[0]?.value).toBe('ВЫКЛ');
    expect(tradeStrip({ ...base, tradingEnabled: null }).cells[0]?.value).toBe('н/д');
  });
});

describe('depositCompare', () => {
  it('сравнивает деньги брокера и операции, не смешивая с бумагой', () => {
    const result = depositCompare({
      equity: 1234567, flows: -100000, positions: 5, pnl: 2345.6,
    });
    // toLocaleString('ru-RU') ставит неразрывный пробел — сравниваем обычным.
    expect(result.cells.map((cell) => cell.value.replace(/\u00a0/g, ' '))).toEqual([
      '1 234 567 ₽', '−100 000 ₽', '5', '+2 346 ₽',
    ]);
    expect(result.note).toContain('Бумажного капитала в панели нет');
  });

  it('отсутствующие данные показывает как н/д', () => {
    const result = depositCompare({ equity: null, flows: null, positions: 0, pnl: null });
    expect(result.cells.map((cell) => cell.value)).toEqual([
      'н/д', 'н/д', '0', 'н/д',
    ]);
  });
});
