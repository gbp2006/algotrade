// Единый фильтр роботов панели: бумажного контура больше нет, поэтому
// режим TEST/PAPER больше не существует — только «Все» и «Боевые».

import type { Robot } from './types';

export function visibleRobots(robots: Robot[] | undefined, mode: string): Robot[] {
  const list = robots ?? [];
  return mode === 'LIVE' ? list.filter((robot) => robot.mode === 'live') : list;
}
