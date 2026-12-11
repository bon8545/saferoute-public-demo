@echo off
rem Anonymous public demo only: synthetic route data, no project .env credentials loaded.
cd /d "%~dp0"
set "SAFEROUTE_PUBLIC_DEMO=1"
set "SAFEROUTE_DEMO=1"
echo SafeRoute public demo: http://127.0.0.1:8001
echo Synthetic demo data only. Close this window to stop the server.
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
pause
