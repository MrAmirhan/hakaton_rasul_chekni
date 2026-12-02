# =====================================================================
#  Progresio — микросервис КУРСОВ И УРОКОВ (порт 8002)
# =====================================================================
#  Список курсов, контент уроков, проверка тестов, прогресс и страйк.
#  Правило: следующий урок недоступен, пока не пройден предыдущий.

import json
from datetime import date, timedelta

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import config
import db
import auth_lib

app = FastAPI(title="Progresio · Courses Service")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

PASS_THRESHOLD = 0.6   # 60% правильных — урок пройден
LESSON_STARS = config.LESSON_STARS  # звёзд за первое прохождение урока


class SubmitIn(BaseModel):
    answers: list[int]


class TeacherCourseIn(BaseModel):
    title: str
    description: str = ""
    points: int = 0


class TeacherLessonIn(BaseModel):
    title: str
    content: str
    quiz: list[dict] = []


class TeacherSubmitIn(BaseModel):
    answers: list[int]


def today_str() -> str:
    return date.today().isoformat()


def passed_lessons(user_id: int) -> set[int]:
    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT lesson_id FROM progress WHERE user_id = ? AND status = 'passed'",
            (user_id,),
        ).fetchall()
        return {r["lesson_id"] for r in rows}
    finally:
        conn.close()


def is_unlocked(conn, user_id: int, lesson: dict, prev_passed: set[int]) -> bool:
    """Урок открыт, если он первый в курсе или предыдущий по порядку пройден.

    Ищем строго предыдущий по sort (<), а не sort-1 — иначе после слияния
    или удаления урока в нумерации появляется «дырка» и урок навсегда
    остаётся заблокированным.
    """
    prev = conn.execute(
        "SELECT id FROM lessons WHERE course_id = ? AND sort < ? ORDER BY sort DESC LIMIT 1",
        (lesson["course_id"], lesson["sort"]),
    ).fetchone()
    if not prev:
        return True
    return prev["id"] in prev_passed


def course_unlocked(conn, user_id: int, course) -> bool:
    """Курс 2-го уровня открыт, только если полностью пройден курс 1-го уровня той же линейки."""
    if course["level"] <= 1:
        return True
    prev = conn.execute(
        "SELECT id FROM courses WHERE track = ? AND level = ?",
        (course["track"], course["level"] - 1),
    ).fetchone()
    if not prev:
        return True
    total = conn.execute(
        "SELECT COUNT(*) c FROM lessons WHERE course_id = ?", (prev["id"],)
    ).fetchone()["c"]
    done = conn.execute(
        "SELECT COUNT(*) c FROM progress WHERE user_id = ? AND status = 'passed' "
        "AND lesson_id IN (SELECT id FROM lessons WHERE course_id = ?)",
        (user_id, prev["id"]),
    ).fetchone()["c"]
    return done >= total  # курс без уроков не должен быть вечно закрыт


