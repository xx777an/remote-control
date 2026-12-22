@echo off
chcp 65001 >nul
set "LOGDIR=%ProgramData%\yuankong-server"
echo Log directory: %LOGDIR%
if not exist "%LOGDIR%" (echo No logs yet. & pause & exit /b 0)
echo.
echo ===== install.log =====
powershell -NoProfile -Command "if(Test-Path '%LOGDIR%\install.log'){Get-Content -LiteralPath '%LOGDIR%\install.log' -Tail 80 -Encoding UTF8}else{'missing'}"
echo.
echo ===== server-stdout.log =====
powershell -NoProfile -Command "if(Test-Path '%LOGDIR%\server-stdout.log'){Get-Content -LiteralPath '%LOGDIR%\server-stdout.log' -Tail 120 -Encoding UTF8}else{'missing'}"
echo.
echo Full logs: %LOGDIR%
pause
