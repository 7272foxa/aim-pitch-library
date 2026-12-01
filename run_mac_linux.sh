#!/usr/bin/env bash
# First run creates a virtual environment and installs packages; later runs just start the app.
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  ./.venv/bin/pip install --upgrade pip
  ./.venv/bin/pip install -r requirements.txt
fi
./.venv/bin/streamlit run app.py
