@echo off
setlocal
title Hookcut
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto setup
".venv\Scripts\python.exe" -c "import importlib.util as u,sys; sys.exit(any(u.find_spec(n) is None for n in ('fastapi','uvicorn','webview','yt_dlp','multipart','faster_whisper','cv2')))" >nul 2>&1
if errorlevel 1 goto setup
goto launch

:setup
where py >nul 2>&1
if errorlevel 1 goto no_python
py -3.12 -m venv ".venv" >nul 2>&1
if errorlevel 1 goto no_python
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto setup_failed
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto setup_failed
where ffmpeg >nul 2>&1
if errorlevel 1 echo FFmpeg nao foi encontrado. Instale FFmpeg para habilitar processamento e exportacao.

:launch
if not exist ".venv\Scripts\pythonw.exe" goto setup_failed
start "" ".venv\Scripts\pythonw.exe" backend\app.py
exit /b 0

:no_python
echo Instale Python 3.12 e tente novamente.
pause
exit /b 1

:setup_failed
echo Nao foi possivel preparar o Hookcut. Veja a mensagem acima.
pause
exit /b 1
