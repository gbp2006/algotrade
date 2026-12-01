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


TOKEN_PREFIX = "algo_"


def _read(path: Path | None = None) -> dict:
    target = Path(path or AUTH_PATH)
    try:
        value = json.loads(target.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_auth(data: dict, *, path: Path | None = None) -> None:
    target = Path(path or AUTH_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                      encoding="utf-8")
    try:
        target.chmod(0o600)
    except OSError:
        pass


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
    prev_panel = data.get("panel") if isinstance(data.get("panel"), dict) else {}
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS)
    data["panel"] = {
        "user": USER, "salt": salt, "hash": digest.hex(),
        "iterations": ITERATIONS,
        "token_secret": secrets.token_hex(32),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    if isinstance(prev_panel.get("api_tokens"), list):
        data["panel"]["api_tokens"] = prev_panel["api_tokens"]
    _write_auth(data, path=target)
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


def _hash_api_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def extract_bearer(header: str | None) -> str | None:
    """Вытащить токен из заголовка `Authorization: Bearer <token>`."""
    if not header:
        return None
    parts = str(header).strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def create_api_token(name: str = "api-token", *, days: int | None = None,
                     path: Path | None = None) -> dict:
    """Создать долгоживущий API-токен; в auth.json пишется только SHA-256 хэш."""
    clean_name = (name or "").strip()[:64] or "api-token"
    if days is not None and int(days) <= 0:
        raise ValueError("срок действия должен быть > 0 дней")
    target = Path(path or AUTH_PATH)
    data = _read(target)
    panel = data.get("panel")
    if not isinstance(panel, dict) or not panel.get("hash"):
        raise RuntimeError("Сначала задайте пароль панели (./run.sh panel-auth)")
    tokens = panel.get("api_tokens")
    if not isinstance(tokens, list):
        tokens = []
    raw_token = f"{TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    now = int(time.time())
    expires_at = now + int(days) * 86400 if days is not None else None
    entry = {
        "id": secrets.token_hex(4),
        "name": clean_name,
        "prefix": raw_token[:12],
        "hash": _hash_api_token(raw_token),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "expires_at": expires_at,
    }
    tokens.append(entry)
    panel["api_tokens"] = tokens
    data["panel"] = panel
    _write_auth(data, path=target)
    return {
        "id": entry["id"],
        "name": entry["name"],
        "prefix": entry["prefix"],
        "token": raw_token,
        "created_at": entry["created_at"],
        "expires_at": entry["expires_at"],
    }


def list_api_tokens(*, path: Path | None = None) -> list[dict]:
    """Метаданные API-токенов без хэшей."""
    panel = _read(path).get("panel")
    if not isinstance(panel, dict):
        return []
    tokens = panel.get("api_tokens")
    if not isinstance(tokens, list):
        return []
    return [
        {
            "id": str(item.get("id") or ""),
            "name": str(item.get("name") or ""),
            "prefix": str(item.get("prefix") or ""),
            "created_at": str(item.get("created_at") or ""),
            "expires_at": item.get("expires_at"),
        }
        for item in tokens if isinstance(item, dict) and item.get("id")
    ]


def revoke_api_token(token_id: str, *, path: Path | None = None) -> bool:
    """Удалить API-токен по id; вернуть True, если найден."""
    target = Path(path or AUTH_PATH)
    data = _read(target)
    panel = data.get("panel")
    if not isinstance(panel, dict) or not isinstance(panel.get("api_tokens"), list):
        return False
    before = len(panel["api_tokens"])
    panel["api_tokens"] = [
        item for item in panel["api_tokens"]
        if not (isinstance(item, dict) and str(item.get("id")) == str(token_id))
    ]
    if len(panel["api_tokens"]) == before:
        return False
    data["panel"] = panel
    _write_auth(data, path=target)
    return True


def valid_api_token(token: str | None) -> bool:
    """Проверить API-токен в constant time по SHA-256 хэшу и сроку действия."""
    if not token or not configured():
        return False
    panel = _read().get("panel") or {}
    tokens = panel.get("api_tokens")
    if not isinstance(tokens, list) or not tokens:
        return False
    digest = _hash_api_token(token)
    now = time.time()
    matched = False
    for item in tokens:
        if not isinstance(item, dict):
            continue
        item_hash = str(item.get("hash") or "")
        if item_hash and hmac.compare_digest(digest, item_hash):
            exp = item.get("expires_at")
            if exp is None:
                matched = True
            else:
                try:
                    matched = int(exp) > now
                except (ValueError, TypeError):
                    matched = False
    return matched
