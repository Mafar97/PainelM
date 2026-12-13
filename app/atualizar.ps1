# PainelM - atualizar com um clique
# Baixa a versão mais nova do GitHub (ou usa o PainelM.zip da pasta Downloads / o que você arrastar em cima
# do "Atualizar PainelM"), guarda uma cópia de segurança, troca os arquivos sem mexer nas suas configurações e liga de novo.
# -Silencioso: usado quando o próprio PainelM manda atualizar (sem perguntas; a janela só fica aberta se der erro).
param([string]$Zip = "", [switch]$Silencioso)
$RepoGitHub = "Mafar97/PainelM"
$ErrorActionPreference = "Continue"
$Host.UI.RawUI.WindowTitle = "Atualizando o PainelM"
$app  = Split-Path -Parent $PSCommandPath
$raiz = Split-Path -Parent $app
$backup = Join-Path $env:LOCALAPPDATA "PainelM\backup"

function Titulo($t) { Write-Host ""; Write-Host "  $t" -ForegroundColor Cyan }
function Ok($t)     { Write-Host "     ✓ $t" -ForegroundColor Green }
function Info($t)   { Write-Host "     $t" }
function Pergunta($t) { if ($Silencioso) { return $false }; $r = Read-Host "     $t (S/N)"; return ($r -eq "" -or $r -match "^[sSyY]") }
function NumVersao($v) {
    $n = @([regex]::Matches("$v", "\d+") | ForEach-Object { $_.Value }) + @("0", "0", "0")
    return [version]("{0}.{1}.{2}" -f [int]$n[0], [int]$n[1], [int]$n[2])
}
function BaixarDoGitHub($tmpDir) {
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/$RepoGitHub/releases/latest" -Headers @{ "User-Agent" = "PainelM" } -TimeoutSec 20
        $asset = $rel.assets | Where-Object { $_.name -like "*.zip" } | Select-Object -First 1
        if (-not $asset) { return $null }
        $instalada = Versao (Join-Path $app "agent.py")
        if ((NumVersao $rel.tag_name) -le (NumVersao $instalada)) { Info ("No GitHub a mais nova é " + $rel.tag_name + ": você já está em dia."); return "em-dia" }
        New-Item -ItemType Directory -Path $tmpDir -Force | Out-Null
        $destino = Join-Path $tmpDir $asset.name
        Info ("Baixando " + $rel.tag_name + " do GitHub...")
        Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $destino -UseBasicParsing -TimeoutSec 300
        return $destino
    } catch {
        Info "Não consegui baixar do GitHub (sem internet?). Vou procurar um .zip no PC."
        return $null
    }
}
function Versao($agent) {
    if (Test-Path $agent) {
        $m = Select-String -LiteralPath $agent -Pattern 'VERSAO = "([^"]+)"' | Select-Object -First 1
        if ($m) { return $m.Matches[0].Groups[1].Value }
    }
    return "?"
}
function Parar {
    Get-CimInstance Win32_Process | Where-Object {
        ($_.Name -like "python*" -and ($_.CommandLine -like "*$app*agent.py*" -or $_.CommandLine -like "*$app*amd_gpu.py*")) -or ($_.Name -like "PresentMon*" -and $_.ExecutablePath -like "$app*")
    } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}
function Copiar($de, $para, $extra) {
    $args_ = @($de, $para, "/E", "/R:2", "/W:1", "/NFL", "/NDL", "/NJH", "/NJS", "/NP") + $extra
    & robocopy @args_ | Out-Null
    return ($LASTEXITCODE -lt 8)   # o robocopy usa 0 a 7 para "deu certo"
}

