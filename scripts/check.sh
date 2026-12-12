#!/usr/bin/env bash
# Runs the checks required before every commit (AGENTS.md) on Linux.
# Used by scripts/check.ps1 inside a throwaway python:3.14 container; the
# virtual environment lives in a Docker volume and is rebuilt when
# requirements_test.txt changes. No Home Assistant instance is started.
set -euo pipefail

venv=/venv
stamp="$venv/.requirements.sha256"
want=$(sha256sum requirements_test.txt | cut -d' ' -f1)
if [ ! -x "$venv/bin/python" ] || [ "$(cat "$stamp" 2>/dev/null)" != "$want" ]; then
  python -m venv --clear "$venv"
  "$venv/bin/python" -m pip install --quiet --upgrade pip
  "$venv/bin/python" -m pip install --quiet -r requirements_test.txt
  echo "$want" > "$stamp"
fi
export PATH="$venv/bin:$PATH"
git config --global --add safe.directory "$PWD"

ruff check .
ruff format --check .
python scripts/check_private_data.py
pytest "$@"
