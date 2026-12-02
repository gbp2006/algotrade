import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it, vi } from 'vitest';
import { keys } from '../lib/api';
import { Portfolio } from './Portfolio';

vi.mock('../store/ui', () => ({
  useUi: (select: (state: { tab: string; accountId: string; setTab: () => void }) => unknown) =>
    select({ tab: 'allocation', accountId: 'selected-account', setTab: vi.fn() }),
}));

const fundRobot = {
  id: 'selected-fund',
  spec_id: 'money_market',
  mode: 'live',
  account: 'selected-account',
};

function renderPortfolio(robots: (typeof fundRobot)[]) {
  const client = new QueryClient();
  client.setQueryData(keys.analytics, {});
  client.setQueryData(keys.robots, robots);
  return renderToStaticMarkup(
    <QueryClientProvider client={client}><Portfolio /></QueryClientProvider>,
  );
}

it('показывает действия фонда для LIVE-робота выбранного счёта', () => {
  const html = renderPortfolio([
    { ...fundRobot, id: 'another-fund', account: 'another-account' },
    fundRobot,
  ]);

  expect(html).toContain('Фонд денежного рынка');
  expect(html).toContain('<strong>selected-fund</strong>');
  expect(html).not.toContain('another-fund');
  expect(html).toMatch(/<button(?![^>]*\sdisabled\b)[^>]*>Ребалансировать сейчас<\/button>/);
  expect(html).toMatch(/<button(?![^>]*\sdisabled\b)[^>]*>Закрыть фонд<\/button>/);
});

it('скрывает действия без LIVE-робота фонда на выбранном счёте', () => {
  const html = renderPortfolio([
    { ...fundRobot, id: 'another-fund', account: 'another-account' },
    { ...fundRobot, id: 'paper-fund', mode: 'paper' },
    { ...fundRobot, id: 'other-strategy', spec_id: 'prostushka' },
  ]);

  expect(html).toContain('У выбранного счёта робот фонда не найден.');
  expect(html).not.toContain('>Ребалансировать сейчас</button>');
  expect(html).not.toContain('>Закрыть фонд</button>');
});
