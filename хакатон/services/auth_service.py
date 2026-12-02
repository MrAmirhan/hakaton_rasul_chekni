# =====================================================================
#  Progresio — микросервис АУТЕНТИФИКАЦИИ (порт 8001)
# =====================================================================
#  Регистрация, вход, подтверждение email кодом, согласия (cookie/данные).

import os
import random
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import config
import db
import auth_lib

app = FastAPI(title="Progresio · Auth Service")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# --- Модели запросов ------------------------------------------------
class RegisterIn(BaseModel):
    username: str
    password: str
    email: str | None = None
    role: str = "student"     # student | teacher
    consent_data: bool = False
    consent_cookies: bool = False


class LoginIn(BaseModel):
    login: str        # username или email
    password: str


class VerifyIn(BaseModel):
    email: str
    code: str


class ConsentIn(BaseModel):
    consent_data: bool
    consent_cookies: bool


# --- Отправка кода --------------------------------------------------
USERNAME_RE = re.compile(r"^[A-Za-zА-Яа-яЁё0-9_-]{3,20}$")

# Простейшая защита от перебора 6-значного кода: не больше 10 неудачных
# попыток на email за 15 минут (in-memory, для одного процесса сервиса).
_verify_failures: dict[str, list] = {}


def _verify_blocked(email: str) -> bool:
    count, since = _verify_failures.get(email, [0, 0.0])
    if time.time() - since > 15 * 60:
        _verify_failures.pop(email, None)
        return False
    return count >= 10


def _verify_failed(email: str) -> None:
    count, since = _verify_failures.get(email, [0, 0.0])
    if time.time() - since > 15 * 60:
        count, since = 0, time.time()
    _verify_failures[email] = [count + 1, since]


def generate_code() -> str:
    return f"{random.randint(0, 999999):06d}"


def send_email_code(email: str, code: str) -> None:
    """Отправляет код подтверждения. Сейчас это ШАБЛОН: код пишется в лог.
    Для продакшена раскомментируй SMTP-блок ниже и задай SMTP_* в окружении."""
    print(f"[auth] Отправка кода {code} на {email}")

    smtp_host = os.environ.get("SMTP_HOST", "")
    if smtp_host:
        # Настоящая отправка через SMTP (для деплоя 24/7).
        import smtplib
        from email.message import EmailMessage
        msg = EmailMessage()
        msg["Subject"] = f"{config.APP_NAME}: ваш код подтверждения"
        msg["From"] = os.environ["SMTP_FROM"]
        msg["To"] = email
        msg.set_content(f"Ваш код подтверждения: {code}")
        with smtplib.SMTP_SSL(smtp_host, int(os.environ.get("SMTP_PORT", "465"))) as s:
            s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASS"])
            s.send_message(msg)


def store_code(conn, email: str, code: str) -> None:
    expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    conn.execute(
        "INSERT INTO email_codes (email, code, purpose, expires_at) VALUES (?, ?, 'verify', ?)",
        (email, code, expires),
    )
    conn.commit()


