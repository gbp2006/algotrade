import { useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  createChart, type IChartApi, type ISeriesApi, type SeriesMarker,
  type UTCTimestamp,
} from 'lightweight-charts';
import { api, keys } from '../lib/api';
import { visibleRobots } from '../lib/robotVisibility';
import { money } from '../lib/format';
import { tradeStrip } from '../lib/infoPanels';
import { executionBarTime } from '../lib/chartTime';
import { useUi } from '../store/ui';
import { Badge, Card, ErrorBox, Kpi, Loading, TabPanel, Tabs } from '../components/ui';
import { MarketInstruments, marketInstrumentsKey } from './MarketInstruments';

type Bar = [string, number, number, number, number];
const periods = ['M1', 'M5', 'M15', 'M30', 'H1', 'D'];
const chartDays: Record<string, number[]> = {
  M1: [2, 7], M5: [2, 7, 30], M15: [2, 7, 30, 90], M30: [2, 7, 30, 90],
  H1: [2, 7, 30, 90, 366], D: [2, 7, 30, 90, 366],
};

function barTime(label: string): UTCTimestamp {
  const [date, hhmm] = label.split(' ');
  const [day, month, year] = (date ?? '01.01.2026').split('.').map(Number);
  const [hour, minute] = (hhmm ?? '00:00').split(':').map(Number);
  return Math.floor(Date.UTC(year ?? 2026, (month ?? 1) - 1, day ?? 1,
    hour ?? 0, minute ?? 0) / 1000) as UTCTimestamp;
}

function Candles({ bars, markers, onSelect }: {
  bars: Bar[]; markers: SeriesMarker<UTCTimestamp>[]; onSelect: (time: UTCTimestamp | null) => void;
}) {
  const host = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const fitted = useRef(false);
  useEffect(() => {
    const node = host.current;
    if (!node) return;
    const chart = createChart(node, {
      height: 460,
      layout: { background: { color: 'transparent' }, textColor: '#8793a9' },
      grid: { vertLines: { visible: false }, horzLines: { color: '#26314955' } },
      timeScale: { borderVisible: false, timeVisible: true },
    });
    chartRef.current = chart;
    seriesRef.current = chart.addCandlestickSeries({
      upColor: '#35d399', downColor: '#ff6373',
      borderUpColor: '#35d399', borderDownColor: '#ff6373',
      wickUpColor: '#35d399', wickDownColor: '#ff6373',
    });
    chart.subscribeClick(({ time }) => onSelect(typeof time === 'number' ? time : null));
    const observer = new ResizeObserver(() => chart.resize(node.clientWidth, 460));
    observer.observe(node);
    return () => {
      observer.disconnect();
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
      fitted.current = false;
    };
  }, [onSelect]);

  useEffect(() => {
    seriesRef.current?.setData(bars.map(([label, open, high, low, close]) => ({
      time: barTime(label), open, high, low, close,
    })));
    if (!fitted.current && chartRef.current) {
      chartRef.current.timeScale().fitContent();
      fitted.current = true;
    }
  }, [bars, onSelect]);
  useEffect(() => {
    seriesRef.current?.setMarkers(markers);
  }, [markers, onSelect]);

  return <div role="group" aria-label="График свечей">
    <div className="mb-2 flex flex-wrap gap-2">
      <button className="btn" onClick={() => chartRef.current?.timeScale().fitContent()}>
        Весь период
      </button>
      <button className="btn" onClick={() => chartRef.current?.timeScale().scrollToRealTime()}>
        К последней свече
      </button>
    </div>
    <div ref={host} className="w-full overflow-hidden rounded-lg border border-line" />
  </div>;
}

const tabs = [
  { id: 'candles', label: 'Свечи и индикаторы' },
  { id: 'orders', label: 'Сделки роботов' },
  { id: 'orders-live', label: 'Заявки брокера' },
  { id: 'flows', label: 'Денежные потоки' },
  { id: 'market-instruments', label: 'Торговые инструменты' },
];

