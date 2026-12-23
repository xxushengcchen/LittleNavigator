@echo off
setlocal
cd /d "%~dp0"
set "LITTLE_NAVIGATOR_AI_KEY="
set "LITTLE_NAVIGATOR_TTS_KEY="
set "PYTHON=python"
if exist "..\.venv\Scripts\python.exe" set "PYTHON=..\.venv\Scripts\python.exe"
"%PYTHON%" -X utf8 -m app.desktop --sim --no-listen %*
if errorlevel 1 pause
