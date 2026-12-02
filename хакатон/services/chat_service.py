# =====================================================================
#  Progresio — микросервис ЧАТОВ (порт 8003)
# =====================================================================
#  - Сообщения хранятся и передаются в base64 (требование ТЗ).
#  - Личные чаты: у каждой пары пользователей ровно ОДИН чат (без дублей).
#  - Чат с ИИ: при отправке сообщения чат-сервис сам вызывает ИИ-сервис.

import base64

import httpx
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import config
import db
import auth_lib

app = FastAPI(title="Progresio · Chat Service")

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def enc(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode()


def dec(b64: str) -> str:
    return base64.b64decode(b64.encode()).decode("utf-8")


class CreateChatIn(BaseModel):
    kind: str = "ai"          # 'ai' | 'direct'


class DirectIn(BaseModel):
    peer_id: int


class MessageIn(BaseModel):
    body_b64: str


def can_access(conn, chat_id: int, user_id: int):
    chat = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
    if not chat:
        raise HTTPException(404, "Чат не найден")
    if chat["kind"] == "direct":
        if user_id not in (chat["user_id"], chat["peer_id"]):
            raise HTTPException(403, "Нет доступа к этому чату")
    elif chat["user_id"] != user_id:
        raise HTTPException(403, "Нет доступа к этому чату")
    return chat


@app.get("/chats")
def list_chats(user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        # peer_name — это ВТОРОЙ участник пары. Раньше имя всегда бралось по
        # c.peer_id, поэтому собеседник видел в списке собственное имя.
        rows = conn.execute(
            "SELECT c.*, "
            "CASE WHEN c.user_id = ? THEN (SELECT username FROM users u WHERE u.id = c.peer_id) "
            "     ELSE (SELECT username FROM users u WHERE u.id = c.user_id) END AS peer_name, "
            "(SELECT MAX(ts) FROM chat_messages m WHERE m.chat_id = c.id) AS last_ts "
            "FROM chats c WHERE c.user_id = ? OR c.peer_id = ? "
            "ORDER BY last_ts IS NULL, last_ts DESC",
            (user["uid"], user["uid"], user["uid"]),
        ).fetchall()
        chats = []
        for r in rows:
            d = dict(r)
            if d["kind"] == "direct":
                d["peer_id"] = d["peer_id"] if d["user_id"] == user["uid"] else d["user_id"]
            chats.append(d)
        return {"chats": chats}
    finally:
        conn.close()


@app.post("/chats")
def create_chat(data: CreateChatIn, user: dict = Depends(auth_lib.current_user)):
    if data.kind != "ai":
        raise HTTPException(400, "Для личного чата используйте /chats/direct")
    conn = db.get_conn()
    try:
        existing = conn.execute(
            "SELECT id FROM chats WHERE user_id = ? AND kind = 'ai' ORDER BY id LIMIT 1",
            (user["uid"],),
        ).fetchone()
        if existing:
            return {"id": existing["id"], "kind": "ai"}
        cur = conn.execute(
            "INSERT INTO chats (user_id, kind, created_at) VALUES (?, 'ai', ?)",
            (user["uid"], db.now_iso()),
        )
        conn.commit()
        return {"id": cur.lastrowid, "kind": "ai"}
    finally:
        conn.close()


@app.post("/chats/direct")
def direct_chat(data: DirectIn, user: dict = Depends(auth_lib.current_user)):
    """Создаёт (или возвращает существующий) личный чат с другим пользователем."""
    if data.peer_id == user["uid"]:
        raise HTTPException(400, "Нельзя написать самому себе")
    conn = db.get_conn()
    try:
        peer = conn.execute("SELECT id, username FROM users WHERE id = ?", (data.peer_id,)).fetchone()
        if not peer:
            raise HTTPException(404, "Пользователь не найден")
        key = f"{min(user['uid'], data.peer_id)}_{max(user['uid'], data.peer_id)}"
        existing = conn.execute(
            "SELECT * FROM chats WHERE direct_key = ?", (key,)
        ).fetchone()
        if existing:
            return {"id": existing["id"], "kind": "direct", "peer_id": data.peer_id, "peer_name": peer["username"]}
        cur = conn.execute(
            "INSERT INTO chats (user_id, kind, peer_id, direct_key, created_at) VALUES (?, 'direct', ?, ?, ?)",
            (user["uid"], data.peer_id, key, db.now_iso()),
        )
        conn.commit()
        return {"id": cur.lastrowid, "kind": "direct", "peer_id": data.peer_id, "peer_name": peer["username"]}
    finally:
        conn.close()


@app.get("/chats/{chat_id}/messages")
def get_messages(chat_id: int, user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        can_access(conn, chat_id, user["uid"])
        rows = conn.execute(
            "SELECT id, role, body_b64, ts, sender_id FROM chat_messages "
            "WHERE chat_id = ? ORDER BY id",
            (chat_id,),
        ).fetchall()
        return {"messages": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.post("/chats/{chat_id}/messages")
def send_message(chat_id: int, data: MessageIn, user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        chat = can_access(conn, chat_id, user["uid"])
        try:
            text = dec(data.body_b64)
        except Exception:
            raise HTTPException(400, "Некорректный base64 в body_b64")
        conn.execute(
            "INSERT INTO chat_messages (chat_id, role, body_b64, ts, sender_id) "
            "VALUES (?, 'user', ?, ?, ?)",
            (chat_id, data.body_b64, db.now_iso(), user["uid"]),
        )
        conn.commit()
        db.log_activity(conn, user["uid"], "chat_message")

        result = {"user_message": {"role": "user", "body_b64": data.body_b64}}

        if chat["kind"] == "ai":
            # Последние реплики — чтобы ИИ держал нить разговора,
            # а не отвечал на каждое сообщение «с чистого листа».
            history = []
            try:
                prev = conn.execute(
                    "SELECT role, body_b64 FROM chat_messages WHERE chat_id = ? "
                    "ORDER BY id DESC LIMIT 9",
                    (chat_id,),
                ).fetchall()
                for m in reversed(prev[0:]):
                    if m["role"] in ("user", "assistant"):
                        history.append({"role": m["role"], "content": dec(m["body_b64"])})
                # последнее (только что сохранённое) сообщение уже в истории —
                # оставляем его отдельно, чтобы не дублировать в промпте
                if history and history[-1]["role"] == "user":
                    history = history[:-1]
            except Exception:
                history = []
            try:
                r = httpx.post(
                    f"http://127.0.0.1:{config.AI_PORT}/ask",
                    json={"message": text, "user_id": user["uid"], "history": history},
                    headers={"X-Internal-Key": config.SECRET_KEY},
                    timeout=90,
                )
                payload = r.json() if r.status_code == 200 else {}
                answer = payload.get("answer") or "ИИ недоступен."
                engine = payload.get("engine", "")
            except Exception:
                answer, engine = "ИИ-ассистент временно недоступен.", ""
            answer_b64 = enc(answer)
            conn.execute(
                "INSERT INTO chat_messages (chat_id, role, body_b64, ts) VALUES (?, 'assistant', ?, ?)",
                (chat_id, answer_b64, db.now_iso()),
            )
            conn.commit()
            result["assistant_message"] = {"role": "assistant", "body_b64": answer_b64}
            result["engine"] = engine

        return result
    finally:
        conn.close()
