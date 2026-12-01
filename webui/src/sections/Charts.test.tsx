import { expect, it } from 'vitest';
import { chartMarketSymbol } from './Charts';

const registry = [
  { symbol: 'SiZ6@RTSX', last_bar: '2026-12-01 19:45:00' },
  { symbol: 'SiH7@RTSX', last_bar: null },
];

it('uses the registered contract of the robot for the current chart', () => {
  expect(chartMarketSymbol('', '', 'SiZ6@RTSX', registry)).toBe('SiZ6@RTSX');
});

it('keeps the explicit contract when displaying historical candles', () => {
  expect(chartMarketSymbol('SiH7@RTSX', '2026-11-25', 'SiZ6@RTSX', registry)).toBe('SiH7@RTSX');
});

it('leaves historical robot dates and unavailable contracts to the robot candle query', () => {
  expect(chartMarketSymbol('', '2026-11-25', 'SiZ6@RTSX', registry)).toBeUndefined();
  expect(chartMarketSymbol('', '', null, registry)).toBeUndefined();
  expect(chartMarketSymbol('', '', 'SiM7@RTSX', registry)).toBeUndefined();
  expect(chartMarketSymbol('', '', 'SiH7@RTSX', registry)).toBeUndefined();
});
