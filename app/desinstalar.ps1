# PainelM - desinstalar: tira atalhos, regra do Firewall e o início automático. Seus arquivos ficam.
$app = Split-Path -Parent $PSCommandPath
Write-Host ""; Write-Host "  Desinstalando o PainelM..." -ForegroundColor Cyan
Get-CimInstance Win32_Process | Where-Object { ($_.Name -like "python*" -and $_.CommandLine -like "*$app*agent.py*") -or ($_.Name -like "PresentMon*" -and $_.ExecutablePath -like "$app*") } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
foreach ($p in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Startup"))) {
  Remove-Item (Join-Path $p "PainelM.lnk") -ErrorAction SilentlyContinue }
Remove-Item (Join-Path ([Environment]::GetFolderPath("SendTo")) "PainelM (celular).lnk") -ErrorAction SilentlyContinue
try { Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList @("-NoProfile","-Command","Remove-NetFirewallRule -DisplayName 'PainelM' -ErrorAction SilentlyContinue") } catch {}
Write-Host "  Pronto. Agora você pode apagar a pasta do PainelM, se quiser." -ForegroundColor Green
Read-Host "  Aperte Enter para fechar"
