@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ===== Nghe Tai Lieu - chay thu tren may tinh =====
python -m pip install -q -r requirements.txt
echo.
echo Mo trinh duyet: http://localhost:7860
start "" http://localhost:7860
python -m uvicorn app.main:app --host 0.0.0.0 --port 7860
pause
