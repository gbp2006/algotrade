import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { api, keys } from './lib/api';
import { hydrate, offline, offlineRead } from './lib/offline';
import { money } from './lib/format';
import type { Section } from './lib/types';
import { useUi } from './store/ui';
import { EntityDetails } from './components/EntityDetails';
import { ConfirmDialog } from './components/ui';
import { Portfolio } from './sections/Portfolio';
import { Charts } from './sections/Charts';
import { Library } from './sections/Library';
import { Robots } from './sections/Robots';
import { Accounts } from './sections/Accounts';
import { History } from './sections/History';
import { Logs } from './sections/Logs';

const sections: { id: Section; label: string; icon: string; path: string }[] = [
  { id: 'portfolio', label: 'Портфель и обзор', icon: '▦', path: '/portfolio' },
  { id: 'charts', label: 'Торговля и графики', icon: '⌁', path: '/charts' },
  { id: 'library', label: 'Алгоритмы и шаблоны', icon: '▤', path: '/library' },
  { id: 'robots', label: 'Роботы', icon: '⛭', path: '/robots' },
  { id: 'accounts', label: 'Счета и брокеры', icon: '▣', path: '/accounts' },
  { id: 'history', label: 'Операции и сделки', icon: '≡', path: '/history' },
  { id: 'logs', label: 'Логи и диагностика', icon: '⚙', path: '/logs' },
];

const content: Record<Section, () => JSX.Element> = {
  portfolio: Portfolio,
  charts: Charts,
  library: Library,
  robots: Robots,
  accounts: Accounts,
  history: History,
  logs: Logs,
};

// Прямая ссылка /robots (и /ui/robots) должна открывать раздел «Роботы»,
// а не последний сохранённый в localStorage. Раньше URL не читался вообще.
export const sectionFromPath = (pathname: string): Section => {
  const path = pathname.replace(/^\/ui(?=\/|$)/, '') || '/';
  return sections.find((item) => item.path === path)?.id ?? 'portfolio';
};

