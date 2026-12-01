#!/usr/bin/env bash
# Безопасная выкладка кода на WSL: только whitelist, без --delete.
#
#   ./scripts/deploy_wsl.sh              # dry-run: что изменится (по умолчанию)
#   ./scripts/deploy_wsl.sh --apply      # скопировать + сверить md5
#   ./scripts/deploy_wsl.sh --apply --restart  # ещё и перезапустить панель и планировщик
#   ./scripts/deploy_wsl.sh --list       # только список файлов whitelist'а
#
# Настройки: ALGO_WSL (по умолчанию wsl-algo), ALGO_WSL_DIR (по умолчанию
# ~/algotrading). Секреты, данные, журналы и БД НЕ передаются — только код и
# документация. Перезапуск служб — только с явным --restart.
set -euo pipefail
shopt -s nullglob

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

REMOTE="${ALGO_WSL:-wsl-algo}"
REMOTE_DIR="${ALGO_WSL_DIR:-~/algotrading}"
APPLY=0
RESTART=0
LIST=0

for arg in "$@"; do
  case "$arg" in
    --apply) APPLY=1 ;;
    --restart) RESTART=1 ;;
    --list) LIST=1 ;;
    -h|--help)
      sed -n '2,10p' "$0"
      exit 0 ;;
    *) echo "неизвестный флаг: $arg" >&2; exit 2 ;;
  esac
done

SOURCE_FILES=(
  run.sh requirements.txt AGENTS.md PROGRESS.md README.md
  algo/*.py algo/broker/*.py algo/strategies/*.py
  scripts/*.py scripts/README.md scripts/deploy_wsl.sh scripts/start_project.sh
  tests/*.py
  web/*.py web/static/img/*
  docs/*.md docs/strategies/*.md docs/sources/*.md
  infra/db/memory.py infra/db/schema.sql infra/db/schema_timescale.sql infra/systemd/*.service infra/systemd/*.timer
  infra/systemd/*.service.d/* infra/systemd/*.conf infra/logrotate/* infra/windows/*.ps1 infra/windows/.wslconfig
)

FILES=("${SOURCE_FILES[@]}" webui/dist/index.html webui/dist/assets/*)

# Защита от случайного попадания секретов и состояния в выгрузку.
for f in "${FILES[@]}"; do
  if [ -d "$f" ]; then
    echo "ОТКАЗ: в списке выкладки допустимы только файлы: $f" >&2
    exit 2
  fi
  case "$f" in
    /*|*..*|.env|.env.*|*/data/*|*/results/*|*/infra/db/*.db*|*/.venv/*|*/materials/*|*/cources/*|*/cache/*|*/.cache/*|*__pycache__*|*.pyc)
      echo "ОТКАЗ: файл вне whitelist-ограничений: $f" >&2
      exit 2 ;;
  esac
done

if [ "$LIST" = 1 ]; then
  printf '%s\n' "${FILES[@]}"
  exit 0
fi

if [ "$APPLY" = 1 ]; then
  # Артефакты сборки UI создаются локально. Остальные файлы должны совпадать с HEAD.
  if ! git --literal-pathspecs ls-files --error-unmatch -- "${SOURCE_FILES[@]}" >/dev/null; then
    echo "ОТКАЗ: в списке выкладки есть файлы вне индекса Git" >&2
    exit 2
  fi
  if ! git --literal-pathspecs diff --exit-code --name-status HEAD -- "${SOURCE_FILES[@]}"; then
    echo "ОТКАЗ: исходники выкладки должны совпадать с HEAD. Используйте рабочее дерево нужного коммита." >&2
    exit 2
  fi
  if ! ui_status="$(git status --porcelain=v1 --untracked-files=all -- webui)" || [ -n "$ui_status" ]; then
    printf '%s\n' "$ui_status"
    echo "ОТКАЗ: перед выкладкой соберите панель из рабочего дерева нужного коммита без правок в webui." >&2
    exit 2
  fi
  FLAGS=(-aiR)             # archive, itemized, relative
else
  FLAGS=(-aniR)            # + dry-run
fi

# Раскрываем тильду на удалённой стороне после локальных проверок.
REMOTE_ABS="$(ssh "$REMOTE" "cd $REMOTE_DIR && pwd")"
echo "деплой ${REMOTE}:${REMOTE_DIR}, файлов ${#FILES[@]}, режим $([ "$APPLY" = 1 ] && echo APPLY || echo DRY-RUN)"
rsync "${FLAGS[@]}" "${FILES[@]}" "$REMOTE:$REMOTE_ABS/"

if [ "$APPLY" = 1 ]; then
  local_md5="$(md5sum "${FILES[@]}")"
  remote_md5="$(printf '%s\n' "${FILES[@]}" | \
    ssh "$REMOTE" "cd '$REMOTE_ABS' && xargs -d '\\n' md5sum 2>/dev/null" || true)"
  if [ "$local_md5" = "$remote_md5" ]; then
    echo "md5: OK (${#FILES[@]} файлов совпадают)"
  else
    echo "md5: РАСХОЖДЕНИЕ — сверьте файлы вручную" >&2
    diff <(printf '%s\n' "$local_md5") <(printf '%s\n' "$remote_md5") | head -20 >&2 || true
    exit 3
  fi
  if [ "$RESTART" = 1 ]; then
    # Планировщик — долгоживущий процесс: без перезапуска он продолжает работать
    # на старом коде даже после выкладки (например, без ALGO_JOB_OWNER).
    ssh "$REMOTE" 'set -e; for unit in algotrading-web.service algotrading-scheduler.service; do sudo -n systemctl restart "$unit"; sudo -n systemctl is-active "$unit"; done'
    echo "панель и планировщик перезапущены"
    health_code=$(curl -sS -m 5 -o /tmp/algo_health.json -w '%{http_code}' http://192.168.0.230/api/health 2>/dev/null || echo "000")
    echo "healthcheck http://192.168.0.230/api/health -> HTTP $health_code $(head -c 160 /tmp/algo_health.json 2>/dev/null || true)"
  fi
fi
