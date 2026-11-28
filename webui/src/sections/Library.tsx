import type { ColumnDef } from '@tanstack/react-table';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { api, keys } from '../lib/api';
import { draftFromTemplate, draftToPayload, emptyDraft, type Draft } from '../lib/libraryForm';
import type { Robot, RobotTemplate } from '../lib/types';
import {
  Card, ConfirmDialog, DataTable, ErrorBox, FormDialog,
  Loading, TabPanel, Tabs,
} from '../components/ui';

export function Library() {
  const qc = useQueryClient();
  const [tab, setTab] = useState('algorithms');
  const [draft, setDraft] = useState<Draft | null>(null);
  const [deployId, setDeployId] = useState<string | null>(null);
  const [accountIds, setAccountIds] = useState<string[]>([]);
  const [showDeployments, setShowDeployments] = useState<string | null>(null);
  const [deleteId, setDeleteId] = useState<string | null>(null);
  const [notice, setNotice] = useState('');
  const [specDescription, setSpecDescription] = useState<Record<string, string>>({});

  const library = useQuery({ queryKey: keys.library, queryFn: api.library });
  const accounts = useQuery({ queryKey: keys.accounts, queryFn: api.accounts });
  const deployments = useQuery({
    queryKey: ['deployments', showDeployments],
    queryFn: () => api.deployments(showDeployments ?? ''),
    enabled: !!showDeployments,
  });

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: keys.library });
    void qc.invalidateQueries({ queryKey: keys.robots });
  };

  const saveTemplate = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      draft?.id ? api.updateTemplate(draft.id, payload) : api.createTemplate(payload),
    onSuccess: (data) => {
      setDraft(null);
      setNotice(`Шаблон «${data.name}» сохранён`);
      refresh();
    },
  });

  const deploy = useMutation({
    mutationFn: ({ id, ids }: { id: string; ids: string[] }) => api.deployTemplate(id, ids),
    onSuccess: (data) => {
      setDeployId(null);
      setAccountIds([]);
      setNotice(`Создано роботов: ${data.created.length}${data.errors.length ? `, ошибок: ${data.errors.length}` : ''}`);
      if (data.errors.length) setNotice((old) => `${old} — ${data.errors.join('; ')}`);
      refresh();
    },
  });

  const apply = useMutation({
    mutationFn: ({ tid, iid }: { tid: string; iid: string }) => api.applyTemplate(tid, iid),
    onSuccess: (robot: Robot) => {
      setNotice(`Шаблон применён к ${robot.id}; робот на паузе, запустите его вручную`);
      refresh();
    },
  });

  const remove = useMutation({
    mutationFn: (id: string) => api.deleteTemplate(id),
    onSuccess: () => { setDeleteId(null); refresh(); },
  });

  const describe = useMutation({
    mutationFn: ({ id, description }: { id: string; description: string }) =>
      api.setSpecDescription(id, description),
    onSuccess: () => { setNotice('Описание алгоритма сохранено'); refresh(); },
  });

  const fromInstance = useMutation({
    mutationFn: ({ iid, name }: { iid: string; name: string }) =>
      api.templateFromInstance(iid, name),
    onSuccess: (data) => {
      setTab('templates');
      setDraft(draftFromTemplate(data));
      setNotice(`Снят снапшот робота ${data.source_instance_id}`);
      refresh();
    },
  });

  const clone = useMutation({
    mutationFn: ({ id, name }: { id: string; name: string }) => api.cloneTemplate(id, name),
    onSuccess: (data) => {
      setTab('templates');
      setDraft(draftFromTemplate(data));
      refresh();
    },
  });

  const specs = library.data?.specs ?? [];
  const templates = library.data?.templates ?? [];
  const spec = specs.find((item) => item.id === draft?.spec_id);

  const startFromSpec = (specId: string) => {
    const item = specs.find((s) => s.id === specId);
    if (!item) return;
    setTab('templates');
    setDraft({
      ...emptyDraft(), spec_id: specId, name: item.title,
      description: item.description ?? '', instrument: item.instruments?.[0] ?? 'CNY',
      params: { ...item.defaults },
    });
  };

  const saveDraft = () => {
    if (!draft) return;
    saveTemplate.mutate(draftToPayload(draft));
  };

  const columns: ColumnDef<RobotTemplate>[] = [
    { accessorKey: 'name', header: 'Шаблон' },
    { accessorKey: 'spec_id', header: 'Алгоритм' },
    { accessorKey: 'instrument', header: 'Инструмент' },
    {
      id: 'deployments', header: 'На счетах',
      cell: ({ row }) => Number(row.original.deployments ?? 0),
    },
    {
      id: 'description', header: 'Идея',
      cell: ({ row }) => <span className="text-xs text-muted">
        {(row.original.description ?? '').slice(0, 70) || '—'}
      </span>,
    },
    {
      id: 'actions', header: '',
      cell: ({ row }) => <div className="flex flex-wrap gap-1">
        <button className="btn" onClick={() => setDraft(draftFromTemplate(row.original))}>Править</button>
        <button className="btn" onClick={() => clone.mutate({
          id: row.original.id, name: `${row.original.name} — копия`})}>Дублировать</button>
        <button className="btn" onClick={() => {
          setDeployId(row.original.id); setAccountIds([]);
        }}>Развернуть</button>
        <button className="btn" onClick={() => setShowDeployments(row.original.id)}>Копии</button>
        <button className="btn-danger" onClick={() => setDeleteId(row.original.id)}>Удалить</button>
      </div>,
    },
  ];

  if (library.isLoading) return <Loading />;
  if (library.isError) return <ErrorBox error={library.error} />;

  return (
    <div>
      {notice && <div className="mb-3 rounded-lg border border-line bg-elevated p-3 text-xs">
        {notice} <button className="btn ml-2" onClick={() => setNotice('')}>Закрыть</button>
      </div>}
      <Tabs tabs={[
        { id: 'algorithms', label: 'Алгоритмы' },
        { id: 'templates', label: 'Шаблоны роботов' },
      ]} value={tab} onChange={setTab}>
        <TabPanel value="algorithms">
          <Card title="Алгоритмы — что и почему торгуем">
            <p className="mb-3 text-xs text-muted">
              Описание алгоритма редактируется и сохраняется в библиотеке; код стратегии не меняется.
              Из алгоритма создаётся шаблон робота без счёта.
            </p>
            <div className="grid gap-3 md:grid-cols-2">
              {specs.map((item) => {
                const text = specDescription[item.id] ?? item.description ?? '';
                return <div key={item.id} className="rounded-lg border border-line bg-elevated p-3">
                  <div className="flex items-center justify-between">
                    <strong>{item.title}</strong>
                    <button className="btn" onClick={() => startFromSpec(item.id)}>Создать шаблон</button>
                  </div>
                  <p className="mt-1 text-[11px] text-muted">{item.about}</p>
                  <textarea className="input mt-2" rows={3} value={text}
                    aria-label={`Описание алгоритма ${item.title}`}
                    onChange={(e) => setSpecDescription((old) => ({ ...old, [item.id]: e.target.value }))} />
                  <button className="btn mt-2" disabled={describe.isPending}
                    onClick={() => describe.mutate({ id: item.id, description: text })}>
                    Сохранить описание
                  </button>
                </div>;
              })}
            </div>
            <div className="mt-3 border-t border-line pt-3">
              <p className="mb-2 text-xs text-muted">Сохранить работающего робота как шаблон:</p>
              <FromRobotForm disabled={fromInstance.isPending}
                onSave={(iid, name) => fromInstance.mutate({ iid, name })} />
            </div>
          </Card>
        </TabPanel>

        <TabPanel value="templates">
          {draft && <Card title={draft.id ? `Шаблон ${draft.id} · версия ${draft.version}` : 'Новый шаблон робота'}>
            <div className="grid gap-3 md:grid-cols-2">
              <label className="text-xs">Название
                <input className="input mt-1" value={draft.name}
                  onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
              </label>
              <label className="text-xs">Алгоритм
                <input className="input mt-1" value={draft.spec_id} readOnly />
              </label>
              <label className="text-xs md:col-span-2">Идея: что и почему торгуем
                <textarea className="input mt-1" rows={3} value={draft.description}
                  onChange={(e) => setDraft({ ...draft, description: e.target.value })} />
              </label>
              <label className="text-xs">Инструмент
                <input className="input mt-1" value={draft.instrument}
                  onChange={(e) => setDraft({ ...draft, instrument: e.target.value })} />
              </label>
              <label className="text-xs">Режим по умолчанию
                <select className="input mt-1" value={draft.mode}
                  onChange={(e) => setDraft({ ...draft, mode: e.target.value as 'paper' | 'live' })}>
                  <option value="paper">TEST</option><option value="live">LIVE</option>
                </select>
              </label>
              {spec && Object.entries(spec.schema ?? {}).map(([key, kind]) => (
                <label className="text-xs" key={key}>{key}
                  {kind === 'bool' ? (
                    <input className="ml-2" type="checkbox" checked={!!draft.params[key]}
                      onChange={(e) => setDraft({ ...draft,
                        params: { ...draft.params, [key]: e.target.checked } })} />
                  ) : (
                    <input className="input mt-1"
                      type={kind === 'int' || kind === 'float' ? 'number' : 'text'}
                      step={kind === 'float' ? '0.01' : undefined}
                      value={String(draft.params[key] ?? '')}
                      onChange={(e) => setDraft({ ...draft, params: { ...draft.params,
                        [key]: kind === 'int' || kind === 'float' ? Number(e.target.value) : e.target.value } })} />
                  )}
                </label>
              ))}
              <label className="text-xs">Режим цены
                <input className="input mt-1" value={draft.pricing} placeholder="signal / marketable / market"
                  onChange={(e) => setDraft({ ...draft, pricing: e.target.value })} />
              </label>
              <label className="text-xs">Капитал (TEST)
                <input className="input mt-1" type="number" value={draft.capital}
                  onChange={(e) => setDraft({ ...draft, capital: e.target.value })} />
              </label>
              <label className="text-xs">Экспозиция
                <input className="input mt-1" type="number" step="0.1" value={draft.exposure}
                  onChange={(e) => setDraft({ ...draft, exposure: e.target.value })} />
              </label>
              <label className="text-xs">Максимальный лот
                <input className="input mt-1" type="number" value={draft.max_qty}
                  onChange={(e) => setDraft({ ...draft, max_qty: e.target.value })} />
              </label>
              <label className="mt-1 flex items-center gap-2 text-xs">
                <input type="checkbox" checked={draft.trade_on_expiry}
                  onChange={(e) => setDraft({ ...draft, trade_on_expiry: e.target.checked })} />
                Торговать в день экспирации
              </label>
              <label className="text-xs">Времена запуска (HH:MM через запятую)
                <input className="input mt-1" value={draft.times}
                  onChange={(e) => setDraft({ ...draft, times: e.target.value })} />
              </label>
              <label className="text-xs">Дни недели (0=Пн … 6=Вс)
                <input className="input mt-1" value={draft.weekdays}
                  onChange={(e) => setDraft({ ...draft, weekdays: e.target.value })} />
              </label>
              <label className="mt-1 flex items-center gap-2 text-xs">
                <input type="checkbox" checked={draft.schedule_enabled}
                  onChange={(e) => setDraft({ ...draft, schedule_enabled: e.target.checked })} />
                Включить расписание при развёртывании
              </label>
            </div>
            <div className="mt-4 flex gap-2">
              <button className="btn-primary" disabled={saveTemplate.isPending || !draft.name}
                onClick={saveDraft}>Сохранить шаблон</button>
              <button className="btn" onClick={() => setDraft(null)}>Отмена</button>
            </div>
            {saveTemplate.error && <ErrorBox error={saveTemplate.error} />}
          </Card>}
          <Card title="Шаблоны роботов">
            <DataTable data={templates} columns={columns} sortable searchable
              storageKey="library" empty="Шаблонов пока нет — создайте его из алгоритма" />
            {clone.error && <ErrorBox error={clone.error} />}
            {remove.error && <ErrorBox error={remove.error} />}
          </Card>
          {showDeployments && <Card title={`Развёрнутые копии шаблона ${showDeployments}`}>
            {deployments.isLoading ? <Loading /> : (
              <div className="grid gap-2">
                {(deployments.data ?? []).map((row) => <div key={row.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line p-2 text-xs">
                  <span><strong>{row.id}</strong> · {row.account} · {row.mode} · {row.status}</span>
                  <span className={row.params_match ? 'text-muted' : 'text-warn'}>
                    {row.params_match ? 'параметры совпадают' : 'параметры отличаются'}
                  </span>
                  <button className="btn" disabled={apply.isPending}
                    onClick={() => apply.mutate({ tid: showDeployments, iid: row.id })}>
                    Применить шаблон
                  </button>
                </div>)}
              </div>
            )}
            <button className="btn mt-2" onClick={() => setShowDeployments(null)}>Закрыть</button>
          </Card>}
        </TabPanel>
      </Tabs>

      {deployId && <FormDialog title="Развернуть шаблон на счета"
        message="TEST-робот создаётся активным. LIVE-робот создаётся на паузе — заявки уйдут только после отдельного «Старт»."
        onCancel={() => setDeployId(null)}
        onConfirm={() => deploy.mutate({ id: deployId, ids: accountIds })}>
        {(accounts.data ?? []).map((acc) => {
          const id = String(acc.id);
          return <label className="flex items-center gap-2 text-xs" key={id}>
            <input type="checkbox" checked={accountIds.includes(id)}
              onChange={(e) => setAccountIds((old) => e.target.checked
                ? [...old, id] : old.filter((x) => x !== id))} />
            {String(acc.label ?? id)} · {String(acc.mode ?? 'LIVE').toUpperCase()}
          </label>;
        })}
        {accountIds.length === 0 && <span className="text-xs text-warn">Выберите хотя бы один счёт</span>}
        {deploy.error && <ErrorBox error={deploy.error} />}
      </FormDialog>}

      {deleteId && <ConfirmDialog open title="Удалить шаблон?"
        message="Шаблон можно удалить, только если на нём нет развёрнутых роботов."
        onCancel={() => setDeleteId(null)} onConfirm={() => remove.mutate(deleteId)} />}
    </div>
  );
}

function FromRobotForm({ disabled, onSave }: {
  disabled: boolean; onSave: (iid: string, name: string) => void;
}) {
  const robots = useQuery({ queryKey: keys.robots, queryFn: () => api.robots() });
  const [iid, setIid] = useState('');
  const [name, setName] = useState('');
  return <div className="flex flex-wrap items-end gap-2">
    <label className="text-xs">Робот
      <select className="input mt-1" value={iid} onChange={(e) => setIid(e.target.value)}>
        <option value="">выберите робота</option>
        {(robots.data ?? []).map((r) => <option key={r.id} value={r.id}>{r.id}</option>)}
      </select>
    </label>
    <label className="text-xs">Имя шаблона
      <input className="input mt-1" value={name} onChange={(e) => setName(e.target.value)} />
    </label>
    <button className="btn" disabled={disabled || !iid}
      onClick={() => onSave(iid, name)}>Сохранить в библиотеку</button>
  </div>;
}
