# 29.11 22:02 — UX-панель: информационные панели и разбор контроля исполнения

### 22:02 — Постановка
Пользователь: «давай дальше улучшать панель, что не сделано?» и «как происходит
контроль исполнения сделок?». На вопрос о приоритете выбран вариант «Мелкие
UX-правки»: вернуть утерянные информационные панели и переименовать кнопку.

### Что не сделано (audit)
- Явный ToDo: импорт/экспорт готовых идей в Библиотеке (`PROGRESS.md`,
  `ONBOARDING.md`, `decisions.md` ADR 29.11, `panel-manual.md`): ни API, ни кнопки.
- Открытый вопрос 29.11: «Создать шаблон» → «Дублировать в шаблон».
- Проверка первого реального прогона 30.11: фонд 10:05 и `live-run` 13:30–13:55
  с новым `ALGO_JOB_OWNER` (рестарт планировщика сделан 29.11).
- `reports/research/backlog.md` п. 25 частично устарел: KPI-полоса и «Портфель
  против депозита» были в Jinja-UI 24.11 и потерялись при переходе на React.
- Сайзинг от свободного кэша — только отдельным ADR (инвариант: весь equity).

### 22:05–22:12 — Правка
- Добавлен `webui/src/lib/infoPanels.ts`: чистые `tradeStrip()` (четыре числа +
  подстрока) и `depositCompare()` (equity, операции, позиции, P&L + пояснение про
  убранный бумажный контур). Тест `infoPanels.test.ts`.
- `Charts.tsx`: полоса KPI над графиком, данные из `/api/trading/status`,
  `/api/instances`, `/api/journal`, `/api/runtime`, `/api/cash-flows`.
- `Accounts.tsx`: карточка «Портфель против депозита» на вкладке «Счета»,
  сравнение, адаптированное под реальные счета (без виртуального капитала).
- `Library.tsx`: кнопка «Дублировать в шаблон»; регрессия в `check-all.mjs`
  и обновление `panel-manual.md`, `MODULES.md`, `decisions.md`, `PROGRESS.md`.
- Ошибки локально: `toLocaleString('ru-RU')` даёт неразрывный пробел — тест
  сравнивает с нормализацией; TS strict потребовал `cells[0]?.value`. Исправлено.
- Проверки: npm 32/32, `npm run build` OK, `./run.sh test` exit 0.

### 22:13 — Выкладка
Коммит `6184ca9` запушен; `deploy_wsl.sh --apply --restart` — 211 файлов, md5 OK,
web и scheduler active. `./run.sh check-ui` — `problems: []`, `/api/health` OK
(`problems=[]`, `warnings=[]`, `stop=false`). Реальные заявки не отправлялись.

### Контроль исполнения (разбор для ответа)
```
SYSTEMD scheduler (ALGO_SCHEDULER_MODE=robots) → algo/scheduler.py (inst:*)
 → ALGO_JOB_OWNER→--instance → scripts/34_live_execute.py
 → algo/live_signal.collect() (сигнал + robot_decisions)
 → live_settings_from_store() (только активные LIVE и enabled-счета)
 → свежий account_equity → size_contracts() → лимиты/экспирация/котировка/reconcile
 → OrderGateway.submit() → Finam place_limit/place_market(client_order_id)
 → trades.db + live.csv + live_run[_<id>].json + runtime_state
 → панель: «История», «Заявки брокера», дневник робота, «Логи».
```
Идемпотентность: `client_id` от остатка `delta`; `executed_qty` = MAX, partial
догоняется новой заявкой. Авария (uncertain/расхождение) → авто-пауза только
роботов проблемного счёта (`auto_pause_account`), STOP_REAL удалён. Отмена заявок
есть в адаптере, но раннером не вызывается. Нет ARM, `FINAM_ALLOW_TRADING`,
репетиции, дневного лимита убытка, ATR-сайзинга, Reduce-Only и новостного фильтра.

### Открытые вопросы
- Импорт/экспорт идей в Библиотеку — остаётся ToDo, не трогался.
- Первая реальная сессия 30.11: проверить прогоны 10:05 и 13:30–13:55.

### 22:15 — Конец: UX-панель и разбор контроля исполнения
Возвращены полоса KPI в «Торговле» и карточка «Портфель против депозита» в
«Счетах» (без бумажного капитала), кнопка шаблона переименована. Всё
закоммичено, запушено и выложено на WSL с проверкой UI и health. Разбор
исполнения передан пользователю в чате; ToDo по импорту идей и проверка
прогонов 30.11 остаются открытыми. Статус: **решено** (по выбранным правкам).
Файлы: `webui/src/lib/infoPanels.ts`, `infoPanels.test.ts`, `Charts.tsx`,
`Accounts.tsx`, `Library.tsx`, `check-all.mjs`, docs, `PROGRESS.md`.
