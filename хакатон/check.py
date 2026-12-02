# =====================================================================
#  Progresio — сквозная проверка (запуск после правок)
#  Использование:  python check.py
#  Поднимает все микросервисы на ОТДЕЛЬНЫХ портах (+100) и ОТДЕЛЬНОЙ
#  тестовой базе, поэтому может работать даже когда основной сайт
#  запущен. Реальная база data/progresio.db не затрагивается.
# =====================================================================
import os
os.environ["PROGRESIO_DB"] = "progresio_test.db"        # изолированная БД
os.environ["PROGRESIO_PORT_OFFSET"] = "100"              # изолированные порты

import subprocess, sys, time, json, base64
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import httpx
import config, db
import content_seed

CHILD_ENV = {**os.environ, "PROGRESIO_DB": "progresio_test.db",
             "PROGRESIO_PORT_OFFSET": "100", "PYTHONIOENCODING": "utf-8"}

ROOT = config.BASE_DIR
SERVICES = [
    ("services.auth_service", config.AUTH_PORT),
    ("services.courses_service", config.COURSES_PORT),
    ("services.chat_service", config.CHAT_PORT),
    ("services.ai_service", config.AI_PORT),
    ("services.admin_service", config.ADMIN_PORT),
    ("services.social_service", config.SOCIAL_PORT),
    ("services.gateway", config.GATEWAY_PORT),
]

if config.DB_PATH.exists():
    config.DB_PATH.unlink()
db.init_db()
procs = []
for m, p in SERVICES:
    procs.append(subprocess.Popen(
        [sys.executable, "-m", "uvicorn", f"{m}:app", "--host", "127.0.0.1",
         "--port", str(p), "--app-dir", str(ROOT), "--log-level", "error"],
        cwd=str(ROOT), env=CHILD_ENV,
    ))

# ждём готовности шлюза; если тестовые процессы не поднялись — падаем
base = f"http://127.0.0.1:{config.GATEWAY_PORT}"
ready = False
for _ in range(60):
    if any(p.poll() is not None for p in procs):
        break
    try:
        httpx.get(base + "/docs", timeout=1)
        ready = True
        break
    except Exception:
        time.sleep(0.5)
if not ready:
    for p in procs:
        p.terminate()
    print("❌ Тестовые сервисы не поднялись. Проверь, что порты "
          f"{config.GATEWAY_PORT}–{config.SOCIAL_PORT} свободны.")
    sys.exit(1)

def call(method, path, token=None, body=None):
    h = {}
    if token:
        h["Authorization"] = "Bearer " + token
    r = httpx.request(method, base + path, json=body, headers=h, timeout=30)
    return r.status_code, r.json()

ok = True
def check(name, cond, extra=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + ("  " + str(extra) if extra else ""))
    if not cond:
        ok = False

# Правильные ответы ищем по названию урока, а не по индексу — тест не
# ломается, если уроки перегруппируют или вставят новый урок.
quiz_by_title = {l["title"]: l["quiz"] for l in content_seed.LESSONS}
def answers_for(title):
    return [q["answer"] for q in quiz_by_title[title]]

