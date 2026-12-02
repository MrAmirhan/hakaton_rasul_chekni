# =====================================================================
#  Progresio — микросервис ИИ (порт 8004)
# =====================================================================
#  Отвечает на вопросы ученика. Работает в двух режимах:
#    1) Настоящая LLM GigaChat (по умолчанию, если есть SDK и ключ).
#       Получает контекст ученика: курсы, прогресс, текущий урок, историю.
#    2) Локальный мини-ассистент (офлайн-фолбэк 24/7): понимает простые
#       намерения и ищет ответ по базе уроков.
#
#  Безопасность: /ask доступен либо с токеном ученика (Bearer), либо
#  изнутри платформы с заголовком X-Internal-Key (chat_service).

import hmac
import random
import re

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import auth_lib
import config
import db

# GigaChat SDK (устанавливается через pip install gigachat)
try:
    from gigachat import GigaChat
    _HAS_GIGA = True
except Exception:
    _HAS_GIGA = False

_giga_client = None


def _giga() -> "GigaChat":
    global _giga_client
    if _giga_client is None:
        _giga_client = GigaChat(
            base_url=config.GIGACHAT_BASE_URL,
            credentials=config.GIGACHAT_CREDENTIALS,
            scope=config.GIGACHAT_SCOPE,
            verify_ssl_certs=False,
            model=config.GIGACHAT_MODEL,
        )
    return _giga_client


app = FastAPI(title="Progresio · AI Service")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class AskIn(BaseModel):
    message: str
    user_id: int = 0
    history: list[dict] = []


def strip_html(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s)
    s = s.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"\s+", " ", s).strip()


# =====================================================================
#  Контекст ученика: кто он, где остановился, что уже прошёл
# =====================================================================
def _passed_ids(conn, uid: int) -> set[int]:
    return {
        r["lesson_id"]
        for r in conn.execute(
            "SELECT lesson_id FROM progress WHERE user_id = ? AND status = 'passed'", (uid,)
        )
    }


def _course_unlocked(conn, uid: int, course, passed: set[int]) -> bool:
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
        (uid, prev["id"]),
    ).fetchone()["c"]
    return done >= total


def course_context(user_id: int) -> dict:
    """Собирает профиль ученика и текущий/последний урок из общей БД."""
    conn = db.get_conn()
    try:
        user = conn.execute(
            "SELECT id, username, stars FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if not user:
            return {}
        passed = _passed_ids(conn, user_id)
        total_lessons = conn.execute("SELECT COUNT(*) c FROM lessons").fetchone()["c"]
        streak = conn.execute(
            "SELECT current, best FROM streaks WHERE user_id = ?", (user_id,)
        ).fetchone()

        courses = conn.execute("SELECT * FROM courses ORDER BY sort").fetchall()
        current_course = None
        current_lesson = None
        position = (0, 0)
        done_in_course = 0
        for c in courses:
            if not _course_unlocked(conn, user_id, c, passed):
                continue
            lessons = conn.execute(
                "SELECT * FROM lessons WHERE course_id = ? ORDER BY sort", (c["id"],)
            ).fetchall()
            undone = [l for l in lessons if l["id"] not in passed]
            if undone:
                current_course = c
                current_lesson = undone[0]
                position = (lessons.index(undone[0]) + 1, len(lessons))
                done_in_course = len(lessons) - len(undone)
                break

        last = conn.execute(
            "SELECT l.*, c.title AS course_title, c.emoji AS course_emoji, "
            "c.slug AS course_slug FROM progress p "
            "JOIN lessons l ON l.id = p.lesson_id JOIN courses c ON c.id = l.course_id "
            "WHERE p.user_id = ? AND p.status = 'passed' "
            "ORDER BY p.completed_at DESC LIMIT 1",
            (user_id,),
        ).fetchone()

        rank = config.rank_for(user["stars"] or 0)
        return {
            "uid": user["id"],
            "username": user["username"],
            "stars": user["stars"] or 0,
            "rank_name": rank["name"],
            "rank_num": rank["num"],
            "streak": streak["current"] if streak else 0,
            "best_streak": streak["best"] if streak else 0,
            "done": len(passed),
            "total": total_lessons,
            "current_course": dict(current_course) if current_course else None,
            "current_lesson": dict(current_lesson) if current_lesson else None,
            "position": position,
            "done_in_course": done_in_course,
            "last_lesson": dict(last) if last else None,
        }
    finally:
        conn.close()


def context_for_prompt(ctx: dict, include_lesson: int = 2200) -> str:
    """Текстовая сводка для системного промпта GigaChat."""
    if not ctx:
        return "Данные об ученике недоступны."
    lines = [
        f"Ученик: {ctx['username']}.",
        f"Звёзды: {ctx['stars']}, ранг «{ctx['rank_name']}» ({ctx['rank_num']}/10). "
        f"Страйк: {ctx['streak']} дн. подряд (лучший — {ctx['best_streak']}).",
        f"Пройдено уроков: {ctx['done']} из {ctx['total']}.",
    ]
    lesson = ctx.get("current_lesson")
    course = ctx.get("current_course")
    if lesson and course:
        pos_now, pos_total = ctx["position"]
        lines.append(
            f"Сейчас учится на курсе «{course['title']}» ({course['emoji']}), "
            f"урок {pos_now} из {pos_total}: «{lesson['title']}». "
            f"В этом курсе пройдено {ctx['done_in_course']} из {pos_total}."
        )
        lines.append(f"Тема урока: {lesson['summary']}.")
        body = strip_html(lesson["content"])
        if body:
            lines.append("Содержание текущего урока (для объяснений и ответов):")
            lines.append(body[:include_lesson])
    elif ctx.get("last_lesson"):
        last = ctx["last_lesson"]
        lines.append(
            f"Все доступные уроки на данный момент пройдены. Последний пройденный — "
            f"«{last['title']}» из курса «{last['course_title']}»."
        )
    return "\n".join(lines)


# =====================================================================
#  Локальный ассистент (офлайн-фолбэк)
# =====================================================================
def load_knowledge() -> list[dict]:
    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT l.title, l.summary, l.content, c.title AS course, c.emoji "
            "FROM lessons l JOIN courses c ON c.id = l.course_id ORDER BY c.sort, l.sort"
        ).fetchall()
        return [
            {
                "course": r["course"],
                "emoji": r["emoji"],
                "title": r["title"],
                "summary": r["summary"],
                "text": strip_html(r["content"]),
            }
            for r in rows
        ]
    finally:
        conn.close()