@app.get("/courses")
def list_courses(user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        passed = passed_lessons(user["uid"])
        courses = conn.execute("SELECT * FROM courses ORDER BY sort").fetchall()
        result = []
        for c in courses:
            lessons = conn.execute(
                "SELECT * FROM lessons WHERE course_id = ? ORDER BY sort", (c["id"],)
            ).fetchall()
            done = sum(1 for l in lessons if l["id"] in passed)
            result.append({
                "id": c["id"],
                "slug": c["slug"],
                "title": c["title"],
                "emoji": c["emoji"],
                "description": c["description"],
                "color": c["color"],
                "track": c["track"],
                "level": c["level"],
                "unlocked": course_unlocked(conn, user["uid"], c),
                "lessons_total": len(lessons),
                "lessons_done": done,
                "progress": round(done / len(lessons) * 100) if lessons else 0,
            })
        return {"courses": result}
    finally:
        conn.close()


@app.get("/public/courses")
def public_courses():
    """Каталог курсов без авторизации — для лендинга (гости видят направления)."""
    conn = db.get_conn()
    try:
        rows = conn.execute("SELECT * FROM courses ORDER BY sort").fetchall()
        result = []
        for c in rows:
            total = conn.execute(
                "SELECT COUNT(*) c FROM lessons WHERE course_id = ?", (c["id"],)
            ).fetchone()["c"]
            result.append({
                "id": c["id"], "slug": c["slug"], "title": c["title"],
                "emoji": c["emoji"], "description": c["description"],
                "color": c["color"], "track": c["track"], "level": c["level"],
                "unlocked": True, "lessons_total": total, "lessons_done": 0,
                "progress": 0,
            })
        return {"courses": result}
    finally:
        conn.close()


@app.get("/courses/{slug}")
def course_detail(slug: str, user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        course = conn.execute("SELECT * FROM courses WHERE slug = ?", (slug,)).fetchone()
        if not course:
            raise HTTPException(404, "Курс не найден")
        if not course_unlocked(conn, user["uid"], course):
            raise HTTPException(403, "Сначала полностью пройдите предыдущий курс")
        passed = passed_lessons(user["uid"])
        lessons = conn.execute(
            "SELECT * FROM lessons WHERE course_id = ? ORDER BY sort", (course["id"],)
        ).fetchall()
        items = []
        for l in lessons:
            done = l["id"] in passed
            items.append({
                "id": l["id"],
                "sort": l["sort"],
                "title": l["title"],
                "summary": l["summary"],
                "completed": done,
                "unlocked": done or is_unlocked(conn, user["uid"], l, passed),
            })
        return {
            "id": course["id"],
            "slug": course["slug"],
            "title": course["title"],
            "emoji": course["emoji"],
            "description": course["description"],
            "color": course["color"],
            "lessons": items,
        }
    finally:
        conn.close()


@app.get("/lessons/{lesson_id}")
def lesson(lesson_id: int, user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        l = conn.execute("SELECT * FROM lessons WHERE id = ?", (lesson_id,)).fetchone()
        if not l:
            raise HTTPException(404, "Урок не найден")
        passed = passed_lessons(user["uid"])
        if not is_unlocked(conn, user["uid"], l, passed) and l["id"] not in passed:
            raise HTTPException(403, "Сначала пройдите предыдущий урок")
        quiz = json.loads(l["quiz"])
        # не отдаём правильные ответы на клиент
        safe_quiz = [
            {"q": q["q"], "options": q["options"], "hint": q.get("hint", "")}
            for q in quiz
        ]
        return {
            "id": l["id"],
            "title": l["title"],
            "summary": l["summary"],
            "content": l["content"],
            "quiz": safe_quiz,
            "completed": l["id"] in passed,
        }
    finally:
        conn.close()


@app.post("/lessons/{lesson_id}/submit")
def submit(lesson_id: int, data: SubmitIn, user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        l = conn.execute("SELECT * FROM lessons WHERE id = ?", (lesson_id,)).fetchone()
        if not l:
            raise HTTPException(404, "Урок не найден")
        course = conn.execute(
            "SELECT * FROM courses WHERE id = ?", (l["course_id"],)
        ).fetchone()
        if course and not course_unlocked(conn, user["uid"], course):
            raise HTTPException(403, "Сначала полностью пройдите предыдущий курс")

        already_passed = conn.execute(
            "SELECT 1 FROM progress WHERE user_id = ? AND lesson_id = ? AND status = 'passed'",
            (user["uid"], lesson_id),
        ).fetchone()
        prev_passed = passed_lessons(user["uid"])
        if not already_passed and not is_unlocked(conn, user["uid"], l, prev_passed):
            raise HTTPException(403, "Сначала пройдите предыдущий урок")

        quiz = json.loads(l["quiz"])
        if not quiz:
            # Урок-«просто почитать» без теста — засчитываем как пройденный.
            score, passed, correct, results = 1.0, True, 0, []
        else:
            if len(data.answers) != len(quiz):
                raise HTTPException(400, "Нужно ответить на все вопросы")
            correct = 0
            results = []
            for i, q in enumerate(quiz):
                ok = data.answers[i] == q["answer"]
                correct += ok
                results.append({
                    "q": q["q"],
                    "your": data.answers[i],
                    "correct": q["answer"],
                    "ok": ok,
                    "hint": q.get("hint", ""),
                    "explanation": q.get("explanation", ""),
                })
            score = correct / len(quiz)
            passed = score >= PASS_THRESHOLD

        existing = conn.execute(
            "SELECT * FROM progress WHERE user_id = ? AND lesson_id = ?",
            (user["uid"], lesson_id),
        ).fetchone()

        stars_awarded = 0
        if passed and (not existing or existing["status"] != "passed"):
            conn.execute(
                "INSERT INTO progress (user_id, lesson_id, status, score, attempts, completed_at) "
                "VALUES (?, ?, 'passed', ?, ?, ?) "
                "ON CONFLICT(user_id, lesson_id) DO UPDATE SET status='passed', score=excluded.score, "
                "attempts=progress.attempts + 1, completed_at=excluded.completed_at",
                (user["uid"], lesson_id, score, 1, db.now_iso()),
            )
            update_streak(conn, user["uid"])
            db.log_activity(conn, user["uid"], f"lesson_passed:{lesson_id}")
            # Первый переход урока в статус 'passed' — начисляем звёзды.
            # Внешнее условие гарантирует, что это случится ровно один раз,
            # в том числе если первая попытка была неудачной (status='failed').
            stars_awarded = LESSON_STARS
            db.add_stars(conn, user["uid"], stars_awarded)
        elif not passed and not existing:
            conn.execute(
                "INSERT INTO progress (user_id, lesson_id, status, score, attempts, completed_at) "
                "VALUES (?, ?, 'failed', ?, 1, ?)",
                (user["uid"], lesson_id, score, db.now_iso()),
            )
        elif not passed and existing:
            conn.execute(
                "UPDATE progress SET score = ?, attempts = attempts + 1 WHERE user_id = ? AND lesson_id = ?",
                (score, user["uid"], lesson_id),
            )
        conn.commit()

        return {
            "passed": passed,
            "score": round(score * 100),
            "correct": correct,
            "total": len(quiz),
            "threshold": round(PASS_THRESHOLD * 100),
            "stars_awarded": stars_awarded,
            "results": results,
        }
    finally:
        conn.close()


def update_streak(conn, user_id: int) -> dict:
    """Обновляет страйк (дней подряд). Возвращает актуальные значения."""
    row = conn.execute("SELECT * FROM streaks WHERE user_id = ?", (user_id,)).fetchone()
    today = today_str()
    if not row:
        conn.execute(
            "INSERT INTO streaks (user_id, current, best, last_date) VALUES (?, 1, 1, ?)",
            (user_id, today),
        )
        return {"current": 1, "best": 1}

    if row["last_date"] == today:
        current = row["current"] or 1
    elif row["last_date"] == (date.today() - timedelta(days=1)).isoformat():
        current = (row["current"] or 0) + 1
    else:
        current = 1
    best = max(row["best"] or 0, current)
    conn.execute(
        "UPDATE streaks SET current = ?, best = ?, last_date = ? WHERE user_id = ?",
        (current, best, today, user_id),
    )
    return {"current": current, "best": best}


@app.get("/me/overview")
def overview(user: dict = Depends(auth_lib.current_user)):
    """Сводка прогресса пользователя для дашборда."""
    conn = db.get_conn()
    try:
        total_lessons = conn.execute("SELECT COUNT(*) c FROM lessons").fetchone()["c"]
        done = conn.execute(
            "SELECT COUNT(*) c FROM progress WHERE user_id = ? AND status = 'passed'",
            (user["uid"],),
        ).fetchone()["c"]
        streak = conn.execute(
            "SELECT * FROM streaks WHERE user_id = ?", (user["uid"],)
        ).fetchone()
        courses = conn.execute("SELECT COUNT(*) c FROM courses").fetchone()["c"]
        return {
            "lessons_done": done,
            "lessons_total": total_lessons,
            "courses": courses,
            "streak": streak["current"] if streak else 0,
            "best_streak": streak["best"] if streak else 0,
        }
    finally:
        conn.close()


# =====================================================================
#  Курсы, создаваемые учителями
# =====================================================================
@app.post("/teacher/courses")
def create_teacher_course(data: TeacherCourseIn, user: dict = Depends(auth_lib.require_role("teacher"))):
    conn = db.get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO teacher_courses (teacher_id, title, description, points, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (user["uid"], data.title.strip(), data.description.strip(), data.points, db.now_iso()),
        )
        conn.commit()
        return {"id": cur.lastrowid}
    finally:
        conn.close()


@app.get("/teacher/courses")
def list_teacher_courses(user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT c.*, u.username AS teacher, "
            "(SELECT COUNT(*) FROM teacher_lessons l WHERE l.course_id = c.id) AS lessons_total, "
            "(SELECT COUNT(*) FROM teacher_progress p JOIN teacher_lessons l ON l.id = p.lesson_id "
            " WHERE l.course_id = c.id AND p.user_id = ? AND p.status = 'passed') AS lessons_done, "
            "(SELECT COUNT(*) FROM enrollments e WHERE e.course_id = c.id AND e.user_id = ?) AS enrolled "
            "FROM teacher_courses c JOIN users u ON u.id = c.teacher_id ORDER BY c.id DESC",
            (user["uid"], user["uid"]),
        ).fetchall()
        return {"courses": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.get("/teacher/courses/{course_id}")
def teacher_course_detail(course_id: int, user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        c = conn.execute(
            "SELECT c.*, u.username AS teacher FROM teacher_courses c JOIN users u ON u.id = c.teacher_id WHERE c.id = ?",
            (course_id,),
        ).fetchone()
        if not c:
            raise HTTPException(404, "Курс не найден")
        lessons = conn.execute(
            "SELECT * FROM teacher_lessons WHERE course_id = ? ORDER BY sort", (course_id,)
        ).fetchall()
        done = {r["lesson_id"] for r in conn.execute(
            "SELECT lesson_id FROM teacher_progress WHERE user_id = ? AND status = 'passed'",
            (user["uid"],)
        )}
        items = []
        for l in lessons:
            passed = l["id"] in done
            if l["sort"] == 1:
                unlocked = True
            else:
                prev = next((x for x in lessons if x["sort"] == l["sort"] - 1), None)
                unlocked = bool(prev and prev["id"] in done)
            items.append({"id": l["id"], "sort": l["sort"], "title": l["title"],
                          "completed": passed, "unlocked": unlocked})
        enrolled = conn.execute(
            "SELECT COUNT(*) c FROM enrollments WHERE course_id = ? AND user_id = ?", (course_id, user["uid"])
        ).fetchone()["c"]
        return {**dict(c), "lessons": items, "enrolled": bool(enrolled),
                "is_owner": c["teacher_id"] == user["uid"]}
    finally:
        conn.close()


@app.post("/teacher/courses/{course_id}/lessons")
def add_teacher_lesson(course_id: int, data: TeacherLessonIn, user: dict = Depends(auth_lib.require_role("teacher"))):
    conn = db.get_conn()
    try:
        c = conn.execute("SELECT * FROM teacher_courses WHERE id = ?", (course_id,)).fetchone()
        if not c:
            raise HTTPException(404, "Курс не найден")
        if c["teacher_id"] != user["uid"]:
            raise HTTPException(403, "Это не ваш курс")
        sort = conn.execute(
            "SELECT COUNT(*) c FROM teacher_lessons WHERE course_id = ?", (course_id,)
        ).fetchone()["c"] + 1
        cur = conn.execute(
            "INSERT INTO teacher_lessons (course_id, sort, title, content, quiz) VALUES (?, ?, ?, ?, ?)",
            (course_id, sort, data.title.strip(), data.content, json.dumps(data.quiz, ensure_ascii=False)),
        )
        conn.commit()
        return {"id": cur.lastrowid, "sort": sort}
    finally:
        conn.close()


@app.get("/teacher/lessons/{lesson_id}")
def teacher_lesson(lesson_id: int, user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        l = conn.execute("SELECT * FROM teacher_lessons WHERE id = ?", (lesson_id,)).fetchone()
        if not l:
            raise HTTPException(404, "Урок не найден")
        quiz = json.loads(l["quiz"])
        safe = [{"q": q["q"], "options": q["options"]} for q in quiz]
        return {"id": l["id"], "course_id": l["course_id"], "title": l["title"],
                "content": l["content"], "quiz": safe}
    finally:
        conn.close()


@app.post("/teacher/courses/{course_id}/enroll")
def enroll(course_id: int, user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        c = conn.execute("SELECT * FROM teacher_courses WHERE id = ?", (course_id,)).fetchone()
        if not c:
            raise HTTPException(404, "Курс не найден")
        conn.execute("INSERT OR IGNORE INTO enrollments (user_id, course_id) VALUES (?, ?)", (user["uid"], course_id))
        conn.commit()
        return {"enrolled": True}
    finally:
        conn.close()


@app.post("/teacher/lessons/{lesson_id}/submit")
def submit_teacher_lesson(lesson_id: int, data: TeacherSubmitIn, user: dict = Depends(auth_lib.current_user)):
    conn = db.get_conn()
    try:
        l = conn.execute("SELECT * FROM teacher_lessons WHERE id = ?", (lesson_id,)).fetchone()
        if not l:
            raise HTTPException(404, "Урок не найден")
        quiz = json.loads(l["quiz"])
        if not quiz:
            passed, score = True, 1.0   # урок без теста — просто «пройден»
        else:
            correct = sum(1 for i, q in enumerate(quiz) if i < len(data.answers) and data.answers[i] == q["answer"])
            score = correct / len(quiz)
            passed = score >= PASS_THRESHOLD
        award = 0
        if passed:
            already = conn.execute(
                "SELECT 1 FROM teacher_progress WHERE user_id = ? AND lesson_id = ? AND status = 'passed'",
                (user["uid"], lesson_id),
            ).fetchone()
            conn.execute(
                "INSERT OR IGNORE INTO enrollments (user_id, course_id) VALUES (?, ?)",
                (user["uid"], l["course_id"]),
            )
            conn.execute(
                "INSERT INTO teacher_progress (user_id, lesson_id, status, score, completed_at) "
                "VALUES (?, ?, 'passed', ?, ?) "
                "ON CONFLICT(user_id, lesson_id) DO UPDATE SET status='passed', score=excluded.score",
                (user["uid"], lesson_id, score, db.now_iso()),
            )
            conn.commit()
            # Звёзды курса начисляем только один раз — когда последний урок
            # курса стал пройденным впервые, а не при каждом ресабмите.
            if not already:
                course_id = l["course_id"]
                total = conn.execute("SELECT COUNT(*) c FROM teacher_lessons WHERE course_id = ?", (course_id,)).fetchone()["c"]
                done = conn.execute(
                    "SELECT COUNT(*) c FROM teacher_progress p JOIN teacher_lessons t ON t.id = p.lesson_id "
                    "WHERE t.course_id = ? AND p.user_id = ? AND p.status = 'passed'",
                    (course_id, user["uid"]),
                ).fetchone()["c"]
                if done >= total:
                    pts = conn.execute("SELECT points FROM teacher_courses WHERE id = ?", (course_id,)).fetchone()["points"]
                    if pts:
                        award = pts
                        db.add_stars(conn, user["uid"], pts)
                        db.log_activity(conn, user["uid"], f"course_completed:{course_id}")
        return {"passed": passed, "score": round(score * 100), "awarded_stars": award}
    finally:
        conn.close()
