import { describe, expect, it } from 'vitest';
import { connectionStatus } from './connectionStatus';

describe('состояние связи панели', () => {
  it('показывает первое подключение, предупреждение и нормальное состояние', () => {
    expect(connectionStatus(undefined, false).label).toBe('Проверяем связь');
    expect(connectionStatus({ warnings: ['Снимок устарел'] }, false).label).toBe('Есть предупреждения');
    expect(connectionStatus({}, false).label).toBe('Связь в норме');
  });

  it('отдаёт приоритет сбою и потере связи, даже если есть прошлый ответ', () => {
    const health = { problems: ['Планировщик'], warnings: ['Снимок устарел'] };
    expect(connectionStatus(health, false).label).toBe('Сбой панели');
    expect(connectionStatus(health, true).label).toBe('Нет связи с панелью');
  });
});
