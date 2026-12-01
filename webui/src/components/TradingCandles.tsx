import { useEffect, useRef, useState } from 'react';
import { ActionType, CandleType, LineType, dispose, init, registerOverlay, type Chart, type KLineData } from 'klinecharts';
import { chartViewportAnchor } from '../lib/chartTime';

const indicators = [
  { name: 'MA', period: 20, pane: { id: 'candle_pane' }, color: '#f5bc57' },
  { name: 'EMA', period: 20, pane: { id: 'candle_pane' }, color: '#43b7e0' },
  { name: 'RSI', period: 14, pane: { id: 'rsi_pane', height: 110, minHeight: 70 }, color: '#ac94ff' },
] as const;

export interface ChartMarker {
  time: number;
  price?: number;
  position: 'aboveBar' | 'belowBar';
  shape: 'arrowUp' | 'arrowDown' | 'circle';
  color: string;
  text?: string;
}

registerOverlay({
  name: 'tradeMarker',
  totalStep: 2,
  needDefaultPointFigure: false,
  createPointFigures: ({ coordinates, overlay }) => {
    const point = coordinates[0];
    if (!point) return [];
    const marker: ChartMarker = overlay.extendData;
    const { x, y } = point;
    const direction = marker.shape === 'arrowUp' ? 1 : -1;
    return [
      marker.shape === 'circle'
        ? { type: 'circle', attrs: { x, y, r: 4 }, styles: { color: marker.color } }
        : {
          type: 'polygon',
          attrs: { coordinates: [{ x, y }, { x: x - 5, y: y + 9 * direction },
            { x: x + 5, y: y + 9 * direction }] },
          styles: { color: marker.color },
        },
      ...(marker.text ? [{
        type: 'text', attrs: { x: x + 6, y, text: marker.text },
        styles: { color: marker.color, size: 11 },
      }] : []),
    ];
  },
});

