@echo off
cd /d C:\ai9run
del /q a3.json a3.log frame.bmp sess.txt 2>nul
powershell -NoProfile -Command "$s=(Get-Process -Id $PID).SessionId; 'SESSION='+$s" > C:\ai9run\sess.txt 2>&1
C:\ai9dec.exe --url http://192.168.6.2:8832/live --x 200 --y 150 --w 1280 --h 720 --seconds 18 --dump C:\ai9run\frame.bmp --dump-after 250 --json C:\ai9run\a3.json > C:\ai9run\a3.log 2>&1
echo EXIT=%ERRORLEVEL% >> C:\ai9run\a3.log
