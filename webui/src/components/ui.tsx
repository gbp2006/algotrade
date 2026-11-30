import * as TabsPrimitive from '@radix-ui/react-tabs';
import * as DialogPrimitive from '@radix-ui/react-dialog';
import {
  flexRender, getCoreRowModel, getSortedRowModel, useReactTable,
  type ColumnDef, type ColumnFiltersState, type SortingState, type VisibilityState,
} from '@tanstack/react-table';
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { TABLE_MAX_HEIGHT } from '../lib/tableLayout';
import { columnValues, filterValue, formatFilterValue, rowMatches } from '../lib/tableFilter';

export function Card({ title, children, action, className = '' }: {
  title?: string; children: ReactNode; action?: ReactNode; className?: string;
}) {
  return (
    <section className={`card ${className}`}>
      {(title || action) && (
        <header className="mb-3 flex items-center justify-between gap-3">
          {title && <h3 className="panel-title">{title}</h3>}
          {action}
        </header>
      )}
      {children}
    </section>
  );
}

export function Badge({ live }: { live: boolean }) {
  return <span className={live ? 'badge-live' : 'badge-test'}>{live ? 'LIVE' : 'TEST'}</span>;
}

export function Kpi({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="card min-w-[150px] flex-1">
      <div className="panel-title">{label}</div>
      <div className="num mt-1 text-xl font-semibold">{value}</div>
      {hint && <div className="mt-1 text-[11px] text-muted">{hint}</div>}
    </div>
  );
}

interface TabDef { id: string; label: string }

export function Tabs({ tabs, value, onChange, children }: {
  tabs: TabDef[]; value: string; onChange: (tab: string) => void; children: ReactNode;
}) {
  return (
    <TabsPrimitive.Root value={value} onValueChange={onChange} className="mt-4">
      <TabsPrimitive.List className="mb-3 flex flex-wrap gap-1 border-b border-line pb-2">
        {tabs.map((tab) => (
          <TabsPrimitive.Trigger
            key={tab.id}
            value={tab.id}
            className="rounded-md px-3 py-1.5 text-xs text-muted transition hover:bg-elevated hover:text-ink data-[state=active]:bg-accent data-[state=active]:text-white"
          >
            {tab.label}
          </TabsPrimitive.Trigger>
        ))}
      </TabsPrimitive.List>
      {children}
    </TabsPrimitive.Root>
  );
}

export function TabPanel({ value, children }: { value: string; children: ReactNode }) {
  return <TabsPrimitive.Content value={value} className="outline-none">{children}</TabsPrimitive.Content>;
}

