import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { Card, ErrorBox } from '../components/ui';
import { api, type CollectionEvent } from '../lib/api';

export const marketInstrumentsKey = ['market-instruments'];

export function CollectionLog({ events }: { events: CollectionEvent[] }) {
  const phaseLabel = {
    recent: 'Текущая загрузка', history: 'Загрузка истории',
    rolling: 'Сверка последних суток', archive: 'Сверка архива',
  };
  return (
    <details>
      <summary>Журнал котировок{events.some((event) => !event.resolved_at) && ' · есть сбои'}</summary>
      {events.length === 0 && <p>Событий пока нет.</p>}
      <ul className="space-y-1">
        {events.map((event) => (
          <li key={event.id}>
            <strong>{phaseLabel[event.phase]}</strong>
            <div>{event.range_start} → {event.range_end} МСК</div>
            {event.resolved_at
              ? <div>{event.failures ? 'Запрос восстановлен' : 'Сверка завершена'} · {event.resolved_at} МСК.
                  Добавлено {event.inserted}, исправлено {event.corrected}.</div>
              : <div>Ожидает повтора · {event.updated_at} МСК.</div>}
            {event.failures > 0 && <div>Сбоев {event.failures} · {event.error}</div>}
          </li>
        ))}
      </ul>
    </details>
  );
}

const DEFAULT_HISTORY_START = '2021-01-01';

export function HistoricalDownload({ symbol, historyStart }: { symbol: string; historyStart: string }) {
  const client = useQueryClient();
  const [selected, setSelected] = useState(historyStart);
  const extend = useMutation({
    mutationFn: (date: string) => api.addMarketInstrument(symbol, date),
    onSuccess: () => client.invalidateQueries({ queryKey: marketInstrumentsKey }),
  });
  const canExtend = Boolean(selected && selected < historyStart);
  return (
    <details>
      <summary>Историческая загрузка</summary>
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
        event.preventDefault();
        if (canExtend && !extend.isPending) extend.mutate(selected);
      }}>
        <label>Догрузить историю с
          <input className="input" type="date" required value={selected} max={historyStart}
            onChange={(event) => { setSelected(event.target.value); extend.reset(); }} />
        </label>
        <button className="btn" type="submit" disabled={!canExtend || extend.isPending}>
          Догрузить историю
        </button>
      </form>
      <p>Чтобы расширить историю, выберите дату раньше {historyStart}.</p>
      {extend.isSuccess && <p role="status">Новая дата сохранена. История догружается в фоне.</p>}
      {extend.error && <ErrorBox error={extend.error} />}
    </details>
  );
}

export function MarketInstruments() {
  const client = useQueryClient();
  const [search, setSearch] = useState('');
  const [symbol, setSymbol] = useState('');
  const [start, setStart] = useState(DEFAULT_HISTORY_START);
  const catalog = useQuery({
    queryKey: ['market-instrument-search', search],
    queryFn: () => api.instruments(search, 'all'),
    enabled: search.trim().length >= 2,
  });
  const instruments = useQuery({
    queryKey: marketInstrumentsKey, queryFn: api.marketInstruments, refetchInterval: 15_000,
  });
  const add = useMutation({
    mutationFn: () => api.addMarketInstrument(symbol, start),
    onSuccess: () => client.invalidateQueries({ queryKey: marketInstrumentsKey }),
  });
  return (
    <Card title="Торговые инструменты">
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
        event.preventDefault();
        if (symbol && start) add.mutate();
      }}>
        <label>Поиск в каталоге
          <input className="input" value={search} placeholder="Название или тикер"
            onChange={(event) => { setSearch(event.target.value); setSymbol(''); }} />
        </label>
        <label>Инструмент
          <select className="input" value={symbol} onChange={(event) => setSymbol(event.target.value)}>
            <option value="">Выберите инструмент</option>
            {(catalog.data ?? []).map((row) => <option key={String(row.symbol)} value={String(row.symbol)}>
              {String(row.symbol)} · {String(row.name ?? '')}
            </option>)}
          </select>
        </label>
        <label>История с
          <input className="input" required type="date" value={start}
            onChange={(event) => setStart(event.target.value)} />
        </label>
        <button className="btn" type="submit" disabled={!symbol || !start || add.isPending}>
          Добавить для торгов
        </button>
      </form>
      {(add.error || catalog.error || instruments.error) &&
        <ErrorBox error={add.error || catalog.error || instruments.error} />}
      {add.isSuccess && <p role="status">Инструмент {add.data.symbol} добавлен. История загружается фоном.</p>}
      <div className="mt-3 grid gap-2">
        {(instruments.data ?? []).map((row) => (
          <article className="rounded border border-line p-2" key={row.symbol}>
            <strong>{row.symbol} · {row.name}</strong>
            <div>Свечи: {row.first_bar ?? '—'} → {row.last_bar ?? '—'} МСК</div>
            <div>Опрос проверен до: {row.recent_until ?? 'ожидается'} МСК</div>
            <div>История с {row.history_start}: {row.history_before?.slice(0, 10) === row.history_start
              ? 'диапазон запрошен у брокера' : `проверена назад до ${row.history_before ?? '—'}`}</div>
            <div>Сверка последних суток до {row.rolling_checked_until ?? '—'} МСК</div>
            <div>Сверка архива до {row.archive_checked_until ?? '—'} МСК</div>
            <HistoricalDownload symbol={row.symbol} historyStart={row.history_start} />
            <CollectionLog events={row.collection_events ?? []} />
            {(row.recent_error || row.history_error) &&
              <div role="status">{row.recent_error || row.history_error}</div>}
          </article>
        ))}
      </div>
    </Card>
  );
}
