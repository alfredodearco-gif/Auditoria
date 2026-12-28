#!/bin/sh
set -e
cd "$(dirname "$0")"
if [ ! -f .venv/listo ]; then
  python3 -m venv .venv
  .venv/bin/python -m pip install -r requirements.txt
  touch .venv/listo
fi
exec .venv/bin/python app.py "$@"
