#!/usr/bin/env bash
cd "$(dirname "$0")"
[ -d .venv ] && source .venv/bin/activate
( sleep 2; python -m webbrowser http://localhost:8000 >/dev/null 2>&1 ) &
# Update app exits with code 3: start again with the new code
while true; do
  uvicorn app.main:app --port 8000
  [ $? -eq 3 ] || break
done
