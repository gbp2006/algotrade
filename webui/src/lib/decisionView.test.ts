import { describe, expect, it } from 'vitest';
import { decisionInputs, decisionLabel } from './decisionView';

describe('decisionView', () => {
  it('shows status, params version and order link', () => {
    const text = decisionLabel({
      signal: 1, price: 12.345, status: 'sent',
      params_version: 4, client_id: 'prostushka:2026-11-30:13:50:buy:2',
    });
    expect(text).toContain('сигнал 1');
    expect(text).toContain('v4');
    expect(text).toContain('sent');
    expect(text).toContain('prostushka:2…');
  });

  it('reads structured signal inputs and ignores broken json', () => {
    expect(decisionInputs({ inputs_json: '{"ma":12.336,"close":12.345}' }))
      .toBe('ma=12.336 · close=12.345');
    expect(decisionInputs({ inputs_json: '{oops' })).toBe('');
    expect(decisionInputs({})).toBe('');
  });
});
