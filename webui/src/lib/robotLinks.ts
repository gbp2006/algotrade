/** Связки «робот ↔ счёт» для таблиц панели. */

import type { Robot } from './types';

export interface AccountLike {
  id?: string | number | null;
  label?: string | null;
}

/** Имя робота, которое видит пользователь в таблице. */
export const robotLabel = (robot: Robot): string => robot.note || robot.id;

/** Роботы, которые реально торгуют на счёте (статус active). */
export const activeRobotsForAccount = (robots: Robot[], accountId: string): Robot[] =>
  robots.filter((robot) =>
    String(robot.account ?? '') === accountId && robot.status === 'active');

/** Подпись счёта, на котором работает робот. У робота один активный счёт. */
export const accountLabelsForRobot = (robot: Robot, accounts: AccountLike[]): string[] => {
  const id = String(robot.account ?? '');
  if (!id) return [];
  const found = accounts.find((account) =>
    account.id !== null && account.id !== undefined && String(account.id) === id);
  return [String(found?.label || id)];
};

/** Список в ячейке: первые max имён, остальные счётчиком. */
export const formatLinks = (names: string[], max = 3): string => {
  if (!names.length) return '—';
  const head = names.slice(0, max).join(', ');
  return names.length > max ? `${head} +${names.length - max}` : head;
};

export function robotAccountGroups<T extends Robot>(rows: T[], accountLabels: ReadonlyMap<string, string>, query: string) {
  const search = query.trim().toLocaleLowerCase();
  const matches = rows.filter((robot) => [
    robotLabel(robot), robot.id, robot.strategy_name, robot.strategy, robot.instrument,
    robot.account, accountLabels.get(String(robot.account ?? '')),
  ].some((value) => value?.toLocaleLowerCase().includes(search)));
  const groups = new Map<string, T[]>();
  for (const robot of matches) {
    const id = String(robot.account ?? '');
    const group = groups.get(id) ?? [];
    group.push(robot);
    groups.set(id, group);
  }
  const accountGroups = Array.from(groups).sort(([a], [b]) =>
    Number(!a) - Number(!b) || (accountLabels.get(a) || a).localeCompare(accountLabels.get(b) || b, 'ru'));
  return { matches, accountGroups, searching: search.length > 0 };
}
