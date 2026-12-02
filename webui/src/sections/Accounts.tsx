import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { api, keys } from '../lib/api';
import { money, time } from '../lib/format';
import { depositCompare } from '../lib/infoPanels';
import { activeRobotsForAccount, formatLinks, robotLabel } from '../lib/robotLinks';
import type { CashFlowRow } from '../lib/types';
import { EntityLink } from '../components/EntityDetails';
import { BrokerCalendar } from '../components/BrokerCalendar';
import { CashFlowForm } from '../components/CashFlowForm';
import { useUi } from '../store/ui';
import {
  Badge, Card, ConfirmDialog, DataTable, ErrorBox, FormDialog, Loading, TabPanel, Tabs,
} from '../components/ui';

const tabs = [
  { id: 'list', label: 'Счета' },
  { id: 'connections', label: 'Брокеры и коннекторы' },
  { id: 'flows', label: 'Операции' },
];

interface AccountRow {
  id: string;
  label: string;
  mode: 'live' | 'paper';
  equity: number | null;
  status: string;
  robots: number;
  robotNames: string[];
  enabled: boolean;
  keyRef: string;
}

export function Accounts() {
  const tab = useUi((s) => s.tab) || 'list';
  const setTab = useUi((s) => s.setTab);
  const accountId = useUi((s) => s.accountId);
  const setAccount = useUi((s) => s.setAccount);
  const queryClient = useQueryClient();
  const [newId, setNewId] = useState('');
  const [newLabel, setNewLabel] = useState('');

  const [newSecret, setNewSecret] = useState('');
  const [editSecret, setEditSecret] = useState('');
  const [editOriginalId, setEditOriginalId] = useState('');
  const [editAccount, setEditAccount] = useState<Record<string, unknown> | null>(null);
  const [deleteId, setDeleteId] = useState<string | null>(null);
  const [notice, setNotice] = useState('');

  const analytics = useQuery({ queryKey: keys.analytics, queryFn: api.analytics, refetchInterval: 30_000 });
  const flows = useQuery({
    queryKey: keys.flows(accountId), queryFn: () => api.flows(accountId), refetchInterval: 30_000,
  });
  const tradingAudit = useQuery({
    queryKey: ['trading-audit'], queryFn: () => api.tradingAudit(20), refetchInterval: 60_000,
  });
  const accQuery = useQuery({
    queryKey: keys.accounts, queryFn: api.accounts, refetchInterval: 30_000,
  });
  const robotsQuery = useQuery({
    queryKey: keys.robots, queryFn: () => api.robots(), refetchInterval: 30_000,
  });
  const brokers = useQuery({
    queryKey: ['brokers'], queryFn: api.brokers, enabled: tab === 'connections',
  });
  const keyNames = useQuery({
    queryKey: ['key-names'], queryFn: api.keys, enabled: tab === 'connections',
  });
  const serviceKey = useQuery({
    queryKey: ['service-key'], queryFn: api.serviceKey, enabled: tab === 'connections',
  });
  const panelTokens = useQuery({
    queryKey: ['panel-tokens'], queryFn: api.panelTokens, enabled: tab === 'connections',
  });
  const [serviceSecret, setServiceSecret] = useState('');
  const [tokenName, setTokenName] = useState('agent');
  const [tokenDays, setTokenDays] = useState<string>('');
  const [createdToken, setCreatedToken] = useState<string | null>(null);
  const brokerCheck = useMutation({
    mutationFn: (name: string) => api.brokerCheck(name),
    onSuccess: (data) => setNotice(data.detail || (data.ok ? 'соединение OK' : 'нет соединения')),
  });
  const saveServiceKey = useMutation({
    mutationFn: () => api.setServiceKey(serviceSecret),
    onSuccess: () => {
      setServiceSecret('');
      setNotice('сервисный ключ сохранён');
      void queryClient.invalidateQueries({ queryKey: ['service-key'] });
    },
  });
  const createPanelToken = useMutation({
    mutationFn: () => api.createPanelToken(
      tokenName.trim() || 'api-token',
      tokenDays ? Number(tokenDays) : null,
    ),
    onSuccess: (data) => {
      setCreatedToken(data.token);
      setNotice(`API-токен «${data.name}» создан`);
      void queryClient.invalidateQueries({ queryKey: ['panel-tokens'] });
    },
  });
  const revokePanelToken = useMutation({
    mutationFn: (id: string) => api.revokePanelToken(id),
    onSuccess: () => {
      setNotice('API-токен отозван');
      void queryClient.invalidateQueries({ queryKey: ['panel-tokens'] });
    },
  });
  const sync = useMutation({
    mutationFn: () => api.sync({}),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.analytics });
      void queryClient.invalidateQueries({ queryKey: keys.flows(accountId) });
    },
  });
  const invalidateAccounts = () => {
    void queryClient.invalidateQueries({ queryKey: keys.accounts });
    void queryClient.invalidateQueries({ queryKey: keys.analytics });
  };
  const createAcc = useMutation({
    mutationFn: async () => {
      const id = newId.trim();
      const payload: Record<string, unknown> = {
        id, label: newLabel || id, mode: 'LIVE',
      };
      // Ключ передаём сразу в createAccount: сервер пишет его в auth.json до
      // создания счёта, поэтому неудачная запись не оставляет половинчатый счёт.
      if (newSecret.trim()) payload.key_ref = newSecret.trim();
      return api.createAccount(payload);
    },
    onSuccess: () => {
      invalidateAccounts();
      setNewId(''); setNewLabel(''); setNewSecret('');
    },
  });
  const updateAcc = useMutation({
    mutationFn: async ({ id, payload, secret }: {
      id: string; payload: Record<string, unknown>; secret?: string;
    }) => {
      let body = payload;
      if (secret?.trim()) {
        const ref = `acc:${id}`;
        await api.saveKey(ref, secret.trim());
        body = { ...payload, key_ref: ref };
      }
      return api.updateAccount(id, body);
    },
    onSuccess: () => {
      invalidateAccounts();
      setEditAccount(null); setEditSecret(''); setEditOriginalId('');
      setNotice('счёт сохранён');
    },
    onError: (error) => setNotice(`Ошибка сохранения счёта: ${error.message}`),
  });
  const refreshAcc = useMutation({
    mutationFn: (id: string) => api.refreshAccount(id),
    onSuccess: (data) => {
      invalidateAccounts();
      setNotice(data.ok
        ? `Баланс запрошен: ${data.equity ?? '—'} ₽${data.delta ? `, дельта ${data.delta.toFixed(2)} ₽` : ''}`
        : `Запрос баланса: ${data.error || 'ошибка брокера'}`);
    },
    onError: (error) => setNotice(`Ошибка запроса баланса: ${error.message}`),
  });
  const closePositions = useMutation({
    mutationFn: (id: string) => api.closeAll(id),
    onSuccess: (data) => {
      invalidateAccounts();
      const bad = data.errors.length;
      setNotice(`Счёт ${data.account}: закрыто позиций ${data.closed}, `
        + `пропусков ${data.skipped.length}${bad ? `, ошибок ${bad}` : ''}`);
    },
    onError: (error) => setNotice(`Ошибка закрытия позиций: ${error.message}`),
  });
  const removeAcc = useMutation({
    mutationFn: (id: string) => api.deleteAccount(id),
    onSuccess: () => { invalidateAccounts(); setDeleteId(null); },
  });
  if (analytics.isLoading) return <Loading />;
  if (analytics.error) return <ErrorBox error={analytics.error} />;

  const realAccounts = analytics.data?.real ?? [];
  const equityValues = realAccounts.map((a) => a.equity)
    .filter((value): value is number => typeof value === 'number' && Number.isFinite(value));
  const flowValues = (flows.data?.items ?? []).map((item) => Number(item.amount))
    .filter((value) => Number.isFinite(value));
  const positions = realAccounts.flatMap((a) => a.positions ?? []);
  const pnlValues = positions.map((item) => item.pnl)
    .filter((value): value is number => typeof value === 'number' && Number.isFinite(value));
  const compare = depositCompare({
    equity: equityValues.length ? equityValues.reduce((sum, value) => sum + value, 0) : null,
    flows: flowValues.length ? flowValues.reduce((sum, value) => sum + value, 0) : null,
    positions: positions.length,
    pnl: pnlValues.length ? pnlValues.reduce((sum, value) => sum + value, 0) : null,
  });
  const realById = new Map(realAccounts.map((a) => [a.id, a]));
  const rows: AccountRow[] = (accQuery.data ?? []).map((acc) => {
    const id = String(acc.id);
    const real = realById.get(id);
    return {
      id,
      label: String(acc.label ?? id),
      mode: String(acc.mode ?? 'LIVE').toLowerCase() === 'test' ? 'paper' : 'live',
      equity: real?.equity ?? (acc.mode === 'TEST' ? Number(acc.capital ?? 0) : null),
      status: real?.status ?? (acc.enabled === 0 ? 'отключён' : 'локальный'),
      robots: 0,
      robotNames: activeRobotsForAccount(robotsQuery.data ?? [], id).map(robotLabel),
      enabled: acc.enabled !== 0,
      keyRef: String(acc.key_ref ?? ''),
    };
  });

  const columns: ColumnDef<AccountRow, unknown>[] = [
    { accessorKey: 'label', header: 'Счёт', cell: ({ row }) => <EntityLink section="accounts" id={row.original.id}>{row.original.label}</EntityLink> },
    { accessorKey: 'id', header: 'ID счёта', cell: ({ row }) =>
      <span className="num text-[11px]">{row.original.id}</span> },
    { id: 'robotNames', header: 'Работают роботы', enableSorting: false, cell: ({ row }) =>
      <span className="text-[11px]" title={row.original.robotNames.join(', ')}>
        {formatLinks(row.original.robotNames)}
      </span> },
    { accessorKey: 'mode', header: 'Режим', cell: ({ row }) => <Badge live={row.original.mode === 'live'} /> },
    { accessorKey: 'enabled', header: 'Работа', cell: ({ row }) => (
      <button className={row.original.enabled ? 'btn' : 'btn-danger'} onClick={() =>
        updateAcc.mutate({ id: row.original.id, payload: { enabled: !row.original.enabled } })}>
        {row.original.enabled ? 'Вкл' : 'Выкл'}
      </button>
    ) },
    { accessorKey: 'equity', header: 'Equity', cell: ({ row }) =>
      <span className="num">{money(row.original.equity)} ₽</span> },
    { accessorKey: 'keyRef', header: 'Ключ', cell: ({ row }) =>
      <span className="text-[11px] text-muted">{row.original.keyRef || 'не задан'}</span> },
    { accessorKey: 'status', header: 'Статус', cell: ({ row }) =>
      <span className="text-[11px] text-muted">{row.original.status}</span> },
    { id: 'close', header: 'Закрыть позиции', enableSorting: false, cell: ({ row }) =>
      row.original.mode === 'live' ? (
        <button className="btn-danger" disabled={closePositions.isPending}
          onClick={() => {
            if (window.confirm(`ЗАКРЫТЬ ВСЕ позиции счёта ${row.original.id}? Заявки уйдут брокеру.`))
              closePositions.mutate(row.original.id);
          }}>Закрыть всё</button>
      ) : <span className="text-[11px] text-muted">—</span> },
    { id: 'actions', header: 'Действия', enableSorting: false, cell: ({ row }) => (
      <div className="flex gap-1">
        <button className="btn" disabled={refreshAcc.isPending}
          onClick={() => refreshAcc.mutate(row.original.id)}>
          {refreshAcc.isPending ? 'Запрос…' : 'Баланс'}
        </button>
        <button className="btn" onClick={() => {
          setEditSecret('');
          setEditOriginalId(String(row.original.id));
          setEditAccount(accQuery.data?.find((a) => String(a.id) === row.original.id) ?? null);
        }}>Изменить</button>
        <button className="btn-danger" onClick={() => setDeleteId(row.original.id)}>Удалить</button>
        <button className="btn" onClick={() => setAccount(row.original.id)}>Выбрать</button>
      </div>
    ) },
  ];

  const flowColumns: ColumnDef<CashFlowRow, unknown>[] = [
    { id: 'date', header: 'Дата', cell: ({ row }) => time(row.original.created_at) },
    { id: 'type', header: 'Тип', cell: ({ row }) => row.original.type },
    { id: 'amount', header: 'Сумма', cell: ({ row }) => <span className="num">{money(row.original.amount)} ₽</span> },
    { id: 'balance', header: 'Баланс', cell: ({ row }) => <span className="num">{money(row.original.balance_before)} → {money(row.original.balance_after)}</span> },
    { id: 'source', header: 'Источник', cell: ({ row }) => row.original.source },
  ];

  return (
    <div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted">Активный счёт: {accountId || 'все'}</span>
        <button className="btn" onClick={() => sync.mutate()} disabled={sync.isPending}>
          {sync.isPending ? 'Опрос…' : 'Опросить счета'}
        </button>
        {sync.data?.needs_report?.length ? (
          <span className="text-xs text-warn">Требуется сверка: {sync.data.needs_report.join(', ')}</span>
        ) : null}
      </div>
      {sync.error && <div className="mt-2"><ErrorBox error={sync.error} /></div>}
      {notice && tab !== 'list' && <NoticeBar text={notice} onClose={() => setNotice('')} />}
      <Tabs tabs={tabs} value={tab} onChange={setTab}>
        <TabPanel value="list">
          <Card title="Портфель против депозита">
            <div className="flex flex-wrap gap-x-6 gap-y-2 text-xs">
              {compare.cells.map((cell) => (
                <span key={cell.label} className="text-muted">
                  {cell.label}: <b className="num">{cell.value}</b>
                </span>
              ))}
            </div>
            <p className="mt-2 text-[11px] text-muted">{compare.note}</p>
          </Card>
          <Card title="Добавить счёт" className="mt-4">
            <div className="grid gap-3 md:grid-cols-3">
              <label className="text-xs">ID счёта
                <input className="input mt-1" value={newId} onChange={(e) => setNewId(e.target.value)}
                  placeholder="ID счёта у брокера, например 2102993" />
              </label>
              <label className="text-xs">Название
                <input className="input mt-1" value={newLabel} onChange={(e) => setNewLabel(e.target.value)} />
              </label>
              <label className="text-xs">API-ключ (опц.)
                <input className="input mt-1" type="password" value={newSecret}
                  onChange={(e) => setNewSecret(e.target.value)} placeholder="tapi_sk_..." />
              </label>
            </div>
            <div className="mt-3 flex gap-2">
              <button className="btn-primary" disabled={!newId.trim() || createAcc.isPending}
                onClick={() => createAcc.mutate()}>Добавить счёт</button>
              {createAcc.error && <ErrorBox error={createAcc.error} />}
            </div>
            <p className="mt-2 text-[11px] text-muted">
              Для LIVE укажите реальный ID брокерского счёта — капитал берётся у брокера.
              Можно вставить «КлФ-2115210»: сохранится только «2115210», а имя останется подписью.
              Ключ сохраняется в auth.json на сервере; в списке видно только имя ссылки.
            </p>
          </Card>
          <Card title="Все счета" className="mt-4">
            {notice && <NoticeBar text={notice} onClose={() => setNotice('')} />}
            {updateAcc.error && <div className="mb-2"><ErrorBox error={updateAcc.error} /></div>}
            {removeAcc.error && <div className="mb-2"><ErrorBox error={removeAcc.error} /></div>}
            <DataTable data={rows} columns={columns} sortable columnToggle searchable
              storageKey="accounts" maxHeight="none" />
          </Card>
        </TabPanel>
        <TabPanel value="connections">
          <Card title="Брокеры и соединение">
            <div className="grid gap-3 md:grid-cols-2">
              {(brokers.data ?? []).map((row) => {
                const name = String(row.name ?? row.id ?? '');
                return <div key={name} className="rounded-lg border border-line p-3">
                  <div className="flex items-center justify-between gap-2">
                    <b className="text-xs">{name}</b>
                    <button className="btn" disabled={brokerCheck.isPending}
                      onClick={() => brokerCheck.mutate(name)}>Проверить</button>
                  </div>
                  <p className="mt-1 text-[11px] text-muted">
                    {String(row.status ?? row.detail ?? row.description ?? 'статус неизвестен')}
                  </p>
                </div>;
              })}
              {!brokers.data?.length && <div className="empty">Брокеры не зарегистрированы</div>}
            </div>
          </Card>
          <BrokerCalendar broker="finam" />
          <Card title="Имена ключей" className="mt-4">
            <p className="text-[11px] text-muted">Только имена ссылок из auth.json — значения никогда не показываются.</p>
            <div className="mt-2 flex flex-wrap gap-2">
              {(keyNames.data?.names ?? []).map((name) => (
                <span key={name} className="rounded-lg bg-elevated px-2 py-1 text-[11px]">{name}</span>
              ))}
              {!keyNames.data?.names?.length && <span className="empty">Ключей нет</span>}
            </div>
          </Card>
          <Card title="Сервисный ключ" className="mt-4">
            <p className="text-[11px] text-muted">
              Используется каталогом инструментов и добором данных.
              Рабочий ключ счёта задаётся в таблице счетов. Секрет пишется только в `auth.json`.
            </p>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <span className="text-xs">Текущий: {serviceKey.data?.set
                ? `задан (${String(serviceKey.data.ref ?? '')})` : 'не задан'}
                {serviceKey.data?.env_fallback ? ' · есть env-fallback' : ''}</span>
              <input className="input w-72" type="password" value={serviceSecret}
                placeholder="новый сервисный ключ"
                onChange={(e) => setServiceSecret(e.target.value)} />
              <button className="btn" disabled={!serviceSecret.trim() || saveServiceKey.isPending}
                onClick={() => saveServiceKey.mutate()}>Сохранить</button>
            </div>
          </Card>
          <Card title="API-токены панели" className="mt-4">
            <p className="text-[11px] text-muted">
              Токен даёт полный доступ к API панели через заголовок
              {' '}<code>Authorization: Bearer &lt;токен&gt;</code>.
              Хранится только хэш, сам токен показывается один раз после создания.
            </p>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <input className="input w-48" type="text" value={tokenName}
                placeholder="название (например, agent)"
                onChange={(e) => setTokenName(e.target.value)} />
              <select className="input w-40" value={tokenDays}
                onChange={(e) => setTokenDays(e.target.value)}>
                <option value="">Бессрочный</option>
                <option value="30">30 дней</option>
                <option value="90">90 дней</option>
                <option value="365">365 дней</option>
              </select>
              <button className="btn" disabled={createPanelToken.isPending}
                onClick={() => createPanelToken.mutate()}>Сгенерировать токен</button>
            </div>
            {createdToken && (
              <div className="mt-3 rounded border border-line bg-panel p-2 text-xs">
                <div className="text-muted">Скопируйте токен сейчас — повторно он не будет показан:</div>
                <div className="mt-1 flex flex-wrap items-center gap-2">
                  <code className="select-all break-all font-mono">{createdToken}</code>
                  <button className="btn btn-sm" onClick={() => {
                    void navigator.clipboard?.writeText(createdToken);
                    setNotice('токен скопирован в буфер');
                  }}>Скопировать</button>
                  <button className="btn btn-sm" onClick={() => setCreatedToken(null)}>Скрыть</button>
                </div>
              </div>
            )}
            <div className="mt-3 grid gap-1.5">
              {(panelTokens.data?.items ?? []).map((tok) => (
                <div key={tok.id} className="flex flex-wrap items-center justify-between gap-2 border-b border-line py-1.5 text-xs">
                  <span>
                    <strong>{tok.name}</strong>{' '}
                    <code className="text-muted">{tok.prefix}…</code>
                  </span>
                  <span className="num text-muted">
                    создан {tok.created_at.slice(0, 16).replace('T', ' ')}
                    {' · '}
                    {tok.expires_at
                      ? `до ${new Date(tok.expires_at * 1000).toLocaleDateString('ru-RU')}`
                      : 'бессрочный'}
                  </span>
                  <button className="btn btn-sm" disabled={revokePanelToken.isPending}
                    onClick={() => revokePanelToken.mutate(tok.id)}>Отозвать</button>
                </div>
              ))}
              {!(panelTokens.data?.items ?? []).length && (
                <span className="empty">API-токенов пока нет</span>
              )}
            </div>
          </Card>
          <Card title="Журнал вкл/выкл торговли" className="mt-4">
            {(tradingAudit.data?.items ?? []).length ? (
              <div className="grid gap-2">
                {(tradingAudit.data?.items ?? []).map((row, index) => (
                  <div key={`${row.ts}-${index}`} className="flex justify-between border-b border-line py-1.5 text-xs">
                    <span className="num text-muted">{time(row.ts)}</span>
                    <span>{row.action === 'enable' ? 'включено' : 'выключено'}</span>
                    <span className="text-muted">{row.detail}</span>
                  </div>
                ))}
              </div>
            ) : <div className="empty">Переключений пока не было</div>}
          </Card>
        </TabPanel>
        <TabPanel value="flows">
          <CashFlowForm
            paperRobots={(robotsQuery.data ?? []).filter((r) => r.mode === 'paper' && r.status !== 'archived')}
            onApplied={() => {
              void queryClient.invalidateQueries({ queryKey: keys.flows(accountId) });
              void queryClient.invalidateQueries({ queryKey: keys.robots });
              void queryClient.invalidateQueries({ queryKey: keys.analytics });
            }}
          />
          <Card title="История операций">
            {flows.isLoading && <Loading />}
            {flows.error && <ErrorBox error={flows.error} />}
            {flows.data && (
              <DataTable data={flows.data.items ?? []} columns={flowColumns}
                empty="Операций пока нет" />
            )}
          </Card>
        </TabPanel>
      </Tabs>

      {editAccount !== null && (
        <FormDialog title="Редактирование счёта"
          onCancel={() => { setEditAccount(null); setEditSecret(''); setEditOriginalId(''); }}
          onConfirm={() => updateAcc.mutate({
            id: editOriginalId,
            secret: editSecret,
            payload: {
              new_id: String(editAccount.id ?? ''),
              label: String(editAccount.label ?? ''),
              mode: 'LIVE',
              enabled: editAccount.enabled !== 0,
            },
          })}>
          <label className="text-xs font-semibold">ID счёта — сюда вставляй номер счёта брокера
            <input className="input mt-1" autoFocus value={String(editAccount.id ?? '')}
              placeholder="например 2115210 или КлФ-2115210"
              onChange={(e) => setEditAccount({ ...editAccount, id: e.target.value })} />
            <span className="mt-1 block text-[10px] text-muted">
              Для LIVE сохранятся только цифры. Роботы, ключ и журнал операций переедут на новый ID.
            </span>
          </label>
          <label className="text-xs">Название
            <input className="input mt-1" value={String(editAccount.label ?? '')}
              onChange={(e) => setEditAccount({ ...editAccount, label: e.target.value })} />
          </label>
          <label className="text-xs">API-ключ (новый, опц.)
            <input className="input mt-1" type="password" value={editSecret}
              onChange={(e) => setEditSecret(e.target.value)} placeholder="tapi_sk_..." />
            <span className="mt-1 block text-[10px] text-muted">
              Оставь пустым, чтобы сохранить текущий ключ. Новый пишется в auth.json (600).
            </span>
          </label>
        </FormDialog>
      )}
      <ConfirmDialog open={deleteId !== null} title="Удалить счёт"
        message="Счёт можно удалить, только если к нему не привязаны роботы. Секрет в auth.json не удаляется."
        onCancel={() => setDeleteId(null)}
        onConfirm={() => { if (deleteId) removeAcc.mutate(deleteId); }} />
    </div>
  );
}

function NoticeBar({ text, onClose }: { text: string; onClose: () => void }) {
  return <div className="mb-2 rounded-lg border border-line bg-elevated p-2 text-xs">
    {text} <button className="btn ml-2" onClick={onClose}>Закрыть</button>
  </div>;
}
