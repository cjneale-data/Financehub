@echo off
REM Daily: pull SimpleFIN (last 10 days covers late-posting items), import inbox files, encrypted backup.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m finance sync --days 10 >> data\sync.log 2>&1
".venv\Scripts\python.exe" -m finance import >> data\sync.log 2>&1
".venv\Scripts\python.exe" -m finance backup >> data\sync.log 2>&1
