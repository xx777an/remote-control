@echo off
chcp 65001 >nul
"%~dp0runtime\python.exe" "%~dp0show_access_token.py"
pause
