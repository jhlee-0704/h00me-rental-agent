@echo off
rem 공공임대 일일 점검 (작업 스케줄러가 호출)
cd /d "%~dp0\..\.."
if not exist logs mkdir logs
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python.exe -m rental_agent run --notify >> logs\agent.log 2>&1
) else (
  python -m rental_agent run --notify >> logs\agent.log 2>&1
)
