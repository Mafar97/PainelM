# PainelM - ativa o medidor de FPS
# 1) baixa o PresentMon oficial da Intel (github.com/GameTechDev/PresentMon) para a pasta tools
# 2) coloca o seu usuario no grupo "Usuarios de log de desempenho", que o PresentMon precisa para medir o FPS
param([string]$Usuario = "")

$ErrorActionPreference = "Stop"
$pasta = Split-Path -Parent $PSCommandPath
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if (-not $admin) {
    $quem = "$env:USERDOMAIN\$env:USERNAME"
    Write-Host ""
    Write-Host "  O Windows vai pedir permissao de administrador. Clique em Sim."
    Start-Process powershell -Verb RunAs -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"", "-Usuario", "`"$quem`"")
    exit
}
if (-not $Usuario) { $Usuario = "$env:USERDOMAIN\$env:USERNAME" }

try {
    Write-Host ""
    Write-Host "  === PainelM: ativar FPS ===" -ForegroundColor Cyan
    Write-Host ""
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $exe = Join-Path $pasta "PresentMon.exe"
    if (Test-Path $exe) {
        Write-Host "  [1/2] PresentMon ja esta baixado."
    } else {
        Write-Host "  [1/2] Procurando a versao mais nova do PresentMon (Intel, GitHub)..."
        $rels = Invoke-RestMethod -Uri "https://api.github.com/repos/GameTechDev/PresentMon/releases?per_page=15" -Headers @{ "User-Agent" = "PainelM" }
        $asset = $null
        foreach ($r in $rels) {
            if ($r.prerelease) { continue }
            $asset = $r.assets | Where-Object { $_.name -like "PresentMon-*-x64.exe" } | Select-Object -First 1
            if ($asset) { break }
        }
        if (-not $asset) { throw "Nao encontrei o arquivo do PresentMon no GitHub. Baixe manualmente em https://github.com/GameTechDev/PresentMon/releases e coloque na pasta tools com o nome PresentMon.exe" }
        Write-Host "        Baixando $($asset.name)..."
        Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $exe -UseBasicParsing
        Write-Host "        Pronto."
    }

    Write-Host "  [2/2] Dando permissao de medir FPS para $Usuario ..."
    # S-1-5-32-559 = grupo "Performance Log Users" / "Usuarios de log de desempenho" (funciona em qualquer idioma)
    try {
        Add-LocalGroupMember -SID "S-1-5-32-559" -Member $Usuario -ErrorAction Stop
        Write-Host "        Pronto."
        $precisaSair = $true
    } catch {
        if ($_.Exception.GetType().Name -eq "MemberExistsException" -or $_.Exception.Message -match "already|membro|MemberExists") {
            Write-Host "        Voce ja tinha essa permissao."
            $precisaSair = $false
        } else { throw }
    }

    Write-Host ""
    Write-Host "  Tudo certo!" -ForegroundColor Green
    if ($precisaSair) {
        Write-Host "  IMPORTANTE: saia e entre de novo na sua conta do Windows (ou reinicie o PC)." -ForegroundColor Yellow
        Write-Host "  Depois disso o FPS aparece no painel sozinho."
    } else {
        Write-Host "  Desligue e ligue o PainelM de novo (ícone perto do relógio > Desligar, depois o atalho PainelM)."
    }
} catch {
    Write-Host ""
    Write-Host "  Deu erro: $($_.Exception.Message)" -ForegroundColor Red
}
Write-Host ""
Read-Host "  Aperte Enter para fechar"
