# Предпросмотр в Библиотеке и миграция путей
- Сделано: кнопка «Проверить на истории» в форме шаблона (`Library.tsx`, `backtestPreview.ts`), `inf/nan` в `/api/backtest-preview` → `null`; тесты 415 Python / 74 UI, сборка и `check-all.mjs` зелёные.
- Сделано: пути и индекс переведены на `/mnt/DiskD/LLM/projects/algo` и `knowledge/projects/algo/memory.db`, битый симлинк `infra/db/memory.db` исправлен, `94_context_cleanup.py` читает профиль `algo`.
- Сделано: `docs/decisions.md` 105 → 17 КБ, `PROGRESS.md` 36 → 8 КБ; полные версии — в архивах.
- [ ] Закоммитить, запушить и выложить на WSL, затем `./run.sh check-ui` и `/api/health`; сразу после записи.
- [ ] Сверить первые запуски по новым слотам M5; после 14:00 МСК 2 декабря; `sessions/2026-12-01_20-15_robot-daily-review/`.