export function TradingCandles({ data, markers, onSelect, isChangingPeriod }: {
  data: KLineData[];
  markers: ChartMarker[];
  onSelect: (time: number | null) => void;
  isChangingPeriod: boolean;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const host = useRef<HTMLDivElement>(null);
  const chartRef = useRef<Chart | null>(null);
  const [activeIndicators, setActiveIndicators] = useState<string[]>([]);
  const fit = () => {
    const chart = chartRef.current;
    if (!chart || !host.current) return;
    chart.setBarSpace(Math.max(1, Math.min(24, (host.current.clientWidth - 100) / chart.getDataList().length)));
    chart.scrollToRealTime();
  };

  useEffect(() => {
    const node = host.current;
    if (!node) return;
    const chart = init(node, {
      timezone: 'UTC',
      locale: 'ru-RU',
      styles: {
        candle: { bar: { upColor: '#35d399', downColor: '#ff6373',
          upBorderColor: '#35d399', downBorderColor: '#ff6373',
          upWickColor: '#35d399', downWickColor: '#ff6373' } },
        grid: { horizontal: { color: '#8793a933' }, vertical: { show: false } },
        xAxis: { tickText: { color: '#8793a9' } },
        yAxis: { tickText: { color: '#8793a9' } },
      },
    });
    if (!chart) return;
    chartRef.current = chart;
    const select = (event?: { data?: KLineData }) => onSelect(event?.data?.timestamp ?? null);
    chart.subscribeAction(ActionType.OnCandleBarClick, select);
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(node);
    return () => {
      observer.disconnect();
      chart.unsubscribeAction(ActionType.OnCandleBarClick, select);
      dispose(node);
      chartRef.current = null;
    };
  }, [onSelect]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const precision = data.reduce((digits, bar) => Math.max(digits,
      ...[bar.open, bar.high, bar.low, bar.close].map((price) =>
        (price.toFixed(8).replace(/0+$/, '').split('.')[1] ?? '').length),
    ), 2);
    chart.setPriceVolumePrecision(precision, 0);
    const previous = chart.getDataList();
    const prefix = previous.length > 0 && data.length >= previous.length &&
      previous.slice(0, -1).every((bar, index) => {
        const next = data[index];
        return next && bar.timestamp === next.timestamp && bar.open === next.open &&
          bar.high === next.high && bar.low === next.low && bar.close === next.close;
      }) && previous.at(-1)?.timestamp === data[previous.length - 1]?.timestamp;
    if (prefix) {
      data.slice(previous.length - 1).forEach((bar) => chart.updateData(bar));
    } else {
      const anchor = chartViewportAnchor(previous, chart.getVisibleRange().to, data);
      chart.applyNewData(data, false);
      if (anchor !== undefined) chart.scrollToTimestamp(anchor);
    }
  }, [data]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    chart.removeOverlay({ groupId: 'market-events' });
    const byTime = new Map(data.map((bar) => [bar.timestamp, bar]));
    chart.createOverlay(markers.flatMap((marker) => {
      const bar = byTime.get(marker.time);
      if (!bar) return [];
      const offset = (bar.high - bar.low) * 0.12;
      const value = marker.price ?? (marker.position === 'aboveBar' ? bar.high + offset : bar.low - offset);
      return [{
        name: 'tradeMarker', groupId: 'market-events', lock: true, extendData: marker,
        points: [{ timestamp: bar.timestamp, value }],
        onClick: () => { onSelect(bar.timestamp); return true; },
      }];
    }), 'candle_pane');
  }, [data, markers, onSelect]);

  const draw = (name: string) => chartRef.current?.createOverlay({ name, groupId: 'drawings' }, 'candle_pane');
  const toggleIndicator = ({ name, period, pane, color }: typeof indicators[number]) => {
    const chart = chartRef.current;
    if (!chart) return;
    if (activeIndicators.includes(name)) {
      chart.removeIndicator(pane.id, name);
      setActiveIndicators((current) => current.filter((item) => item !== name));
    } else if (chart.createIndicator({
      name, calcParams: [period],
      styles: { lines: [{ color, size: 1.5, style: LineType.Solid, dashedValue: [], smooth: false }] },
    }, true, pane)) {
      setActiveIndicators((current) => [...current, name]);
    }
  };

  return <div ref={panel} role="group" aria-label="График свечей"
    className="bg-surface [&:fullscreen]:flex [&:fullscreen]:flex-col">
    <div className="mb-2 flex flex-wrap gap-2">
      <select className="input" aria-label="Вид баров" defaultValue={CandleType.CandleSolid}
        onChange={(event) => chartRef.current?.setStyles({ candle: { type: event.target.value as CandleType } })}>
        <option value={CandleType.CandleSolid}>Свечи</option>
        <option value={CandleType.Ohlc}>Бары OHLC</option>
        <option value={CandleType.Area}>Линия закрытия</option>
      </select>
      <button className="btn" onClick={fit}>Весь период</button>
      <button className="btn" onClick={() => chartRef.current?.scrollToRealTime()}>К последней свече</button>
      <button className="btn" onClick={() => draw('horizontalStraightLine')}>Уровень</button>
      <button className="btn" onClick={() => draw('segment')}>Трендовая линия</button>
      <button className="btn" onClick={() => chartRef.current?.removeOverlay({ groupId: 'drawings' })}>
        Очистить рисунки
      </button>
      {document.fullscreenEnabled && <button className="btn" onClick={() => {
        const action = document.fullscreenElement ? document.exitFullscreen() : panel.current?.requestFullscreen();
        void action?.catch(() => undefined);
      }}>Полный экран</button>}
    </div>
    <div role="group" aria-label="Индикаторы" className="mb-2 flex flex-wrap items-center gap-2">
      {indicators.map((indicator) => {
        const active = activeIndicators.includes(indicator.name);
        return <button key={indicator.name} className={active ? 'btn-primary' : 'btn'}
          aria-pressed={active} onClick={() => toggleIndicator(indicator)}>
          {indicator.name} {indicator.period}
        </button>;
      })}
      {isChangingPeriod && <span role="status" className="text-xs text-muted">Загружаем свечи…</span>}
    </div>
    <div ref={host} aria-busy={isChangingPeriod}
      className={`h-[460px] w-full overflow-hidden rounded-lg border border-line [div:fullscreen_&]:flex-1
        ${isChangingPeriod ? 'pointer-events-none opacity-60' : ''}`} />
  </div>;
}
