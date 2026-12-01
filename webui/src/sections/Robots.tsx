import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { ColumnDef } from '@tanstack/react-table';
import { useEffect, useState, type ReactNode } from 'react';
import { api, keys } from '../lib/api';
import { decisionInputs, decisionLabel } from '../lib/decisionView';
import { money, time } from '../lib/format';
import { robotEquity } from '../lib/robotEquity';
import { renamePayload, validateRename } from '../lib/renameForm';
import { robotAccountGroups, robotLabel } from '../lib/robotLinks';
import { visibleRobots } from '../lib/robotVisibility';
import { scheduleRunStatus, scheduleTime } from '../lib/scheduleView';
import type { Robot, RuntimeState } from '../lib/types';
import { EntityLink, RobotStatus } from '../components/EntityDetails';
import { useUi } from '../store/ui';
import {
  Badge, Card, DataTable, ErrorBox, FormDialog, Loading,
  TabPanel, Tabs,
} from '../components/ui';

interface RobotRow extends Robot {
  position: number | null;
  equity: number | null;
}

const tabs = [
  { id: 'mine', label: 'Мои роботы' },
  { id: 'schedule', label: 'Расписание' },
  { id: 'history', label: 'Дневник' },
];

export function RobotJournal({ query, prompt, empty, children }: {
  query: {
    isPending: boolean;
    isFetching: boolean;
    isRefetchError: boolean;
    error: Error | null;
    refetch: () => unknown;
  } | null;
  prompt: string;
  empty: string;
  children?: ReactNode;
}) {
  if (!query) return <div className="empty">{prompt}</div>;
  if (query.isPending) return <div className="empty" role="status">Загрузка журнала…</div>;

  return <>
    {query.error && <div className="mb-2 grid justify-items-start gap-2">
      <div role="alert">
        <ErrorBox error={`${query.isRefetchError ? 'Не удалось обновить журнал' : 'Не удалось загрузить журнал'}. ${query.error.message}`} />
      </div>
      <button type="button" className="btn" disabled={query.isFetching} onClick={() => void query.refetch()}>
        {query.isFetching ? 'Загрузка…' : 'Повторить запрос'}
      </button>
    </div>}
    {children ?? (!query.error && <div className="empty">{empty}</div>)}
  </>;
}

