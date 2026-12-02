import type {
  AlertAckState, Analytics, CashFlowRow, EquityResponse, Health,
  InstanceEvent, LibraryBundle, LibraryImportResult, LogItem, ParamVersion, Robot,
  RobotTemplate, RuntimeState, Spec, TradeExecution,
} from './types';
import type { BacktestPreviewData } from './backtestPreview';

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
    this.name = 'ApiError';
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  });
  if (!response.ok) {
    const text = await response.text().catch(() => '');
    let message = text || response.statusText;
    // FastAPI отдаёт {"detail":"..."} — в панели показываем сам текст ошибки,
    // а не сырой JSON (например, «Счёт ... уже добавлен» вместо 500).
    try {
      const parsed = JSON.parse(text) as { detail?: unknown };
      if (typeof parsed.detail === 'string') message = parsed.detail;
    } catch { /* не JSON — оставляем ответ как есть */ }
    throw new ApiError(response.status, message.slice(0, 300));
  }
  return (await response.json()) as T;
}

export const get = <T>(path: string): Promise<T> => request<T>(path);
export const post = <T>(path: string, body: unknown): Promise<T> =>
  request<T>(path, { method: 'POST', body: JSON.stringify(body) });
export const put = <T>(path: string, body: unknown): Promise<T> =>
  request<T>(path, { method: 'PUT', body: JSON.stringify(body) });
export const patchRequest = <T>(path: string, body: unknown): Promise<T> =>
  request<T>(path, { method: 'PATCH', body: JSON.stringify(body) });
export const del = <T>(path: string): Promise<T> =>
  request<T>(path, { method: 'DELETE' });

export type CollectionEvent = {
  id: number;
  phase: 'recent' | 'history' | 'rolling' | 'archive';
  range_start: string;
  range_end: string;
  updated_at: string;
  error: string | null;
  failures: number;
  inserted: number;
  corrected: number;
  resolved_at: string | null;
};

export type CashFlowPreview = {
  account_id: string;
  flow: { type: string; amount: number; balance_before: number; balance_after: number; key: string };
  free_before: number;
  free_after: number;
  impact: { robot_id: string; name: string; old_lots: number; new_lots: number; delta_lots: number }[];
  validation: { errors: string[]; warnings: string[] };
  valid: boolean;
  requires_confirmation: boolean;
};

export type MarketSchedule = {
  checked_at: string;
  sessions: { type: string; start: string; end: string }[];
};