def _pick(options: list[str]) -> str:
    return random.choice(options)


def _bullets_from_text(text: str, limit: int = 6) -> list[str]:
    """Делит текст урока на короткие тезисы для локального объяснения."""
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()]
    return parts[:limit]


def explain_current(user_id: int) -> str:
    """Подробное объяснение текущего урока без LLM (офлайн-режим)."""
    ctx = course_context(user_id)
    lesson = ctx.get("current_lesson") or ctx.get("last_lesson")
    if not lesson:
        return (
            "Пока не вижу, на каком уроке ты остановился. Открой любой курс на главной — "
            "и я разберу его вместе с тобой."
        )
    body = strip_html(lesson["content"])
    points = _bullets_from_text(body, limit=7)
    summary = lesson.get("summary") or ""
    topic = "" if "тем ·" in summary else f" Тема — {summary}."
    text = [
        f"Смотрим, где ты остановился: «{lesson['title']}».{topic}",
        "",
        "Разберу по шагам, чуть подробнее, чем в самом уроке:",
    ]
    for i, p in enumerate(points, 1):
        text.append(f"{i}. {p}")
    text += [
        "",
        "Если что-то из этого звучит непонятно — напиши, какой именно пункт, и я разжую его "
        "на примере. А если хочешь проверить себя — вернись к уроку и пройди тест: нужно 60%.",
    ]
    return "\n".join(text)


