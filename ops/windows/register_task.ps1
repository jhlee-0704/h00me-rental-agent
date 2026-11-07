# 매일 정해진 시각에 실행되는 작업 등록 (PowerShell에서 실행)
#   powershell -ExecutionPolicy Bypass -File ops\windows\register_task.ps1 -Time 18:40
param([string]$Time = "18:40")
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$bat = Join-Path $root "ops\windows\run_daily.bat"
$action = New-ScheduledTaskAction -Execute $bat -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
# StartWhenAvailable: 예정 시각에 PC가 꺼져 있었으면 켜진 뒤 실행 / WakeToRun: 절전 해제 허용 시 깨워서 실행
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName "PublicRentalAgent" -Action $action -Trigger $trigger -Settings $settings `
  -Description "공공임대 공고 일일 점검 + 디스코드 리포트" -Force | Out-Null
Write-Host "등록 완료: 매일 $Time  (확인: 작업 스케줄러 > PublicRentalAgent, 즉시 실행: Start-ScheduledTask PublicRentalAgent)"
