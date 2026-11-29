import { describe, expect, it } from 'vitest';
import { renamePayload, validateRename } from './renameForm';

const base = { oldId: 'prostushka-test-1', newId: 'prostushka-baza-klf-2102993',
  note: 'Простушка база · КлФ-2102993', version: 3 };

describe('форма переименования робота', () => {
  it('пропускает корректный ID и собирает payload с версией', () => {
    expect(validateRename(base)).toBeNull();
    expect(renamePayload(base)).toEqual({
      version: 3, new_id: 'prostushka-baza-klf-2102993',
      note: 'Простушка база · КлФ-2102993',
    });
  });

  it('не даёт пустой, одинаковый или некорректный ID', () => {
    expect(validateRename({ ...base, newId: '' })).toContain('новый ID');
    expect(validateRename({ ...base, newId: base.oldId })).toContain('не изменился');
    expect(validateRename({ ...base, newId: 'КлФ-2102993' })).toContain('латиница');
    expect(validateRename({ ...base, newId: 'имеет пробел' })).toContain('латиница');
  });
});
