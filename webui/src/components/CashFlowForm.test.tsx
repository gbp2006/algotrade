import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it, vi } from 'vitest';
import type { Robot } from '../lib/types';
import { CashFlowForm } from './CashFlowForm';

const samplePaper: Robot = {
  id: 'paper-cny-1',
  spec_id: 'prostushka',
  strategy: 'prostushka',
  instrument: 'CNY',
  account: 'paper-1',
  capital: 100000,
  mode: 'paper',
  status: 'active',
  version: 1,
  note: 'Бумажный CNY',
  params: {},
};

it('shows informational hint when no active paper robots exist', () => {
  const client = new QueryClient();
  const html = renderToStaticMarkup(
    <QueryClientProvider client={client}>
      <CashFlowForm paperRobots={[]} onApplied={vi.fn()} />
    </QueryClientProvider>,
  );
  expect(html).toContain('Нет активных бумажных роботов');
  expect(html).not.toContain('Применить операцию');
});

it('renders preview and apply actions for active paper robots', () => {
  const client = new QueryClient();
  const html = renderToStaticMarkup(
    <QueryClientProvider client={client}>
      <CashFlowForm paperRobots={[samplePaper]} onApplied={vi.fn()} />
    </QueryClientProvider>,
  );
  expect(html).toContain('Бумажный CNY');
  expect(html).toContain('Проверить влияние');
  expect(html).toContain('Применить операцию');
  expect(html).toContain('Пополнение');
  expect(html).toContain('Снятие');
});
