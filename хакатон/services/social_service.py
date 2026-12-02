# =====================================================================
#  Progresio — микросервис СОЦИАЛЬНОЙ ЧАСТИ (порт 8006)
# =====================================================================
#  Лента постов, лайки, комментарии, рейтинг (звёзды и ранги),
#  начисление звёзд администратором или учителем.

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import config
import db
import auth_lib

app = FastAPI(title="Progresio · Social Service")

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class PostIn(BaseModel):
    text: str


class CommentIn(BaseModel):
    text: str


class AwardIn(BaseModel):
    username: str
    stars: int
    reason: str = ""


def author_name(conn, user_id: int) -> str:
    r = conn.execute("SELECT username FROM users WHERE id = ?", (user_id,)).fetchone()
    return r["username"] if r else "?"


@app.get("/feed")
def feed(user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT p.*, u.username, u.role, u.stars, "
            "(SELECT COUNT(*) FROM post_likes l WHERE l.post_id = p.id) AS likes, "
            "(SELECT COUNT(*) FROM post_comments c WHERE c.post_id = p.id) AS comments, "
            "(SELECT COUNT(*) FROM post_likes l2 WHERE l2.post_id = p.id AND l2.user_id = ?) AS liked "
            "FROM posts p JOIN users u ON u.id = p.user_id ORDER BY p.id DESC LIMIT 100",
            (user["uid"],),
        ).fetchall()
        posts = []
        for r in rows:
            rank = config.rank_for(r["stars"])
            posts.append({
                "id": r["id"], "user_id": r["user_id"], "author": r["username"],
                "author_role": r["role"], "text": r["text"], "created_at": r["created_at"],
                "likes": r["likes"], "comments": r["comments"], "liked": bool(r["liked"]),
                "author_rank": rank["name"],
            })
        return {"posts": posts}
    finally:
        conn.close()


@app.post("/posts")
def create_post(data: PostIn, user: dict = Depends(auth_lib.current_user)):
    if not data.text.strip():
        raise HTTPException(400, "Пост не может быть пустым")
    conn = db.get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO posts (user_id, text, created_at) VALUES (?, ?, ?)",
            (user["uid"], data.text.strip(), db.now_iso()),
        )
        conn.commit()
        db.log_activity(conn, user["uid"], "post_created")
        return {"id": cur.lastrowid}
    finally:
        conn.close()


@app.post("/posts/{post_id}/like")
def like(post_id: int, user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        # BEGIN IMMEDIATE сериализует два одновременных клика по лайку:
        # без него оба запроса проходят проверку и второй INSERT падает
        # на PRIMARY KEY (500 в ленте).
        conn.execute("BEGIN IMMEDIATE")
        p = conn.execute("SELECT id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not p:
            raise HTTPException(404, "Пост не найден")
        existing = conn.execute(
            "SELECT 1 FROM post_likes WHERE post_id = ? AND user_id = ?", (post_id, user["uid"])
        ).fetchone()
        if existing:
            conn.execute("DELETE FROM post_likes WHERE post_id = ? AND user_id = ?", (post_id, user["uid"]))
            liked = False
        else:
            conn.execute("INSERT OR IGNORE INTO post_likes (post_id, user_id) VALUES (?, ?)", (post_id, user["uid"]))
            liked = True
        conn.commit()
        count = conn.execute("SELECT COUNT(*) c FROM post_likes WHERE post_id = ?", (post_id,)).fetchone()["c"]
        return {"liked": liked, "likes": count}
    except HTTPException:
        conn.commit()
        raise
    finally:
        conn.close()


@app.get("/posts/{post_id}")
def post_detail(post_id: int, user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        p = conn.execute(
            "SELECT p.*, u.username, u.role, u.stars FROM posts p JOIN users u ON u.id = p.user_id WHERE p.id = ?",
            (post_id,),
        ).fetchone()
        if not p:
            raise HTTPException(404, "Пост не найден")
        comments = conn.execute(
            "SELECT c.*, u.username FROM post_comments c JOIN users u ON u.id = c.user_id "
            "WHERE c.post_id = ? ORDER BY c.id",
            (post_id,),
        ).fetchall()
        return {
            "id": p["id"], "author": p["username"], "author_role": p["role"],
            "text": p["text"], "created_at": p["created_at"],
            "comments": [dict(c) for c in comments],
        }
    finally:
        conn.close()


@app.post("/posts/{post_id}/comments")
def add_comment(post_id: int, data: CommentIn, user: dict = Depends(auth_lib.current_user)):
    if not data.text.strip():
        raise HTTPException(400, "Комментарий пуст")
    conn = db.get_conn()
    try:
        p = conn.execute("SELECT id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not p:
            raise HTTPException(404, "Пост не найден")
        cur = conn.execute(
            "INSERT INTO post_comments (post_id, user_id, text, created_at) VALUES (?, ?, ?, ?)",
            (post_id, user["uid"], data.text.strip(), db.now_iso()),
        )
        conn.commit()
        return {"id": cur.lastrowid, "author": user["sub"]}
    finally:
        conn.close()


@app.get("/leaderboard")
def leaderboard(user: dict = Depends(auth_lib.current_user)):
    """Топ пользователей по звёздам с рангами."""
    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT id, username, role, stars FROM users ORDER BY stars DESC, id LIMIT 50"
        ).fetchall()
        out = []
        for i, r in enumerate(rows):
            rank = config.rank_for(r["stars"])
            out.append({
                "place": i + 1, "id": r["id"], "username": r["username"],
                "role": r["role"], "stars": r["stars"],
                "rank_num": rank["num"], "rank_name": rank["name"], "progress": rank["progress"],
            })
        return {"leaderboard": out}
    finally:
        conn.close()


@app.get("/me/rating")
def my_rating(user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        r = conn.execute("SELECT stars FROM users WHERE id = ?", (user["uid"],)).fetchone()
        rank = config.rank_for(r["stars"] if r else 0)
        return {"stars": r["stars"] if r else 0, "rank_num": rank["num"], "rank_name": rank["name"], "progress": rank["progress"]}
    finally:
        conn.close()


@app.post("/award")
def award(data: AwardIn, user: dict = Depends(auth_lib.require_role("admin"))):
    """Админ начисляет звёзды вручную (учителя звёзды получают за курсы)."""
    if data.stars <= 0:
        raise HTTPException(400, "Количество звёзд должно быть положительным")
    conn = db.get_conn()
    try:
        target = conn.execute("SELECT id, username FROM users WHERE username = ?", (data.username,)).fetchone()
        if not target:
            raise HTTPException(404, "Пользователь не найден")
        total = db.add_stars(conn, target["id"], data.stars)
        db.log_activity(conn, target["id"], f"awarded:{data.stars} by {user['sub']}")
        rank = config.rank_for(total)
        return {"username": target["username"], "stars": total, "rank_name": rank["name"]}
    finally:
        conn.close()
