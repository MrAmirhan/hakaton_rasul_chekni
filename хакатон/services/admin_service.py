# =====================================================================
#  Progresio — микросервис АДМИН-ПАНЕЛИ (порт 8005)
# =====================================================================
#  Статистика и отчёты. ВАЖНО (по ТЗ): детальная статистика и отчёты
#  строятся ТОЛЬКО по пользователям, которые согласились на обработку
#  данных И приняли cookies (consent_data = 1, consent_cookies = 1).

from datetime import date, timedelta

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

import config
import db
import auth_lib

app = FastAPI(title="Progresio · Admin Service")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# SQL-фильтр: только давшие согласие (данные + cookie)
CONSENT_FILTER = "consent_data = 1 AND consent_cookies = 1"


def admin_only(user: dict = Depends(auth_lib.current_user)) -> dict:
    if not user.get("adm"):
        raise HTTPException(403, "Доступ только для администратора")
    return user


@app.get("/overview")
def overview(_admin: dict = Depends(admin_only)):
    """Ключевые метрики по пользователям, давшим согласие."""
    conn = db.get_conn()
    try:
        total_users = conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]
        consented = conn.execute(
            f"SELECT COUNT(*) c FROM users WHERE {CONSENT_FILTER}"
        ).fetchone()["c"]

        lessons_done = conn.execute(
            "SELECT COUNT(*) c FROM progress p JOIN users u ON u.id = p.user_id "
            f"WHERE p.status = 'passed' AND u.{CONSENT_FILTER}"
        ).fetchone()["c"]

        avg_streak = conn.execute(
            f"SELECT AVG(current) c FROM streaks s JOIN users u ON u.id = s.user_id WHERE u.{CONSENT_FILTER}"
        ).fetchone()["c"] or 0

        active_today = conn.execute(
            "SELECT COUNT(DISTINCT user_id) c FROM activity a JOIN users u ON u.id = a.user_id "
            f"WHERE a.ts LIKE ? AND u.{CONSENT_FILTER}",
            (date.today().isoformat() + "%",),
        ).fetchone()["c"]

        return {
            "total_users": total_users,
            "consented_users": consented,
            "lessons_done": lessons_done,
            "avg_streak": round(float(avg_streak), 1),
            "active_today": active_today,
            "privacy_note": "Статистика построена только по пользователям, давшим согласие на обработку данных и принявшим cookies.",
        }
    finally:
        conn.close()


@app.get("/registrations")
def registrations(_admin: dict = Depends(admin_only)):
    """Регистрации за последние 14 дней (по давшим согласие)."""
    conn = db.get_conn()
    try:
        days = []
        for i in range(13, -1, -1):
            d = (date.today() - timedelta(days=i)).isoformat()
            c = conn.execute(
                f"SELECT COUNT(*) c FROM users WHERE {CONSENT_FILTER} AND created_at LIKE ?",
                (d + "%",),
            ).fetchone()["c"]
            days.append({"date": d[5:], "count": c})
        return {"days": days}
    finally:
        conn.close()


@app.get("/lessons_by_course")
def lessons_by_course(_admin: dict = Depends(admin_only)):
    """Пройденные уроки в разрезе курсов (по давшим согласие)."""
    conn = db.get_conn()
    try:
        # Фильтр согласия применяем к самой метрике (CASE), а не к строкам:
        # WHERE u.id IS NOT NULL выкидывал курсы, где у давших согласие
        # ещё нет ни одного пройденного урока, и график оставался пустым.
        rows = conn.execute(
            "SELECT c.title, c.emoji, c.color, "
            "SUM(CASE WHEN u.id IS NOT NULL AND p.lesson_id IS NOT NULL THEN 1 ELSE 0 END) AS done "
            "FROM courses c "
            "LEFT JOIN lessons l ON l.course_id = c.id "
            "LEFT JOIN progress p ON p.lesson_id = l.id AND p.status = 'passed' "
            "LEFT JOIN users u ON u.id = p.user_id AND u." + CONSENT_FILTER + " "
            "GROUP BY c.id ORDER BY c.sort"
        ).fetchall()
        return {"courses": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.get("/report")
def report(_admin: dict = Depends(admin_only)):
    """Детальный отчёт по пользователям, давшим согласие."""
    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT u.id, u.username, u.email, u.role, u.stars, u.created_at, u.last_active, "
            "(SELECT COUNT(*) FROM progress p WHERE p.user_id = u.id AND p.status='passed') AS done, "
            "(SELECT current FROM streaks s WHERE s.user_id = u.id) AS streak "
            f"FROM users u WHERE u.{CONSENT_FILTER} ORDER BY u.created_at DESC"
        ).fetchall()
        users = []
        for r in rows:
            users.append({
                "id": r["id"],
                "username": r["username"],
                "email": r["email"],
                "role": r["role"],
                "stars": r["stars"],
                "created_at": r["created_at"],
                "last_active": r["last_active"],
                "lessons_done": r["done"],
                "streak": r["streak"] or 0,
            })
        return {"users": users}
    finally:
        conn.close()


@app.get("/activity")
def activity(_admin: dict = Depends(admin_only)):
    """Последние действия пользователей (по давшим согласие)."""
    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT u.username, a.action, a.ts FROM activity a "
            "JOIN users u ON u.id = a.user_id "
            f"WHERE u.{CONSENT_FILTER} ORDER BY a.id DESC LIMIT 30"
        ).fetchall()
        return {"activity": [dict(r) for r in rows]}
    finally:
        conn.close()
