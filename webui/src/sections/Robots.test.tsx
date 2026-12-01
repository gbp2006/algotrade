import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it, vi } from 'vitest';
import { RobotJournal } from './Robots';

const query = {
  isPending: false,
  isFetching: false,
  isRefetchError: false,
  error: null,
  refetch: vi.fn(),
};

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