export function DataTable<T>({ data, columns, empty = 'Данных пока нет',
  sortable = false, columnToggle = false, searchable = false,
  storageKey = '', maxHeight = TABLE_MAX_HEIGHT }: {
  data: T[]; columns: ColumnDef<T, unknown>[]; empty?: string;
  sortable?: boolean; columnToggle?: boolean; searchable?: boolean;
  storageKey?: string; maxHeight?: string;
}) {
  const load = <K,>(suffix: string, fallback: K): K => {
    if (!storageKey) return fallback;
    try {
      const raw = localStorage.getItem(`dt:${storageKey}:${suffix}`);
      return raw ? JSON.parse(raw) as K : fallback;
    } catch { return fallback; }
  };
  const [sorting, setSorting] = useState<SortingState>(() => load('sort', []));
  const [visibility, setVisibility] = useState<VisibilityState>(() => load('cols', {}));
  const [columnOrder, setColumnOrder] = useState<string[]>(() => load('order', [] as string[]));
  const [columnFilters, setColumnFilters] = useState<ColumnFiltersState>(
    () => load('filters', [] as ColumnFiltersState));
  const [dragging, setDragging] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [filterOpen, setFilterOpen] = useState(false);
  const [columnsOpen, setColumnsOpen] = useState(false);
  const [pickerField, setPickerField] = useState<string | null>(null);
  const [pickerQuery, setPickerQuery] = useState('');
  const filterRef = useRef<HTMLDivElement>(null);
  const columnsRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!storageKey) return;
    localStorage.setItem(`dt:${storageKey}:sort`, JSON.stringify(sorting));
    localStorage.setItem(`dt:${storageKey}:cols`, JSON.stringify(visibility));
    localStorage.setItem(`dt:${storageKey}:order`, JSON.stringify(columnOrder));
    localStorage.setItem(`dt:${storageKey}:filters`, JSON.stringify(columnFilters));
  }, [sorting, visibility, columnOrder, columnFilters, storageKey]);
  useEffect(() => {
    if (!filterOpen && !columnsOpen) return;
    const onDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (filterOpen && filterRef.current && !filterRef.current.contains(target)) {
        setFilterOpen(false);
        setPickerField(null);
      }
      if (columnsOpen && columnsRef.current && !columnsRef.current.contains(target)) setColumnsOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      setFilterOpen(false);
      setColumnsOpen(false);
      setPickerField(null);
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [filterOpen, columnsOpen, pickerField]);

  // Ссылка на отфильтрованный массив обязана быть стабильной между
  // перерисовками: react-table на новую ссылку `data` ставит в очередь
  // resetPageIndex → setState → перерисовка → снова новая ссылка. Это
  // бесконечный цикл, который вешал вкладку (поиск по строкам в «Счетах»).
  // Сначала строковый поиск, затем быстрый фильтр по выбранным значениям
  // колонок. Оба прохода на одной мемоизированной ссылке — без этого
  // react-table зацикливает setState на новой ссылке `data`.
  const rows = useMemo(() => {
    let result = data;
    if (searchable && query.trim()) result = result.filter((row) => rowMatches(row, query));
    if (columnFilters.length) {
      result = result.filter((row) => columnFilters.every(
        ({ id, value }) => filterValue((row as Record<string, unknown>)[id]) === String(value)));
    }
    return result;
  }, [data, query, searchable, columnFilters]);
  const table = useReactTable({
    data: rows, columns,
    state: { sorting, columnVisibility: visibility, columnOrder },
    onSortingChange: setSorting,
    onColumnVisibilityChange: setVisibility,
    onColumnOrderChange: setColumnOrder,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    // Пагинации в таблице нет: авто-сброс индекса страницы только дёргает
    // состояние на каждую новую ссылку data — источник того же цикла.
    autoResetPageIndex: false,
  });

  // Быстрый фильтр строим только по колонкам с реальным полем данных.
  // Сервисные колонки («Действия», «Закрыть позиции») фильтровать нечем.
  const filterColumns = columns
    .map((column) => ({ column, field: (column as { accessorKey?: unknown }).accessorKey }))
    .filter((item): item is { column: ColumnDef<T, unknown>; field: string } =>
      typeof item.field === 'string');
  const columnLabel = (column: ColumnDef<T, unknown>) =>
    typeof column.header === 'string' ? column.header : ((column as { id?: string }).id ?? '');
  const currentFilter = (field: string) =>
    columnFilters.find((item) => item.id === field)?.value ?? '';
  const setFilter = (field: string, value: string) => setColumnFilters((prev) => {
    const rest = prev.filter((item) => item.id !== field);
    return value ? [...rest, { id: field, value }] : rest;
  });
  const resetFilters = () => {
    setColumnFilters([]);
    setQuery('');
  };

  // Порядок храним для всех колонок, включая скрытые: при обратном включении
  // колонка вернётся на своё место, а не в конец таблицы.
  const reorder = (from: string, to: string) => {
    if (!from || from === to) return;
    const ids = [...new Set([...columnOrder, ...table.getAllLeafColumns().map((c) => c.id)])];
    const src = ids.indexOf(from);
    const dst = ids.indexOf(to);
    if (src < 0 || dst < 0) return;
    ids.splice(src, 1);
    ids.splice(dst, 0, from);
    setColumnOrder(ids);
  };
  const shown = rows.length;
  if (!data.length) return <div className="empty">{empty}</div>;
  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center gap-3">
        {searchable && (
          <input className="input w-64" placeholder="Поиск по строкам таблицы"
            value={query} onChange={(e) => setQuery(e.target.value)} />
        )}
        <span className="text-[11px] text-muted">
          Строк: {shown}{shown !== data.length ? ` из ${data.length}` : ''}
        </span>
        {columnToggle && (
          <>
            <div className="relative" ref={filterRef}>
              <button type="button" className="btn" onClick={() => {
                setFilterOpen(!filterOpen);
                setColumnsOpen(false);
                setPickerField(null);
                setPickerQuery('');
              }}>Фильтр {filterOpen ? '▴' : '▾'}</button>
              {filterOpen && (
                <div className="absolute left-0 z-30 mt-1 w-72 rounded-lg border border-line bg-surface p-3 shadow-xl">
                  <div className="panel-title mb-2">Быстрый фильтр</div>
                  <div className="grid gap-1">
                    {filterColumns.map(({ column, field }) => {
                      const active = String(currentFilter(field));
                      const query = pickerQuery.trim().toLowerCase();
                      const values = columnValues(data, field)
                        .filter((value) => formatFilterValue(value, field).toLowerCase().includes(query));
                      return (
                        <div key={field} className="flex items-center justify-between gap-2 text-[11px]">
                          <span className="text-muted">{columnLabel(column)}</span>
                          <div className="relative">
                            <button type="button" className="btn px-2 py-0.5 text-[11px]"
                              onClick={() => {
                                setPickerField(pickerField === field ? null : field);
                                setPickerQuery('');
                              }}>
                              {active ? formatFilterValue(active, field) : 'Все'} ▾
                            </button>
                            {pickerField === field && (
                              <div className="absolute right-0 z-40 mt-1 w-48 rounded-lg border border-line bg-surface p-2 shadow-xl">
                                <input className="input w-full" placeholder="Найти значение"
                                  value={pickerQuery} onChange={(e) => setPickerQuery(e.target.value)}
                                  autoFocus />
                                <div className="mt-1 max-h-40 overflow-y-auto">
                                  <button type="button"
                                    className="block w-full rounded px-2 py-1 text-left text-[11px] hover:bg-elevated"
                                    onClick={() => { setFilter(field, ''); setPickerField(null); }}>
                                    Все
                                  </button>
                                  {values.map((value) => (
                                    <button key={value} type="button"
                                      className={`block w-full rounded px-2 py-1 text-left text-[11px] ${
                                        active === value ? 'bg-accent text-white' : 'hover:bg-elevated'}`}
                                      onClick={() => { setFilter(field, value); setPickerField(null); }}>
                                      {formatFilterValue(value, field)}
                                    </button>
                                  ))}
                                  {!values.length && (
                                    <div className="px-2 py-1 text-[11px] text-muted">Нет значений</div>
                                  )}
                                </div>
                              </div>
                            )}
                          </div>
                        </div>
                      );
                    })}
                    {!filterColumns.length && (
                      <span className="text-[11px] text-muted">Фильтруемых колонок нет</span>
                    )}
                  </div>
                  <div className="mt-3 flex gap-2">
                    <button type="button" className="btn" onClick={() => {
                      resetFilters();
                      setPickerField(null);
                    }}>Сбросить</button>
                    <button type="button" className="btn" onClick={() => setFilterOpen(false)}>Закрыть</button>
                  </div>
                </div>
              )}
            </div>
            <div className="relative" ref={columnsRef}>
              <button type="button" className="btn" onClick={() => {
                setColumnsOpen(!columnsOpen);
                setFilterOpen(false);
              }}>Колонки {columnsOpen ? '▴' : '▾'}</button>
              {columnsOpen && (
                <div className="absolute left-0 z-30 mt-1 max-h-[70vh] w-56 overflow-y-auto rounded-lg border border-line bg-surface p-3 shadow-xl">
                  <div className="panel-title mb-2">Видимость колонок</div>
                  <div className="grid gap-1">
                    {table.getAllLeafColumns().filter((c) => c.getCanHide()).map((c) => (
                      <label key={c.id} className="flex items-center gap-2 text-[11px]">
                        <input type="checkbox" checked={c.getIsVisible()}
                          onChange={c.getToggleVisibilityHandler()} />
                        {columnLabel(c.columnDef)}
                      </label>
                    ))}
                  </div>
                  <div className="mt-2 text-[10px] text-muted">Порядок — перетаскиванием заголовков.</div>
                  <div className="mt-3">
                    <button type="button" className="btn" onClick={() => setColumnsOpen(false)}>Закрыть</button>
                  </div>
                </div>
              )}
            </div>
          </>
        )}
      </div>
      {searchable && !shown && <div className="empty">Ничего не найдено</div>}
      <div className="overflow-auto rounded-lg border border-line" style={{ maxHeight }}>
        <table className="w-full min-w-[640px] border-collapse">
          <thead>{table.getHeaderGroups().map((group) => (
            <tr key={group.id}>
              <th className="th sticky top-0 z-10 w-10 bg-surface text-center">№</th>
              {group.headers.map((header) => (
                <th key={header.id}
                  className={`th sticky top-0 z-10 bg-surface ${dragging === header.id ? 'opacity-50' : ''}`}
                  draggable={columnToggle}
                  title={columnToggle ? 'Перетащите, чтобы поменять колонки местами' : undefined}
                  onClick={sortable && header.column.getCanSort()
                    ? header.column.getToggleSortingHandler() : undefined}
                  onDragStart={(event) => {
                    setDragging(header.column.id);
                    event.dataTransfer.effectAllowed = 'move';
                    event.dataTransfer.setData('text/plain', header.column.id);
                  }}
                  onDragOver={(event) => {
                    if (!columnToggle) return;
                    event.preventDefault();
                    event.dataTransfer.dropEffect = 'move';
                  }}
                  onDrop={(event) => {
                    if (!columnToggle) return;
                    event.preventDefault();
                    reorder(dragging ?? event.dataTransfer.getData('text/plain'), header.column.id);
                    setDragging(null);
                  }}
                  onDragEnd={() => setDragging(null)}
                  style={{ cursor: columnToggle ? 'grab' : sortable && header.column.getCanSort() ? 'pointer' : undefined }}>
                  {header.isPlaceholder ? null : flexRender(header.column.columnDef.header, header.getContext())}
                  {sortable && header.column.getCanSort() && (
                    <span className="ml-1 text-[10px] text-muted">
                      {{ asc: '▲', desc: '▼' }[header.column.getIsSorted() as string] ?? '↕'}
                    </span>
                  )}
                </th>
              ))}</tr>
          ))}</thead>
          <tbody>{table.getRowModel().rows.map((row, index) => (
            <tr key={row.id} className="hover:bg-elevated">
              <td className="td num w-10 text-center text-muted">{index + 1}</td>
              {row.getVisibleCells().map((cell) => (
                <td key={cell.id} className="td">{flexRender(cell.column.columnDef.cell, cell.getContext())}</td>
              ))}
            </tr>
          ))}</tbody>
        </table>
      </div>
    </div>
  );
}

