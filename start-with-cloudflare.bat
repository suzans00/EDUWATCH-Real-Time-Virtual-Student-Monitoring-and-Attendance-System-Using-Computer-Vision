@echo off
REM OPTIONAL: only if your internet provider gives you no public IP (CGNAT) and port forwarding is impossible.
REM Starts EDUWatch plus a free Cloudflare Tunnel (a third-party service) and prints a temporary https link.
cd /d "%~dp0"
if not exist venv (echo Run setup.bat first. & pause & exit /b 1)
if not exist tools\cloudflared.exe (
  echo Downloading Cloudflare Tunnel - cloudflared.exe, about 60 MB, only once...
  if not exist tools mkdir tools
  powershell -NoProfile -Command "Invoke-WebRequest -Uri 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe' -OutFile 'tools\cloudflared.exe'" || (echo Download failed. Get cloudflared-windows-amd64.exe from https://github.com/cloudflare/cloudflared/releases and save it as tools\cloudflared.exe & pause & exit /b 1)
)
set PORT=5000
for /f "tokens=2 delims==" %%p in ('findstr /b "PORT=" .env 2^>nul') do set PORT=%%p
start "EDUWatch server" cmd /k "call venv\Scripts\activate.bat && python run.py"
timeout /t 6 >nul
echo.
echo ================================================================================
echo  In a few seconds a line like   https://something-random.trycloudflare.com
echo  appears below. That is your class link: open it yourself and share it.
echo  Keep BOTH windows open during class. The link changes every time you start.
echo ================================================================================
echo.
tools\cloudflared.exe tunnel --no-autoupdate --url http://localhost:%PORT%
pause