export function Robots() {
  const tab = useUi((s) => s.tab) || 'mine';
  const setTab = useUi((s) => s.setTab);
  const mode = useUi((s) => s.mode);
  const robotQuery = useUi((s) => s.robotQuery);
  const setRobotQuery = useUi((s) => s.setRobotQuery);
  const grouped = useUi((s) => s.robotsGrouped);
  const setGrouped = useUi((s) => s.setRobotsGrouped);
  const collapsed = useUi((s) => s.collapsedRobotGroups);
  const toggleGroup = useUi((s) => s.toggleRobotGroup);
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState('');
  const [historyId, setHistoryId] = useState('');
  const [job, setJob] = useState({ id: '', command: '', times: '', note: '' });
  const [renameId, setRenameId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState({
    newId: '', note: '', version: 1, description: '',
  });

  // Удалённые вкладки не должны оставаться в сохранённом состоянии UI.
  useEffect(() => {
    if (['instruments', 'templates', 'wizard', 'versions', 'robot-schedule', 'live'].includes(tab)) {
      setTab('mine');
    }
  }, [tab, setTab]);

  const robots = useQuery({ queryKey: keys.robots, queryFn: () => api.robots(), refetchInterval: 30_000 });
  const runtime = useQuery({ queryKey: keys.runtime, queryFn: api.runtime, refetchInterval: 30_000 });
  const analytics = useQuery({ queryKey: keys.analytics, queryFn: api.analytics, refetchInterval: 30_000 });
  const accounts = useQuery({ queryKey: keys.accounts, queryFn: api.accounts });
  const changes = useQuery({
    queryKey: ['robot-history', historyId],
    queryFn: () => api.instanceHistory(historyId),
    enabled: Boolean(historyId),
  });
  const decisions = useQuery({
    queryKey: ['robot-decisions', historyId],
    queryFn: () => api.instanceDecisions(historyId),
    enabled: Boolean(historyId),
    refetchInterval: 30_000,
  });
  const jobs = useQuery({
    queryKey: ['scheduler-jobs'], queryFn: api.schedulerJobs, enabled: tab === 'schedule',
  });
  const jobRuns = useQuery({
    queryKey: keys.schedulerRuns, queryFn: api.schedulerRuns, enabled: tab === 'schedule',
    refetchInterval: 30_000,
  });

  const refreshAll = () => void queryClient.invalidateQueries();
  const schedulerMut = useMutation({
    mutationFn: ({ action, id }: { action: 'create' | 'delete'; id?: string }) =>
      action === 'create'
        ? api.schedulerCreateJob({ id: job.id, command: job.command,
            times: job.times.split(',').map((x) => x.trim()).filter(Boolean),
            enabled: 1, note: job.note })
        : api.schedulerDeleteJob(id ?? ''),
    onSuccess: () => {
      setJob({ id: '', command: '', times: '', note: '' });
      void queryClient.invalidateQueries({ queryKey: ['scheduler-jobs'] });
      void queryClient.invalidateQueries({ queryKey: ['scheduler-runs'] });
    },
  });
  const action = useMutation({
    mutationFn: ({ id, name }: { id: string; name: string }) => api.instanceAction(id, name),
    onSuccess: (_data, { name }) => {
      if (name === 'archive') {
        setNotice('Робот в архиве. Его расписание выключено.');
        return queryClient.invalidateQueries();
      }
      return queryClient.invalidateQueries({ queryKey: keys.robots });
    },
    // Раньше ошибка старта (например, отсутствующий pricing) пропадала молча.
    onError: (error) => setNotice(`Ошибка действия робота: ${error.message}`),
  });
  const trade = useMutation({
    mutationFn: ({ id, start }: { id: string; start: boolean }) =>
      api.tradeControl(id, start),
    onSuccess: (data) => {
      setNotice(data.status === 'active'
        ? (data.timer?.error
          ? `Робот запущен, но торговля не разрешена: ${data.timer.error}`
          : 'Робот запущен: расписание включено')
        : 'Робот остановлен: расписание выключено');
      refreshAll();
    },
    onError: (error) => setNotice(`Ошибка управления: ${error.message}`),
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.removeInstance(id),
    onSuccess: () => refreshAll(),
  });
  const switchAccount = useMutation({
    mutationFn: ({ id, account }: { id: string; account: string }) =>
      api.updateInstance(id, { account }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: keys.robots }),
  });
  const rename = useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: Record<string, unknown> }) =>
      api.renameInstance(id, payload),
    onSuccess: (data) => {
      setNotice(`Робот переименован: ${data.id}`);
      setHistoryId(data.id);
      setRenameId(null);
      refreshAll();
    },
    onError: (error) => setNotice(`Ошибка переименования: ${error.message}`),
  });

  if (robots.isLoading) return <Loading />;
  if (robots.error) return <ErrorBox error={robots.error} />;

  const runtimeById = new Map<string, RuntimeState>(
    (runtime.data ?? []).map((item) => [item.instance_id, item]));
  const rows: RobotRow[] = visibleRobots(robots.data, mode).map((robot) => ({
    ...robot,
    position: runtimeById.get(robot.id)?.position ?? null,
    equity: robotEquity(robot, runtimeById.get(robot.id), analytics.data),
  }));

  const accountLabels = new Map((accounts.data ?? []).map((account) => [
    String(account.id), String(account.label || account.id),
  ]));
  const { matches, accountGroups, searching } = robotAccountGroups(rows, accountLabels, robotQuery);

  const columns: ColumnDef<RobotRow, unknown>[] = [
    { accessorFn: (row) => row.note || row.id, header: 'Робот', cell: ({ row }) => <div><EntityLink section="robots" id={row.original.id}>{robotLabel(row.original)}</EntityLink>
      <div className="text-[10px] text-muted" title={row.original.description || ''}>
        {row.original.description
          ? (row.original.description.length > 90
            ? `${row.original.description.slice(0, 90)}…` : row.original.description)
          : (row.original.strategy_name || row.original.strategy)}
        {row.original.mode === 'live' && row.original.source_config
          && ` · сигнал: ${row.original.source_config}`}
      </div></div> },
    { accessorKey: 'account', header: 'Счёт', cell: ({ row }) => (
      <select className="input w-auto max-w-[150px] text-[11px]"
        value={row.original.account ?? ''} title="Сменить счёт робота"
        disabled={row.original.status === 'archived'}
        onChange={(e) => {
          const next = e.target.value;
          if (window.confirm(`Перевести робота ${row.original.id} на счёт ${next || 'без счёта'}?`)) {
            switchAccount.mutate({ id: row.original.id, account: next });
          }
        }}>
        <option value="">—</option>
        {(accounts.data ?? []).map((acc) => (
          <option key={String(acc.id)} value={String(acc.id)}>{String(acc.label ?? acc.id)}</option>
        ))}
      </select>
    ) },
    { accessorKey: 'mode', header: 'Режим', cell: ({ row }) => <Badge live={row.original.mode === 'live'} /> },
    { accessorKey: 'status', header: 'Статус', cell: ({ row }) => <RobotStatus status={row.original.status} /> },
    { accessorKey: 'position', header: 'Позиция', cell: ({ row }) => <span className="num">{row.original.position ?? '—'}</span> },
    { accessorKey: 'equity', header: 'Equity', cell: ({ row }) => <span className="num">{money(row.original.equity)} ₽</span> },
    { id: 'actions', header: 'Управление', enableSorting: false, cell: ({ row }) => {
      const robot = row.original;
      const act = (name: string) => action.mutate({ id: robot.id, name });
      const deleteButton = robot.mode !== 'live'
        && (robot.status === 'draft' || robot.status === 'archived')
        && <button className="btn-danger"
          onClick={() => { if (window.confirm(`Удалить ${robot.id} из базы? Журнал сделок не трогается.`)) remove.mutate(robot.id); }}>
          Удалить
        </button>;
      if (robot.status === 'archived') return deleteButton || null;
      return (
      <div className="flex max-w-[560px] flex-wrap gap-1">
        {robot.status !== 'active' ? (
          <button className="btn-primary" onClick={() => {
            if (window.confirm(robot.mode === 'live'
              ? 'Запустить робота по его расписанию? Для боевого робота это разрешит реальные заявки.'
              : 'Запустить робота по его расписанию?'))
              trade.mutate({ id: robot.id, start: true });
          }}>Старт · торговать</button>
        ) : (
          <button className="btn-danger" onClick={() => {
            if (window.confirm('Остановить робота? Расписание выключится, реальные заявки будут запрещены.'))
              trade.mutate({ id: robot.id, start: false });
          }}>Стоп · остановить</button>
        )}
        <button className="btn" onClick={() => {
          void api.robot(robot.id).then((fresh) => {
            setRenameId(robot.id);
            setRenameDraft({ newId: fresh.id, note: fresh.note || '',
              version: fresh.version ?? 1, description: fresh.description || '' });
          });
        }}>Переименовать</button>
        <button className="btn" disabled={action.isPending && action.variables?.id === robot.id}
          onClick={() => {
            if (window.confirm(`Архивировать ${robot.id}? Расписание выключится. Открытые позиции сохранятся.`)) {
              act('archive');
            }
          }}>В архив</button>
        {robot.mode === 'live' && robot.status === 'active' && <button className="btn"
          onClick={() => { if (window.confirm(`Закрыть позиции робота ${robot.id}? Заявка уйдёт брокеру.`)) act('close'); }}>
          Закрыть позиции
        </button>}
        {deleteButton}
      </div>
      );
    } },
  ];

  return (
    <div>
      {notice && <div className="mb-3 rounded-lg border border-line bg-elevated p-3 text-xs">
        <span className="text-muted">Результат: </span>{notice}
        <button className="btn ml-2" onClick={() => setNotice('')}>Закрыть</button>
      </div>}
      <Tabs tabs={tabs} value={tab} onChange={setTab}>
        <TabPanel value="mine">
          <Card title="Роботы">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <input className="input w-full sm:max-w-xs" type="search" aria-label="Поиск роботов"
                placeholder="Робот, инструмент или счёт" value={robotQuery}
                onChange={(event) => setRobotQuery(event.target.value)} />
              <div role="group" aria-label="Вид списка" className="flex gap-1">
                <button type="button" className={grouped ? 'btn-primary' : 'btn'} aria-pressed={grouped}
                  onClick={() => setGrouped(true)}>По счетам</button>
                <button type="button" className={grouped ? 'btn' : 'btn-primary'} aria-pressed={!grouped}
                  onClick={() => setGrouped(false)}>Общий список</button>
              </div>
            </div>
            {accounts.error && <ErrorBox error={accounts.error} />}
            {grouped && matches.length > 0 ? <div className="grid gap-3">
              {accountGroups.map(([id, group], index) => {
                const open = !collapsed.includes(id) || searching;
                return <section key={id} className="min-w-0 overflow-hidden rounded-lg border border-line">
                  <div className="flex flex-wrap items-center gap-3 bg-elevated px-3 py-2">
                    <button type="button" className="btn" aria-expanded={open} aria-controls={`robot-group-${index}`}
                      aria-label={`${open ? 'Свернуть' : 'Раскрыть'} группу ${accountLabels.get(id) || id || 'Без счёта'}`}
                      disabled={searching} onClick={() => toggleGroup(id)}>{open ? '▾' : '▸'}</button>
                    <h3 className="min-w-0 break-words text-sm font-semibold">
                      <span className="mr-2 text-accent" aria-hidden="true">▣</span>
                      {id ? <EntityLink section="accounts" id={id}>{accountLabels.get(id) || id}</EntityLink> : 'Без счёта'}
                      {id && accountLabels.get(id) && accountLabels.get(id) !== id && <small className="ml-2 text-muted">{id}</small>}
                    </h3>
                    <span className="ml-auto rounded-full border border-line px-2 py-1 text-[11px] text-muted">
                      {group.filter((robot) => robot.status === 'active').length} активных из {group.length}
                    </span>
                  </div>
                  <div id={`robot-group-${index}`} hidden={!open}>
                    {open && <DataTable data={group} columns={columns} sortable maxHeight="none" />}
                  </div>
                </section>;
              })}
            </div> : <DataTable data={matches} columns={columns} sortable columnToggle
              storageKey="robots" maxHeight="none" empty={searching ? 'Ничего не найдено' : 'Роботов нет — добавьте идею из Библиотеки'} />}
          </Card>
        </TabPanel>

        <TabPanel value="schedule">
          <div className="grid grid-cols-1 gap-3">
            <Card title="Задачи планировщика" action={<button className="btn" onClick={() => schedulerMut.mutate({ action: 'create' })}>Добавить задачу</button>}>
              {schedulerMut.isError && <ErrorBox error={schedulerMut.error} />}
              <div className="mb-3 grid gap-2 md:grid-cols-4">
                <label className="text-xs">ID<input className="input mt-1" value={job.id} onChange={(e) => setJob({ ...job, id: e.target.value })} /></label>
                <label className="text-xs">Команда<input className="input mt-1" value={job.command} onChange={(e) => setJob({ ...job, command: e.target.value })} /></label>
                <label className="text-xs">Время (через запятую)<input className="input mt-1" value={job.times} onChange={(e) => setJob({ ...job, times: e.target.value })} /></label>
                <label className="text-xs">Описание<input className="input mt-1" value={job.note} onChange={(e) => setJob({ ...job, note: e.target.value })} /></label>
              </div>
              {jobs.isError && <ErrorBox error={jobs.error} />}
              {jobs.isPending ? <Loading /> : (!jobs.isError || jobs.data) && <DataTable
                data={jobs.data ?? []}
                columns={[
                  { header: 'ID', cell: ({ row }) => <span className="whitespace-normal break-all">{String(row.original.id ?? '')}</span> },
                  { header: 'Владелец', cell: ({ row }) => <span className="whitespace-normal break-all">{String(row.original.owner ?? '')}</span> },
                  { header: 'Время, МСК', cell: ({ row }) => scheduleTime(row.original) },
                  { header: 'Состояние', cell: ({ row }) => row.original.enabled ? 'Включено' : 'Выключено' },
                  { header: 'Команда', cell: ({ row }) => <details className="max-w-56">
                    <summary className="cursor-pointer">Показать</summary>
                    <code className="whitespace-normal break-all">{String(row.original.command ?? '')}</code>
                  </details> },
                  { id: 'delete', header: '', cell: ({ row }) => <button className="btn-danger"
                      onClick={() => { if (window.confirm(`Удалить задачу ${String(row.original.id)}?`)) schedulerMut.mutate({ action: 'delete', id: String(row.original.id) }); }}>
                      Удалить</button> },
                ]}
                empty="Задач нет" />}
            </Card>
            <Card title="Последние запуски">
              {jobRuns.isError && <ErrorBox error={jobRuns.error} />}
              {jobRuns.isPending ? <Loading /> : (!jobRuns.isError || jobRuns.data) && <DataTable
                data={jobRuns.data ?? []}
                columns={[
                  { header: 'Задача', cell: ({ row }) => String(row.original.job_id ?? '') },
                  { header: 'По расписанию, МСК', cell: ({ row }) => String(row.original.slot ?? '') },
                  { header: 'Статус', cell: ({ row }) => scheduleRunStatus(row.original.status) },
                  { header: 'Детали', cell: ({ row }) => <span className="whitespace-normal break-words">
                    {String(row.original.detail ?? '')}
                  </span> },
                ]}
                empty="Запусков пока нет" />}
              <p className="mt-2 text-[11px] text-muted">
                Пропущенные слоты не догоняются автоматически и вручную: автоматический
                catch-up для реальной торговли запрещён (ADR 30.11). Следующий слот — по расписанию.
              </p>
            </Card>
          </div>
        </TabPanel>

        <TabPanel value="history">
          <Card title="Дневник изменений робота" action={
            <select className="input w-64" value={historyId}
              onChange={(e) => setHistoryId(e.target.value)}>
              <option value="">Выберите робота</option>
              {(robots.data ?? []).map((robot) => (
                <option key={robot.id} value={robot.id}>{robot.note || robot.id}</option>
              ))}
            </select>
          }>
            <RobotJournal query={historyId ? changes : null}
              prompt="Выберите робота, чтобы увидеть историю параметров, счёта и статусов"
              empty="Событий пока нет">
              {changes.data?.length ? (
                <div className="grid gap-2">
                  {changes.data.map((event) => (
                    <div key={event.id} className="rounded-lg border-l-2 border-accent bg-elevated p-3">
                      <div className="flex justify-between text-[11px] text-muted">
                        <span>{time(event.created_at)} · {event.actor}</span>
                        <span>{event.action}</span>
                      </div>
                      {event.reason && <div className="mt-1 text-xs">{event.reason}</div>}
                      {event.after_json && (
                        <pre className="num mt-1 overflow-x-auto text-[10px] text-muted">
                          {event.after_json.slice(0, 240)}
                        </pre>
                      )}
                    </div>
                  ))}
                </div>
              ) : null}
            </RobotJournal>
          </Card>
          <Card title="Журнал решений робота">
            <RobotJournal query={historyId ? decisions : null}
              prompt="Выберите робота, чтобы увидеть его сигналы" empty="Решений пока нет">
              {decisions.data?.items.length ? (
                <div className="grid gap-2">
                  {decisions.data.items.map((row, index) => (
                    <div key={`${String(row.ts)}-${index}`}
                      className="rounded-lg border-l-2 border-accent bg-elevated p-3">
                      <div className="flex justify-between text-[11px] text-muted">
                        <span>{String(row.day)} · {String(row.ts)} · {String(row.symbol)}</span>
                        <span>{decisionLabel(row)}</span>
                      </div>
                      {row.detail ? <div className="mt-1 text-xs">{String(row.detail)}</div> : null}
                      {decisionInputs(row) ? (
                        <div className="num mt-1 text-[10px] text-muted">
                          входные данные: {decisionInputs(row)}
                        </div>
                      ) : null}
                    </div>
                  ))}
                </div>
              ) : null}
            </RobotJournal>
          </Card>
        </TabPanel>
      </Tabs>
      {renameId && (() => {
        const draft = { oldId: renameId, ...renameDraft };
        const error = validateRename(draft);
        return <FormDialog title="Переименовать робота"
          message="ID меняется вместе с расписанием, журналом и историей — торговля и статус не прерываются."
          onCancel={() => setRenameId(null)}
          onConfirm={() => {
            if (!error) rename.mutate({ id: renameId, payload: renamePayload(draft) });
          }}>
          <label className="text-xs">Новый ID
            <input className="input mt-1" value={draft.newId}
              onChange={(e) => setRenameDraft({ ...renameDraft, newId: e.target.value })} />
          </label>
          <label className="text-xs">Отображаемое имя
            <input className="input mt-1" value={draft.note}
              onChange={(e) => setRenameDraft({ ...renameDraft, note: e.target.value })} />
          </label>
          {error && <div className="text-xs text-red-400">{error}</div>}
        </FormDialog>;
      })()}
    </div>
  );
}
