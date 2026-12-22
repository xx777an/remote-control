@echo off
cd /d "%~dp0"
if exist "%~dp0runtime\python.exe" (
  "%~dp0runtime\python.exe" -B "%~dp0admin_open.py"
) else (
  start "" "http://127.0.0.1:9096/"
)
