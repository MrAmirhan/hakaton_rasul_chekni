# =====================================================================
#  Progresio — библиотека аутентификации (общая для всех сервисов)
# =====================================================================
#  - Пароли хэшируются через PBKDF2-HMAC-SHA256 (стандарт, без внешних пакетов).
#  - Токены доступа — подписанные HMAC токены (аналог JWT, сделанный вручную),
#    чтобы наглядно показать, как работает авторизация между микросервисами.

import base64
import hashlib
import hmac
import json
import os
import secrets
import time

from fastapi import Depends, Header, HTTPException

import config


# --- Пароли ----------------------------------------------------------
def make_salt() -> str:
    return secrets.token_hex(16)


def hash_password(password: str, salt: str) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000)
    return base64.b64encode(dk).decode()


def verify_password(password: str, salt: str, expected_hash: str) -> bool:
    return hmac.compare_digest(hash_password(password, salt), expected_hash)


# --- Токены ----------------------------------------------------------
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def create_token(user_id: int, username: str, role: str = "student") -> str:
    """Создаёт подписанный токен: payload + подпись HMAC-SHA256."""
    payload = {
        "uid": user_id,
        "sub": username,
        "role": role,
        "adm": role == "admin",
        "exp": int(time.time()) + config.TOKEN_TTL_SECONDS,
    }
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(config.SECRET_KEY.encode(), body.encode(), hashlib.sha256).digest()
    return body + "." + _b64(sig)


def verify_token(token: str) -> dict | None:
    """Проверяет подпись и срок действия токена. Возвращает payload или None."""
    try:
        body, sig = token.split(".")
        expected = hmac.new(config.SECRET_KEY.encode(), body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(_unb64(sig), expected):
            return None
        payload = json.loads(_unb64(body))
        if payload.get("exp", 0) < time.time():
            return None
        return payload
    except Exception:
        return None


# --- FastAPI-зависимость --------------------------------------------
def current_user(authorization: str = Header(default="")) -> dict:
    """Извлекает пользователя из заголовка Authorization: Bearer <token>.
    Подключается в каждом сервисе как Depends(current_user)."""
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Требуется авторизация")
    payload = verify_token(authorization[7:])
    if not payload:
        raise HTTPException(status_code=401, detail="Недействительный токен")
    return payload


def require_role(*roles: str):
    """Зависимость: доступ только для указанных ролей."""
    from fastapi import Depends

    def dep(user: dict = Depends(current_user)) -> dict:
        if user.get("role") not in roles and not user.get("adm"):
            raise HTTPException(status_code=403, detail="Недостаточно прав")
        return user
    return dep


def require_admin(user: dict = Depends(current_user)) -> dict:
    """Проверяет, что пользователь — админ. Используется в admin-сервисе."""
    if not user.get("adm"):
        raise HTTPException(status_code=403, detail="Доступ только для администратора")
    return user
