# =====================================================================
#  Progresio — общий слой базы данных (SQLite)
# =====================================================================
import sqlite3
import json
from datetime import datetime, timezone

import config


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    username        TEXT UNIQUE NOT NULL,
    email           TEXT UNIQUE,
    password_hash   TEXT NOT NULL,
    salt            TEXT NOT NULL,
    role            TEXT NOT NULL DEFAULT 'student',
    stars           INTEGER NOT NULL DEFAULT 0,
    email_verified  INTEGER NOT NULL DEFAULT 0,
    consent_data    INTEGER NOT NULL DEFAULT 0,
    consent_cookies INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    last_active     TEXT
);

CREATE TABLE IF NOT EXISTS email_codes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    email      TEXT NOT NULL,
    code       TEXT NOT NULL,
    purpose    TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used       INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS courses (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    slug        TEXT UNIQUE NOT NULL,
    title       TEXT NOT NULL,
    emoji       TEXT NOT NULL,
    description TEXT NOT NULL,
    color       TEXT NOT NULL,
    sort        INTEGER NOT NULL,
    track       TEXT NOT NULL DEFAULT '',
    level       INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS lessons (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id INTEGER NOT NULL REFERENCES courses(id),
    sort      INTEGER NOT NULL,
    title     TEXT NOT NULL,
    summary   TEXT NOT NULL,
    content   TEXT NOT NULL,
    quiz      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS progress (
    user_id      INTEGER NOT NULL REFERENCES users(id),
    lesson_id    INTEGER NOT NULL REFERENCES lessons(id),
    status       TEXT NOT NULL,
    score        REAL NOT NULL,
    attempts     INTEGER NOT NULL DEFAULT 1,
    completed_at TEXT NOT NULL,
    PRIMARY KEY (user_id, lesson_id)
);

CREATE TABLE IF NOT EXISTS streaks (
    user_id   INTEGER PRIMARY KEY REFERENCES users(id),
    current   INTEGER NOT NULL DEFAULT 0,
    best      INTEGER NOT NULL DEFAULT 0,
    last_date TEXT
);

CREATE TABLE IF NOT EXISTS activity (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    action  TEXT NOT NULL,
    ts      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chats (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    kind       TEXT NOT NULL,
    peer_id    INTEGER,
    direct_key TEXT UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id  INTEGER NOT NULL REFERENCES chats(id),
    role     TEXT NOT NULL,
    body_b64 TEXT NOT NULL,
    ts       TEXT NOT NULL,
    sender_id INTEGER
);

CREATE TABLE IF NOT EXISTS posts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS post_likes (
    post_id INTEGER NOT NULL REFERENCES posts(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    PRIMARY KEY (post_id, user_id)
);

CREATE TABLE IF NOT EXISTS post_comments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id    INTEGER NOT NULL REFERENCES posts(id),
    user_id    INTEGER NOT NULL REFERENCES users(id),
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS teacher_courses (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    teacher_id  INTEGER NOT NULL REFERENCES users(id),
    title       TEXT NOT NULL,
    description TEXT NOT NULL,
    points      INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS teacher_lessons (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id INTEGER NOT NULL REFERENCES teacher_courses(id),
    sort      INTEGER NOT NULL,
    title     TEXT NOT NULL,
    content   TEXT NOT NULL,
    quiz      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS teacher_progress (
    user_id      INTEGER NOT NULL REFERENCES users(id),
    lesson_id    INTEGER NOT NULL REFERENCES teacher_lessons(id),
    status       TEXT NOT NULL,
    score        REAL NOT NULL,
    completed_at TEXT NOT NULL,
    PRIMARY KEY (user_id, lesson_id)
);

CREATE TABLE IF NOT EXISTS enrollments (
    user_id   INTEGER NOT NULL REFERENCES users(id),
    course_id INTEGER NOT NULL REFERENCES teacher_courses(id),
    PRIMARY KEY (user_id, course_id)
);
"""


def init_db() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = get_conn()
    try:
        conn.executescript(SCHEMA)
        conn.commit()
        _migrate(conn)
        _seed(conn)
    finally:
        conn.close()


def _migrate(conn: sqlite3.Connection) -> None:
    """Добавляет колонки в старые базы, если их ещё нет."""
    def has_col(table, col):
        cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]
        return col in cols
    if not has_col("users", "role"):
        conn.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'student'")
    if not has_col("users", "stars"):
        conn.execute("ALTER TABLE users ADD COLUMN stars INTEGER NOT NULL DEFAULT 0")
    if not has_col("chats", "peer_id"):
        conn.execute("ALTER TABLE chats ADD COLUMN peer_id INTEGER")
    if not has_col("chats", "direct_key"):
        conn.execute("ALTER TABLE chats ADD COLUMN direct_key TEXT UNIQUE")
    if not has_col("chat_messages", "sender_id"):
        conn.execute("ALTER TABLE chat_messages ADD COLUMN sender_id INTEGER")
    # Уроки синхронизируются из сида по ключу (course_id, sort).
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_lessons_course_sort ON lessons(course_id, sort)"
        )
    except sqlite3.IntegrityError:
        # В очень старой базе могли остаться дубли — чистим, оставляя поздние id.
        conn.execute(
            "DELETE FROM lessons WHERE id NOT IN "
            "(SELECT MAX(id) FROM lessons GROUP BY course_id, sort)"
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_lessons_course_sort ON lessons(course_id, sort)"
        )
    conn.commit()


def _seed(conn: sqlite3.Connection) -> None:
    """Синхронизирует курсы и уроки из content_seed с базой (идемпотентно).

    Раньше сид вставлял данные только в пустую базу, поэтому новые и
    расширенные уроки не доезжали до уже работающего сайта. Теперь курсы
    обновляются по slug, а уроки — по (course_id, sort), при этом прогресс
    пользователей сохраняется (id уроков не меняются).
    """
    from content_seed import COURSES, LESSONS
    import auth_lib

    # --- Курсы: upsert по slug -------------------------------------
    for c in COURSES:
        conn.execute(
            "INSERT INTO courses (slug, title, emoji, description, color, sort, track, level) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(slug) DO UPDATE SET title=excluded.title, emoji=excluded.emoji, "
            "description=excluded.description, color=excluded.color, sort=excluded.sort, "
            "track=excluded.track, level=excluded.level",
            (c["slug"], c["title"], c["emoji"], c["description"], c["color"],
             c["sort"], c["track"], c["level"]),
        )
    slug_by_seed_id = {i + 1: c["slug"] for i, c in enumerate(COURSES)}
    real_course_id = {
        r["slug"]: r["id"] for r in conn.execute("SELECT id, slug FROM courses")
    }

    # --- Уроки: upsert по (course_id, sort) ------------------------
    by_course: dict[int, list[dict]] = {}
    for lesson in LESSONS:
        slug = slug_by_seed_id.get(lesson["course_id"])
        cid = real_course_id.get(slug)
        if cid is None:
            continue
        by_course.setdefault(cid, []).append(lesson)

    for cid, lessons in by_course.items():
        for lesson in lessons:
            conn.execute(
                "INSERT INTO lessons (course_id, sort, title, summary, content, quiz) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(course_id, sort) DO UPDATE SET title=excluded.title, "
                "summary=excluded.summary, content=excluded.content, quiz=excluded.quiz",
                (cid, lesson["sort"], lesson["title"], lesson["summary"],
                 lesson["content"], json.dumps(lesson["quiz"], ensure_ascii=False)),
            )
        # Уроки, которых больше нет в сиде (курс «слился»), удаляем вместе
        # с осиротевшим прогрессом — иначе останутся старые короткие темы.
        max_sort = max(l["sort"] for l in lessons)
        stale = [r["id"] for r in conn.execute(
            "SELECT id FROM lessons WHERE course_id = ? AND sort > ?", (cid, max_sort)
        )]
        if stale:
            qmarks = ",".join("?" for _ in stale)
            conn.execute(f"DELETE FROM progress WHERE lesson_id IN ({qmarks})", stale)
            conn.execute(f"DELETE FROM lessons WHERE id IN ({qmarks})", stale)

    # --- Восстановление звёзд за уже пройденные уроки --------------
    # Раньше звёзды не начислялись при повторной попытке; лечим
    # пострадавших пользователей: звёзд должно быть не меньше,
    # чем 20 × (число пройденных встроенных уроков). Меньше — только
    # если человеку начисляли учительские звёзды или админ, так что
    # такой пересчёт ничего не отнимает.
    stars_per_lesson = getattr(__import__("config"), "LESSON_STARS", 20)
    for row in conn.execute(
        "SELECT u.id, u.stars, COUNT(p.lesson_id) AS passed FROM users u "
        "LEFT JOIN progress p ON p.user_id = u.id AND p.status = 'passed' "
        "GROUP BY u.id"
    ).fetchall():
        expected = (row["passed"] or 0) * stars_per_lesson
        if (row["stars"] or 0) < expected:
            conn.execute(
                "UPDATE users SET stars = ? WHERE id = ?", (expected, row["id"])
            )

    has_admin = conn.execute(
        "SELECT COUNT(*) AS c FROM users WHERE username = ?", (config.ADMIN_USERNAME,)
    ).fetchone()["c"]
    if not has_admin:
        salt = auth_lib.make_salt()
        conn.execute(
            "INSERT INTO users (username, email, password_hash, salt, role, email_verified, "
            "consent_data, consent_cookies, created_at) VALUES (?, NULL, ?, ?, 'admin', 1, 1, 1, ?)",
            (config.ADMIN_USERNAME, auth_lib.hash_password(config.ADMIN_PASSWORD_ENV, salt), salt, now_iso()),
        )

    conn.commit()


def log_activity(conn: sqlite3.Connection, user_id: int, action: str) -> None:
    conn.execute(
        "INSERT INTO activity (user_id, action, ts) VALUES (?, ?, ?)",
        (user_id, action, now_iso()),
    )
    conn.commit()


def add_stars(conn: sqlite3.Connection, user_id: int, amount: int) -> int:
    """Начисляет звёзды пользователю, возвращает новое количество."""
    conn.execute("UPDATE users SET stars = stars + ? WHERE id = ?", (amount, user_id))
    conn.commit()
    return conn.execute("SELECT stars FROM users WHERE id = ?", (user_id,)).fetchone()["stars"]