export function Charts() {
  const tab = useUi((s) => s.tab) || 'candles';
  const setTab = useUi((s) => s.setTab);
  const mode = useUi((s) => s.mode);
  const [tf, setTf] = useState('M5');
  const [layers, setLayers] = useState({ trades: true, orders: false, flows: false });
  const [selected, setSelected] = useState('');
  const [symbol, setSymbol] = useState('');
  const [endDate, setEndDate] = useState('');
  const [days, setDays] = useState(2);
  const [selectedBar, setSelectedBar] = useState<UTCTimestamp | null>(null);
  const allowedDays = chartDays[tf] ?? [2];
  const windowDays = Math.min(days, Math.max(...allowedDays));
  const instruments = useQuery({
    queryKey: marketInstrumentsKey, queryFn: api.marketInstruments, refetchInterval: 30_000,
  });
  const robots = useQuery({ queryKey: ['robots-charts'], queryFn: () => api.robots(), refetchInterval: 30_000 });
  const visible = visibleRobots(robots.data, mode);
  useEffect(() => {
    if (!visible.some((r) => r.id === selected)) setSelected(visible[0]?.id ?? '');
  }, [robots.data, mode, selected]);
  const robot = visible.find((r) => r.id === selected) ?? visible[0];
  const candleKey = symbol
    ? ['candles', 'market', symbol, tf, windowDays, endDate]
    : ['candles', 'robot', robot?.id ?? '', tf];
  const chartKey = JSON.stringify(candleKey);
  useEffect(() => setSelectedBar(null), [chartKey]);
  const candles = useQuery({
    queryKey: candleKey,
    queryFn: () => symbol ? api.marketCandles(symbol, tf, windowDays, endDate)
      : api.candles(tf, 2, robot?.id ?? ''),
    enabled: Boolean(symbol || robot),
    refetchInterval: 30_000,
  });
  const flows = useQuery({
    queryKey: ['flows-charts'], queryFn: () => api.flows(''), refetchInterval: 30_000,
  });
  // Бумажный журнал удалён: сделки берём из боевого журнала заявок.
  const journal = useQuery({
    queryKey: ['journal-charts'], queryFn: () => api.journal(200), refetchInterval: 30_000,
  });
  const journalRows = (Array.isArray(journal.data) ? journal.data : [])
    .filter((row) => symbol ? String(row.symbol ?? '') === symbol
      : String(row.config ?? '') === (robot?.id ?? ''));
  const liveOrders = useQuery({
    queryKey: ['live-orders-charts'], queryFn: api.liveOrders,
    enabled: layers.orders || tab === 'orders', refetchInterval: 30_000,
  });
  const orderRows = Array.isArray(liveOrders.data) ? liveOrders.data : [];
  const fills = useQuery({
    queryKey: ['chart-fills'], queryFn: () => api.tradeExecutions(500),
    enabled: Boolean(symbol && layers.trades), refetchInterval: 30_000,
  });
  const runtime = useQuery({ queryKey: keys.runtime, queryFn: api.runtime, refetchInterval: 30_000 });
  const trading = useQuery({
    queryKey: ['trading-status'], queryFn: api.tradingStatus, refetchInterval: 30_000,
  });
  const last = candles.data?.at(-1);
  const displayedFills = useMemo(() => {
    if (!symbol || !candles.data || !layers.trades) return [];
    const labels = new Map(candles.data.map(([label]) => [barTime(label), label]));
    const available = new Set(labels.keys());
    return (fills.data ?? []).flatMap((fill) => {
      if (fill.symbol !== symbol || !fill.trade_id) return [];
      const time = executionBarTime(fill.ts, tf, available);
      return time === null ? [] : [{ fill, time, label: labels.get(time) }];
    });
  }, [symbol, tf, candles.data, layers.trades, fills.data]);

  const markers = useMemo<SeriesMarker<UTCTimestamp>[]>(() => {
    if (!candles.data) return [];
    const result: SeriesMarker<UTCTimestamp>[] = [];
    const available = new Set(candles.data.map(([label]) => barTime(label)));
    // Метки свечей — "ДД.ММ ЧЧ:ММ", а заявки/потоки приходят ISO "ГГГГ-ММ-ДД".
    const firstBarTime = (raw: string): UTCTimestamp | null => {
      const parts = String(raw).slice(0, 10).split('-');
      if (parts.length !== 3) return null;
      const prefix = `${parts[2]}.${parts[1]}`;
      if (symbol) {
        // Журнал заявок хранит МСК; новые свечи содержат полную дату.
        const exact = `${prefix}.${parts[0]}`;
        const dayBars = candles.data?.filter(([label]) => label.startsWith(exact)) ?? [];
        const minute = raw.slice(11, 16) || '00:00';
        const hit = dayBars.filter(([label]) => label.slice(11, 16) <= minute).at(-1);
        return hit ? barTime(hit[0]) : null;
      }
      const bar = candles.data?.find((item) => item[0].startsWith(prefix));
      return bar ? barTime(bar[0]) : null;
    };
    if (symbol) {
      const sidesByBar = new Map<UTCTimestamp, Set<string>>();
      for (const { fill, time } of displayedFills) {
        const sides = sidesByBar.get(time) ?? new Set<string>();
        sides.add(fill.side);
        sidesByBar.set(time, sides);
      }
      for (const [time, sides] of sidesByBar) {
        for (const side of sides) {
          const buy = side === 'buy';
          result.push({ time, position: buy ? 'belowBar' : 'aboveBar',
            shape: buy ? 'arrowUp' : 'arrowDown', color: buy ? '#35d399' : '#ff6373' });
        }
      }
    } else if (layers.trades) {
      for (const row of journalRows) {
        const time = firstBarTime(String(row.ts ?? ''));
        if (time === null) continue;
        result.push({
          time, position: 'belowBar', shape: 'circle',
          color: String(row.side ?? '') === 'buy' ? '#35d399' : '#ff6373',
          text: `${String(row.side ?? '')} ${String(row.qty ?? '')}`,
        });
      }
    }
    if (layers.orders) {
      for (const order of orderRows) {
        if (symbol && String(order.symbol ?? '') !== symbol) continue;
        const time = symbol ? executionBarTime(String(order.ts ?? ''), tf, available)
          : firstBarTime(String(order.ts ?? ''));
        if (time !== null) result.push({
          time, position: 'belowBar', shape: 'circle',
          color: '#8b7cf6', text: String(order.status ?? 'заявка'),
        });
      }
    }
    if (layers.flows) {
      for (const flow of flows.data?.items ?? []) {
        const time = firstBarTime(String(flow.created_at ?? ''));
        if (time !== null) result.push({
          time, position: 'aboveBar', shape: 'circle',
          color: '#43b7e0', text: String(flow.type ?? 'поток'),
        });
      }
    }
    return result.sort((left, right) => left.time - right.time);
  }, [candles.data, journal.data, displayedFills, robot?.id, flows.data, orderRows, layers, symbol, tf]);
  const detailFills = selectedBar === null
    ? displayedFills.slice(0, 10) : displayedFills.filter(({ time }) => time === selectedBar);

  const exposure = useMemo(() => {
    const groups = new Map<string, { count: number; lots: number; names: string[] }>();
    for (const robot of robots.data ?? []) {
      const key = robot.instrument;
      const position = runtime.data?.find((item) => item.instance_id === robot.id)?.position ?? 0;
      const row = groups.get(key) ?? { count: 0, lots: 0, names: [] };
      row.count += 1;
      row.lots += Math.abs(position);
      row.names.push(robot.note || robot.id);
      groups.set(key, row);
    }
    return [...groups.entries()].map(([symbol, value]) => ({ symbol, ...value }));
  }, [robots.data, runtime.data]);

  const rows = useMemo(() => (flows.data?.items ?? []).slice(0, 50), [flows.data]);
  const journalAll = Array.isArray(journal.data) ? journal.data : [];
  const strip = useMemo(() => tradeStrip({
    tradingEnabled: trading.data ? trading.data.enabled : null,
    activeRobots: visible.filter((item) => item.status === 'active').length,
    orders: journalAll.length,
    positions: (runtime.data ?? []).filter((item) => Number(item.position ?? 0) !== 0).length,
    fills: journalAll.filter((row) =>
      String(row.status ?? '').toLowerCase().includes('filled')).length,
    flows: flows.data?.items?.length ?? 0,
  }), [trading.data, robots.data, mode, journal.data, runtime.data, flows.data]);

  return (
    <div>
      <div className="mb-3 flex flex-wrap gap-3">
        {strip.cells.map((cell) => <Kpi key={cell.label} label={cell.label} value={cell.value} />)}
      </div>
      <p className="mb-3 text-[11px] text-muted">{strip.sub}</p>
      <div className="mt-4 grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div>
          <Tabs tabs={tabs} value={tab} onChange={setTab}>
            <TabPanel value="market-instruments"><MarketInstruments /></TabPanel>
            <TabPanel value="candles">
              <div className="mb-3 grid gap-3 rounded-lg border border-line p-3">
                <div className="flex flex-wrap items-end gap-3">
                  <label className="grid gap-1 text-xs text-muted">
                    Инструмент
                    <select aria-label="Торговый инструмент графика" className="input w-full" value={symbol}
                      onChange={(event) => setSymbol(event.target.value)}>
                      <option value="">По выбранному роботу</option>
                      {(instruments.data ?? []).map((item) => <option key={item.symbol} value={item.symbol}>
                        {item.symbol}
                      </option>)}
                    </select>
                  </label>
                  {!symbol && <label className="grid max-w-full gap-1 text-xs text-muted">
                    Робот
                    <select className="input w-full max-w-[240px]" value={robot?.id ?? ''}
                      onChange={(event) => setSelected(event.target.value)}>
                      {visible.map((item) => <option key={item.id} value={item.id}>
                        {item.note || item.id} · {item.instrument}
                      </option>)}
                    </select>
                  </label>}
                  <label className="grid gap-1 text-xs text-muted">
                    Таймфрейм
                    <select className="input w-full" value={tf} onChange={(event) => setTf(event.target.value)}>
                      {periods.map((period) => <option key={period} value={period}>{period}</option>)}
                    </select>
                  </label>
                  {symbol && <>
                    <label className="grid gap-1 text-xs text-muted">
                      Глубина
                      <select className="input w-full" aria-label="Период графика" value={windowDays}
                        onChange={(event) => setDays(Number(event.target.value))}>
                        {allowedDays.map((value) => <option key={value} value={value}>{value} дней</option>)}
                      </select>
                    </label>
                    <label className="grid gap-1 text-xs text-muted">
                      Дата окончания
                      <input type="date" aria-label="Дата конца графика" className="input w-full"
                        value={endDate} onChange={(event) => setEndDate(event.target.value)} />
                    </label>
                  </>}
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-2">
                  <fieldset className="flex flex-wrap gap-x-4 gap-y-2 text-xs text-muted">
                    <legend className="sr-only">Слои графика</legend>
                    <label>
                      <input type="checkbox" className="mr-1" checked={layers.trades}
                        onChange={(event) => setLayers({ ...layers, trades: event.target.checked })} />
                      Сделки роботов
                    </label>
                    <label>
                      <input type="checkbox" className="mr-1" checked={layers.orders}
                        onChange={(event) => setLayers({ ...layers, orders: event.target.checked })} />
                      Активные заявки
                    </label>
                    <label>
                      <input type="checkbox" className="mr-1" checked={layers.flows}
                        onChange={(event) => setLayers({ ...layers, flows: event.target.checked })} />
                      Денежные потоки
                    </label>
                  </fieldset>
                  {last && <span className="num text-xs">Цена: {money(last[4], 2)}</span>}
                </div>
              </div>
              {instruments.error && <ErrorBox error={instruments.error} />}
              {candles.isLoading && <Loading />}
              {candles.error && <ErrorBox error={candles.error} />}
              {symbol && layers.trades && fills.error && <ErrorBox error={fills.error} />}
              {candles.data?.length ? (
                <Candles key={chartKey}
                  bars={candles.data} markers={markers} onSelect={setSelectedBar} />
              ) : !candles.isLoading && !candles.error &&
                <div className="empty">Нет свечей за выбранный период</div>}
            </TabPanel>
            <TabPanel value="orders">
              <Card title="Сделки роботов (журнал заявок)">
                {journalRows.length ? (
                  <div className="grid gap-2">
                    {journalRows.map((row, index) => (
                      <div key={`${String(row.client_order_id)}-${index}`}
                        className="flex justify-between border-b border-line py-1.5 text-xs">
                        <span>{String(row.ts ?? '')} · {String(row.side ?? '')} {String(row.qty ?? '')}</span>
                        <span className="num">{String(row.price ?? '')} · {String(row.status ?? '')}</span>
                      </div>
                    ))}
                  </div>
                ) : <div className="empty">Сделок по роботу пока нет</div>}
              </Card>
            </TabPanel>
            <TabPanel value="orders-live">
              <Card title="Заявки брокера">
                {orderRows.length ? (
                  <div className="grid gap-2">
                    {orderRows.map((order, index) => (
                      <div key={`${String(order.client_id)}-${index}`}
                        className="flex flex-wrap justify-between gap-2 border-b border-line py-1.5 text-xs">
                        <span>{String(order.ts ?? '')} · {String(order.client_id ?? '')}</span>
                        <span className="num">{String(order.side ?? '')} {String(order.qty ?? '')}
                          {' · '}{String(order.status ?? '')}</span>
                        <span className="text-muted">{String(order.reason ?? '')}</span>
                      </div>
                    ))}
                  </div>
                ) : <div className="empty">Активных и недавних заявок нет</div>}
              </Card>
            </TabPanel>
            <TabPanel value="flows">
              <Card title="Маркеры денежных потоков">
                <div className="grid gap-2">
                  {rows.length ? rows.map((row) => (
                    <div key={row.id} className="flex justify-between border-b border-line py-1.5 text-xs">
                      <span>{row.type}</span><span className="num">{money(row.amount)} ₽</span>
                    </div>
                  )) : <div className="empty">Операций пока нет</div>}
                </div>
              </Card>
            </TabPanel>
          </Tabs>
        </div>
        {symbol && tab === 'candles' ? <Card title="Исполнения на графике"
          action={selectedBar !== null && <button className="btn" onClick={() => setSelectedBar(null)}>Последние</button>}>
          <p className="mb-3 text-xs text-muted">Нажмите на свечу, чтобы увидеть её сделки.</p>
          <div className="grid max-h-96 gap-2 overflow-auto">
            {!layers.trades && <div className="empty">Слой сделок выключен</div>}
            {layers.trades && !fills.isLoading && !fills.error && !detailFills.length &&
              <div className="empty">{selectedBar === null ? 'На графике нет исполнений' : 'На этой свече нет исполнений'}</div>}
            {detailFills.map(({ fill, label }) => (
              <div key={fill.id} className="rounded-lg border border-line p-2 text-xs">
                <div className="flex flex-wrap justify-between gap-2">
                  <b className={fill.side === 'buy' ? 'text-profit' : 'text-loss'}>
                    {fill.side === 'buy' ? 'Покупка' : fill.side === 'sell' ? 'Продажа' : fill.side}
                  </b>
                  <span className="num">{fill.qty} шт. · {fill.real_price > 0 ? fill.real_price : 'цена —'}</span>
                </div>
                <div className="mt-1 break-words text-muted">{label} МСК · {fill.config || fill.account}</div>
              </div>
            ))}
          </div>
        </Card> : <Card title="Роботы инструмента">
          {exposure.some((row) => row.count > 1) && (
            <div className="mb-3 rounded-lg border border-warn p-2 text-[11px] text-warn">
              Невидимая корреляция: несколько роботов на одном инструменте.{' '}
              {exposure.filter((row) => row.count > 1).map((row) => (
                <span key={row.symbol}>{row.symbol}: {row.count} роб., {row.lots} лотов. </span>
              ))}
            </div>
          )}
          <div className="grid gap-2">
            {(robots.data ?? []).slice(0, 12).map((robot) => (
              <div key={robot.id} onClick={() => setSelected(robot.id)}
                className={`cursor-pointer rounded-lg border p-3 ${
                  robot.id === selected ? 'border-accent bg-elevated' : 'border-line'}`}>
                <div className="flex items-center justify-between gap-2">
                  <b className="text-xs">{robot.note || robot.id}</b><Badge live={robot.mode === 'live'} />
                </div>
                <div className="mt-1 text-[11px] text-muted">{robot.status} · {robot.instrument}</div>
              </div>
            ))}
          </div>
        </Card>}
      </div>
    </div>
  );
}
