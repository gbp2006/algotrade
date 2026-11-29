/* Поиск по строкам таблицы (DataTable, вкладки «Счета» и «Мои роботы»).
   Вынесено из компонента, чтобы покрыть тестом: рекурсивный обход строки
   вместо `Object.values(row).join(' ')` (тот не видел вложенные объекты и
   падал на них как «[object Object]»). */

const MAX_DEPTH = 3;

const textOf = (value: unknown, depth: number, seen: WeakSet<object>): string => {
  if (value === null || value === undefined) return '';
  if (typeof value !== 'object') return String(value);
  if (depth <= 0) return '';
  const object = value as object;
  if (seen.has(object)) return '';
  seen.add(object);
  const parts = Array.isArray(value)
    ? value.map((item) => textOf(item, depth - 1, seen))
    : Object.values(value as Record<string, unknown>)
      .map((item) => textOf(item, depth - 1, seen));
  seen.delete(object);
  return parts.filter(Boolean).join(' ');
};

/** Всё текстовое содержимое строки одним регистронезависимым поиском. */
export const rowText = (row: unknown): string => textOf(row, MAX_DEPTH, new WeakSet());

/** Подходит ли строка под запрос. Пустой запрос пропускает все строки. */
export const rowMatches = (row: unknown, query: string): boolean => {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  return rowText(row).toLowerCase().includes(needle);
};

/** Скалярное значение поля таблицы: объекты и пустые значения не фильтруем. */
export const filterValue = (value: unknown): string => {
  if (value === null || value === undefined) return '';
  if (typeof value === 'object') return '';
  return String(value);
};

/** Уникальные значения колонки для быстрого фильтра, отсортированные по-русски. */
export const columnValues = <T,>(rows: T[], field: string): string[] =>
  [...new Set(rows.map((row) => filterValue((row as Record<string, unknown>)[field])))]
    .filter(Boolean)
    .sort((a, b) => a.localeCompare(b, 'ru', { numeric: true }));

/** Человеческая подпись значения в списке фильтра. */
export const formatFilterValue = (value: string, field: string): string => {
  if (value === 'true') return 'Да';
  if (value === 'false') return 'Нет';
  if (field === 'mode') return value === 'paper' ? 'TEST' : value.toUpperCase();
  return value;
};
