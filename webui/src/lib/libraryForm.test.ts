import { describe, expect, it } from 'vitest';
import { draftFromTemplate, draftToPayload, emptyDraft } from './libraryForm';
import type { RobotTemplate } from './types';

const template: RobotTemplate = {
  id: 'prostushka-master', spec_id: 'prostushka', name: 'Простушка',
  instrument: 'CNY', description: 'Идея: тренд', params: { ma_window: 200 },
  mode: 'paper', pricing: 'marketable', capital: 300000, exposure: 2,
  max_qty: 5, trade_on_expiry: true,
  schedule: { times: ['13:50', '10:20'], weekdays: [0, 1, 2], enabled: true },
  version: 3,
};

describe('форма шаблона робота', () => {
  it('переносит все входные настройки из шаблона в форму', () => {
    const draft = draftFromTemplate(template);
    expect(draft).toMatchObject({
      id: 'prostushka-master', version: 3, description: 'Идея: тренд',
      pricing: 'marketable', capital: '300000', exposure: '2', max_qty: '5',
      trade_on_expiry: true, times: '13:50, 10:20', weekdays: '0, 1, 2',
      schedule_enabled: true,
    });
  });

  it('собирает payload с версией для правки и без spec_id для нового шаблона', () => {
    const edit = draftToPayload(draftFromTemplate(template));
    expect(edit.version).toBe(3);
    expect(edit.spec_id).toBeUndefined();
    expect(edit.schedule).toMatchObject({ times: ['13:50', '10:20'],
      weekdays: [0, 1, 2], enabled: true });

    const create = draftToPayload({ ...emptyDraft(), spec_id: 'donchian',
      name: 'Donchian', times: '09:00', weekdays: '0, 9' });
    expect(create.spec_id).toBe('donchian');
    expect(create.version).toBeUndefined();
    expect(create.schedule).toMatchObject({ times: ['09:00'], weekdays: [0] });
    expect(create.capital).toBeNull();
  });
});
