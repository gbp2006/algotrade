# Быстрый предпросмотр в Библиотеке и миграция путей

Статус: **в работе**

### 21:40 — Поиск незакрытых дефектов

Проверены открытые пункты `PLAN.md` (13) — почти все ждут слотов 2 декабря или
явного решения пользователя. Прогнаны `./run.sh test` (414 зелёных) и
`npm test` (71 зелёный), сборка. Сверены 102 API-маршрута с исходниками
`webui/src`: нашлась фича без кнопки — `POST /api/backtest-preview`
(предпросмотр параметров на истории), потерянная при переходе на React.

### 21:45 — Предпросмотр: `inf` ломал JSON

`algo/backtest_preview.py` отдавал `profit_factor=inf`, когда убыточных сделок
нет. Starlette сериализует JSON с `allow_nan=False`, поэтому такой ответ — 500,
а не сводка. Добавлен `_number()`: нечисловые `inf/nan` → `null`.
Тест `test_backtest_preview_is_json_safe_and_has_a_button` мокает `engine.run`
с `inf` и проверяет `json.dumps(..., allow_nan=False)`.

### 21:46 — Кнопка «Проверить на истории»

В форме шаблона (`webui/src/sections/Library.tsx`) добавлена кнопка и сводка:
сделки, net, PF, max DD, доля прибыльных, баров. Любая правка черновика
сбрасывает сводку. Чистое форматирование — `webui/src/lib/backtestPreview.ts`
(`previewSummary`, `previewCells`, PF `null` → ∞), 3 теста. `check-all.mjs`
открывает редактор шаблона и ждёт сводку, не меняя данные.

### 21:47 — Миграция путей и индекса

Рабочее дерево содержало незакоммиченную миграцию
`/mnt/DiskD/opencode-algo` → `/mnt/DiskD/LLM/projects/algo` (AGENTS, ONBOARDING,
`infra/db/memory.py`, `opencode.jsonc`). Дополнено: активные документы
(`sandbox-rules`, `how-to`, `robot-testing`, `moex-archive`, `autonomous-improvement-brief`,
`.opencode/commands/mem*`), докстринги `memory.py`, `infra/db/README.md`.
Битый симлинк `infra/db/memory.db` → несуществующий `knowledge/algo/memory.db`
перенаправлен на реальную базу `knowledge/projects/algo/memory.db`.
MCP-профили описаны по факту: конфиг генерирует `llm-mcp`, скрипт 96 — резерв.

### 22:00 — Уборка документов

`docs/decisions.md` разросся до 105 КБ: записи 24.11–29.11 (103 строки) вынесены
в `docs/decisions-archive-2026-12-01.md`, в рабочем файле остались 23 свежих ADR
(30.11–01.12). `PROGRESS.md` сжат с 36 КБ до 8 КБ: подробности 28.11–30.11 и
история аудита панели сохранены целиком в `reports/PROGRESS-archive-2026-12-01.md`.

`scripts/94_context_cleanup.py` больше не смотрит на удалённые адреса: корень —
`ALGO_ROOT` или `/mnt/DiskD/LLM/projects/algo`, профиль OpenCode —
`/mnt/DiskD/LLM/harnesses/opencode/profiles/algo`, база токенов — из `XDG_DATA_HOME`.
Проверка «чужих доменов» в индексе упрощена: путь в индексе относительный,
абсолютный путь или `../` — уже чужая запись. Сессии с потерянным статусом
поправлены: две финализированы записью «Конец:», у отложенной появился
следующий шаг. `memory.py check` чист, кроме текущей темы.

### 22:10 — Конец: предпросмотр в Библиотеке и миграция путей

Кнопка «Проверить на истории» вернулась в форму шаблона, `inf` больше не ломает
JSON; тесты 415 Python / 74 UI, сборка и `check-all.mjs` зелёные. Пути песочницы
и индекс переведены на `/mnt/DiskD/LLM/projects/algo` и
`/mnt/DiskD/LLM/knowledge/projects/algo/memory.db`, `memory.py check` чист.
Документы урезаны: `decisions.md` 105 → 17 КБ (архив 24.11–29.11),
`PROGRESS.md` 36 → 8 КБ (полная версия в `reports/PROGRESS-archive-2026-12-01.md`).

### 21:55 — Выкладка

Коммиты `ec1d85e` (предпросмотр) и `c7dc37a` (пути и сжатие документов)
запушены в `origin/master`. `./scripts/deploy_wsl.sh --apply --restart` —
231 файл совпал по MD5, web и scheduler active. `check-ui` через SSH-туннель на
`127.0.0.1:8080`: 7 разделов, 0 проблем (сводка предпросмотра появилась).
`/api/health` на WSL — OK без проблем и предупреждений, снаружи 401 (вход).

Статус: **решено**.
