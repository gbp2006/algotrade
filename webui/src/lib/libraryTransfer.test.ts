import { describe, expect, it } from 'vitest';
import { parseIdeaFile } from './libraryTransfer';

const valid = {
  format: 'algo-ideas', version: 1,
  specs: [{ id: 'prostushka', description: 'Идея' }],
  templates: [
    { id: 'prostushka-master', spec_id: 'prostushka', name: 'Мастер' },
    { id: 'another', spec_id: 'univers', name: 'Универсалка' },
  ],
};

describe('parseIdeaFile', () => {
  it('показывает шаблоны, конфликты и число описаний', () => {
    const result = parseIdeaFile(JSON.stringify(valid), ['prostushka-master']);
    expect(result.errors).toEqual([]);
    expect(result.bundle).not.toBeNull();
    expect(result.descriptions).toBe(1);
    expect(result.items).toEqual([
      { id: 'prostushka-master', name: 'Мастер', specId: 'prostushka', conflict: true },
      { id: 'another', name: 'Универсалка', specId: 'univers', conflict: false },
    ]);
  });

  it('отвергает битый формат и версию', () => {
    const result = parseIdeaFile(JSON.stringify({ format: 'other', version: 2 }), []);
    expect(result.bundle).toBeNull();
    expect(result.errors).toHaveLength(2);
  });

  it('некорректный JSON не падает', () => {
    const result = parseIdeaFile('{', []);
    expect(result.bundle).toBeNull();
    expect(result.errors).toEqual(['некорректный JSON']);
  });

  it('плохие строки пропускает, но файл остаётся пригодным', () => {
    const result = parseIdeaFile(JSON.stringify({
      ...valid,
      templates: [{ spec_id: 'prostushka', name: '' }, valid.templates[0]],
    }), []);
    expect(result.bundle).not.toBeNull();
    expect(result.items).toHaveLength(1);
    expect(result.errors).toHaveLength(1);
  });
});
