@echo off
rem Phase C7 - stop the supervised Fleet-AI backend (supervisor first, then uvicorn).
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop_backend.ps1" -Port 3001
exit /b %ERRORLEVEL%
