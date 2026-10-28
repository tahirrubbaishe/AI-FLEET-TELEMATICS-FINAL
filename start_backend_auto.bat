@echo off
rem Phase C7 - Fleet-AI backend auto-start / keep-alive entry point.
rem Double-click, run from a boot scheduled task, or call from a session: it starts uvicorn for
rem this repo and restarts it whenever it exits, appending everything to backend_auto.log.
rem Binds loopback on purpose - Caddy already fronts this port on :8000, and the portal is guarded
rem by one shared credential, so a 0.0.0.0 bind would expose the API on every interface.
rem
rem To stop it: run stop_backend_auto.bat (stops the supervisor, then uvicorn).

cd /d "%~dp0"
if "%BACKEND_PORT%"=="" set "BACKEND_PORT=3001"
if "%BACKEND_HOST%"=="" set "BACKEND_HOST=127.0.0.1"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0backend_supervisor.ps1" -BindAddress "%BACKEND_HOST%" -Port %BACKEND_PORT%
exit /b %ERRORLEVEL%
