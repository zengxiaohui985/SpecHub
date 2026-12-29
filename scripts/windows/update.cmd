@echo off
setlocal
set "PYTHONUTF8=1"
set "PY=%~dp0..\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Clone the windows-client branch into the client folder inside your existing SpecHub installation.
  exit /b 1
)
cd /d "%~dp0" || exit /b 1
git diff --quiet HEAD -- . || exit /b 1
git pull --ff-only origin windows-client || exit /b 1
"%PY%" -I -X utf8 install.py
exit /b %ERRORLEVEL%
