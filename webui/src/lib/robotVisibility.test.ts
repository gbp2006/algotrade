import { describe, expect, it } from 'vitest';
import type { Robot } from './types';
import { visibleRobots } from './robotVisibility';

const robot = (id: string, mode: string) => ({ id, mode }) as Robot;

describe('robotVisibility', () => {
  it('shows all robots in «Все» and only live in «Боевые»', () => {
    const list = [robot('a', 'live'), robot('b', 'paper')];
    expect(visibleRobots(list, 'ALL').map((r) => r.id)).toEqual(['a', 'b']);
    expect(visibleRobots(list, 'LIVE').map((r) => r.id)).toEqual(['a']);
  });

  it('handles undefined and stale TEST mode', () => {
    expect(visibleRobots(undefined, 'ALL')).toEqual([]);
    expect(visibleRobots([robot('a', 'live')], 'TEST').map((r) => r.id)).toEqual(['a']);
  });
});