try:
    # 1. Регистрация без email
    s, r = call("POST", "/api/auth/register", body={"username": "testuser", "password": "1234"})
    check("register без email", s == 200 and r.get("token"), r.get("detail"))
    token = r.get("token")

    # 1b. Плохой логин отклоняется (анти-XSS)
    s, rbad = call("POST", "/api/auth/register", body={"username": "<img>x", "password": "1234"})
    check("небезопасный логин отклонён", s == 400, rbad.get("detail"))

    # 2. Регистрация с email (демо-код)
    s, r2 = call("POST", "/api/auth/register", body={"username": "mailuser", "password": "1234", "email": "a@b.c", "consent_data": True, "consent_cookies": True})
    check("register с email + demo_code", s == 200 and r2.get("demo_code"), r2.get("detail"))
    demo = r2.get("demo_code")

    # 3. Подтверждение email
    s, r3 = call("POST", "/api/auth/verify-email", body={"email": "a@b.c", "code": demo})
    check("verify-email", s == 200 and r3.get("ok"))

    # 3b. Неверный код отклоняется
    s, r3b = call("POST", "/api/auth/verify-email", body={"email": "a@b.c", "code": "000000"})
    check("неверный код email отклонён", s == 400)

    # 4. Вход
    s, r4 = call("POST", "/api/auth/login", body={"login": "testuser", "password": "1234"})
    check("login", s == 200 and r4.get("token"))

    # 5. Курсы
    s, r5 = call("GET", "/api/courses/courses", token=token)
    check("список курсов (6)", s == 200 and len(r5["courses"]) == 6)

    # 5a. Публичный каталог для лендинга (без токена)
    s, rpub = call("GET", "/api/courses/public/courses")
    check("публичный каталог курсов", s == 200 and len(rpub.get("courses", [])) == 6)

    # 5b. Курс 2-го уровня заблокирован, пока не пройден 1-й
    pro = next((c for c in r5["courses"] if c["slug"] == "python-pro"), None)
    check("python-pro заблокирован в списке", pro and pro["unlocked"] is False)
    s, r5b = call("GET", "/api/courses/courses/python-pro", token=token)
    check("python-pro открыть напрямую -> 403", s == 403, r5b.get("detail"))

    # 6. Деталь курса: 1-й урок открыт, 2-й заблокирован
    s, r6 = call("GET", "/api/courses/courses/python", token=token)
    lessons = r6["lessons"]
    check("1-й урок открыт", lessons[0]["unlocked"] is True)
    check("2-й урок заблокирован", lessons[1]["unlocked"] is False)

    # 7. Открыть 2-й урок напрямую -> 403
    s, r7 = call("GET", f"/api/courses/lessons/{lessons[1]['id']}", token=token)
    check("блокировка следующего урока (403)", s == 403, r7.get("detail"))

    # 7b. Сабмит заблокированного урока в обход UI -> 403
    s, r7b = call("POST", f"/api/courses/lessons/{lessons[1]['id']}/submit", token=token,
                  body={"answers": answers_for(lessons[1]["title"])})
    check("сабмит заблокированного урока -> 403", s == 403, r7b.get("detail"))

    # 8. Пройти 1-й урок (правильные ответы из контента)
    s, r8 = call("POST", f"/api/courses/lessons/{lessons[0]['id']}/submit", token=token,
                 body={"answers": answers_for(lessons[0]["title"])})
    check("прохождение урока", s == 200 and r8["passed"] is True, f"score={r8.get('score')}")
    check("звёзды за первый урок (+20)", r8.get("stars_awarded") == 20, r8.get("stars_awarded"))
    s, rat = call("GET", "/api/social/me/rating", token=token)
    check("баланс звёзд после урока", rat.get("stars") == 20, rat)

    # 8b. Провал -> повторное прохождение: звёзды должны начислиться
    wrong = [0] * len(quiz_by_title[lessons[1]["title"]])
    correct = answers_for(lessons[1]["title"])
    # подбираем заведомо неверный ответ для каждого вопроса
    for i, q in enumerate(quiz_by_title[lessons[1]["title"]]):
        wrong[i] = (q["answer"] + 1) % len(q["options"])
    s, rf = call("POST", f"/api/courses/lessons/{lessons[1]['id']}/submit", token=token, body={"answers": wrong})
    check("неудачная попытка засчитана как провал", s == 200 and rf["passed"] is False, rf.get("score"))
    s, r8b = call("POST", f"/api/courses/lessons/{lessons[1]['id']}/submit", token=token, body={"answers": correct})
    check("прохождение со второй попытки", s == 200 and r8b["passed"] is True)
    check("звёзды после провала и повторного прохождения (+20)", r8b.get("stars_awarded") == 20, r8b.get("stars_awarded"))
    s, rat2 = call("GET", "/api/social/me/rating", token=token)
    check("звёзды не задвоились (40)", rat2.get("stars") == 40, rat2)

    # 9. После прохождения 3-й урок открыт
    s, r9 = call("GET", "/api/courses/courses/python", token=token)
    check("3-й урок открыт после прохождения", r9["lessons"][2]["unlocked"] is True)

    # 10. Страйк и прогресс
    s, r10 = call("GET", "/api/courses/me/overview", token=token)
    check("страйк = 1 и 2 урока пройдено", r10["streak"] == 1 and r10["lessons_done"] == 2, r10)

    # 11. Чат с ИИ (base64)
    s, r11 = call("POST", "/api/chat/chats", token=token, body={"kind": "ai"})
    chat_id = r11["id"]
    s, r11b = call("POST", "/api/chat/chats", token=token, body={"kind": "ai"})
    check("ИИ-чат не дублируется", r11b.get("id") == chat_id, r11b)
    q = base64.b64encode("мой прогресс".encode()).decode()
    s, r12 = call("POST", f"/api/chat/chats/{chat_id}/messages", token=token, body={"body_b64": q})
    check("чат base64: ответ ИИ", s == 200 and r12.get("assistant_message"), r12.get("detail"))
    ans = base64.b64decode(r12["assistant_message"]["body_b64"]).decode()
    check("ИИ отвечает на 'мой прогресс'", len(ans.strip()) > 20, ans[:60])
    if r12.get("engine") == "local":
        check("локальный ИИ знает прогресс", "урок" in ans.lower() or "страйк" in ans.lower(), ans[:80])

    # 12. Админ-вход и статистика
    s, radm = call("POST", "/api/auth/login", body={"login": "Admin", "password": config.ADMIN_PASSWORD_ENV})
    check("вход админа", s == 200 and radm["user"]["username"] == "Admin")
    atok = radm["token"]
    s, ov = call("GET", "/api/admin/overview", token=atok)
    check("админ-статистика", s == 200 and "consented_users" in ov, ov.get("detail"))
    check("фильтр по согласию (mailuser учтён)", ov.get("consented_users", 0) >= 1)
    s, rep = call("GET", "/api/admin/report", token=atok)
    names = [u["username"] for u in rep.get("users", [])]
    check("в отчёте только давшие согласие", "mailuser" in names and "testuser" not in names, names)
    s, lc = call("GET", "/api/admin/lessons_by_course", token=atok)
    check("график уроков по курсам непустой", s == 200 and len(lc.get("courses", [])) == 6, lc)

    # 13. Обычный пользователь не может в админку
    s, r13 = call("GET", "/api/admin/overview", token=token)
    check("не-админ получает 403", s == 403)

    # 14. Учитель: регистрация, курс, урок, завершение -> звёзды
    s, rt = call("POST", "/api/auth/register", body={"username": "teacher1", "password": "1234", "role": "teacher"})
    check("регистрация учителя", s == 200 and rt["user"]["role"] == "teacher")
    ttok = rt["token"]
    s, rc = call("POST", "/api/courses/teacher/courses", token=ttok, body={"title": "Мой курс", "description": "описание", "points": 50})
    check("учитель создаёт курс", s == 200)
    cid = rc["id"]
    s, rl = call("POST", f"/api/courses/teacher/courses/{cid}/lessons", token=ttok, body={"title": "Урок 1", "content": "<p>Теория</p>"})
    check("учитель добавляет урок", s == 200)
    lid = rl["id"]
    s, rsub = call("POST", f"/api/courses/teacher/lessons/{lid}/submit", token=token, body={"answers": []})
    check("завершение урока учителя + звёзды", s == 200 and rsub["passed"] and rsub["awarded_stars"] == 50, rsub)
    # 14b. Повторный сабмит не начисляет звёзды ещё раз
    s, rsub2 = call("POST", f"/api/courses/teacher/lessons/{lid}/submit", token=token, body={"answers": []})
    check("повторный сабмит без повторных звёзд", s == 200 and rsub2["awarded_stars"] == 0, rsub2)
    s, rat3 = call("GET", "/api/social/me/rating", token=token)
    check("баланс после учительского курса (90)", rat3.get("stars") == 90, rat3)

    # 15. Личный чат без дублей
    s, d1 = call("POST", "/api/chat/chats/direct", token=token, body={"peer_id": rt["user"]["id"]})
    s, d2 = call("POST", "/api/chat/chats/direct", token=token, body={"peer_id": rt["user"]["id"]})
    check("личный чат без дублей", d1["id"] == d2["id"])
    # 15b. Собеседник видит имя партнёра, а не своё
    s, cl = call("GET", "/api/chat/chats", token=ttok)
    peer_names = [c.get("peer_name") for c in cl.get("chats", []) if c["kind"] == "direct"]
    check("в чате собеседника правильное имя", "testuser" in peer_names, peer_names)
    # 15c. У сообщения известен автор — по нему фронт выравнивает стороны
    hello = base64.b64encode("привет".encode()).decode()
    call("POST", f"/api/chat/chats/{d1['id']}/messages", token=token, body={"body_b64": hello})
    s, dm = call("GET", f"/api/chat/chats/{d1['id']}/messages", token=ttok)
    last = dm.get("messages", [{}])[-1] if dm.get("messages") else {}
    check("в личном чате виден автор сообщения", last.get("sender_id") == r["user"]["id"], last)

    # 16. Посты, лайки, комментарии
    s, p1 = call("POST", "/api/social/posts", token=token, body={"text": "Привет, мир!"})
    check("создание поста", s == 200)
    pid = p1["id"]
    s, feed = call("GET", "/api/social/feed", token=token)
    check("лента отдаёт пост", s == 200 and any(p["id"] == pid for p in feed.get("posts", [])), feed.get("detail"))
    s, lk = call("POST", f"/api/social/posts/{pid}/like", token=token)
    check("лайк поста", lk["liked"] is True and lk["likes"] == 1)
    s, lk2 = call("POST", f"/api/social/posts/{pid}/like", token=token)
    check("повторный лайк снимается без ошибки", lk2.get("liked") is False and lk2.get("likes") == 0, lk2)
    s, lk3 = call("POST", f"/api/social/posts/{pid}/like", token=token)
    check("лайк снова ставится", lk3.get("liked") is True and lk3.get("likes") == 1, lk3)
    s, cm = call("POST", f"/api/social/posts/{pid}/comments", token=token, body={"text": "Класс!"})
    check("комментарий", s == 200)

    # 17. Рейтинг и начисление звёзд админом
    s, lb = call("GET", "/api/social/leaderboard", token=token)
    check("лидерборд", s == 200 and len(lb["leaderboard"]) >= 1)
    s, before = call("GET", "/api/social/me/rating", token=token)
    s, aw = call("POST", "/api/social/award", token=atok, body={"username": "testuser", "stars": 150})
    expected = before.get("stars", 0) + 150
    check("админ выдаёт звёзды (накопительно)", s == 200 and aw["stars"] == expected, (aw, expected))

    # 17b. Учитель не может выдавать звёзды вручную
    s, awt = call("POST", "/api/social/award", token=ttok, body={"username": "testuser", "stars": 1})
    check("учитель не выдаёт звёзды -> 403", s == 403)

    # 18. AI-сервис
    s, h = call("GET", "/api/ai/health", token=None)
    check("ai-сервис отвечает", s == 200 and h.get("engine") in ("gigachat", "local"))
    s, bad = call("POST", "/api/ai/ask", body={"message": "мой прогресс", "user_id": 1})
    check("прямой /ai/ask без токена -> 401", s == 401, bad.get("detail"))

finally:
    for p in procs:
        p.terminate()
    if config.DB_PATH.exists():
        config.DB_PATH.unlink()

print("\n" + ("ВСЕ ТЕСТЫ ПРОЙДЕНЫ ✅" if ok else "ЕСТЬ ОШИБКИ ❌"))
sys.exit(0 if ok else 1)