def local_answer(message: str, user_id: int) -> str:
    """Правила локального ассистента (без внешней сети)."""
    m = message.lower().strip()
    ctx = course_context(user_id)
    name = ctx.get("username", "")
    hi = f", {name}" if name else ""

    # «Объясни» — подробный разбор текущего урока (раньше это правило
    # проглатывалось, потому что «объясни» было в стоп-листе ключевых слов).
    if re.search(r"(объясни|расскажи подробнее|подробнее|не понял|не понимаю|ещё раз|еще раз|что значит)", m):
        return explain_current(user_id)

    if re.search(r"\b(привет|здравствуй|здравствуйте|добрый (день|вечер|утро)|hello|hi)\b", m):
        return _pick([
            f"Привет{hi}! Я твой наставник на Progresio. Могу объяснить тему, показать, "
            "где ты остановился, или просто поболтать о коде. С чего начнём?",
            f"О, привет{hi}! Хорошо, что заглянул. Спроси что угодно про курсы — "
            "или напиши «объясни», и я разберу твой текущий урок по шагам.",
            f"Привет{hi}! Готов помочь с Python, English и Java. Если застрял на теме — "
            "просто напиши «объясни», и разложу всё по полочкам.",
        ])

    if re.search(r"\b(пока|до свидания|bye|спокойной)\b", m):
        return _pick([
            "Пока! Возвращайся — страйк ждёт 🔥",
            "До встречи! Один урок в день — и через месяц не узнаешь себя.",
            "Пока-пока! Заглядывай ещё, я никуда не денусь.",
        ])

    if re.search(r"\b(спасибо|благодарю|thanks|thank you)\b", m):
        return _pick([
            "Пожалуйста! Рад помочь. Учись дальше 💪",
            "Не за что! Если что-то ещё непонятно — я тут.",
            "Всегда пожалуйста. Ты сегодня молодец, что разбираешься.",
        ])

    if re.search(r"\b(что ты умеешь|помощь|help|команды|возможности)\b", m):
        return (
            "Я умею:\n"
            "• объяснять темы из курсов Python, English и Java («объясни» — разбор твоего урока);\n"
            "• показывать прогресс, страйк и где ты остановился («мой прогресс»);\n"
            "• подсказывать, почему следующий урок заблокирован.\n"
            "Просто напиши вопрос своими словами."
        )

    if re.search(r"\b(какие курсы|что есть|предметы|курсы|курсах)\b", m):
        return (
            "На платформе три направления:\n"
            "🐍 Python — от первой программы до ООП;\n"
            "🇬🇧 English — от алфавита до разговорной речи;\n"
            "☕ Java — типизация, коллекции и продвинутые приёмы.\n"
            "Выбери курс на главной странице и начни с первого урока."
        )

    # Прогресс / страйк / «где я остановился»
    if re.search(r"\b(прогресс|страйк|серия|сколько я прошёл|мой прогресс|успехи|остановился|на чём я|что дальше)\b", m):
        lesson = ctx.get("current_lesson")
        course = ctx.get("current_course")
        if lesson and course:
            pos_now, pos_total = ctx["position"]
            where = (
                f"Ты остановился на уроке «{lesson['title']}» курса "
                f"«{course['title']}» ({pos_now}-й из {pos_total})."
            )
        else:
            where = "Похоже, все доступные уроки пройдены — можно похвастаться в ленте!"
        return (
            f"Так, смотрю твою статистику… пройдено {ctx.get('done', 0)} из {ctx.get('total', 0)} уроков, "
            f"набрано {ctx.get('stars', 0)} ⭐ (ранг «{ctx.get('rank_name', 'Новичок')}»), "
            f"страйк — {ctx.get('streak', 0)} 🔥.\n\n{where}\n\n"
            "Продолжай в том же духе — звёзды не сами начисляются."
        )

    if re.search(r"\b(заблокирован|не открывается|почему не могу|следующий урок|открыть урок)\b", m):
        return (
            "На Progresio уроки открываются по порядку: следующий становится доступен, "
            "только когда ты набрал 60%+ в тесте текущего урока. Пройди текущий урок — "
            "и следующий разблокируется ✅"
        )

    # Поиск по базе уроков
    knowledge = load_knowledge()
    course_hint = None
    if re.search(r"\b(python|питон|пайтон)\b", m):
        course_hint = "Python"
    elif re.search(r"\b(java|джава)\b", m):
        course_hint = "Java"
    elif re.search(r"\b(english|англ)\b", m):
        course_hint = "English"

    # Слова для поиска: латиница с 2 символов (int, API), кириллица с 4.
    keywords = [
        w for w in re.findall(r"[а-яёa-z]{2,}", m)
        if w not in (
            "какое", "такое", "расскажи", "объясни", "рассказать", "объяснить",
            "пожалуйста", "помоги", "python", "java", "english", "питон", "джава",
            "англ", "можно", "нужно", "урок", "уроке", "тема", "тему",
        )
    ]
    best = None
    best_score = 0
    for item in knowledge:
        if course_hint and course_hint.lower() not in item["course"].lower():
            continue
        haystack = item["text"].lower() + " " + item["title"].lower()
        score = sum(1 for k in keywords if k in haystack)
        if score > best_score:
            best_score = score
            best = item

    if best and best_score > 0:
        body = best["text"]
        points = _bullets_from_text(body, limit=5)
        return (
            f"{best['emoji']} Нашёл тему «{best['title']}» в курсе {best['course']}.\n\n"
            + "\n".join(f"• {p}" for p in points)
            + "\n\nОткрой этот урок на платформе, чтобы прочитать полностью и пройти тест. "
              "А если хочешь разбор глубже — напиши «объясни»."
        )

    if course_hint:
        return (
            f"По курсу {course_hint} у нас несколько уроков: от основ до практики. "
            "Загляни на страницу курса — там виден список уроков по порядку. "
            "Можешь уточнить конкретную тему, например «циклы» или «переменные»."
        )

    return _pick([
        "Хороший вопрос! Лучше всего я отвечаю на темы из курсов Python, English и Java, "
        "а ещё знаю твой прогресс. Попробуй спросить «объясни» или «мой прогресс».",
        "Хм, тут я не уверен. Давай сузим: спроси про конкретную тему из курса — "
        "например «что такое функции» — или напиши «объясни», и я разберу твой урок.",
        "Я пока учусь вместе с тобой 🙂 Если спросишь про текущий урок или прогресс — "
        "отвечу уверенно. Остальное — давай обсудим на странице курса.",
    ])