export const api = {
  marketInstruments: () => get<{
    symbol: string; name: string; history_start: string;
    history_before: string | null; recent_until: string | null;
    recent_error: string | null; history_error: string | null;
    first_bar: string | null; last_bar: string | null;
    rolling_checked_until: string | null; archive_checked_until: string | null;
    collection_events?: CollectionEvent[];
  }[]>('/api/market-instruments'),
  addMarketInstrument: (symbol: string, historyStart: string) =>
    post<{ symbol: string }>('/api/market-instruments', { symbol, history_start: historyStart }),
  marketSchedule: (symbol: string) =>
    get<MarketSchedule>(`/api/market-instruments/schedule?${new URLSearchParams({ symbol })}`),
  marketCandles: (symbol: string, tf: string, days: number, endDate: string) =>
    get<{ candles: [string, number, number, number, number][] }>(
      `/api/market-instruments/candles?${new URLSearchParams({
        symbol, tf, days: String(days), ...(endDate ? { end_date: endDate } : {}),
      })}`,
    ).then((data) => data.candles),
  analytics: () => get<Analytics>('/api/portfolio/analytics'),
  equity: (accountId = '', since = '') => get<EquityResponse>(
    `/api/portfolio/equity?limit=1000${accountId ? `&account_id=${encodeURIComponent(accountId)}` : ''}${since ? `&since=${encodeURIComponent(since)}` : ''}`),
  flows: (accountId = '') => get<{ items: CashFlowRow[] }>(
    `/api/cash-flows?limit=200${accountId ? `&account_id=${encodeURIComponent(accountId)}` : ''}`),
  previewCashFlow: (payload: { instance_id: string; type: string; amount: number; note?: string }) =>
    post<CashFlowPreview>('/api/cash-flows/preview', payload),
  applyCashFlow: (payload: {
    instance_id: string; type: string; amount: number; client_key: string; note?: string;
  }) => post<{ applied: boolean; reason?: string; key?: string }>('/api/cash-flows', payload),
  sync: (payload: Record<string, unknown> = {}) => post<{ items: unknown[]; needs_report: string[] }>('/api/cash-flows/sync', payload),
  createInstance: (payload: Record<string, unknown>) => post<Robot>('/api/instances', payload),
  robot: (id: string) => get<Robot>(`/api/instances/${encodeURIComponent(id)}`),
  instanceAction: (id: string, action: string) =>
    post<Record<string, unknown>>(`/api/instances/${encodeURIComponent(id)}/${action}`, {}),
  tradeControl: (id: string, start: boolean) =>
    post<{ status: string; scheduled: number; timer?: { error?: string } | null }>(
      `/api/instances/${encodeURIComponent(id)}/trade`, { start }),
  updateInstance: (id: string, payload: Record<string, unknown>) =>
    patchRequest<Robot>(`/api/instances/${encodeURIComponent(id)}`, payload),
  renameInstance: (id: string, payload: Record<string, unknown>) =>
    patchRequest<Robot>(`/api/instances/${encodeURIComponent(id)}`, payload),
  instanceHistory: (id: string) =>
    get<InstanceEvent[]>(`/api/instances/${encodeURIComponent(id)}/history`),
  instanceDecisions: (id: string) => get<{ items: Record<string, unknown>[] }>(
    `/api/instances/${encodeURIComponent(id)}/decisions`),
  removeInstance: (id: string) =>
    del<{ deleted: boolean }>(`/api/instances/${encodeURIComponent(id)}`),
  robots: (mode = '') => get<Robot[]>(
    `/api/instances${mode ? `?mode=${encodeURIComponent(mode)}` : ''}`),
  runtime: () => get<RuntimeState[]>('/api/runtime'),
  specs: () => get<Spec[]>('/api/specs'),
  library: () => get<{ specs: Spec[]; templates: RobotTemplate[] }>('/api/library'),
  exportLibrary: () => get<LibraryBundle>('/api/library/export'),
  importLibrary: (payload: {
    bundle: LibraryBundle; mode: 'copy' | 'update'; descriptions: boolean;
  }) => post<LibraryImportResult>('/api/library/import', payload),
  setSpecDescription: (specId: string, description: string) =>
    patchRequest<Spec>(`/api/specs/${encodeURIComponent(specId)}/description`, { description }),
  createTemplate: (payload: Record<string, unknown>) =>
    post<RobotTemplate>('/api/library/templates', payload),
  updateTemplate: (id: string, payload: Record<string, unknown>) =>
    patchRequest<RobotTemplate>(`/api/library/templates/${encodeURIComponent(id)}`, payload),
  deleteTemplate: (id: string) =>
    del<{ deleted: string }>(`/api/library/templates/${encodeURIComponent(id)}`),
  cloneTemplate: (id: string, name: string) =>
    post<RobotTemplate>(`/api/library/templates/${encodeURIComponent(id)}/clone`, { name }),
  deployTemplate: (id: string, accounts: string[]) =>
    post<{ created: Robot[]; errors: string[] }>(
      `/api/library/templates/${encodeURIComponent(id)}/deploy`, { accounts }),
  deployments: (id: string) =>
    get<(Robot & { params_match: boolean })[]>(
      `/api/library/templates/${encodeURIComponent(id)}/deployments`),
  applyTemplate: (id: string, iid: string) =>
    post<Robot>(`/api/library/templates/${encodeURIComponent(id)}/apply/${encodeURIComponent(iid)}`, {}),
  backtestPreview: (payload: {
    spec_id: string; instrument: string;
    params: Record<string, string | number | boolean>; days?: number;
  }) => post<BacktestPreviewData>('/api/backtest-preview', payload),
  instanceVersions: (iid: string) =>
    get<ParamVersion[]>(`/api/instances/${encodeURIComponent(iid)}/versions`),
  restoreVersion: (iid: string, version: number) =>
    post<Robot>(`/api/instances/${encodeURIComponent(iid)}/versions/${version}/restore`, {}),
  logs: (limit = 100) => get<{ items: LogItem[] }>(`/api/logs?limit=${limit}`),
  health: () => get<Health>('/api/health'),
  logout: () => post<{ ok: boolean }>('/api/logout', {}),
  alertAcks: () => get<AlertAckState>('/api/alerts/ack'),
  ackAlerts: (items: { id: string; detail: string }[], active: string[]) =>
    post<AlertAckState>('/api/alerts/ack', { items, active }),
  resetAlertAcks: () => del<{ cleared: number }>('/api/alerts/ack'),
  journal: (limit = 100) => get<Record<string, unknown>[]>(`/api/journal?limit=${limit}`),
  tradeExecutions: (limit = 50) => get<TradeExecution[]>(
    `/api/trades/executions?limit=${limit}`),
  chartExecutions: (symbol: string, config: string, start: string, end: string) =>
    get<Omit<TradeExecution, 'pnl'>[]>(`/api/trades/executions?${new URLSearchParams({ symbol, config, start, end })}`),
  candles: (tf: string, days: number, config: string, endDate: string) => {
    const params = new URLSearchParams({ tf, days: String(days), config, full_date: 'true' });
    if (endDate) params.set('end_date', endDate);
    return get<{ candles: [string, number, number, number, number][]; symbol?: string; error?: string }>(
      `/api/candles?${params}`).then((data) => {
      if (data.error) throw new Error(data.error);
      return data;
    });
  },
  trades: (config = '') => get<{
    config: string;
    trades: { dir: string; in: string; in_px: number; out: string; out_px: number; pnl: number }[];
    open: { dir: string; in: string; in_px: number } | null;
  }>(`/api/trades${config ? `?config=${encodeURIComponent(config)}` : ''}`),
  accounts: () => get<Record<string, unknown>[]>('/api/accounts'),
  createAccount: (payload: Record<string, unknown>) =>
    post<{ id: string }>('/api/accounts', payload),
  updateAccount: (id: string, payload: Record<string, unknown>) =>
    patchRequest<Record<string, unknown>>(`/api/accounts/${encodeURIComponent(id)}`, payload),
  deleteAccount: (id: string) =>
    del<{ deleted: boolean }>(`/api/accounts/${encodeURIComponent(id)}`),
  refreshAccount: (id: string) => post<{
    ok: boolean; equity: number | null; delta: number; error: string;
  }>(`/api/accounts/${encodeURIComponent(id)}/refresh`, {}),
  saveKey: (key_ref: string, secret: string) =>
    post<{ key_ref: string; saved: boolean }>('/api/keys', { key_ref, secret }),
  keys: () => get<{ names: string[] }>('/api/keys'),
  tradingAudit: (limit = 50) => get<{ items: {
    ts: string; action: string; detail: string;
  }[] }>(`/api/trading/audit?limit=${limit}`),
  tradingStatus: () => get<{
    timer_installed: boolean; enabled: boolean; next_run: string | null;
    mode: string;
  }>('/api/trading/status'),
  tradingToggle: (enabled: boolean) => post<{
    timer_installed: boolean; enabled: boolean; next_run: string | null;
    mode: string;
  }>('/api/trading/toggle', { enabled }),

  // Реальная торговля: состояние, заявки.
  liveState: () => get<Record<string, unknown>>('/api/live-state'),
  liveOrders: () => get<Record<string, unknown>[] | { items: Record<string, unknown>[] }>('/api/live-orders'),
  closeAll: (account: string) => post<{
    ok: boolean;
    account: string;
    closed: number;
    items: Record<string, unknown>[];
    skipped: Record<string, unknown>[];
    errors: Record<string, unknown>[];
  }>('/api/positions/close-all', { account }),

  // Фонд денежного рынка.
  mmRebalance: (id: string, regime?: string) => post<Record<string, unknown>>(
    `/api/money-market/${encodeURIComponent(id)}/rebalance`, regime ? { regime } : {}),
  mmClose: (id: string) =>
    post<Record<string, unknown>>(`/api/money-market/${encodeURIComponent(id)}/close`, {}),

  // Справочник инструментов.
  instruments: (search: string, scope = '') => get<Record<string, unknown>[]>(
    `/api/instruments?search=${encodeURIComponent(search)}&limit=40${scope ? `&scope=${encodeURIComponent(scope)}` : ''}`),
  instrumentFavorites: () => get<Record<string, unknown>[]>('/api/instruments/favorites'),
  instrumentFavorite: (symbol: string, note = '') =>
    post<Record<string, unknown>>(
      `/api/instruments/${encodeURIComponent(symbol)}/favorite`, { note }),
  instrumentStats: () => get<Record<string, unknown>>('/api/instruments/stats'),
  instrumentRefresh: () => post<Record<string, unknown>>('/api/instruments/refresh', {}),
  instrumentRefreshLiquid: () =>
    post<Record<string, unknown>>('/api/instruments/refresh-liquid', {}),
  instrumentParams: (symbol: string) =>
    post<Record<string, unknown>>(`/api/instruments/${encodeURIComponent(symbol)}/params`, {}),

  // Планировщик.
  schedulerJobs: () => get<Record<string, unknown>[]>('/api/scheduler/jobs'),
  schedulerCreateJob: (payload: Record<string, unknown>) =>
    post<Record<string, unknown>>('/api/scheduler/jobs', payload),
  schedulerDeleteJob: (id: string) =>
    del<{ deleted: boolean }>(`/api/scheduler/jobs/${encodeURIComponent(id)}`),
  latestJobRun: (id: string) => get<Record<string, unknown>[]>(
    `/api/scheduler/runs?limit=1&job_id=${encodeURIComponent(id)}`),
  schedulerRuns: () => get<Record<string, unknown>[]>('/api/scheduler/runs'),
  schedules: () => get<Record<string, {
    enabled: boolean; times: string[]; weekdays: number[];
  }>>('/api/schedules'),
  schedule: (id: string) => get<Record<string, unknown>>(
    `/api/instances/${encodeURIComponent(id)}/schedule`),
  scheduleSave: (id: string, payload: Record<string, unknown>) =>
    post<Record<string, unknown>>(
      `/api/instances/${encodeURIComponent(id)}/schedule`, payload),

  // Брокеры и ключи.
  brokers: () => get<Record<string, unknown>[]>('/api/brokers'),
  brokerCheck: (name: string) =>
    post<{ ok: boolean; detail: string }>(`/api/brokers/${encodeURIComponent(name)}/check`, {}),
  brokerSchedule: (name: string, month?: string) =>
    get<BrokerScheduleResponse>(
      `/api/brokers/${encodeURIComponent(name)}/schedule${month ? `?month=${encodeURIComponent(month)}` : ''}`),
  brokerScheduleSave: (name: string, payload: {
    weekdays: number[]; start_time: string; end_time: string;
  }) => put<{ broker: string; schedule: BrokerSchedule; robot_conflicts: BrokerRobotConflict[] }>(
    `/api/brokers/${encodeURIComponent(name)}/schedule`, payload),
  brokerCalendarSet: (name: string, day: string, payload: {
    status: 'blocked' | 'allowed'; start_time?: string; end_time?: string; reason?: string;
  }) => put<BrokerCalendarOverride>(
    `/api/brokers/${encodeURIComponent(name)}/calendar/${encodeURIComponent(day)}`, payload),
  brokerCalendarDelete: (name: string, day: string) =>
    del<{ ok: boolean; removed: boolean }>(
      `/api/brokers/${encodeURIComponent(name)}/calendar/${encodeURIComponent(day)}`),
  serviceKey: () => get<Record<string, unknown>>('/api/service-key'),
  setServiceKey: (secret: string) =>
    post<Record<string, unknown>>('/api/service-key', { secret }),
  panelTokens: () => get<{ items: PanelToken[] }>('/api/panel-tokens'),
  createPanelToken: (name: string, days?: number | null) =>
    post<PanelTokenCreated>('/api/panel-tokens', { name, days: days ?? null }),
  revokePanelToken: (id: string) =>
    del<{ ok: boolean; id: string }>(`/api/panel-tokens/${encodeURIComponent(id)}`),
  archive: () => get<Record<string, unknown>[]>('/api/archive'),
  journalBackup: () => post<{ ok: boolean; backup: string }>('/api/journal/backup', {}),
};

