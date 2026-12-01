"""Однократная настройка входа в панель: ./run.sh panel-auth (только на WSL).

Логин фиксирован — `admin`. Пароль спрашивается интерактивно (getpass) и
в auth.json попадает только PBKDF2-хэш с солью; сам пароль никуда не пишется.
"""

from __future__ import annotations

import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from algo import panel_auth  # noqa: E402


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--status":
        print(f"логин: {panel_auth.USER}; вход настроен: "
              f"{'да' if panel_auth.configured() else 'нет'}; "
              f"API-токенов: {len(panel_auth.list_api_tokens())}")
        return 0
    if len(sys.argv) > 1 and sys.argv[1] == "--new-token":
        name = sys.argv[2] if len(sys.argv) > 2 else "cli-token"
        created = panel_auth.create_api_token(name=name)
        print(f"id: {created['id']}  name: {created['name']}")
        print(f"token: {created['token']}")
        return 0
    print(f"Логин панели: {panel_auth.USER} (фиксированный)")
    first = getpass.getpass("Пароль: ")
    if len(first) < 8:
        print("пароль слишком короткий — минимум 8 символов")
        return 2
    second = getpass.getpass("Повторите пароль: ")
    if first != second:
        print("пароли не совпадают")
        return 2
    result = panel_auth.setup(first)
    print(f"готово: логин {result['user']}, хэш в auth.json ({result['updated_at']})")
    print("перезапустите панель: sudo systemctl restart algotrading-web.service")
    return 0


if __name__ == "__main__":
    sys.exit(main())
