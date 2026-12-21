@echo off
cd /d C:\ai9run
del /q control.log 2>nul
C:\ai9dec.exe --url http://192.168.6.2:8860/live --input 192.168.6.2:8850 --x 200 --y 100 --w 1600 --h 900 --seconds 1800 > C:\ai9run\control.log 2>&1
