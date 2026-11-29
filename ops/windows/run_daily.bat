@echo off
rem Daily public-rental check (called by Task Scheduler). ASCII only: cmd.exe reads .bat in the system code page.
rem Arg 1 (optional): absolute path to python.exe (register_task.ps1 passes the conda/venv python it was registered with)
cd /d "%~dp0\..\.."
if not exist logs mkdir logs
set "PY=%~1"
if "%PY%"=="" if exist .venv\Scripts\python.exe set "PY=.venv\Scripts\python.exe"
if "%PY%"=="" set "PY=python"
rem conda env without activation may miss SSL DLLs: prepend the same paths conda activate adds
for %%I in ("%PY%") do set "PYDIR=%%~dpI"
if exist "%PYDIR%Library\bin" set "PATH=%PYDIR%;%PYDIR%Library\mingw-w64\bin;%PYDIR%Library\usr\bin;%PYDIR%Library\bin;%PYDIR%Scripts;%PATH%"
set "PYTHONIOENCODING=utf-8"
"%PY%" -m rental_agent run --notify >> logs\agent.log 2>&1
