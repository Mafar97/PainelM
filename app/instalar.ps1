# PainelM - instalador
# Faz tudo sozinho: confere o Python (instala se faltar), prepara o programa, libera o Firewall,
# cria o atalho na área de trabalho e liga o PainelM.
# "Continue": avisos de programas externos (pip, python) não podem interromper a instalação;
# cada passo importante confere o resultado e para com uma mensagem clara se falhar.
$ErrorActionPreference = "Continue"
$Host.UI.RawUI.WindowTitle = "Instalando o PainelM"
$app  = Split-Path -Parent $PSCommandPath
$raiz = Split-Path -Parent $app

function Titulo($t) { Write-Host ""; Write-Host "  $t" -ForegroundColor Cyan }
function Ok($t)     { Write-Host "     ✓ $t" -ForegroundColor Green }
function Info($t)   { Write-Host "     $t" }
function Pergunta($t) { $r = Read-Host "     $t (S/N)"; return ($r -eq "" -or $r -match "^[sSyY]") }

function Achar-Python {
    $cands = @()
    if (Get-Command py -ErrorAction SilentlyContinue) { foreach ($v in "-3.13", "-3.12", "-3.14", "-3.11", "-3") { $cands += ,@("py", $v) } }
    if (Get-Command python -ErrorAction SilentlyContinue) { $cands += ,@("python") }
    $local = Join-Path $env:LOCALAPPDATA "Programs\Python"
    if (Test-Path $local) {
        Get-ChildItem $local -Directory | Sort-Object Name -Descending | ForEach-Object {
            $exe = Join-Path $_.FullName "python.exe"; if (Test-Path $exe) { $cands += ,@($exe) } }
    }
    foreach ($c in $cands) {
        $exe = $c[0]; $extra = @($c | Select-Object -Skip 1)
        try {
            $v = & $exe @extra -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
            if ($LASTEXITCODE -eq 0 -and "$v" -match '^3\.(\d+)$' -and [int]$Matches[1] -ge 10) { return ,$c }
        } catch {}
    }
    return $null
}

