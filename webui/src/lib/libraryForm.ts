/* Чистые преобразования формы шаблона робота. Тестируются без React/DOM. */

import type { RobotTemplate } from './types';

export type Scalar = string | number | boolean;

export interface Draft {
  id?: string;
  version?: number;
  spec_id: string;
  name: string;
  description: string;
  instrument: string;
  params: Record<string, Scalar>;
  mode: 'paper' | 'live';
  pricing: string;
  capital: string;
  exposure: string;
  max_qty: string;
  trade_on_expiry: boolean;
  times: string;
  weekdays: string;
  schedule_enabled: boolean;
}

export const emptyDraft = (): Draft => ({
  spec_id: '', name: '', description: '', instrument: 'CNY', params: {},
  mode: 'paper', pricing: '', capital: '', exposure: '', max_qty: '',
  trade_on_expiry: false, times: '', weekdays: '', schedule_enabled: false,
});

export const strList = (value: string): string[] =>
  value.split(',').map((x) => x.trim()).filter(Boolean);

export const numOrNull = (value: string): number | null =>
  value.trim() === '' ? null : Number(value);

export function draftFromTemplate(t: RobotTemplate): Draft {
  const schedule = t.schedule ?? {};
  return {
    id: t.id, version: t.version, spec_id: t.spec_id, name: t.name,
    description: t.description ?? '', instrument: t.instrument,
    params: { ...(t.params ?? {}) }, mode: t.mode,
    pricing: t.pricing ?? '', capital: t.capital == null ? '' : String(t.capital),
    exposure: t.exposure == null ? '' : String(t.exposure),
    max_qty: t.max_qty == null ? '' : String(t.max_qty),
    trade_on_expiry: !!t.trade_on_expiry,
    times: Array.isArray(schedule.times) ? (schedule.times as string[]).join(', ') : '',
    weekdays: Array.isArray(schedule.weekdays) ? (schedule.weekdays as number[]).join(', ') : '',
    schedule_enabled: !!schedule.enabled,
  };
}

export function draftToPayload(d: Draft): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    name: d.name, description: d.description,
    instrument: d.instrument, params: d.params,
    mode: d.mode, pricing: d.pricing || null,
    capital: numOrNull(d.capital), exposure: numOrNull(d.exposure),
    max_qty: numOrNull(d.max_qty), trade_on_expiry: d.trade_on_expiry,
    schedule: {
      times: strList(d.times),
      weekdays: strList(d.weekdays).map(Number).filter((n) => n >= 0 && n <= 6),
      enabled: d.schedule_enabled, interval_min: null,
      hours_from: null, hours_to: null, timeout: 1800, stop_aware: true,
    },
  };
  if (!d.id) payload.spec_id = d.spec_id;
  else payload.version = d.version;
  return payload;
}
