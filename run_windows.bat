@echo off
REM First run creates a virtual environment and installs packages; later runs just start the app.
cd /d "%~dp0"
if not exist .venv (
  py -m venv .venv
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\pip install -r requirements.txt
)
.venv\Scripts\streamlit run app.py
