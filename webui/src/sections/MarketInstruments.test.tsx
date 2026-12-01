import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import { CollectionLog, HistoricalDownload } from './MarketInstruments';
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