export function ConfirmDialog({ open, title, message, onConfirm, onCancel }: {
  open: boolean; title: string; message: string;
  onConfirm: () => void; onCancel: () => void;
}) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={(next) => { if (!next) onCancel(); }}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-40 bg-black/60" />
        <DialogPrimitive.Content className="fixed left-1/2 top-1/2 z-50 w-[min(420px,92vw)] -translate-x-1/2 -translate-y-1/2 rounded-card border border-line bg-surface p-6 shadow-2xl">
          <DialogPrimitive.Title className="text-base font-semibold">{title}</DialogPrimitive.Title>
          <DialogPrimitive.Description className="mt-2 text-sm text-muted">{message}</DialogPrimitive.Description>
          <div className="mt-5 flex justify-end gap-2">
            <button type="button" className="btn" onClick={onCancel}>Отмена</button>
            <button type="button" className="btn-danger" onClick={onConfirm}>Подтвердить</button>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

export function FormDialog({ title, message, onConfirm, onCancel, children,
  confirmLabel = 'Сохранить', confirmDisabled = false }: {
  title: string; message?: string; onConfirm: () => void; onCancel: () => void;
  children: ReactNode; confirmLabel?: string; confirmDisabled?: boolean;
}) {
  return (
    <DialogPrimitive.Root open onOpenChange={(next) => { if (!next) onCancel(); }}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-40 bg-black/60" />
        <DialogPrimitive.Content className="fixed left-1/2 top-1/2 z-50 max-h-[90dvh] w-[min(440px,92vw)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-card border border-line bg-surface p-6 shadow-2xl">
          <DialogPrimitive.Title className="text-base font-semibold">{title}</DialogPrimitive.Title>
          {message && <DialogPrimitive.Description className="mt-1 text-xs text-muted">{message}</DialogPrimitive.Description>}
          <div className="mt-4 grid gap-3">{children}</div>
          <div className="mt-5 flex justify-end gap-2">
            <button type="button" className="btn" onClick={onCancel}>Отмена</button>
            <button type="button" className="btn-primary" disabled={confirmDisabled}
              onClick={onConfirm}>{confirmLabel}</button>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

export function JsonDialog({ title, value, onClose }: {
  title: string; value: Record<string, unknown> | null; onClose: () => void;
}) {
  return (
    <DialogPrimitive.Root open={value !== null} onOpenChange={(next) => { if (!next) onClose(); }}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-40 bg-black/60" />
        <DialogPrimitive.Content className="fixed left-1/2 top-1/2 z-50 max-h-[80vh] w-[min(640px,92vw)] -translate-x-1/2 -translate-y-1/2 overflow-auto rounded-card border border-line bg-surface p-6 shadow-2xl">
          <DialogPrimitive.Title className="text-base font-semibold">{title}</DialogPrimitive.Title>
          <pre className="num mt-3 overflow-x-auto rounded-lg bg-elevated p-3 text-[11px] leading-relaxed">
            {JSON.stringify(value ?? {}, null, 2)}
          </pre>
          <div className="mt-4 flex justify-end">
            <button type="button" className="btn" onClick={onClose}>Закрыть</button>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

export function Loading() {
  return <div className="grid gap-3 sm:grid-cols-3">{[0, 1, 2].map((n) => (
    <div key={n} className="skeleton h-20" />))}</div>;
}

export function ErrorBox({ error }: { error: unknown }) {
  const message = error instanceof Error ? error.message : String(error);
  return <div className="rounded-lg border border-loss bg-surface p-3 text-xs text-loss">{message}</div>;
}
