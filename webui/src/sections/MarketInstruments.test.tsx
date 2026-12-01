import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import { CollectionLog, HistoricalDownload, ScheduleSnapshot } from './MarketInstruments';
import type { CollectionEvent } from '../lib/api';

it('shows pending retries and the result of a completed recovery', () => {
  const failure: CollectionEvent = {
    id: 1, phase: 'rolling', range_start: '2026-11-29 13:00:00',
    range_end: '2026-11-30 13:00:00', updated_at: '2026-11-30 13:15:00',
    failures: 2, error: 'ConnectionError', inserted: 0, corrected: 0, resolved_at: null,
  };
  const page = renderToStaticMarkup(<CollectionLog events={[
    failure, { ...failure, id: 2, resolved_at: failure.updated_at, inserted: 3, corrected: 1 },
  ]} />);
  expect(page).toContain('есть сбои');
  expect(page).toContain('Ожидает повтора');
  expect(page).toContain('Запрос восстановлен');
  expect(page).toContain('Добавлено 3, исправлено 1');
});

it('offers historical backfill using the date already configured for the instrument', () => {
  const page = renderToStaticMarkup(
    <QueryClientProvider client={new QueryClient()}>
      <HistoricalDownload symbol="SiZ6@RTSX" historyStart="2021-01-01" />
    </QueryClientProvider>,
  );
  expect(page).toContain('Историческая загрузка');
  expect(page).toContain('value="2021-01-01"');
  expect(page).toContain('disabled="">Догрузить историю');
});

it('shows only the active scheduled session at a shared boundary and converts to Moscow time', () => {
  const page = renderToStaticMarkup(<ScheduleSnapshot schedule={{
    checked_at: '2026-12-01T06:00:00Z',
    sessions: [
      { type: 'EARLY_TRADING', start: '2026-12-01T04:00:00Z', end: '2026-12-01T06:00:00Z' },
      { type: 'CORE_TRADING', start: '2026-12-01T06:00:00Z', end: '2026-12-01T16:00:00Z' },
    ],
  }} />);
  expect(page).toContain('09:00:00 МСК по расписанию Финама · Основные торги</p>');
  expect(page).toContain('19:00:00 МСК</summary>');
});

it('shows missing coverage at the end of the last interval', () => {
  const page = renderToStaticMarkup(<ScheduleSnapshot schedule={{
    checked_at: '2026-12-01T04:00:00Z',
    sessions: [
      { type: 'CLOSED', start: '2026-11-30T21:00:00Z', end: '2026-12-01T04:00:00Z' },
    ],
  }} />);
  expect(page).toContain('Нет данных о сессии</p>');
});
