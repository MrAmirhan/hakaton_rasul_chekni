# =====================================================================
#  Progresio — общий конфиг для всех микросервисов
# =====================================================================
import os
from pathlib import Path

# --- Бренд -----------------------------------------------------------
APP_NAME = "Progresio"
APP_TAGLINE = "Расти каждый день"

# --- Пути ------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / os.environ.get("PROGRESIO_DB", "progresio.db")
FRONTEND_DIR = BASE_DIR / "frontend"

# --- Секреты ---------------------------------------------------------
SECRET_KEY = os.environ.get("PROGRESIO_SECRET", "progresio-dev-secret-change-me")

# --- Админ -----------------------------------------------------------
ADMIN_USERNAME = "Admin"
ADMIN_PASSWORD_ENV = os.environ.get("PROGRESIO_ADMIN_PASS", "cgwgwisk")

# --- Порты микросервисов --------------------------------------------
# PROGRESIO_PORT_OFFSET позволяет поднять тестовый контур рядом с живым
# (check.py использует +100, чтобы не трогать запущенный сайт).
PORT_OFFSET  = int(os.environ.get("PROGRESIO_PORT_OFFSET", "0"))
GATEWAY_PORT = 8000 + PORT_OFFSET
AUTH_PORT    = 8001 + PORT_OFFSET
COURSES_PORT = 8002 + PORT_OFFSET
CHAT_PORT    = 8003 + PORT_OFFSET
AI_PORT      = 8004 + PORT_OFFSET
ADMIN_PORT   = 8005 + PORT_OFFSET
SOCIAL_PORT  = 8006 + PORT_OFFSET

SERVICE_PORTS = {
    "auth":    AUTH_PORT,
    "courses": COURSES_PORT,
    "chat":    CHAT_PORT,
    "ai":      AI_PORT,
    "admin":   ADMIN_PORT,
    "social":  SOCIAL_PORT,
}

# --- Режимы ----------------------------------------------------------
DEMO_MODE = os.environ.get("PROGRESIO_DEMO", "1") == "1"

# --- ИИ (GigaChat) ---------------------------------------------------
# Проверено: токен и chat/completions работают с этими настройками.
GIGACHAT_CREDENTIALS = os.environ.get(
    "PROGRESIO_AI_KEY",
    "MDFhMjMxYzAtZjQ0Ny03MzBmLWFiZWUtZmFhYzY5YzVhZDQ0OjI5YjhjMWU4LTdmOTMtNDFjNi1iMjk1LTg5NWIyZThkNzIwZQ==",
)
GIGACHAT_BASE_URL = os.environ.get("PROGRESIO_AI_URL", "https://api.giga.chat/v1")
GIGACHAT_MODEL = os.environ.get("PROGRESIO_AI_MODEL", "GigaChat-2")
GIGACHAT_SCOPE = "GIGACHAT_API_PERS"

# --- Рейтинг и ранги -------------------------------------------------
LESSON_STARS = 20             # звёзд за первое прохождение урока
STARS_PER_RANK = 100          # каждые 100 звёзд — новый ранг
RANKS = [
    "Новичок", "Ученик", "Знаток", "Эксперт", "Мастер",
    "Гуру", "Профи", "Легенда", "Гранд-мастер", "Архитектор знаний",
]

def rank_for(stars: int) -> dict:
    """Возвращает номер (1..10), название ранга и прогресс до следующего."""
    stars = max(0, int(stars))
    rank_num = min(len(RANKS), stars // STARS_PER_RANK + 1)
    if rank_num >= len(RANKS):
        return {"num": len(RANKS), "name": RANKS[-1], "progress": 100}
    in_rank = stars % STARS_PER_RANK
    return {"num": rank_num, "name": RANKS[rank_num - 1], "progress": round(in_rank / STARS_PER_RANK * 100)}

# --- Прочее ----------------------------------------------------------
TOKEN_TTL_SECONDS = 7 * 24 * 3600
