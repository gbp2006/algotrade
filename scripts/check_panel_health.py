#!/usr/bin/env python3
"""Проверка панели после выкладки по авторизованному /api/health."""

import json
import os
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def main(url: str) -> int:
    token = os.environ.get("ALGO_UI_TOKEN", "")
    if not token:
        auth_file = Path(__file__).resolve().parents[1] / "auth.json"
        try:
            data = json.loads(auth_file.read_text(encoding="utf-8"))
            token = data.get("panel_ui_token", "") if isinstance(data, dict) else ""
        except (OSError, ValueError):
            token = ""
    if not isinstance(token, str) or not token.strip():
        print("Проверка панели: нужен ALGO_UI_TOKEN или panel_ui_token в auth.json", file=sys.stderr)
        return 2

    request = Request(url, headers={"Authorization": f"Bearer {token.strip()}"})
    for attempt in range(5):
        try:
            with urlopen(request, timeout=2) as response:
                data = json.load(response)
                if response.status == 200 and isinstance(data, dict) and data.get("status") == "OK":
                    print(f"Проверка панели {url}: HTTP 200, OK")
                    return 0
                reason = "в ответе отсутствует статус OK"
        except HTTPError as exc:
            reason = f"HTTP {exc.code}"
            if exc.code < 500:
                break
        except (URLError, TimeoutError, ValueError):
            reason = "нет корректного ответа"
        if attempt < 4:
            time.sleep(1)
    print(f"Проверка панели {url}: {reason}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main("http://192.168.0.230/api/health"))
