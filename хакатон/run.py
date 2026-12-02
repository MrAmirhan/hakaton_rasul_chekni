# =====================================================================
#  Progresio — запуск всей платформы
# =====================================================================
#  Один скрипт поднимает ВСЕ микросервисы как отдельные процессы и
#  открывает сайт в браузере. Запуск:  python run.py   (или start.bat)

import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import config
import db

# Дочерние процессы пишут в консоль по-русски — фиксируем UTF-8,
# чтобы на Windows не было UnicodeEncodeError в логах.
CHILD_ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}

ROOT = Path(__file__).resolve().parent

# имя_модуля -> порт
SERVICES = [
    ("services.auth_service",    config.AUTH_PORT),
    ("services.courses_service", config.COURSES_PORT),
    ("services.chat_service",    config.CHAT_PORT),
    ("services.ai_service",      config.AI_PORT),
    ("services.admin_service",   config.ADMIN_PORT),
    ("services.social_service",  config.SOCIAL_PORT),
    ("services.gateway",         config.GATEWAY_PORT),
]


def main():
    print("=" * 62)
    print(f"  {config.APP_NAME} — {config.APP_TAGLINE}")
    print("=" * 62)

    print("[init] Готовлю базу данных…")
    db.init_db()
    print("[init] База готова.")

    procs = []
    try:
        for module, port in SERVICES:
            print(f"[start] {module} -> http://127.0.0.1:{port}")
            p = subprocess.Popen(
                [
                    sys.executable, "-m", "uvicorn", f"{module}:app",
                    "--host", "127.0.0.1", "--port", str(port),
                    "--app-dir", str(ROOT), "--log-level", "warning",
                ],
                cwd=str(ROOT),
                env=CHILD_ENV,
            )
            procs.append(p)
            time.sleep(0.4)

        print("-" * 62)
        print(f"  Сайт:  http://127.0.0.1:{config.GATEWAY_PORT}")
        print(f"  Документация API (шлюз):  http://127.0.0.1:{config.GATEWAY_PORT}/docs")
        print(f"  Админ: логин {config.ADMIN_USERNAME} / пароль {config.ADMIN_PASSWORD_ENV}")
        print("-" * 62)
        print("  Нажмите Ctrl+C, чтобы остановить все сервисы.")
        print("=" * 62)

        time.sleep(1.5)
        webbrowser.open(f"http://127.0.0.1:{config.GATEWAY_PORT}")

        # Держим главный процесс живым, пока работают сервисы
        while True:
            time.sleep(1)
            for p in procs:
                if p.poll() is not None:
                    print(f"[!] Процесс {p.args[-2]} завершился с кодом {p.returncode}")
    except KeyboardInterrupt:
        print("\n[stop] Останавливаю сервисы…")
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
        print("[stop] Все сервисы остановлены.")


if __name__ == "__main__":
    main()
