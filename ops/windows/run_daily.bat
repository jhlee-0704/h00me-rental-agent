@echo off
rem 공공임대 일일 점검 (작업 스케줄러가 호출)
rem 인자 1(선택): python.exe 절대경로 — register_task.ps1이 등록 시점의 conda/venv 파이썬을 넘겨줌
cd /d "%~dp0\..\.."
if not exist logs mkdir logs
set "PY=%~1"
if "%PY%"=="" if exist .venv\Scripts\python.exe set "PY=.venv\Scripts\python.exe"
if "%PY%"=="" set "PY=python"
rem conda 환경은 활성화 없이 실행하면 SSL 등 DLL을 못 찾을 수 있어 conda activate와 같은 경로를 PATH 앞에 추가
for %%I in ("%PY%") do set "PYDIR=%%~dpI"
if exist "%PYDIR%Library\bin" set "PATH=%PYDIR%;%PYDIR%Library\mingw-w64\bin;%PYDIR%Library\usr\bin;%PYDIR%Library\bin;%PYDIR%Scripts;%PATH%"
"%PY%" -m rental_agent run --notify >> logs\agent.log 2>&1
