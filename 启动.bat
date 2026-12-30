@echo off
cd /d "%~dp0"
set ELECTRON_RUN_AS_NODE=
set NODE_OPTIONS=
set NODE_PATH=
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0main.py"
