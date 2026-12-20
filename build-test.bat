@echo off
REM SYNWAVE-TOOLS - written by SYNWAVE-DOCS/tools/sync_ci_tools.py
REM Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src"
python tools/synwave_ci_validate.py
if errorlevel 1 exit /b 1
python -m compileall -q tools tests
if errorlevel 1 exit /b 1
python -m unittest discover -s tests -v
if errorlevel 1 exit /b 1
