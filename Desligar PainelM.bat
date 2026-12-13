@echo off
powershell -NoProfile -Command "$p='%~dp0'; $n=0; Get-CimInstance Win32_Process | Where-Object { ($_.Name -like 'python*' -and ($_.CommandLine -like ('*' + $p + 'app\agent.py*') -or $_.CommandLine -like ('*' + $p + 'app\amd_gpu.py*'))) -or ($_.Name -like 'PresentMon*' -and $_.ExecutablePath -like ($p + '*')) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; $n++ }; if ($n) { Write-Host '  PainelM desligado.' } else { Write-Host '  O PainelM ja estava desligado.' }"
timeout /t 3 >nul
