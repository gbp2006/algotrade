"""Вход в панель: один логин `admin`, пароль хранится только хэшем в auth.json.

Секрет не пишется в конфиги и чат (ADR профиля). Сессия — подписанная cookie
`algo_panel`: логин с «Запомнить меня» живёт год, без флага — до закрытия браузера.
Локальные вызовы 127.0.0.1 (планировщик, watchdog, health) не требуют входа.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
AUTH_PATH = Path(os.environ.get("ALGO_AUTH", str(ROOT / "auth.json")))
COOKIE = "algo_panel"
USER = "admin"
REMEMBER_SECONDS = 365 * 24 * 3600
ITERATIONS = 480_000


def _read() -> dict:
    try:
        value = json.loads(AUTH_PATH.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def configured() -> bool:
    """Панель открыта только после ./run.sh panel-auth на сервере."""
    cfg = _read().get("panel")
    return (isinstance(cfg, dict) and bool(cfg.get("hash"))
            and bool(cfg.get("salt")) and bool(cfg.get("token_secret")))


def setup(password: str, *, path: Path | None = None) -> dict:
    """Записать соль, PBKDF2-хэш и секрет подписи cookie; вернуть метаданные."""
    target = Path(path or AUTH_PATH)
    data: dict[str, Any] = {}
    if target.exists():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except ValueError:
            pass
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS)
    data["panel"] = {
        "user": USER, "salt": salt, "hash": digest.hex(),
        "iterations": ITERATIONS,
        "token_secret": secrets.token_hex(32),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                      encoding="utf-8")
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return {"user": USER, "updated_at": data["panel"]["updated_at"]}


def verify(user: str, password: str) -> bool:
    """Сравнение в constant time; при неверном логине хэш не считаем."""
    cfg = _read().get("panel") if configured() else None
    if not cfg or str(cfg.get("user") or USER) != str(user):
        return False
    try:
        digest = hashlib.pbkdf2_hmac(
            "sha256", str(password).encode("utf-8"),
            bytes.fromhex(str(cfg["salt"])), int(cfg.get("iterations") or ITERATIONS))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), str(cfg.get("hash") or ""))


def issue_token(user: str, remember: bool = True) -> str:
    """Подписанный токен: `user:expiry:signature`."""
    cfg = _read().get("panel") or {}
    expiry = int(time.time()) + (REMEMBER_SECONDS if remember else 8 * 3600)
    payload = f"{user}:{expiry}"
    sig = hmac.new(str(cfg.get("token_secret") or "").encode("utf-8"),
                   payload.encode("utf-8"), hashlib.sha256).hexdigest()
    raw = f"{payload}:{sig}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def valid_token(token: str | None) -> bool:
    if not token or not configured():
        return False
    try:
        padded = token + "=" * (-len(token) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        user, expiry, sig = raw.split(":", 2)
    except (ValueError, UnicodeDecodeError):
        return False
    cfg = _read().get("panel") or {}
    if str(cfg.get("user") or USER) != user:
        return False
    expected = hmac.new(str(cfg.get("token_secret") or "").encode("utf-8"),
                        f"{user}:{expiry}".encode("utf-8"),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        return int(expiry) > time.time()
    except ValueError:
        return False
