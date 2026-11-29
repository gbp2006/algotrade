import { describe, expect, it } from 'vitest';
import { columnValues, filterValue, formatFilterValue, rowMatches, rowText } from './tableFilter';

describe('tableFilter', () => {
  it('находит текст по простым полям строки', () => {
    const row = { id: '2115210', label: 'КлФ-2115210', mode: 'LIVE' };
    expect(rowMatches(row, 'клф')).toBe(true);
    expect(rowMatches(row, '2115')).toBe(true);
    expect(rowMatches(row, '  бумага ')).toBe(false);
  });

  it('пустой запрос пропускает все строки', () => {
    expect(rowMatches({ id: 'a' }, '')).toBe(true);
    expect(rowMatches({ id: 'a' }, '   ')).toBe(true);
  });

  it('видит вложенные объекты и массивы, а не «[object Object]»', () => {
    const row = { id: 'paper-1', config: { note: 'Простушка', tags: ['Si', 'тренд'] } };
    expect(rowMatches(row, 'простушка')).toBe(true);
    expect(rowMatches(row, 'тренд')).toBe(true);
    expect(rowMatches(row, '[object object]')).toBe(false);
  });

  it('ищет по строке робота, включая вложенные параметры алгоритма', () => {
    const row = { id: 'paper-1', note: 'Простушка CNY', mode: 'paper',
      params: { regime: 'OnceADay' } };
    expect(rowMatches(row, 'простушка')).toBe(true);
    expect(rowMatches(row, 'cny')).toBe(true);
    expect(rowMatches(row, 'onceaday')).toBe(true);
    expect(rowMatches(row, 'si')).toBe(false);
  });

  it('не зацикливается на ссылках внутри строки', () => {
    const row: Record<string, unknown> = { id: 'loop' };
    row.self = row;
    expect(rowMatches(row, 'loop')).toBe(true);
    expect(rowText(row)).toContain('loop');
  });

  it('null и undefined не ломают поиск', () => {
    expect(rowText({ a: null, b: undefined })).toBe('');
    expect(rowMatches(null, 'x')).toBe(false);
    expect(rowMatches(undefined, '')).toBe(true);
  });

  it('быстрый фильтр собирает уникальные скалярные значения колонки', () => {
    const rows = [
      { mode: 'live', enabled: true, id: '2', meta: { a: 1 } },
      { mode: 'paper', enabled: false, id: '10' },
      { mode: 'live', enabled: true, id: '1' },
      { mode: '', enabled: null, id: '' },
    ];
    expect(columnValues(rows, 'mode')).toEqual(['live', 'paper']);
    expect(columnValues(rows, 'id')).toEqual(['1', '2', '10']);
    expect(columnValues(rows, 'meta')).toEqual([]);
    expect(filterValue({ a: 1 })).toBe('');
  });

  it('подписи значений фильтра человекочитаемы', () => {
    expect(formatFilterValue('true', 'enabled')).toBe('Да');
    expect(formatFilterValue('false', 'enabled')).toBe('Нет');
    expect(formatFilterValue('live', 'mode')).toBe('LIVE');
    expect(formatFilterValue('paper', 'mode')).toBe('TEST');
    expect(formatFilterValue('CNYRUBF@RTSX', 'symbol')).toBe('CNYRUBF@RTSX');
  });
});