$copiou = $false
$erro = $false
$tmp = $null
$baixados = $null
try {
    Write-Host ""
    Write-Host "  ==========================================" -ForegroundColor DarkCyan
    Write-Host "     PainelM · atualizar   (criado por Mafar)" -ForegroundColor White
    Write-Host "  ==========================================" -ForegroundColor DarkCyan

    Titulo "1/5  Procurando a versão nova"
    $baixados = Join-Path $env:TEMP ("PainelM-download-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
    if (-not $Zip) {
        $g = BaixarDoGitHub $baixados
        if ($g -eq "em-dia") { if (-not (Pergunta "Procurar um PainelM.zip no PC mesmo assim?")) { throw "cancelado: já está na versão mais nova" } }
        elseif ($g) { $Zip = $g }
    }
    if (-not $Zip) {
        $downloads = Join-Path $env:USERPROFILE "Downloads"
        try { $downloads = (New-Object -ComObject Shell.Application).NameSpace("shell:Downloads").Self.Path } catch {}
        $cands = foreach ($l in @($downloads, $raiz, (Split-Path -Parent $raiz))) {
            if ($l -and (Test-Path $l)) { Get-ChildItem -LiteralPath $l -Filter "PainelM*.zip" -File -ErrorAction SilentlyContinue }
        }
        $z = $cands | Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if (-not $z) {
            Info "Não achei nenhum PainelM.zip na pasta Downloads."
            Info "Baixe a versão nova e rode de novo, ou arraste o .zip em cima de 'Atualizar PainelM'."
            throw "arquivo da versão nova não encontrado"
        }
        $Zip = $z.FullName
    }
    if (-not (Test-Path -LiteralPath $Zip)) { throw "não achei o arquivo $Zip" }
    Info ("Arquivo: " + (Split-Path -Leaf $Zip) + "  (" + (Get-Item -LiteralPath $Zip).LastWriteTime.ToString("dd/MM HH:mm") + ")")

    $tmp = Join-Path $env:TEMP ("PainelM-atualizacao-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
    Expand-Archive -LiteralPath $Zip -DestinationPath $tmp -Force
    $novo = Get-ChildItem -LiteralPath $tmp -Recurse -Filter "agent.py" -File | Where-Object { $_.Directory.Name -eq "app" } | Select-Object -First 1
    if (-not $novo) { throw "esse .zip não parece ser do PainelM" }
    $novaRaiz = $novo.Directory.Parent.FullName
    $vAtual = Versao (Join-Path $app "agent.py")
    $vNova = Versao $novo.FullName
    Ok "Versão instalada: $vAtual   →   nova: $vNova"
    if ($vAtual -eq $vNova -and -not (Pergunta "É a mesma versão. Atualizar mesmo assim?")) { throw "cancelado" }

    Titulo "2/5  Desligando o PainelM"
    Parar
    Start-Sleep -Seconds 1
    Ok "Desligado"

    Titulo "3/5  Guardando uma cópia de segurança"
    Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Path $backup -Force | Out-Null
    if (-not (Copiar $raiz $backup @("/XD", ".venv", "__pycache__"))) { throw "não consegui fazer a cópia de segurança" }
    Ok "Cópia guardada (se algo der errado, eu volto tudo sozinho)"

    Titulo "4/5  Trocando os arquivos (suas configurações ficam)"
    $copiou = $true
    if (-not (Copiar $novaRaiz $raiz @("/XF", "config.json", "config.json.bak", "/XD", ".venv", "__pycache__"))) { throw "falha ao copiar os arquivos novos" }
    $venvPy = Join-Path $app ".venv\Scripts\python.exe"
    if (Test-Path $venvPy) {
        & $venvPy -m pip install -r (Join-Path $app "requirements.txt") -q --disable-pip-version-check
        if ($LASTEXITCODE -ne 0) { Info "Aviso: não consegui atualizar as bibliotecas (sem internet?). O PainelM deve funcionar mesmo assim." }
    } else {
        Info "O programa ainda não estava instalado: rode o 'Instalar PainelM'."
    }
    $copiou = $false
    Ok "Arquivos trocados"

    Titulo "5/5  Ligando o PainelM de novo"
    $pyw = Join-Path $app ".venv\Scripts\pythonw.exe"
    if (Test-Path $pyw) { Start-Process $pyw -ArgumentList ("`"" + (Join-Path $app "agent.py") + "`"") -WorkingDirectory $app }
    Ok "Ligado"
    Write-Host ""
    Write-Host "  Pronto! PainelM atualizado para a versão $vNova." -ForegroundColor Green
    Write-Host "  No celular, é só recarregar a página (ou fechar e abrir o ícone)."
} catch {
    $erro = $true
    Write-Host ""
    if ($copiou) {
        Write-Host "  Algo deu errado no meio da troca. Voltando a versão anterior..." -ForegroundColor Yellow
        Copiar $backup $raiz @() | Out-Null
        $pyw = Join-Path $app ".venv\Scripts\pythonw.exe"
        if (Test-Path $pyw) { Start-Process $pyw -ArgumentList ("`"" + (Join-Path $app "agent.py") + "`"") -WorkingDirectory $app }
        Write-Host "  Versão anterior restaurada." -ForegroundColor Yellow
    }
    Write-Host "  Não atualizou: $($_.Exception.Message)" -ForegroundColor Red
} finally {
    if ($tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
    if ($baixados) { Remove-Item -LiteralPath $baixados -Recurse -Force -ErrorAction SilentlyContinue }
}
Write-Host ""
if ($Silencioso -and -not $erro) { Start-Sleep -Seconds 3; exit 0 }
Read-Host "  Aperte Enter para fechar"
