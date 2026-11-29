# 매일 정해진 시각에 실행되는 작업 등록. conda/venv 환경을 켠 상태에서 실행하면 그 파이썬 경로가 기록됨.
#   powershell -ExecutionPolicy Bypass -File ops\windows\register_task.ps1 -Time 18:40
#   (직접 지정) ... -Python C:\Users\me\miniconda3\envs\rental\python.exe
param([string]$Time = "18:40", [string]$Python = "")
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
if (-not $Python) {
  $venv = Join-Path $root ".venv\Scripts\python.exe"
  if (Test-Path $venv) { $Python = $venv }
  elseif ($env:CONDA_PREFIX -and (Test-Path (Join-Path $env:CONDA_PREFIX "python.exe"))) { $Python = Join-Path $env:CONDA_PREFIX "python.exe" }
  else { $Python = (Get-Command python -ErrorAction Stop).Source }
}
if (-not (Test-Path $Python)) { throw "python 경로를 찾을 수 없음: $Python" }
& $Python -c "import pdfplumber, pydantic, yaml" 2>$null
if ($LASTEXITCODE -ne 0) { throw "$Python 에 패키지가 없습니다. 그 환경에서 'python -m pip install -r requirements.txt' 실행 후 다시 등록하세요." }
$bat = Join-Path $root "ops\windows\run_daily.bat"
$action = New-ScheduledTaskAction -Execute $bat -Argument "`"$Python`"" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
# StartWhenAvailable: 예정 시각에 PC가 꺼져 있었으면 켜진 뒤 실행 / WakeToRun: 절전 해제 허용 시 깨워서 실행
# AllowStartIfOnBatteries·DontStopIfGoingOnBatteries: 노트북이 배터리로 동작 중이어도 실행(기본값은 건너뜀)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName "PublicRentalAgent" -Action $action -Trigger $trigger -Settings $settings `
  -Description "공공임대 공고 일일 점검 + 디스코드 리포트" -Force | Out-Null
Write-Host "등록 완료: 매일 $Time"
Write-Host "python: $Python"
Write-Host "즉시 실행 테스트: Start-ScheduledTask -TaskName PublicRentalAgent  (로그: logs\agent.log)"
