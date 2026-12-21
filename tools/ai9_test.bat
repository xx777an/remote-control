@echo off
cd /d C:\ai9run
del /q t1.json t1.log t1.bmp t2.json t2.log sess.txt done.txt 2>nul
powershell -NoProfile -Command "$s=(Get-Process -Id $PID).SessionId; 'SESSION='+$s" > C:\ai9run\sess.txt 2>&1
C:\ai9dec.exe --url http://192.168.6.2:8840/live --x 200 --y 150 --w 1280 --h 720 --seconds 20 --dump C:\ai9run\t1.bmp --dump-after 300 --json C:\ai9run\t1.json > C:\ai9run\t1.log 2>&1
C:\ai9dec.exe --url http://192.168.6.2:8840/live --x 200 --y 150 --w 1280 --h 720 --seconds 10 --tearing --json C:\ai9run\t2.json > C:\ai9run\t2.log 2>&1
echo DONE > C:\ai9run\done.txt
