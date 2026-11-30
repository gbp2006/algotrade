import { describe, expect, it } from 'vitest';
import { scheduleRunStatus, scheduleTime } from './scheduleView';

describe('schedule view', () => {
  it('shows fixed times from the scheduler API in their configured order', () => {
    expect(scheduleTime({ times: ['23:00', '10:05'] })).toBe('23:00, 10:05');
  });

  it('shows intervals with or without a time window', () => {
    expect(scheduleTime({ times: [], interval_min: 10, hours_from: 9, hours_to: 23 }))
      .toBe('Интервал 10 мин (09:00–23:59)');
    expect(scheduleTime({ times: [], interval_min: 5 })).toBe('Интервал 5 мин');
    expect(scheduleTime({ times: [] })).toBe('—');
  });

  it('labels failed and skipped runs and preserves unknown statuses', () => {
    expect(scheduleRunStatus('failed')).toBe('Ошибка');
    expect(scheduleRunStatus('skipped')).toBe('Пропущен');
    expect(scheduleRunStatus('future_status')).toBe('future_status');
  });
});
