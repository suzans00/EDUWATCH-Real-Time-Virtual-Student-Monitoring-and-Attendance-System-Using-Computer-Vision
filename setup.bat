@echo off
REM EDUWatch one-time setup on Windows (needs Python 3.11 64-bit from python.org).
cd /d "%~dp0"
py -3.11 --version >nul 2>&1 || (echo Python 3.11 not found. Install it from https://www.python.org/downloads/release/python-3119/ and tick "Add python.exe to PATH". & pause & exit /b 1)
if not exist venv py -3.11 -m venv venv
call venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt || (echo Installing packages failed. Check your internet connection and try again. & pause & exit /b 1)
if not exist .env (
  copy .env.example .env >nul
  python -c "import secrets,re;p='.env';s=open(p).read();s=re.sub(r'^SECRET_KEY=.*$','SECRET_KEY='+secrets.token_hex(32),s,flags=re.M);open(p,'w').write(s)"
  echo Created .env with a new SECRET_KEY.
)
if not exist models\face_recognition_sface_2021dec.onnx echo WARNING: models\face_recognition_sface_2021dec.onnx is missing - face recognition will fall back to LBPH.
echo.
echo Setup finished.
echo   1. In XAMPP start MySQL, then import database\eduwatch.sql in phpMyAdmin.
echo   2. Right-click allow-firewall.bat - Run as administrator (once), so phones and other laptops can connect.
echo   3. Double-click run.bat. Open http://localhost:5000, then click Invite to see the address for students.
pause
