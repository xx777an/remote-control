@echo off
cd /d C:\hermes\projects\remote-control
"C:\Users\Administrator\AppData\Local\hermes\installs\f17089140c1b792d\environments\20c843e59b3949378766a8a24d63d5fa\venv\Scripts\python.exe" -u tools\s14_check.py --pnp-only --label boot_reinstall >> state\s14_reinstall_boot.out 2>&1
echo done_rc=%ERRORLEVEL% >> state\s14_reinstall_boot.out
