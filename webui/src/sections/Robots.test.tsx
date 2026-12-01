import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, expect, it, vi } from 'vitest';
import { keys } from '../lib/api';
import { RobotJournal, Robots } from './Robots';

const query = {
  isPending: false,
  isFetching: false,
  isRefetchError: false,
  error: null,
  refetch: vi.fn(),
};

afterEach(() => vi.unstubAllGlobals());

it('keeps archived robots visible and offers deletion only for paper robots', () => {
  vi.stubGlobal('window', { location: { pathname: '/ui/robots' } });
  const renderRobot = (status: string, mode: string) => {
    const client = new QueryClient();
    client.setQueryData(keys.robots, [{ id: 'test-robot', status, mode }]);
    return renderToStaticMarkup(
      <QueryClientProvider client={client}><Robots /></QueryClientProvider>,
    );
  };
  const liveArchive = renderRobot('archived', 'live');
  expect(liveArchive).toContain('В архиве');
  expect(liveArchive).not.toContain('Старт · торговать');
  expect(liveArchive).not.toContain('Переименовать');
  expect(liveArchive).not.toContain('Удалить');
  expect(renderRobot('archived', 'paper')).toContain('Удалить');
  expect(renderRobot('active', 'live')).toContain('>В архив</button>');
});

it('distinguishes an unselected robot, a pending request and an empty journal', () => {
  const labels = { prompt: 'Выберите робота', empty: 'Решений пока нет' };
  expect(renderToStaticMarkup(<RobotJournal {...labels} query={null} />)).toContain(labels.prompt);
  const loading = renderToStaticMarkup(<RobotJournal {...labels} query={{ ...query, isPending: true }} />);
  expect(loading).toContain('Загрузка журнала');
  expect(loading).not.toContain(labels.empty);
  expect(renderToStaticMarkup(<RobotJournal {...labels} query={query} />)).toContain(labels.empty);
});

it('offers a retry on failure and keeps entries visible if an update fails', () => {
  const labels = { prompt: 'Выберите робота', empty: 'Решений пока нет' };
  const failed = { ...query, error: new Error('HTTP 503') };
  const initial = renderToStaticMarkup(<RobotJournal {...labels} query={failed} />);
  expect(initial).toContain('Не удалось загрузить журнал. HTTP 503');
  expect(initial).toContain('Повторить запрос');
  expect(initial).not.toContain(labels.empty);

  const update = renderToStaticMarkup(
    <RobotJournal {...labels} query={{ ...failed, isRefetchError: true }}>
      <div>Полученный сигнал</div>
    </RobotJournal>,
  );
  expect(update).toContain('Не удалось обновить журнал. HTTP 503');
  expect(update).toContain('Полученный сигнал');
});
