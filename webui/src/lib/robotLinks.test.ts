import { describe, expect, it } from 'vitest';
import { accountLabelsForRobot, activeRobotsForAccount, formatLinks, robotAccountGroups, robotLabel } from './robotLinks';
import type { Robot } from './types';

const robot = (id: string, account: string, status = 'active', note = ''): Robot => ({
  id, spec_id: 'prostushka', strategy: '', note, instrument: 'CNY',
  mode: 'live', status, account,
});

describe('связки робот ↔ счёт', () => {
  it('берёт только активных роботов счёта и их отображаемые имена', () => {
    const list = [robot('r1', '2112993', 'active', 'База'),
      robot('r2', '2112993', 'paused', 'Фонд'), robot('r3', '2115221')];
    expect(activeRobotsForAccount(list, '2112993').map(robotLabel)).toEqual(['База']);
    expect(activeRobotsForAccount(list, 'нет')).toEqual([]);
  });

  it('показывает подпись счёта робота и укорачивает длинный список', () => {
    expect(accountLabelsForRobot(robot('r1', '2102993'),
      [{ id: '2102993', label: 'КлФ-2102993' }])).toEqual(['КлФ-2102993']);
    expect(accountLabelsForRobot(robot('r1', ''), [])).toEqual([]);
    expect(formatLinks([])).toBe('—');
    expect(formatLinks(['a', 'b', 'c', 'd'])).toBe('a, b, c +1');
  });
});

it('группирует по идентификатору, помещает непривязанных в конец и ищет по названию счёта', () => {
  const rows = [robot('r1', ''), robot('r2', '20'), robot('r3', '10'), robot('r4', '10')];
  const labels = new Map([['10', 'Альфа'], ['20', 'Бета']]);
  expect(robotAccountGroups(rows, labels, '').accountGroups.map(([id, robots]) =>
    [id, robots.map((item) => item.id)])).toEqual([
    ['10', ['r3', 'r4']], ['20', ['r2']], ['', ['r1']],
  ]);
  expect(robotAccountGroups(rows, labels, ' АЛЬФА ').matches.map((item) => item.id)).toEqual(['r3', 'r4']);
  labels.set('20', 'Альфа');
  expect(robotAccountGroups(rows, labels, 'Альфа').accountGroups).toHaveLength(2);
});
