import type { Health } from './types';

export function connectionStatus(health: Health | undefined, failed: boolean) {
  if (failed) return { label: 'Нет связи с панелью', color: 'text-loss' };
  if (!health) return { label: 'Проверяем связь', color: 'text-muted' };
  if (health.problems?.length) return { label: 'Сбой панели', color: 'text-loss' };
  if (health.warnings?.length) return { label: 'Есть предупреждения', color: 'text-warn' };
  return { label: 'Связь в норме', color: 'text-gain' };
}
