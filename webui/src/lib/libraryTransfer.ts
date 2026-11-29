/* Чистый разбор файла идей Библиотеки и скачивание экспорта. */

import type { LibraryBundle } from './types';

export const IDEA_FORMAT = 'algo-ideas';
export const IDEA_VERSION = 1;

export interface IdeaPreviewItem {
  id: string;
  name: string;
  specId: string;
  conflict: boolean;
}

export interface IdeaPreview {
  bundle: LibraryBundle | null;
  items: IdeaPreviewItem[];
  descriptions: number;
  errors: string[];
}

export function parseIdeaFile(text: string, existingIds: string[]): IdeaPreview {
  const out: IdeaPreview = { bundle: null, items: [], descriptions: 0, errors: [] };
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    out.errors.push('некорректный JSON');
    return out;
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    out.errors.push('ожидался JSON-объект');
    return out;
  }
  const data = parsed as Record<string, unknown>;
  if (data.format !== IDEA_FORMAT) out.errors.push(`ожидался формат ${IDEA_FORMAT}`);
  if (data.version !== IDEA_VERSION) out.errors.push(`ожидалась версия ${IDEA_VERSION}`);
  if (out.errors.length) return out;

  const specs = Array.isArray(data.specs) ? data.specs : null;
  const templates = Array.isArray(data.templates) ? data.templates : null;
  if (!specs || !templates) {
    out.errors.push('specs и templates должны быть списками');
    return out;
  }
  for (const [index, row] of specs.entries()) {
    if (!row || typeof row !== 'object') {
      out.errors.push(`описание ${index + 1}: ожидался объект`);
      continue;
    }
    const item = row as Record<string, unknown>;
    if (typeof item.id !== 'string' || !item.id) {
      out.errors.push(`описание ${index + 1}: нет id`);
      continue;
    }
    out.descriptions += 1;
  }

  const known = new Set(existingIds);
  for (const [index, row] of templates.entries()) {
    if (!row || typeof row !== 'object') {
      out.errors.push(`шаблон ${index + 1}: ожидался объект`);
      continue;
    }
    const item = row as Record<string, unknown>;
    if (typeof item.name !== 'string' || !item.name.trim()) {
      out.errors.push(`шаблон ${index + 1}: нет названия`);
      continue;
    }
    if (typeof item.spec_id !== 'string' || !item.spec_id) {
      out.errors.push(`шаблон ${index + 1}: нет алгоритма`);
      continue;
    }
    const id = typeof item.id === 'string' ? item.id : '';
    out.items.push({
      id, name: item.name, specId: item.spec_id,
      conflict: Boolean(id && known.has(id)),
    });
  }
  out.bundle = parsed as LibraryBundle;
  return out;
}

export function downloadIdeaFile(bundle: LibraryBundle): void {
  const day = new Date().toISOString().slice(0, 10);
  const url = URL.createObjectURL(new Blob([JSON.stringify(bundle, null, 2)],
    { type: 'application/json;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `algo-ideas-${day}.json`;
  link.click();
  URL.revokeObjectURL(url);
}