export function App() {
  const ui = useUi();
  const nav = useRef<HTMLElement>(null);

  useEffect(() => {
    const sync = () => {
      const next = sectionFromPath(window.location.pathname);
      if (next !== useUi.getState().section) useUi.getState().setSection(next);
    };
    sync();
    window.addEventListener('popstate', sync);
    return () => window.removeEventListener('popstate', sync);
  }, []);
  useEffect(() => {
    const menu = nav.current;
    const active = menu?.querySelector<HTMLElement>('[aria-current="page"]');
    if (!menu || !active || menu.scrollWidth <= menu.clientWidth) return;
    const menuBounds = menu.getBoundingClientRect();
    const activeBounds = active.getBoundingClientRect();
    if (activeBounds.left < menuBounds.left || activeBounds.right > menuBounds.right) {
      menu.scrollLeft += activeBounds.left - menuBounds.left - 12;
    }
  }, [ui.section]);
  const queryClient = useQueryClient();
  const [confirmTrading, setConfirmTrading] = useState<boolean | null>(null);
  const [offlineCount, setOfflineCount] = useState(0);
  const health = useQuery({ queryKey: keys.health, queryFn: api.health, refetchInterval: 60_000 });
  const analytics = useQuery({ queryKey: keys.analytics, queryFn: api.analytics, refetchInterval: 30_000 });
  const trading = useQuery({
    queryKey: ['trading-status'], queryFn: api.tradingStatus, refetchInterval: 30_000,
  });
  const toggleTrading = useMutation({
    mutationFn: (enabled: boolean) => api.tradingToggle(enabled),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['trading-status'] }),
  });
  useEffect(() => {
    const data = analytics.data;
    if (!data) return;
    const cached = data.real.map((account) => ({
      id: account.id, label: account.label, mode: 'live' as const,
      equity: account.equity, cachedAt: 0,
    }));
    void hydrate({ accounts: cached });
  }, [analytics.data]);

  useEffect(() => {
    if (!analytics.error) return;
    void offlineRead(() => offline.accounts.count()).then((count) => setOfflineCount(count ?? 0));
  }, [analytics.error]);

  const ActiveSection = content[ui.section];
  const equity = analytics.data?.real.reduce((sum, item) => sum + (item.equity ?? 0), 0);
  const healthMessages = [...(health.data?.problems ?? []), ...(health.data?.warnings ?? [])];
  const connection = health.error ? { label: 'Нет связи с панелью', color: 'text-loss' }
    : !health.data ? { label: 'Проверяем связь', color: 'text-muted' }
      : health.data.problems?.length ? { label: 'Сбой панели', color: 'text-loss' }
        : health.data.warnings?.length ? { label: 'Есть предупреждения', color: 'text-warn' }
          : { label: 'Связь в норме', color: 'text-gain' };
  const pathPrefix = /^\/ui(?:\/|$)/.test(window.location.pathname) ? '/ui' : '';

  return (
    <div className="min-h-screen lg:grid lg:grid-cols-[224px_minmax(0,1fr)]">
      <aside className="min-w-0 border-b border-line bg-surface lg:sticky lg:top-0 lg:h-dvh lg:border-b-0 lg:border-r">
        <div className="flex items-center justify-between gap-3 px-4 py-3 lg:mb-4 lg:justify-start lg:py-5">
          <div className="flex items-center gap-3">
            <span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>
            <b className="text-base font-semibold tracking-tight">Autopilot</b>
          </div>
          <details className="relative lg:hidden">
            <summary className="btn cursor-pointer">Настройки</summary>
            <div className="absolute right-0 z-30 mt-2 grid min-w-40 gap-1 rounded-lg border border-line bg-surface p-2 shadow-xl">
              <DisplaySettings />
            </div>
          </details>
        </div>
        <nav ref={nav} aria-label="Разделы панели" className="flex gap-1 overflow-x-auto px-3 pb-2 lg:grid lg:overflow-visible">
          {sections.map((item) => (
            <button
              key={item.id}
              type="button"
              aria-current={ui.section === item.id ? 'page' : undefined}
              onClick={() => {
                const path = pathPrefix + item.path;
                if (window.location.pathname === path && !window.location.search) return;
                window.history.pushState(null, '', path);
                window.dispatchEvent(new PopStateEvent('popstate'));
              }}
              className={`flex shrink-0 items-center gap-2 whitespace-nowrap rounded-lg px-3 py-2.5 text-left text-xs font-medium transition ${
                ui.section === item.id ? 'bg-accent text-white' : 'text-muted hover:bg-elevated hover:text-ink'}`}
            >
              <span aria-hidden="true" className="w-5 text-center text-base leading-none">{item.icon}</span>
              {item.label}
            </button>
          ))}
        </nav>
        <div className="mx-3 mt-4 hidden gap-1 border-t border-line pt-4 lg:grid">
          <DisplaySettings />
        </div>
      </aside>

      <main className="min-w-0">
        <header className="sticky top-0 z-20 border-b border-line bg-surface">
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-line px-3 py-2 lg:px-5">
            <div className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-1">
              <span role="status" title={[...healthMessages, health.data?.checked].filter(Boolean).join(' · ')}
                className={`flex items-center gap-2 text-xs font-medium ${connection.color}`}>
                <span aria-hidden="true" className="h-2 w-2 rounded-full bg-current" />
                {connection.label}
              </span>
              {healthMessages[0] && <span className="text-[11px] text-muted">{healthMessages[0]}</span>}
              {analytics.error && (
                <span className="text-xs text-warn">Данные счетов недоступны · в кэше {offlineCount}</span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <button type="button" className={trading.data?.enabled ? 'btn-danger' : 'btn'}
                disabled={!trading.data || trading.isError || toggleTrading.isPending}
                onClick={() => setConfirmTrading(!trading.data?.enabled)}>
                Торговля: {trading.isError ? 'нет данных' : trading.data?.enabled === true ? 'ВКЛ' : trading.data ? 'ВЫКЛ' : 'загрузка'}
              </button>
              {trading.data?.next_run && <span className="text-[11px] text-muted">Следующий запуск {trading.data.next_run}</span>}
              {toggleTrading.isError && <span role="alert" className="text-xs text-loss">Режим торговли не изменён</span>}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 px-3 py-2 lg:gap-3 lg:px-5">
            <div role="group" aria-label="Режим счетов" className="flex rounded-lg border border-line p-0.5">
              {(['ALL', 'LIVE'] as const).map((mode) => (
                <button key={mode} type="button" aria-pressed={ui.mode === mode}
                  className={`rounded-md px-3 py-1 text-[11px] ${ui.mode === mode ? 'bg-accent text-white' : 'text-muted'}`}
                  onClick={() => ui.setMode(mode)}>
                  {mode === 'ALL' ? 'Все' : 'Боевые'}
                </button>
              ))}
            </div>
            <select aria-label="Счёт в панели" className="input w-auto max-w-[min(240px,100%)]" value={ui.accountId}
              onChange={(e) => ui.setAccount(e.target.value)}>
              <option value="">Все счета</option>
              {(analytics.data?.real ?? []).map((account) => (
                <option key={account.id} value={account.id}>{account.label}</option>
              ))}
            </select>
            <span className="num text-xs text-muted">
              Всего на боевых счетах <strong className="font-semibold text-ink">{equity === undefined ? '—' : `${money(equity)} ₽`}</strong>
            </span>
          </div>
        </header>
        <div className="p-3 sm:p-5"><ActiveSection /></div>
      </main>
      <EntityDetails />
      <ConfirmDialog
        open={confirmTrading !== null}
        title={confirmTrading ? 'Включить реальную торговлю' : 'Выключить реальную торговлю'}
        message={confirmTrading
          ? 'Будут включены расписания активных боевых роботов. Заявки уйдут брокеру по их сигналам. Убедитесь, что на счёте достаточно средств и вы согласны с риском.'
          : 'Расписания боевых роботов будут выключены. Открытые позиции у брокера останутся.'}
        onCancel={() => setConfirmTrading(null)}
        onConfirm={() => {
          if (confirmTrading !== null) toggleTrading.mutate(confirmTrading);
          setConfirmTrading(null);
        }}
      />
    </div>
  );
}

function DisplaySettings() {
  const ui = useUi();
  return <>
    <button type="button" className="btn flex items-center gap-2 text-left" onClick={ui.toggleTheme}>
      <span aria-hidden="true">◐</span>{ui.theme === 'dark' ? 'Светлая тема' : 'Тёмная тема'}
    </button>
    <button type="button" className="btn flex items-center gap-2 text-left" onClick={ui.toggleDensity}>
      <span aria-hidden="true">≡</span>{ui.density === 'compact' ? 'Комфортный вид' : 'Компактный вид'}
    </button>
    <button type="button" className="btn flex items-center gap-2 text-left" onClick={() => {
      void api.logout().finally(() => { window.location.href = '/login'; });
    }}>
      <span aria-hidden="true">↗</span>Выйти
    </button>
  </>;
}