# =====================================================================
#  GigaChat
# =====================================================================
HUMAN_STYLE = (
    "Ты — наставник образовательной платформы Progresio. Тебя зовут Прошка. "
    "Ты живой человек, а не энциклопедия: говори простым разговорным языком, на «ты», "
    "короткими абзацами. Начинай ответ по-разному, без штампов вроде «Конечно!», "
    "«Вот подробный ответ», «Как ИИ-ассистент». Не используй канцелярит и списки длиннее "
    "4 пунктов, эмодзи — не больше двух на сообщение. Опирайся на факты об ученике ниже: "
    "не выдумывай уроки, курсы и цифры. Если данных нет — честно скажи. "
    "В конце ответа задай один короткий вопрос или предложи следующий шаг. "
    "Объём: 120–280 слов."
)

EXPLAIN_STYLE = (
    "Сейчас ученик просит объяснить подробнее. Объясни тему текущего урока ГЛУБЖЕ и проще, "
    "чем написано в уроке: приведи аналогию из жизни, разбери по шагам, покажи пример кода "
    "с комментариями (если тема техническая), назови 1–2 типичные ошибки новичка и дай "
    "мини-задачу для самопроверки. Не пересказывай урок дословно и не цитируй его целиком. "
    "Если уместно — свяжи с тем, что ученик уже прошёл."
)


def _clean_llm_answer(text: str) -> str:
    """Убирает типовые шаблонные зачины, чтобы ответ звучал по-человечески."""
    text = (text or "").strip()
    for prefix in (
        "Конечно! ", "Конечно, ", "Конечно. ", "Разумеется! ", "Разумеется, ",
        "Отличный вопрос! ", "Хороший вопрос! ", "Вот подробный ответ: ",
        "Вот ответ на твой вопрос: ", "Как ИИ-ассистент, ", "Как ИИ, ",
    ):
        if text.startswith(prefix):
            text = text[len(prefix):]
            text = text[:1].upper() + text[1:] if text else text
    return text.strip()


def llm_answer(message: str, user_id: int, history: list[dict] | None = None) -> str:
    """Вызов GigaChat с полным контекстом ученика и историей диалога."""
    ctx = course_context(user_id)
    wants_explain = bool(
        re.search(r"(объясни|подробнее|не понял|не понимаю|ещё раз|еще раз|что значит)", message.lower())
    )
    system_parts = [HUMAN_STYLE]
    if wants_explain:
        system_parts.append(EXPLAIN_STYLE)
    system_parts.append("Факты об ученике:\n" + context_for_prompt(
        ctx, include_lesson=4500 if wants_explain else 2200
    ))
    system = "\n\n".join(system_parts)

    messages = [{"role": "system", "content": system}]
    for h in (history or [])[-8:]:
        role = h.get("role")
        content = (h.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": message})

    giga = _giga()
    resp = giga.chat({"messages": messages, "temperature": 0.8})
    return _clean_llm_answer(resp.choices[0].message.content)


# =====================================================================
#  HTTP API
# =====================================================================
def _resolve_user(request: Request, data: AskIn) -> int:
    """Токен ученика ИЛИ внутренний ключ платформы (chat_service)."""
    internal = request.headers.get("x-internal-key", "")
    if internal and hmac.compare_digest(internal, config.SECRET_KEY):
        return data.user_id
    auth = request.headers.get("authorization", "")
    if auth.startswith("Bearer "):
        payload = auth_lib.verify_token(auth[7:])
        if payload:
            return payload["uid"]
    raise HTTPException(401, "Требуется авторизация")


@app.post("/ask")
def ask(data: AskIn, request: Request):
    if not data.message.strip():
        raise HTTPException(400, "Пустой вопрос")

    uid = _resolve_user(request, data)

    if _HAS_GIGA and config.GIGACHAT_CREDENTIALS:
        try:
            return {
                "answer": llm_answer(data.message, uid, data.history),
                "engine": "gigachat",
            }
        except Exception:
            return {"answer": local_answer(data.message, uid), "engine": "local"}

    return {"answer": local_answer(data.message, uid), "engine": "local"}


@app.get("/health")
def health():
    engine = "gigachat" if (_HAS_GIGA and config.GIGACHAT_CREDENTIALS) else "local"
    return {"engine": engine, "model": config.GIGACHAT_MODEL if engine == "gigachat" else "local"}