try {
    Write-Host ""
    Write-Host "  ==========================================" -ForegroundColor DarkCyan
    Write-Host "     PainelM · instalação   (criado por Mafar)" -ForegroundColor White
    Write-Host "  ==========================================" -ForegroundColor DarkCyan

    # 1. Python ---------------------------------------------------------------
    Titulo "1/5  Conferindo o Python"
    $py = Achar-Python
    if (-not $py) {
        Info "O PainelM precisa do Python (gratuito, oficial) para funcionar e ele não está instalado."
        if ((Get-Command winget -ErrorAction SilentlyContinue) -and (Pergunta "Posso instalar o Python agora, automaticamente?")) {
            Info "Instalando o Python 3.12... (pode levar alguns minutos)"
            winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Host
            $py = Achar-Python
        }
        if (-not $py) {
            Info "Não deu para instalar sozinho. Vou abrir o site do Python:"
            Info " - baixe e instale; na primeira tela marque  'Add python.exe to PATH'"
            Info " - depois rode o 'Instalar PainelM' de novo."
            Start-Process "https://www.python.org/downloads/"
            throw "Python não encontrado"
        }
    }
    Ok ("Python encontrado (" + (& $py[0] @($py | Select-Object -Skip 1) --version) + ")")

    # 2. Fecha versões antigas -------------------------------------------------
    Titulo "2/5  Fechando versões antigas que estejam abertas"
    Get-CimInstance Win32_Process | Where-Object {
        $_.Name -like "python*" -and $_.CommandLine -like "*agent.py*" -and ($_.CommandLine -like "*MeuPainel*" -or $_.CommandLine -like "*PainelM*")
    } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    $startup = [Environment]::GetFolderPath("Startup")
    Remove-Item (Join-Path $startup "MeuPainel.lnk") -ErrorAction SilentlyContinue
    Ok "Pronto"

    # 3. Ambiente e bibliotecas -------------------------------------------------
    Titulo "3/5  Preparando o programa (pode levar 1 ou 2 minutos)"
    $venvPy = Join-Path $app ".venv\Scripts\python.exe"
    if (-not (Test-Path $venvPy)) {
        & $py[0] @($py | Select-Object -Skip 1) -m venv (Join-Path $app ".venv")
        if (-not (Test-Path $venvPy)) { throw "não consegui criar o ambiente do programa" }
    }
    & $venvPy -m pip install --upgrade pip -q --disable-pip-version-check | Out-Null
    & $venvPy -m pip install -r (Join-Path $app "requirements.txt") -q --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { throw "a instalação das bibliotecas falhou (veja a mensagem acima). Confira a internet e tente de novo." }
    & $venvPy -c "import aiohttp, psutil" 2>$null
    if ($LASTEXITCODE -ne 0) { throw "as bibliotecas não ficaram instaladas direito. Confira a internet e rode de novo." }
    Ok "Programa pronto"

    # 4. Firewall ---------------------------------------------------------------
    Titulo "4/5  Liberando o PainelM no Firewall do Windows"
    $porta = 8777
    $cfgPath = Join-Path $app "config.json"
    if (Test-Path $cfgPath) { try { $c = Get-Content $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json; if ($c.porta) { $porta = [int]$c.porta } } catch {} }
    Info "O Windows vai pedir permissão de administrador uma vez. Clique em Sim."
    $cmd = "Remove-NetFirewallRule -DisplayName 'PainelM' -ErrorAction SilentlyContinue; " +
           "New-NetFirewallRule -DisplayName 'PainelM' -Direction Inbound -Protocol TCP -LocalPort $porta -Action Allow -Profile Private | Out-Null"
    try {
        Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList @("-NoProfile", "-Command", $cmd)
        Ok "Firewall liberado (só para redes privadas, como a da sua casa)"
    } catch {
        Info "Pulei o Firewall (permissão negada). Se o celular não conectar, veja o Guia > Problemas."
    }

    # 5. Atalhos ----------------------------------------------------------------
    Titulo "5/5  Criando atalhos"
    $pyw  = Join-Path $app ".venv\Scripts\pythonw.exe"
    $ico  = Join-Path $app "web\assets\icon.ico"
    $agent = Join-Path $app "agent.py"
    $sh = New-Object -ComObject WScript.Shell -ErrorAction Stop
    function Atalho($lnk, $argsExtra) {
        $s = $sh.CreateShortcut($lnk); $s.TargetPath = $pyw; $s.Arguments = "`"$agent`" $argsExtra"
        $s.WorkingDirectory = $app; $s.IconLocation = $ico; $s.Description = "PainelM"; $s.Save()
    }
    Atalho (Join-Path ([Environment]::GetFolderPath("Desktop")) "PainelM.lnk") ""
    Atalho (Join-Path ([Environment]::GetFolderPath("Programs")) "PainelM.lnk") ""
    Ok "Atalho 'PainelM' na área de trabalho e no menu Iniciar"
    if (Pergunta "Ligar o PainelM sozinho sempre que o Windows iniciar? (recomendado)") {
        Atalho (Join-Path $startup "PainelM.lnk") "--silencioso"
        Ok "Vai ligar junto com o Windows"
    } else {
        Remove-Item (Join-Path $startup "PainelM.lnk") -ErrorAction SilentlyContinue
        Info "Ok. Para ligar, use o atalho PainelM da área de trabalho."
    }

    Start-Process $pyw -ArgumentList "`"$agent`"" -WorkingDirectory $app
    Write-Host ""
    Write-Host "  Tudo certo! O PainelM está ligado." -ForegroundColor Green
    Write-Host "  Vai abrir uma página com o código para conectar o celular."
    Write-Host "  O ícone do PainelM fica perto do relógio (às vezes escondido na setinha ^)."
} catch {
    Write-Host ""
    Write-Host "  Não terminou: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "  Veja o 'Guia do PainelM' > Problemas comuns, ou peça ajuda mandando esta tela."
}
Write-Host ""
Read-Host "  Aperte Enter para fechar"