# --- Роуты ----------------------------------------------------------
@app.post("/register")
def register(data: RegisterIn):
    conn = db.get_conn()
    try:
        if not USERNAME_RE.match(data.username):
            raise HTTPException(
                400, "Логин: 3–20 символов, буквы, цифры, «_» или «-» (без пробелов и HTML)"
            )
        if len(data.password) < 4:
            raise HTTPException(400, "Пароль должен быть не короче 4 символов")
        role = data.role if data.role in ("student", "teacher") else "student"

        exists = conn.execute(
            "SELECT id FROM users WHERE username = ? OR (email IS NOT NULL AND email = ?)",
            (data.username, data.email),
        ).fetchone()
        if exists:
            raise HTTPException(409, "Такой логин или email уже занят")

        salt = auth_lib.make_salt()
        try:
            conn.execute(
                "INSERT INTO users (username, email, password_hash, salt, role, email_verified, "
                "consent_data, consent_cookies, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    data.username,
                    data.email,
                    auth_lib.hash_password(data.password, salt),
                    salt,
                    role,
                    0 if data.email else 1,
                    1 if data.consent_data else 0,
                    1 if data.consent_cookies else 0,
                    db.now_iso(),
                ),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            # гонка двух одновременных регистраций с одинаковым логином
            conn.rollback()
            raise HTTPException(409, "Такой логин или email уже занят")
        user = conn.execute(
            "SELECT * FROM users WHERE username = ?", (data.username,)
        ).fetchone()

        db.log_activity(conn, user["id"], "register")

        # Если указан email — создаём и "отправляем" код
        demo_code = None
        if data.email:
            code = generate_code()
            store_code(conn, data.email, code)
            send_email_code(data.email, code)
            if config.DEMO_MODE:
                demo_code = code  # в демо код отдаём на клиент, чтобы показать поток

        token = auth_lib.create_token(user["id"], user["username"], user["role"])
        return {
            "token": token,
            "user": public_user(user),
            "email_verification_sent": bool(data.email),
            "demo_code": demo_code,
        }
    finally:
        conn.close()


@app.post("/verify-email")
def verify_email(data: VerifyIn):
    if _verify_blocked(data.email):
        raise HTTPException(429, "Слишком много попыток. Подожди 15 минут или запроси новый код.")
    conn = db.get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM email_codes WHERE email = ? AND code = ? AND used = 0 "
            "ORDER BY id DESC LIMIT 1",
            (data.email, data.code),
        ).fetchone()
        if not row:
            _verify_failed(data.email)
            raise HTTPException(400, "Неверный код")
        if row["expires_at"] < db.now_iso():
            raise HTTPException(400, "Код истёк")
        _verify_failures.pop(data.email, None)
        conn.execute(
            "UPDATE email_codes SET used = 1 WHERE id = ?", (row["id"],)
        )
        conn.execute(
            "UPDATE users SET email_verified = 1 WHERE email = ?", (data.email,)
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@app.post("/login")
def login(data: LoginIn):
    conn = db.get_conn()
    try:
        user = conn.execute(
            "SELECT * FROM users WHERE username = ? OR email = ?",
            (data.login, data.login),
        ).fetchone()
        if not user or not auth_lib.verify_password(data.password, user["salt"], user["password_hash"]):
            raise HTTPException(401, "Неверный логин или пароль")

        conn.execute("UPDATE users SET last_active = ? WHERE id = ?", (db.now_iso(), user["id"]))
        conn.commit()

        token = auth_lib.create_token(user["id"], user["username"], user["role"])
        db.log_activity(conn, user["id"], "login")
        return {"token": token, "user": public_user(user)}
    finally:
        conn.close()


@app.get("/me")
def me(user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user["uid"],)).fetchone()
        if not row:
            raise HTTPException(404, "Пользователь не найден")
        return public_user(row)
    finally:
        conn.close()


@app.post("/consent")
def set_consent(data: ConsentIn, user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        conn.execute(
            "UPDATE users SET consent_data = ?, consent_cookies = ? WHERE id = ?",
            (1 if data.consent_data else 0, 1 if data.consent_cookies else 0, user["uid"]),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def public_user(row) -> dict:
    """Отдаёт безопасное представление пользователя (без пароля и соли)."""
    return {
        "id": row["id"],
        "username": row["username"],
        "email": row["email"],
        "role": row["role"],
        "stars": row["stars"],
        "email_verified": bool(row["email_verified"]),
        "consent_data": bool(row["consent_data"]),
        "consent_cookies": bool(row["consent_cookies"]),
        "created_at": row["created_at"],
    }


@app.get("/users/search")
def search_users(q: str = "", user: dict = Depends(auth_lib.current_user)):
    """Поиск пользователей по имени (для создания личных чатов)."""
    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT id, username, role, stars FROM users WHERE username LIKE ? AND id != ? LIMIT 20",
            (f"%{q}%", user["uid"]),
        ).fetchall()
        return {"users": [dict(r) for r in rows]}
    finally:
        conn.close()
