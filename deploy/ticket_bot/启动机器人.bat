@echo off
setlocal
cd /d "%~dp0"
echo Starting Feishu bot (bot1 only). Keep this window open.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_bot.ps1"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" echo start_bot.ps1 exited with code %RC%.
echo.
pause
exit /b %RC%
