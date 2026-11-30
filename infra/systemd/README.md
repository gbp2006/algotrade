# systemd-юниты WSL

Источники юнитов, которые реально работают на `wsl-algo`: панель, планировщик
роботов, добор баров и бэкап. Учебные таймеры бумаги (daily, morning, friday,
channel) и теневой прогон (shadow) сняты — в репозитории их больше нет.

| Юнит | Расписание (МСК) | Что делает |
|---|---|---|
| `algotrading-web.service` | всегда | панель uvicorn `:8080` ( `:80` занят Caddy соседнего WSL-дистрибутива; внешне — через Windows portproxy) |
| `algotrading-web.service.d/port.conf` | — | drop-in: очищает `ExecStart` и переводит панель на `:8080`; без него `start_project.sh` вернёт `:80` и панель упадёт |
| `algotrading-scheduler.service` | всегда | внутренний планировщик заданий `inst:*`; в репозитории `ALGO_SCHEDULER_MODE=robots` |
| `algotrading-scheduler.service.d/override.conf` | — | на WSL старые флаги `SHADOW=0`, `ONLY_ROBOTS=1` дают тот же режим `robots` |
| `algotrading-update-live.timer` | каждые 10 мин | добор баров Финама (`10b_append_finam.py`) |
| `algotrading-backup.timer` | 03:00 ежедневно | бэкап трёх БД (`95_backup_db.py`) |

Установка/обновление на WSL (только по явному решению — таймеры влияют на
добор данных и бэкапы):

```bash
sudo cp infra/systemd/algotrading-*.service infra/systemd/algotrading-*.timer /etc/systemd/system/
sudo cp infra/systemd/algotrading-scheduler.service.d/override.conf /etc/systemd/system/algotrading-scheduler.service.d/
sudo mkdir -p /etc/systemd/system/algotrading-web.service.d
sudo cp infra/systemd/algotrading-web.service.d/port.conf /etc/systemd/system/algotrading-web.service.d/
sudo systemctl daemon-reload
sudo systemctl enable --now algotrading-update-live.timer algotrading-backup.timer
```

Скрипт выкладки копирует эти файлы только в `~/algotrading/infra/systemd/` —
установленные юниты в `/etc/systemd/system/` он не трогает.
