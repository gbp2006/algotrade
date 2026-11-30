# 30.11.2026 19:00 — реплей пропущенных слотов планировщика (шаг 1 аудита панели)

## Постановка

Продолжение аудита панели 30.11 (`reports/2026-11-30-panel-audit-handoff.md`,
открытая задача №1). После ребутов WSL планировщик пишет
`SKIP ... пропущенный слот 18:10 без реплея`: у заданий роботов нет
`catchup_template`, а `scheduler_runs` имеет `UNIQUE(job_id, slot)`, поэтому
занятый слот нельзя записать повторно. Нужны: политика реплея (ADR),
механизм повторного запуска, кнопка в панели, тесты и полный цикл
(тесты → коммит/push → выкладка → проверка).

## Ход работы

- 19:00 — прочитаны handoff, `algo/scheduler.py`, `algo/robot_store.py`
  (`claim_run`/`finish_run`), `web/instances_api.py` (ручной `/api/live-run`
  с `flock`), `webui/src/sections/Robots.tsx` (вкладка «Задачи»), ADR 27/30.11.
- 19:15 — обсуждение политики: автоматический реплей боя запрещён (старый бар
  = заявка по неактуальным данным); ручной повтор — только для фонда/сервиса.
  Для сигнальных роботов — никакого реплея, только «Прогон сейчас» (есть).
- 19:30 — уточнение пользователя: ручного запуска нет **нигде**, у нас
  автоматизированная торговля. Термин «бой» убрать из лексикона.
  Правильные термины: «реальная торговля», «LIVE», «боевой контур» (сущность).
- 19:35 — итоговая политика (ADR 30.11):
  - Автоматический catch-up запрещён.
  - Ручной реплей удалён полностью (ни для кого, в том числе фонда).
  - `/api/live-run` и кнопка «Прогон сейчас» убраны — только планировщик.
  - Пропущенный слот → статус `skipped`; следующий запуск — только по расписанию.
  - Кнопка «Повторить» в журнале запусков удалена.
- Реализация:
  1. `algo/robot_store.py`: удалены `reclaim_run()`, оставлен `get_run()` для чтения.
  2. `algo/scheduler.py`: удалены `REPLAYABLE`, `replay_run()`; докстринг обновлён,
     терминология «бой» → «реальная торговля».
  3. `web/instances_api.py`: удалены `LIVE_RUN_LOCK`, `_live_run_guard()`,
     `_live_run_view()`, `POST /api/live-run`, `POST /scheduler/runs/{id}/replay`.
     Убраны импорты `fcntl`, `contextmanager`. Терминология в комментариях.
  4. `webui/src/lib/api.ts`: удалены `liveRun`, `schedulerReplayRun`; комментарий
     «Боевой контур» → «Реальная торговля».
  5. `webui/src/sections/Robots.tsx`: удалены `liveRun` и `replayMut` мутации,
     карточка «Прогон боя вручную», колонка «Повтор» в журнале запусков,
     поясняющий текст обновлён.
  6. `webui/check-all.mjs`: убраны маркеры «Прогон сейчас», «Повторить»,
     «Роботов в бою» → «Роботов в реальной торговле».
  7. Тесты:
     - `tests/test_scheduler.py`: удалены тесты реплея, добавлен
       `test_no_manual_replay_or_catchup_for_live`.
     - `tests/test_http_api.py`: удалён `test_scheduler_replay_endpoint`,
       добавлены `test_no_live_run_endpoint`, `test_no_scheduler_replay_endpoint`.
     - `tests/test_instances_api.py`: обновлён `test_form_uses_name_and_toggles`
       (проверка отсутствия «Прогон сейчас» и «Повторить»).
     - `webui/src/lib/api.test.ts`: удалён тест реплея.
     - `tests/test_live_run_guard.py`: удалён (тестировал удалённый лок).
- 19:55 — все тесты проходят: `./run.sh test` (52 тестовых файла), `npm test`
  (47 тестов), `npm run build`.
- Документация: `docs/decisions.md` (ADR), `docs/panel-manual.md`,
  `docs/MODULES.md`, `PROGRESS.md`.

## Файлы изменены

- `algo/robot_store.py`
- `algo/scheduler.py`
- `web/instances_api.py`
- `webui/src/lib/api.ts`
- `webui/src/sections/Robots.tsx`
- `webui/check-all.mjs`
- `tests/test_scheduler.py`
- `tests/test_http_api.py`
- `tests/test_instances_api.py`
- `tests/test_live_run_guard.py` (удалён)
- `webui/src/lib/api.test.ts`
- `docs/decisions.md`
- `docs/panel-manual.md`
- `docs/MODULES.md`
- `PROGRESS.md`

### 19:55 — Конец: политика пропущенных слотов реальной торговли

Автоматический catch-up запрещён (ADR 30.11), ручной реплей и `/api/live-run`
убраны — только планировщик по расписанию. Удалены: `replay_run`/`reclaim_run`,
`/api/scheduler/runs/{id}/replay`, `/api/live-run`, кнопка «Прогон сейчас»,
кнопка «Повторить» в журнале запусков. Пропущенный слот → `skipped`; следующий
запуск — по расписанию. Все тесты зелёные, документация обновлена.
Статус: **решено** (шаг 1 аудита панели).