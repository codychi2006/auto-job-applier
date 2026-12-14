@echo off
cd /d %~dp0
if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat
start "" http://localhost:8000
:start
uvicorn app.main:app --port 8000
rem Update app exits with code 3: install any new packages, then start again with the new code
if not %errorlevel%==3 goto :eof
python -m pip install -q -r requirements.txt
goto start
