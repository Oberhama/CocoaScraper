@echo off
chcp 65001 >nul 2>&1
echo CSCTS Server wird gestartet...

:: AENDERUNG [22.06.2026]: Port von 8000 auf 8008 umgestellt,
:: da Port 8000 bereits durch eine andere Anwendung belegt ist.
:: Laufende Python-Prozesse auf Port 8008 beenden
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8008" ^| findstr "LISTENING" 2^>nul') do (
    echo Beende Prozess %%a auf Port 8008...
    taskkill /F /PID %%a >nul 2>&1
)
timeout /t 2 /nobreak >nul

:: Server starten
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
start "CSCTS Server" cmd /k "python -m uvicorn app:app --host 127.0.0.1 --port 8008"

timeout /t 3 /nobreak >nul
echo Server laeuft auf http://localhost:8008
start http://localhost:8008