export type PanelToken = {
  id: string;
  name: string;
  prefix: string;
  created_at: string;
  expires_at: number | null;
};

export type BrokerSchedule = {
  broker: string;
  weekdays: number[];
  start_time: string;
  end_time: string;
  updated_at?: string;
};

export type BrokerCalendarDay = {
  day: string;
  date_num: number;
  weekday: number;
  allowed: boolean;
  source: 'weekday' | 'weekend' | 'allowed' | 'blocked';
  start_time: string;
  end_time: string;
  reason: string;
  custom_hours: boolean;
};

export type BrokerCalendarOverride = {
  broker: string;
  day: string;
  status: 'blocked' | 'allowed';
  start_time: string;
  end_time: string;
  reason: string;
};

export type BrokerRobotConflict = {
  instance_id: string;
  name: string;
  enabled: boolean;
  issues: string[];
};

export type BrokerScheduleResponse = {
  broker: string;
  schedule: BrokerSchedule;
  calendar: {
    broker: string;
    month: string;
    year: number;
    month_num: number;
    first_weekday: number;
    days: BrokerCalendarDay[];
  };
  overrides: BrokerCalendarOverride[];
  robot_conflicts: BrokerRobotConflict[];
};

export type PanelTokenCreated = PanelToken & { token: string };

export const keys = {
  analytics: ['analytics'] as const,
  equity: (account: string) => ['equity', account] as const,
  flows: (account: string) => ['flows', account] as const,
  robots: ['robots'] as const,
  runtime: ['runtime'] as const,
  specs: ['specs'] as const,
  library: ['library'] as const,
  logs: ['logs'] as const,
  health: ['health'] as const,
  alertsAck: ['alerts-ack'] as const,
  schedulerRuns: ['scheduler-runs'] as const,
  journal: ['journal'] as const,
  executions: ['executions'] as const,
  accounts: ['accounts'] as const,
};
