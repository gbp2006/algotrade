/** Проверка и сборка payload для безопасного переименования робота. */

export interface RenameDraft {
  oldId: string;
  newId: string;
  note: string;
  version: number;
  description?: string;
}

const ID_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;

/** Вернуть текст ошибки или null, если форму можно отправлять. */
export const validateRename = (draft: RenameDraft): string | null => {
  const next = draft.newId.trim();
  if (!next) return 'Укажите новый ID';
  if (!ID_RE.test(next)) return 'ID: латиница, цифры, «-» и «_», до 64 символов';
  if (next === draft.oldId) return 'ID не изменился';
  return null;
};

/** Payload для PATCH /api/instances/{oldId}: сервер сам переносит ссылки. */
export const renamePayload = (draft: RenameDraft): Record<string, unknown> => ({
  version: draft.version,
  new_id: draft.newId.trim(),
  note: draft.note.trim(),
  ...(draft.description === undefined ? {} : { description: draft.description }),
});
