export type Mode = 'TEST' | 'LIVE' | 'ALL';
export type Section = 'portfolio' | 'charts' | 'library' | 'robots' | 'accounts' | 'history' | 'logs';

export interface Position {
  symbol: string;
  qty: number;
  pnl: number;
  avg_price?: number;
  price?: number;
  daily_pnl?: number;
  value?: number;
}

export interface RealAccount {
  id: string;
  label: string;
  mode: 'live';
  equity: number | null;
  cash?: number | null;
  unrealized_profit?: number | null;
  positions: Position[];
  status: string;
}

export interface VirtualAccount {
  id: string;
  mode: 'paper';
  label: string;
  equity: number | null;
  position: number | null;
  last_price: number | null;
  last_decision: string;
}

export interface TradeExecution {
  id: number;
  trade_id: string;
  ts: string;
  symbol: string;
  side: string;
  qty: number;
  price: number;       // цена заявки (для совместимости)
  real_price: number;  // фактическая цена трейда брокера
  commission: number;
  pnl: number;         // наблюдательный FIFO P&L по журналу
  account: string;
  config: string;
  client_order_id: string;
  order_id: string;
}

export interface Metrics {
  equity: number;
  net_pnl: number;
  twr: number | null;
  mwr: number | null;
  current_dd: number;
  max_dd: number;
  max_dd_days: number;
  sharpe: number | null;
  sortino: number | null;
  trades: number;
  winrate: number | null;
  profit_factor: number | null;
  expectancy: number | null;
}

export interface Analytics {
  real: RealAccount[];
  virtual: VirtualAccount[];
  portfolio?: {
    account_id: string;
    points: number;
    flows: number;
    source?: string;
    metrics: Metrics;
  };
}

export interface EquitySnapshot {
  id: number;
  account_id: string;
  timestamp: string;
  equity: number;
  balance: number;
  cash_flow: number;
  drawdown_pct: number;
}

export interface FlowMarker {
  timestamp: string;
  type: string;
  amount: number;
  balance_before: number;
  balance_after: number;
}

export interface EquityResponse {
  snapshots: EquitySnapshot[];
  markers: FlowMarker[];
  metrics: Metrics;
}

export interface CashFlowRow {
  id: number;
  account_id: string;
  type: string;
  amount: number;
  balance_before: number;
  balance_after: number;
  source: string;
  created_at: string;
  impacts?: LotImpact[];
}

export interface LotImpact {
  robot_id: string;
  name: string;
  lots_before: number;
  lots_after: number;
  effective_lots: number;
  status: string;
  reaction: string;
  note: string;
}

export interface Robot {
  id: string;
  spec_id: string;
  strategy: string;
  strategy_name?: string;
  note: string;
  description?: string;
  instrument: string;
  market_symbol?: string | null;
  mode: 'paper' | 'live';
  status: string;
  account?: string | null;
  capital?: number | null;
  exposure?: number | null;
  max_qty?: number | null;
  pricing?: string | null;
  trade_on_expiry?: boolean;
  template_id?: string;
  version?: number;
  source_config?: string | null;
  params?: Record<string, string | number | boolean>;
}

export interface Spec {
  id: string;
  title: string;
  strategy: string;
  description: string;
  custom_description?: boolean;
  about: string;
  defaults: Record<string, number | string | boolean>;
  schema: Record<string, string>;
  instruments?: string[];
}

export interface RobotTemplate {
  id: string;
  spec_id: string;
  name: string;
  instrument: string;
  description: string;
  params: Record<string, string | number | boolean>;
  mode: 'paper' | 'live';
  pricing?: string | null;
  capital?: number | null;
  exposure?: number | null;
  max_qty?: number | null;
  trade_on_expiry: boolean;
  schedule: Record<string, unknown>;
  source_instance_id?: string;
  origin_template_id?: string;
  version: number;
  deployments?: number;
}

export interface LibraryBundle {
  format: string;
  version: number;
  exported_at?: string;
  specs: { id: string; description: string }[];
  templates: Record<string, unknown>[];
}

export interface LibraryImportResult {
  created: RobotTemplate[];
  updated: RobotTemplate[];
  descriptions: number;
  errors: string[];
}

export interface ParamVersion {
  version: number;
  params_json: string;
  reason: string;
  actor: string;
  created_at: string;
}

export interface RuntimeState {
  instance_id: string;
  position: number | null;
  equity: number | null;
  last_price: number | null;
  last_decision: string | null;
}

export interface InstanceEvent {
  id: number;
  instance_id: string;
  action: string;
  before_json: string | null;
  after_json: string | null;
  reason: string;
  actor: string;
  created_at: string;
}

export interface LogItem {
  ts: string;
  source: string;
  text: string;
  details?: Record<string, unknown>;
}

export interface AlertAck {
  id: string;
  detail: string;
  at: string;
}

export interface AlertAckState {
  digest?: string;
  items: AlertAck[];
}

export interface Health {
  checked?: string;
  problems?: string[];
  warnings?: string[];
  [key: string]: unknown;
}
