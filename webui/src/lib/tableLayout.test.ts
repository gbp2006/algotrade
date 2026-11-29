import { describe, expect, it } from 'vitest';
import { TABLE_MAX_HEIGHT } from './tableLayout';

describe('tableLayout', () => {
  it('таблицы тянутся почти на весь экран', () => {
    expect(TABLE_MAX_HEIGHT).toContain('100vh');
    expect(TABLE_MAX_HEIGHT).toContain('240px');
  });
});
