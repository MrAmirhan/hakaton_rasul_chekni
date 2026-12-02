@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo  ============================================
echo   Progresio - запуск платформы
echo  ============================================
echo.
python run.py
echo.
pause
