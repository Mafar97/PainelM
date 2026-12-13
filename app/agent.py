#!/usr/bin/env python3
"""PainelM - o programa que roda no PC (criado por Mafar).

Mostra informações do computador e serve o painel para o celular, só na sua rede de casa.
Normalmente é aberto pelo atalho "PainelM" (sem janela, com ícone perto do relógio).
  python agent.py              liga normalmente
  python agent.py --silencioso liga sem avisos (usado ao iniciar com o Windows)
  python agent.py --demo       dados de exemplo, para testar fora do Windows
"""
import asyncio
import base64
import ctypes
import hashlib
import tempfile
import json
import os
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

VERSAO = "2.0 beta"
BASE = Path(__file__).resolve().parent          # pasta app\
RAIZ = BASE.parent                              # pasta PainelM\ (a que o usuário vê)
WEB = BASE / "web"
CFG_PATH = BASE / "config.json"
GUIA = RAIZ / "Guia do PainelM.html"
IS_WIN = sys.platform == "win32"
DEMO = "--demo" in sys.argv
NOWIN = 0x08000000 if IS_WIN else 0  # CREATE_NO_WINDOW: comandos sem piscar janela preta
SAIDA_ATUALIZACAO = 3                # código de saída quando reinicia por atualização (o vigia não reabre)


def _vigiar():
    """Vigia: roda o PainelM num processo filho e o reabre sozinho se ele cair por erro.
    Não reabre quando você desliga (código 0) nem quando ele reinicia para atualizar (código 3)."""
    args = [a for a in sys.argv[1:] if a != "--filho"]
    quedas = []
    while True:
        try:
            cod = subprocess.call([sys.executable, str(Path(__file__).resolve()), "--filho", *args],
                                  cwd=str(BASE), creationflags=NOWIN)
        except OSError:
            return 1
        if cod in (0, SAIDA_ATUALIZACAO):
            return 0
        agora = time.time()
        quedas = [t for t in quedas if agora - t < 600] + [agora]
        try:
            with open(BASE / "agent.log", "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} O PainelM caiu (código {cod & 0xFFFFFFFF:#x}); "
                        f"{'reabrindo' if len(quedas) <= 5 else 'caiu 6 vezes em 10 minutos, desisti'}\n")
        except OSError:
            pass
        if len(quedas) > 5:
            return cod
        time.sleep(3)
        args = [a for a in args if a not in ("--editor", "--esperar-porta")]
        if "--silencioso" not in args:
            args.append("--silencioso")   # ao reabrir não mostra de novo a página de conectar


if IS_WIN and not DEMO and "--filho" not in sys.argv and __name__ == "__main__":
    sys.exit(_vigiar())

if IS_WIN:
    # COM em modo multithread: objetos de áudio podem ser liberados por qualquer thread sem derrubar o processo.
    sys.coinit_flags = 0
    # A coleta de ciclos roda só dentro da thread da mesa de som (Mixer), nunca em outra thread no meio
    # de uma chamada, para não soltar objetos COM no lugar errado.
    import gc
    gc.disable()

# Sem console (pythonw / iniciar com o Windows): manda o log para um arquivo.
if sys.stdout is None:
    sys.stdout = sys.stderr = open(BASE / "agent.log", "w", encoding="utf-8", buffering=1)

import psutil  # noqa: E402
from aiohttp import ClientSession, ClientTimeout, WSMsgType, web  # noqa: E402


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


POOL = ThreadPoolExecutor(max_workers=4)

# --------------------------------------------------------------------------- configuração

DEFAULT_CFG = {
    "porta": 8777,
    "token": "",
    "clima": {"cidade": "Tóquio", "lat": 35.68, "lon": 139.69},
    "libre_hardware_monitor": "http://127.0.0.1:8085/data.json",
    "claude": {"limite_tokens_sessao": 0},
    "mesa_de_som": True,
    "atalhos": [
        {"nome": "Navegador", "icone": "🌐", "tipo": "abrir", "valor": "https://www.google.com"},
        {"nome": "Explorador", "icone": "📁", "tipo": "abrir", "valor": "explorer.exe"},
        {"nome": "Calculadora", "icone": "🧮", "tipo": "abrir", "valor": "calc.exe"},
        {"nome": "Bloco de notas", "icone": "📝", "tipo": "abrir", "valor": "notepad.exe"},
        {"nome": "Gerenciador", "icone": "📊", "tipo": "teclas", "valor": "ctrl+shift+esc"},
        {"nome": "Print", "icone": "📸", "tipo": "teclas", "valor": "win+shift+s"},
        {"nome": "Área de trabalho", "icone": "🖥️", "tipo": "teclas", "valor": "win+d"},
        {"nome": "Trocar janela", "icone": "🔀", "tipo": "teclas", "valor": "alt+tab"},
        {"nome": "Copiar", "icone": "📋", "tipo": "teclas", "valor": "ctrl+c"},
        {"nome": "Colar", "icone": "📌", "tipo": "teclas", "valor": "ctrl+v"},
        {"nome": "Desfazer", "icone": "↩️", "tipo": "teclas", "valor": "ctrl+z"},
        {"nome": "Limpar DNS", "icone": "🧹", "tipo": "comando", "valor": "ipconfig /flushdns"},
    ],
    "versao": 2,
    "alerta": {"cpu": 90, "gpu": 90, "temp": 85},
    "fps": True,
    "presentmon": "",
    "pasta_recebidos": "",
    "limite_arquivo_mb": 4096,
    "paginas_ocultas": [],
    "primeira_execucao": True,
    "amd_driver": True,
    "hwinfo": False,
    "avisar_conexao": True,
    "pin": "",
    "macro_bloqueio": ["rainbowsix.exe", "rainbowsix_be.exe", "rainbowsix_vulkan.exe"],
    "bordo_webhook": "",
    "som_protegidos": ["rainbowsix.exe", "rainbowsix_be.exe", "rainbowsix_vulkan.exe"],
}

# Atalhos com "app" só aparecem (numa aba própria) quando aquele programa está aberto.
# "aba" escolhe o nome da aba; sem "aba", usa o nome do programa.
ATALHOS_V2 = [
    {"nome": "Mutar", "icone": "🎙️", "tipo": "teclas", "valor": "ctrl+shift+alt+m", "app": "discord.exe", "aba": "Discord"},
    {"nome": "Ensurdecer", "icone": "🎧", "tipo": "teclas", "valor": "ctrl+shift+alt+d", "app": "discord.exe", "aba": "Discord"},
    {"nome": "Modo streamer", "icone": "🕶️", "tipo": "teclas", "valor": "ctrl+shift+alt+s", "app": "discord.exe", "aba": "Discord"},
    {"nome": "Mostrar Discord", "icone": "💬", "tipo": "abrir", "valor": "discord://", "app": "discord.exe", "aba": "Discord"},
    {"nome": "Fechar R6", "icone": "🛑", "tipo": "comando",
     "valor": "taskkill /f /im RainbowSix.exe /im RainbowSix_Vulkan.exe /im RainbowSix_BE.exe",
     "app": ["rainbowsix.exe", "rainbowsix_vulkan.exe", "rainbowsix_be.exe"], "aba": "R6"},
]
DEFAULT_CFG["atalhos"] = DEFAULT_CFG["atalhos"] + ATALHOS_V2


CFG_AVISO = []  # avisos para mostrar no celular (ex.: config com erro foi restaurado)


def save_cfg(cfg):
    """Grava com segurança: guarda a versão anterior em config.json.bak e troca o arquivo de uma vez."""
    tmp = CFG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    if CFG_PATH.exists():
        try:
            shutil.copyfile(CFG_PATH, CFG_PATH.with_suffix(".json.bak"))
        except OSError:
            pass
    os.replace(tmp, CFG_PATH)


def _ler_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def load_cfg():
    # versão antiga: o usuário pode ter colocado o config.json na pasta PainelM (fora de app\)
    if not CFG_PATH.exists() and (RAIZ / "config.json").exists():
        try:
            shutil.move(str(RAIZ / "config.json"), str(CFG_PATH))
            log("config.json da versão antiga importado")
        except OSError:
            pass
    cfg = {}
    if CFG_PATH.exists():
        cfg = _ler_json(CFG_PATH)
        if not isinstance(cfg, dict):
            bak = _ler_json(CFG_PATH.with_suffix(".json.bak"))
            quebrado = CFG_PATH.with_name(f"config-com-erro-{time.strftime('%Y%m%d-%H%M%S')}.json")
            try:
                shutil.copyfile(CFG_PATH, quebrado)
            except OSError:
                pass
            if isinstance(bak, dict):
                cfg = bak
                CFG_AVISO.append("Suas configurações tinham um erro de digitação. Voltei para a última versão boa.")
            else:
                cfg = {}
                CFG_AVISO.append("Suas configurações tinham um erro de digitação. Voltei para o padrão.")
            log(f"config.json com erro; cópia guardada em {quebrado.name}")
            save_cfg(cfg)
    changed = False
    if cfg and cfg.get("versao", 1) < 2:
        # quem já usava: acrescenta os atalhos novos (Discord, R6) sem mexer nos seus
        atual = cfg.setdefault("atalhos", [])
        nomes = {(a.get("nome"), str(a.get("app"))) for a in atual}
        atual += [a for a in ATALHOS_V2 if (a["nome"], str(a["app"])) not in nomes]
        cfg["versao"] = 2
        changed = True
    for k, v in DEFAULT_CFG.items():
        if k not in cfg:
            cfg[k] = v
            changed = True
    ja_tinha_chave = bool(cfg.get("token"))
    if not cfg.get("token"):
        cfg["token"] = secrets.token_urlsafe(16)
        changed = True
    if "aparelhos" not in cfg:
        # 1.6: cada aparelho ganha seu próprio acesso. Quem já estava conectado continua funcionando:
        # a chave antiga vira o primeiro aparelho, e o PC passa a ter uma chave só dele (que só vale no próprio PC).
        cfg["aparelhos"] = []
        if ja_tinha_chave:
            agora = time.time()
            cfg["aparelhos"].append({"id": secrets.token_hex(4), "hash": hashlib.sha256(cfg["token"].encode()).hexdigest(),
                                     "nome": "Celular conectado antes", "criado": agora, "visto": agora, "ip": ""})
            cfg["token"] = secrets.token_urlsafe(16)
        changed = True
    if changed:
        save_cfg(cfg)
    return cfg


CFG = load_cfg()

# --------------------------------------------------------------------------- utilidades


def run(cmd, timeout=5):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=NOWIN)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def fnum(x):
    try:
        return float(str(x).replace(",", ".").split()[0])
    except (ValueError, IndexError):
        return None


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


# --------------------------------------------------------------------------- hardware fixo


def cpu_name():
    if IS_WIN:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "CPU"


def os_name():
    if IS_WIN:
        b = sys.getwindowsversion().build
        return f"{'Windows 11' if b >= 22000 else 'Windows 10'} (build {b})"
    return f"{platform.system()} {platform.release()}"


def gpu_names():
    if IS_WIN:
        out = run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController).Name"], 20)
        return [x.strip() for x in out.splitlines() if x.strip()]
    return []


STATIC = {}


def build_static():
    STATIC.update(
        host=socket.gethostname(), os=os_name(), cpu=cpu_name(),
        nucleos=psutil.cpu_count(logical=False) or 0, threads=psutil.cpu_count() or 0,
        ram_total=psutil.virtual_memory().total, gpus=gpu_names(), boot=psutil.boot_time(),
    )
    if DEMO:
        STATIC["gpus"] = ["NVIDIA GeForce RTX 4070"]


# --------------------------------------------------------------------------- hardware ao vivo

NCPU = psutil.cpu_count() or 1


def find_nvsmi():
    p = shutil.which("nvidia-smi")
    if p:
        return p
    if IS_WIN:
        for c in (r"C:\Windows\System32\nvidia-smi.exe", r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"):
            if os.path.exists(c):
                return c
    return None


NVSMI = find_nvsmi()


def nvidia():
    if DEMO:
        import random
        return [dict(nome="NVIDIA GeForce RTX 4070", uso=random.randint(20, 70), mem_usada=5321, mem_total=12282,
                     temp=random.randint(55, 64), watts=round(random.uniform(80, 140), 1), fan=38, clock=2475)]
    if not NVSMI:
        return []
    q = "name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,fan.speed,clocks.gr"
    gpus = []
    for line in run([NVSMI, f"--query-gpu={q}", "--format=csv,noheader,nounits"], 4).splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) >= 8:
            gpus.append(dict(nome=p[0], uso=fnum(p[1]), mem_usada=fnum(p[2]), mem_total=fnum(p[3]),
                             temp=fnum(p[4]), watts=fnum(p[5]), fan=fnum(p[6]), clock=fnum(p[7])))
    return gpus


def norm_app(n):
    n = str(n or "").strip().lower()
    return n if not n or n.endswith(".exe") else n + ".exe"


def apps_configurados():
    out = set()
    for a in CFG.get("atalhos") or []:
        apps = a.get("app")
        for x in (apps if isinstance(apps, list) else [apps] if apps else []):
            out.add(norm_app(x))
    return out


def top_procs():
    """Processos agrupados por nome: os que mais usam CPU, os que mais usam RAM e quais apps configurados estão abertos."""
    agg = {}
    total = 0
    for p in psutil.process_iter(["name", "cpu_percent", "memory_info"]):
        total += 1
        if p.pid == 0:
            continue
        i = p.info
        name = i.get("name") or "?"
        a = agg.setdefault(name, [0.0, 0, 0])
        a[0] += (i.get("cpu_percent") or 0) / NCPU
        a[1] += i["memory_info"].rss if i.get("memory_info") else 0
        a[2] += 1
    fmt = lambda kv: dict(nome=kv[0], cpu=round(kv[1][0], 1), mem=kv[1][1], n=kv[1][2],
                          protegido=kv[0].lower() in PROTEGIDOS)
    por_cpu = [fmt(kv) for kv in sorted(agg.items(), key=lambda kv: kv[1][0], reverse=True)[:10]]
    por_ram = [fmt(kv) for kv in sorted(agg.items(), key=lambda kv: kv[1][1], reverse=True)[:10]]
    nomes = {n.lower() for n in agg}
    abertos = sorted(apps_configurados() & nomes)
    if DEMO:
        abertos = sorted(apps_configurados())
    return total, por_cpu, por_ram, abertos


# Processos que o painel se recusa a fechar (fechar algum deles trava ou desliga o Windows).
PROTEGIDOS = {
    "system", "registry", "idle", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe",
    "lsass.exe", "lsaiso.exe", "svchost.exe", "dwm.exe", "explorer.exe", "fontdrvhost.exe", "memory compression",
    "sihost.exe", "ctfmon.exe", "msmpeng.exe", "nissrv.exe", "securityhealthservice.exe", "spoolsv.exe",
    "audiodg.exe", "conhost.exe", "runtimebroker.exe", "taskhostw.exe", "startmenuexperiencehost.exe",
    "searchhost.exe", "shellexperiencehost.exe", "textinputhost.exe", "system idle process", "secure system",
    "python.exe", "pythonw.exe", "presentmon.exe", "beservice.exe", "beservice_x64.exe", "easyanticheat.exe",
    "vgc.exe", "vgtray.exe",
}


def matar(nome):
    n = str(nome or "").lower()
    if not n or n in PROTEGIDOS or n.startswith("presentmon"):
        raise ValueError(f"{nome} é do sistema ou do próprio painel; não dá para fechar por aqui")
    if DEMO:
        log("matar (simulado):", nome)
        return 1
    me = os.getpid()
    fechados, negados = 0, 0
    for p in psutil.process_iter(["name"]):
        if (p.info.get("name") or "").lower() == n and p.pid != me:
            try:
                p.kill()
                fechados += 1
            except psutil.AccessDenied:
                negados += 1
            except psutil.NoSuchProcess:
                pass
    if not fechados and negados:
        raise RuntimeError(f"o Windows não deixou fechar {nome} (é de administrador)")
    if not fechados:
        raise RuntimeError(f"{nome} já não está aberto")
    return fechados


def disk_list():
    res = []
    for p in psutil.disk_partitions(all=False):
        if IS_WIN and "cdrom" in p.opts:
            continue
        if not IS_WIN and (p.fstype in ("squashfs", "tmpfs", "overlay") or p.mountpoint.startswith(("/snap", "/boot"))):
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except Exception:
            continue
        res.append(dict(nome=p.mountpoint, fs=p.fstype, total=u.total, usado=u.used, pct=u.percent))
    return res[:8]


async def ping_ms(host="1.1.1.1", port=443):
    t = time.perf_counter()
    try:
        _, w = await asyncio.wait_for(asyncio.open_connection(host, port), 2)
        w.close()
        return round((time.perf_counter() - t) * 1000)
    except Exception:
        return None


# LibreHardwareMonitor: temperaturas, ventoinhas e consumo (opcional)
GRUPOS = {"Temperatures": "temp", "Fans": "fan", "Powers": "power", "Load": "load", "SmallData": "data"}


async def lhm_read(session):
    if DEMO:
        import random
        return [
            dict(hw="AMD Ryzen 7 7800X3D", g="temp", nome="Core (Tctl/Tdie)", v=random.randint(55, 70), un="°C"),
            dict(hw="AMD Ryzen 7 7800X3D", g="power", nome="Package", v=round(random.uniform(40, 80), 1), un="W"),
            dict(hw="NVIDIA GeForce RTX 4070", g="temp", nome="GPU Hot Spot", v=random.randint(65, 75), un="°C"),
            dict(hw="Samsung SSD 990 PRO", g="temp", nome="Temperature", v=41, un="°C"),
            dict(hw="Nuvoton NCT6799D", g="fan", nome="CPU Fan", v=random.randint(900, 1200), un="RPM"),
            dict(hw="Nuvoton NCT6799D", g="fan", nome="System Fan #1", v=820, un="RPM"),
        ]
    url = CFG.get("libre_hardware_monitor")
    if not url:
        return []
    try:
        async with session.get(url, timeout=ClientTimeout(total=1.5)) as r:
            data = await r.json(content_type=None)
    except Exception:
        return []
    out = []

    def walk(node, hw=None, grupo=None, depth=0):
        kids = node.get("Children") or []
        if depth == 2:
            hw = node.get("Text")
        elif depth >= 3 and kids:
            grupo = node.get("Text")
        if not kids and depth >= 3:
            g = GRUPOS.get(grupo)
            v = fnum(node.get("Value"))
            if g and v is not None:
                parts = str(node.get("Value", "")).split()
                out.append(dict(hw=hw, g=g, nome=node.get("Text"), v=v, un=parts[1] if len(parts) > 1 else ""))
        for k in kids:
            walk(k, hw, grupo, depth + 1)

    walk(data)
    return out


CPU_TEMP_NOMES = ("CPU Package", "Core (Tctl/Tdie)", "Core (Tctl)", "Tdie", "Core Average", "CPU")


def pick_cpu_temp(sens):
    temps = [s for s in sens if s["g"] == "temp"]
    for n in CPU_TEMP_NOMES:
        for s in temps:
            if s["nome"] == n:
                return s["v"]
    return None


def lhm_gpu(sens):
    """GPU AMD/Intel pelo LibreHardwareMonitor, quando não há nvidia-smi."""
    hws = [s["hw"] for s in sens if any(k in (s["hw"] or "") for k in ("Radeon", "GeForce", "Arc", "Graphics", "NVIDIA", "AMD Radeon"))]
    if not hws:
        return []
    hw = hws[0]
    d = dict(nome=hw, uso=None, mem_usada=None, mem_total=None, temp=None, watts=None, fan=None, clock=None)
    for s in sens:
        if s["hw"] != hw:
            continue
        if s["g"] == "load" and s["nome"] in ("GPU Core", "D3D 3D") and d["uso"] is None:
            d["uso"] = s["v"]
        elif s["g"] == "temp" and s["nome"] in ("GPU Core", "GPU Temperature") and d["temp"] is None:
            d["temp"] = s["v"]
        elif s["g"] == "power" and d["watts"] is None:
            d["watts"] = s["v"]
        elif s["g"] == "data" and s["nome"] in ("GPU Memory Used", "D3D Dedicated Memory Used"):
            d["mem_usada"] = s["v"]
        elif s["g"] == "data" and s["nome"] in ("GPU Memory Total", "D3D Dedicated Memory Total"):
            d["mem_total"] = s["v"]
    return [d]


# --------------------------------------------------------------------------- GPU pelo Windows (sem driver)


def vram_total_mb():
    """Memória da placa de vídeo pelo registro (o mesmo valor que o Gerenciador de Tarefas mostra)."""
    if not IS_WIN:
        return None
    try:
        import winreg
        base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        best = 0
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as k:
            for i in range(32):
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    break
                try:
                    with winreg.OpenKey(k, sub) as sk:
                        v, _ = winreg.QueryValueEx(sk, "HardwareInformation.qwMemorySize")
                        best = max(best, int(v))
                except (OSError, ValueError, TypeError):
                    continue
        return best / 1048576 if best else None
    except OSError:
        return None


class WinGpu:
    """Uso da GPU e memória de vídeo pelos contadores do Windows (os do Gerenciador de Tarefas).
    Não instala driver nenhum, então não incomoda anti-cheat. Não dá temperatura."""
    FMT = 0x00000200 | 0x00008000  # PDH_FMT_DOUBLE | PDH_FMT_NOCAP100
    MORE_DATA = 0x800007D2

    def __init__(self):
        self.ok = False
        self.pool = ThreadPoolExecutor(max_workers=1)

    def _init(self):
        from ctypes import wintypes
        self.wt = wintypes
        pdh = ctypes.WinDLL("pdh")
        for fn in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData", "PdhGetFormattedCounterArrayW"):
            getattr(pdh, fn).restype = ctypes.c_long
        self.pdh = pdh
        self.q = wintypes.HANDLE()
        if pdh.PdhOpenQueryW(None, None, ctypes.byref(self.q)) != 0:
            return
        self.c_util, self.c_mem = wintypes.HANDLE(), wintypes.HANDLE()
        if pdh.PdhAddEnglishCounterW(self.q, "\\GPU Engine(*engtype_3D)\\Utilization Percentage", None, ctypes.byref(self.c_util)) != 0:
            log("Contador de uso da GPU não disponível neste Windows")
            return
        self.has_mem = pdh.PdhAddEnglishCounterW(self.q, "\\GPU Adapter Memory(*)\\Dedicated Usage", None, ctypes.byref(self.c_mem)) == 0
        self.c_zona = wintypes.HANDLE()  # zonas térmicas do Windows (sensor da placa-mãe via ACPI, sem driver)
        self.has_zona = pdh.PdhAddEnglishCounterW(self.q, "\\Thermal Zone Information(*)\\High Precision Temperature", None, ctypes.byref(self.c_zona)) == 0
        self.zona_div = 10
        if not self.has_zona:  # Windows mais antigo: só o contador em Kelvin inteiro
            self.has_zona = pdh.PdhAddEnglishCounterW(self.q, "\\Thermal Zone Information(*)\\Temperature", None, ctypes.byref(self.c_zona)) == 0
            self.zona_div = 1
        pdh.PdhCollectQueryData(self.q)
        self.total = vram_total_mb()
        self.ok = True

    def _array(self, counter):
        wt = self.wt

        class FMTV(ctypes.Structure):
            _fields_ = [("CStatus", wt.DWORD), ("value", ctypes.c_double)]

        class ITEM(ctypes.Structure):
            _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", FMTV)]

        size, count = wt.DWORD(0), wt.DWORD(0)
        r = self.pdh.PdhGetFormattedCounterArrayW(counter, self.FMT, ctypes.byref(size), ctypes.byref(count), None)
        if (r & 0xFFFFFFFF) != self.MORE_DATA or not size.value:
            return []
        buf = (ctypes.c_byte * size.value)()
        if self.pdh.PdhGetFormattedCounterArrayW(counter, self.FMT, ctypes.byref(size), ctypes.byref(count), buf) != 0:
            return []
        items = ctypes.cast(buf, ctypes.POINTER(ITEM))
        return [(items[i].szName or "", items[i].FmtValue.value) for i in range(count.value)
                if items[i].FmtValue.CStatus in (0, 1)]

    @staticmethod
    def _luid(name):
        return name.split("luid_")[-1].split("_phys")[0] if "luid_" in name else name

    def _read(self):
        if self.pdh.PdhCollectQueryData(self.q) != 0:
            return None
        per = {}
        for name, v in self._array(self.c_util):
            k = self._luid(name)
            per[k] = per.get(k, 0.0) + v
        if not per:
            return dict(uso=0.0, mem=None, luid=None)
        luid = max(per, key=per.get)
        mem = None
        if self.has_mem:
            mems = {self._luid(n): v for n, v in self._array(self.c_mem)}
            if mems:
                mem = (mems.get(luid) if mems.get(luid) else max(mems.values())) / 1048576
        return dict(uso=round(min(100.0, per[luid]), 1), mem=mem)

    def _zonas(self):
        """Temperaturas das zonas térmicas do Windows, em °C (o contador vem em décimos de Kelvin)."""
        if not self.has_zona:
            return []
        out = []
        for nome, v in self._array(self.c_zona):
            c = v / self.zona_div - 273.15
            if 5 < c < 115:
                out.append((nome.split("\\")[-1] or "Zona", round(c, 1)))
        return out

    async def zonas(self):
        if not self.ok:
            return []
        try:
            return await asyncio.get_running_loop().run_in_executor(self.pool, self._zonas)
        except Exception:
            return []

    async def init(self):
        if not IS_WIN or DEMO:
            return
        try:
            await asyncio.get_running_loop().run_in_executor(self.pool, self._init)
        except Exception as e:
            log("Uso da GPU pelo Windows indisponível:", e)

    async def read(self):
        if not self.ok:
            return []
        try:
            d = await asyncio.get_running_loop().run_in_executor(self.pool, self._read)
        except Exception as e:
            log("Erro ao ler GPU:", repr(e))
            return []
        if not d:
            return []
        nomes = STATIC.get("gpus") or ["Placa de vídeo"]
        dedicadas = [g for g in nomes if any(x in g for x in ("NVIDIA", "AMD", "Radeon", "Arc"))]
        return [dict(nome=(dedicadas or nomes)[0], uso=d["uso"], mem_usada=d["mem"], mem_total=self.total,
                     temp=None, watts=None, fan=None, clock=None)]


wingpu = WinGpu()


# --------------------------------------------------------------------------- mídia (Windows)


def _secs(x):
    if x is None:
        return 0.0
    if hasattr(x, "total_seconds"):
        return x.total_seconds()
    try:
        return float(x) / 1e7  # TimeSpan em ticks de 100 ns
    except (TypeError, ValueError):
        return 0.0


APP_NOMES = {"spotify": "Spotify", "chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "308046b0af4a39cb": "Firefox",
             "vlc": "VLC", "zunemusic": "Media Player", "microsoft.zunemusic": "Media Player", "opera": "Opera",
             "brave": "Brave", "discord": "Discord", "applemusic": "Apple Music", "appleinc.applemusic": "Apple Music"}


def app_nome(aumid):
    s = (aumid or "").split("!")[0].split("\\")[-1].lower().removesuffix(".exe")
    for k, v in APP_NOMES.items():
        if k in s:
            return v
    return s.split("_")[0].title() if s else ""


class Media:
    """Controle de mídia do Windows. Lista todas as fontes (Spotify, navegadores...) e controla a escolhida."""

    def __init__(self):
        self.mgr = None
        self.key = None
        self.capa = None
        self.sel = None  # fonte escolhida no celular (None = a que o Windows considera atual)
        self.demo_sel = 0

    async def init(self):
        if DEMO or not IS_WIN:
            return
        try:
            from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as M
            self.mgr = await M.request_async()
        except Exception as e:
            log("Controle de mídia indisponível:", e)

    def _sessions(self):
        """[(id, sessão)] com ids únicos mesmo se o mesmo app tiver duas sessões."""
        out, seen = [], {}
        try:
            lst = list(self.mgr.get_sessions())
        except Exception:
            lst = []
        for s in lst:
            base = s.source_app_user_model_id or "?"
            n = seen.get(base, 0)
            seen[base] = n + 1
            out.append((base if n == 0 else f"{base}#{n}", s))
        return out

    def _target(self, sess):
        if self.sel:
            for sid, s in sess:
                if sid == self.sel:
                    return sid, s
        cur = self.mgr.get_current_session()
        if cur:
            for sid, s in sess:
                if s.source_app_user_model_id == cur.source_app_user_model_id:
                    return sid, s
        return sess[0] if sess else (None, None)

    def _demo(self):
        fontes = [dict(id="spotify", app="Spotify", titulo="Lo-fi para concentrar", artista="Artista Exemplo", tocando=True),
                  dict(id="chrome", app="Chrome", titulo="Vídeo no YouTube", artista="Canal Exemplo", tocando=False),
                  dict(id="firefox", app="Firefox", titulo="Podcast exemplo", artista="Programa", tocando=False)]
        cur = fontes[self.demo_sel % len(fontes)]
        t = time.time() % 214
        return dict(ativo=True, titulo=cur["titulo"], artista=cur["artista"], album="", app=cur["app"],
                    tocando=cur["tocando"], pos=t, dur=214, sel=cur["id"], fontes=fontes), None

    async def read(self):
        if DEMO:
            return self._demo()
        if not self.mgr:
            return None, None
        sess = self._sessions()
        sid, s = self._target(sess)
        if not s:
            self.key = None
            return dict(ativo=False, fontes=[], sel=None), None
        fontes = []
        for oid, o in sess:
            try:
                p = await o.try_get_media_properties_async()
                fontes.append(dict(id=oid, app=app_nome(o.source_app_user_model_id), titulo=p.title or "",
                                   artista=p.artist or "", tocando=int(o.get_playback_info().playback_status) == 4))
            except Exception:
                continue
        props = await s.try_get_media_properties_async()
        pb = s.get_playback_info()
        tl = s.get_timeline_properties()
        tocando = int(pb.playback_status) == 4
        pos, dur = _secs(tl.position), _secs(tl.end_time)
        try:
            if tocando and dur:
                lut = tl.last_updated_time
                if lut and lut.year > 1601:
                    pos += (datetime.now(timezone.utc) - lut).total_seconds()
        except Exception:
            pass
        pos = max(0.0, min(pos, dur)) if dur else 0.0
        nova_capa = None
        key = (props.title, props.artist, sid)
        if key != self.key:
            self.key = key
            self.capa = await self._thumb(props)
            nova_capa = self.capa or ""
        info = dict(ativo=True, titulo=props.title or "", artista=props.artist or "", album=props.album_title or "",
                    app=app_nome(s.source_app_user_model_id), tocando=tocando, pos=pos, dur=dur, sel=sid, fontes=fontes)
        return info, nova_capa

    async def _thumb(self, props):
        try:
            ref = props.thumbnail
            if ref is None:
                return None
            from winrt.windows.storage.streams import Buffer, DataReader, InputStreamOptions
            stream = await ref.open_read_async()
            size = int(stream.size)
            if size <= 0 or size > 6_000_000:
                return None
            res = await stream.read_async(Buffer(size), size, InputStreamOptions.READ_AHEAD)
            try:
                data = bytes(res)
            except TypeError:
                arr = bytearray(res.length)
                DataReader.from_buffer(res).read_bytes(arr)
                data = bytes(arr)
            ct = getattr(stream, "content_type", "") or "image/jpeg"
            return f"data:{ct};base64," + base64.b64encode(data).decode()
        except Exception as e:
            log("Capa do álbum:", e)
            return None

    def select(self, sid):
        if DEMO:
            ids = ["spotify", "chrome", "firefox"]
            if sid == "__proxima__":
                self.demo_sel += 1
            elif sid in ids:
                self.demo_sel = ids.index(sid)
            return
        if sid == "__proxima__" and self.mgr:
            sess = self._sessions()
            if sess:
                cur, _ = self._target(sess)
                ids = [i for i, _ in sess]
                sid = ids[(ids.index(cur) + 1) % len(ids)] if cur in ids else ids[0]
        self.sel = sid or None
        self.key = None  # força mandar a capa da nova fonte

    async def cmd(self, c, sid=None):
        if DEMO:
            return
        s = None
        if self.mgr:
            sess = self._sessions()
            if sid:
                s = next((o for i, o in sess if i == sid), None)
            if s is None:
                s = self._target(sess)[1]
        if s:
            fn = {"play_pause": s.try_toggle_play_pause_async, "next": s.try_skip_next_async,
                  "prev": s.try_skip_previous_async}.get(c)
            if fn:
                await fn()
                return
        press_keys({"play_pause": "playpause", "next": "nexttrack", "prev": "prevtrack"}.get(c, "playpause"))


# --------------------------------------------------------------------------- mesa de som (Windows)

APP_BONITO = {"chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox", "spotify.exe": "Spotify",
              "discord.exe": "Discord", "steam.exe": "Steam", "vlc.exe": "VLC", "obs64.exe": "OBS",
              "steamwebhelper.exe": "Steam", "teams.exe": "Teams", "ms-teams.exe": "Teams", "zoom.exe": "Zoom"}


def gc_here():
    if IS_WIN:
        import gc
        gc.collect()


def som_protegido(nome):
    """Programas em que a mesa de som não mexe: nem volume, nem saída, nem leitura da saída."""
    return str(nome or "").lower() in {x.lower() for x in CFG.get("som_protegidos") or []}


class RotaPorPrograma:
    """Saída de som e microfone de cada programa (a mesma opção de Configurações → Som → Mixer de volume do Windows).
    Usa a função interna do Windows que o EarTrumpet também usa; o Windows guarda a escolha para a próxima vez.
    Precisa rodar no thread do mixer (COM já iniciado)."""
    IIDS = ("{ab3d4648-e242-459f-b02f-541c70306324}",   # Windows 10 21H2 / Windows 11
            "{2a59116d-6c4f-45e0-a74f-707e3fef9258}")   # Windows 10 mais antigo
    PRE = "\\\\?\\SWD#MMDEVAPI#"
    SUF = {0: "#{e6327cad-dcec-4949-ae8a-991e976a79d2}", 1: "#{2eef81be-33fa-4800-9670-1cd474972c3f}"}

    def __init__(self):
        self.ok = None   # None = ainda não tentou; False = não disponível neste Windows
        self.f = None

    def _carregar(self):
        if self.ok is not None:
            return self.ok
        self.ok = False
        from ctypes import POINTER, WINFUNCTYPE, byref, c_int, c_long, c_uint32, c_void_p, c_wchar_p, cast
        from comtypes import GUID
        cb = ctypes.WinDLL("combase")
        cb.WindowsCreateString.argtypes = [c_wchar_p, c_uint32, POINTER(c_void_p)]
        cb.WindowsCreateString.restype = c_long
        cb.WindowsDeleteString.argtypes = [c_void_p]
        cb.WindowsGetStringRawBuffer.argtypes = [c_void_p, POINTER(c_uint32)]
        cb.WindowsGetStringRawBuffer.restype = c_wchar_p
        cb.RoGetActivationFactory.argtypes = [c_void_p, c_void_p, POINTER(c_void_p)]
        cb.RoGetActivationFactory.restype = c_long
        self.cb = cb
        nome = "Windows.Media.Internal.AudioPolicyConfig"
        hs = c_void_p()
        cb.WindowsCreateString(nome, len(nome), byref(hs))
        try:
            for iid in self.IIDS:
                g, f = GUID(iid), c_void_p()
                if cb.RoGetActivationFactory(hs, byref(g), byref(f)) == 0 and f.value:
                    self.f = f
                    break
        finally:
            cb.WindowsDeleteString(hs)
        if not self.f:
            log("Saída por programa: não disponível neste Windows")
            return False
        vt = cast(self.f, POINTER(POINTER(c_void_p)))[0]
        # 6 funções de IInspectable + 19 internas; depois vêm Set (25) e Get (26)
        self._set = WINFUNCTYPE(c_long, c_void_p, c_uint32, c_int, c_int, c_void_p)(vt[25])
        self._get = WINFUNCTYPE(c_long, c_void_p, c_uint32, c_int, c_int, POINTER(c_void_p))(vt[26])
        self.ok = True
        return True

    def ler(self, pid, fluxo):
        """Dispositivo escolhido para o programa ('' = o padrão do Windows)."""
        if not pid or not self._carregar():
            return ""
        from ctypes import byref, c_void_p
        hs = c_void_p()
        if self._get(self.f, pid, fluxo, 1, byref(hs)) != 0 or not hs.value:
            return ""
        try:
            txt = self.cb.WindowsGetStringRawBuffer(hs, None) or ""
        finally:
            self.cb.WindowsDeleteString(hs)
        if txt.startswith(self.PRE):
            txt = txt[len(self.PRE):]
        for suf in self.SUF.values():
            if txt.endswith(suf):
                txt = txt[:-len(suf)]
        return txt

    def mudar(self, pids, fluxo, dev_id):
        if not self._carregar():
            raise RuntimeError("esta versão do Windows não deixa escolher a saída por programa")
        from ctypes import byref, c_void_p
        hs = c_void_p()
        if dev_id:
            txt = self.PRE + dev_id + self.SUF[fluxo]
            self.cb.WindowsCreateString(txt, len(txt), byref(hs))
        try:
            erro = None
            for pid in pids:
                for papel in (1, 0):  # multimídia e console (os mesmos que o Windows muda)
                    r = self._set(self.f, pid, fluxo, papel, hs if hs.value else None)
                    if r != 0:
                        erro = r
            if erro is not None and len(pids) == 1:
                raise RuntimeError(f"o Windows recusou (código {erro & 0xFFFFFFFF:#x})")
        finally:
            if hs.value:
                self.cb.WindowsDeleteString(hs)


class Mixer:
    def __init__(self):
        self.au = None
        self.pool = ThreadPoolExecutor(max_workers=1, initializer=self._coinit)  # COM precisa de thread própria
        self.demo = {"master": {"v": 0.62, "mudo": False}, "mic": {"v": 0.8, "mudo": False},
                     "apps": [{"id": "spotify.exe", "nome": "Spotify", "v": 0.7, "mudo": False, "ativo": True, "rota": True, "saida": "o2", "entrada": ""},
                              {"id": "chrome.exe", "nome": "Chrome", "v": 1.0, "mudo": False, "ativo": True, "rota": True, "saida": "", "entrada": ""},
                              {"id": "discord.exe", "nome": "Discord", "v": 0.45, "mudo": False, "ativo": False, "rota": True, "saida": "", "entrada": ""},
                              {"id": "game.exe", "nome": "Jogo", "v": 0.9, "mudo": True, "ativo": False, "rota": True, "saida": "", "entrada": ""},
                             {"id": "rainbowsix.exe", "nome": "RainbowSix.exe", "v": 1.0, "mudo": False, "ativo": True, "rota": True, "saida": "", "entrada": ""}],
                     "saidas": [{"id": "o1", "nome": "Headset HyperX (USB)", "padrao": True},
                                {"id": "o2", "nome": "Alto-falantes (Realtek)", "padrao": False},
                                {"id": "o3", "nome": "Monitor LG (NVIDIA HDMI)", "padrao": False}],
                     "entradas": [{"id": "i1", "nome": "Microfone do headset", "padrao": True},
                                  {"id": "i2", "nome": "Webcam C920", "padrao": False}]}
        self._devs = None
        self._devs_n = 0
        self.rota = RotaPorPrograma()
        self._pids = {}
        self._rotas = {}
        self.quer_rotas_ate = 0.0   # só consulta a saída de cada programa enquanto a página Som está aberta

    @staticmethod
    def _coinit():
        try:
            import comtypes
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except Exception:
            pass

    async def init(self):
        if DEMO or not IS_WIN:
            return
        if CFG.get("mesa_de_som") is False:
            log("Mesa de som desligada no config.json")
            return
        try:
            await asyncio.get_running_loop().run_in_executor(self.pool, self._load)
        except Exception as e:
            log("Mesa de som indisponível:", e)

    def _load(self):
        from pycaw.pycaw import AudioUtilities
        self.au = AudioUtilities

    @staticmethod
    def _ev(dev):
        ev = getattr(dev, "EndpointVolume", None)  # pycaw novo
        if ev is not None:
            return ev
        from ctypes import POINTER, cast
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import IAudioEndpointVolume
        return cast(dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))

    def _dev(self, alvo):
        return self._ev(self.au.GetSpeakers() if alvo == "master" else self.au.GetMicrophone())

    @staticmethod
    def _nome(s):
        try:
            return s.Process.name() if s.Process else "Sons do sistema"
        except Exception:
            return None

    def _read(self):
        out = {"master": None, "mic": None, "apps": []}
        for alvo in ("master", "mic"):
            try:
                ev = self._dev(alvo)
                out[alvo] = {"v": round(ev.GetMasterVolumeLevelScalar(), 3), "mudo": bool(ev.GetMute())}
            except Exception:
                pass
        apps, pids, protegidos = {}, {}, set()
        for s in self.au.GetAllSessions():
            nome = self._nome(s)
            if not nome or getattr(s, "State", 1) == 2:  # 2 = sessão encerrada
                continue
            if som_protegido(nome):
                protegidos.add(nome)   # nem lê o volume: o PainelM não toca no som dele
                continue
            try:
                sav = s.SimpleAudioVolume
                k = nome.lower()
                pid = getattr(s, "ProcessId", 0) or 0
                if pid:
                    pids.setdefault(k, []).append(pid)
                ativo = getattr(s, "State", 0) == 1
                if k in apps:
                    apps[k]["ativo"] |= ativo
                else:
                    bonito = APP_BONITO.get(k, nome.removesuffix(".exe").removesuffix(".EXE").capitalize())
                    apps[k] = {"id": k, "nome": bonito, "v": round(sav.GetMasterVolume(), 3),
                               "mudo": bool(sav.GetMute()), "ativo": ativo}
            except Exception:
                continue
        self._pids = pids
        out["protegidos"] = sorted(protegidos)
        # dispositivos e saída de cada programa: relidos a cada ~6 s (é mais pesado)
        if self._devs is None or self._devs_n % 4 == 0:
            try:
                self._devs = self._devices()
            except Exception as e:
                log("Erro ao listar dispositivos de áudio:", repr(e))
                self._devs = ([], [])
        if time.time() < self.quer_rotas_ate and (self._devs_n % 4 == 0 or not self._rotas):
            novas = {}
            for k, p in pids.items():
                vivos = [x for x in p if psutil.pid_exists(x)]
                if not vivos:
                    continue
                try:
                    novas[k] = (self.rota.ler(vivos[0], 0), self.rota.ler(vivos[0], 1))
                except Exception as e:
                    log("Erro ao ler a saída por programa:", repr(e))
            self._rotas = novas
        for k, a in apps.items():
            a["rota"] = k in pids and self.rota.ok is not False
            a["saida"], a["entrada"] = self._rotas.get(k, ("", ""))
        out["apps"] = sorted(apps.values(), key=lambda a: (not a["ativo"], a["nome"].lower()))
        self._devs_n += 1
        out["saidas"], out["entradas"] = self._devs
        return out

    def _devices(self):
        from pycaw.constants import DEVICE_STATE
        enum = self.au.GetDeviceEnumerator()
        res = []
        for flow in (0, 1):  # 0 = saída (eRender), 1 = entrada (eCapture)
            try:
                padrao = enum.GetDefaultAudioEndpoint(flow, 1).GetId()  # 1 = eMultimedia
            except Exception:
                padrao = None
            lst = []
            for d in self.au.GetAllDevices(flow, DEVICE_STATE.ACTIVE.value):
                try:
                    lst.append({"id": d.id, "nome": d.FriendlyName or "Dispositivo", "padrao": d.id == padrao})
                except Exception:
                    continue
            lst.sort(key=lambda x: x["nome"].lower())
            res.append(lst)
        return res[0], res[1]

    def _set_default(self, dev_id):
        if not hasattr(self.au, "SetDefaultDevice"):
            raise RuntimeError("atualize a biblioteca: rode o instalar.bat de novo")
        from pycaw.constants import ERole
        # todos os papéis: jogos, música e chamadas (Discord) passam a usar o mesmo dispositivo
        self.au.SetDefaultDevice(dev_id, roles=[ERole.eConsole, ERole.eMultimedia, ERole.eCommunications])
        self._devs = None

    def _set_default_safe(self, dev_id):
        try:
            self._set_default(dev_id)
        finally:
            gc_here()

    def _read_safe(self):
        try:
            return self._read()
        finally:
            gc_here()

    def _set_safe(self, alvo, v, mudo):
        try:
            self._set(alvo, v, mudo)
        finally:
            gc_here()

    def _set(self, alvo, v, mudo):
        if alvo in ("master", "mic"):
            ev = self._dev(alvo)
            if v is not None:
                ev.SetMasterVolumeLevelScalar(max(0.0, min(1.0, v)), None)
            if mudo is not None:
                ev.SetMute(int(mudo), None)
            return
        for s in self.au.GetAllSessions():
            if (self._nome(s) or "").lower() == alvo and not som_protegido(alvo):
                if v is not None:
                    s.SimpleAudioVolume.SetMasterVolume(max(0.0, min(1.0, v)), None)
                if mudo is not None:
                    s.SimpleAudioVolume.SetMute(int(mudo), None)

    def _set_rota_safe(self, app, fluxo, dev_id):
        try:
            pids = self._pids.get(app)
            if not pids:
                raise RuntimeError("esse programa não está mais tocando som")
            self.rota.mudar(pids, fluxo, dev_id)
            self._rotas[app] = tuple(dev_id if i == fluxo else v for i, v in enumerate(self._rotas.get(app, ("", ""))))
        finally:
            gc_here()

    async def set_rota(self, app, fluxo, dev_id):
        """fluxo 0 = saída de som, 1 = microfone; dev_id '' volta para o padrão do Windows."""
        if som_protegido(app):
            raise RuntimeError(f"{app} está protegido: o PainelM não mexe no som dele")
        if DEMO:
            for a in self.demo["apps"]:
                if a["id"] == app:
                    a["saida" if fluxo == 0 else "entrada"] = dev_id
            return
        if not self.au:
            raise RuntimeError("mesa de som indisponível")
        await asyncio.get_running_loop().run_in_executor(self.pool, self._set_rota_safe, app, fluxo, dev_id)

    async def set_default(self, dev_id):
        if DEMO:
            for k in ("saidas", "entradas"):
                if any(d["id"] == dev_id for d in self.demo[k]):
                    for d in self.demo[k]:
                        d["padrao"] = d["id"] == dev_id
            return
        if not self.au:
            raise RuntimeError("mesa de som indisponível")
        await asyncio.get_running_loop().run_in_executor(self.pool, self._set_default_safe, dev_id)

    async def read(self):
        if DEMO:
            d = dict(self.demo)
            d["protegidos"] = [a["nome"] for a in self.demo["apps"] if som_protegido(a["id"])]
            d["apps"] = [a for a in self.demo["apps"] if not som_protegido(a["id"])]
            d["lista_protegidos"] = CFG.get("som_protegidos") or []
            return d
        if not self.au:
            return None
        m = await asyncio.get_running_loop().run_in_executor(self.pool, self._read_safe)
        if m is not None:
            m["lista_protegidos"] = CFG.get("som_protegidos") or []
        return m

    async def set(self, alvo, v=None, mudo=None):
        if som_protegido(alvo):
            raise RuntimeError(f"{alvo} está protegido: o PainelM não mexe no som dele")
        if DEMO:
            tgt = self.demo.get(alvo) or next((a for a in self.demo["apps"] if a["id"] == alvo), None)
            if tgt:
                if v is not None:
                    tgt["v"] = v
                if mudo is not None:
                    tgt["mudo"] = mudo
            return
        if self.au:
            await asyncio.get_running_loop().run_in_executor(self.pool, self._set_safe, alvo, v, mudo)


# --------------------------------------------------------------------------- teclas, atalhos, energia

VK = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "tab": 0x09, "esc": 0x1B,
      "enter": 0x0D, "space": 0x20, "espaco": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D,
      "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23, "pgup": 0x21, "pgdn": 0x22,
      "printscreen": 0x2C, "prtsc": 0x2C, "capslock": 0x14, "volup": 0xAF, "voldown": 0xAE, "volmute": 0xAD,
      "playpause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1, "stop": 0xB2,
      # lado específico (o Discord diferencia Ctrl/Alt/Shift da direita e da esquerda)
      "lctrl": 0xA2, "rctrl": 0xA3, "lalt": 0xA4, "ralt": 0xA5, "altgr": 0xA5,
      "lshift": 0xA0, "rshift": 0xA1, "lwin": 0x5B, "rwin": 0x5C}
EXTENDED = {0x26, 0x28, 0x25, 0x27, 0x24, 0x23, 0x21, 0x22, 0x2D, 0x2E, 0x5B, 0x5C, 0xA3, 0xA5}


def parse_keys(combo):
    codes = []
    for part in str(combo).lower().replace(" ", "").split("+"):
        if part in VK:
            codes.append(VK[part])
        elif len(part) == 1 and part.isalnum():
            codes.append(ord(part.upper()))
        elif part.startswith("f") and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            codes.append(0x6F + int(part[1:]))
        else:
            raise ValueError(f"tecla desconhecida: {part or '(vazio)'}")
    return codes


def press_keys(combo):
    codes = parse_keys(combo)
    if not IS_WIN:
        log("teclas (simulado):", combo)
        return
    u32 = ctypes.windll.user32
    scan = {k: u32.MapVirtualKeyW(k, 0) & 0xFF for k in codes}  # código físico da tecla, que alguns programas conferem
    for k in codes:
        u32.keybd_event(k, scan[k], 1 if k in EXTENDED else 0, 0)
    time.sleep(0.03)
    for k in reversed(codes):
        u32.keybd_event(k, scan[k], (1 if k in EXTENDED else 0) | 2, 0)


def run_atalho(a):
    tipo, val = a.get("tipo"), a.get("valor", "")
    if tipo == "teclas":
        press_keys(val)
    elif tipo in ("abrir", "app", "url"):
        if not IS_WIN:
            log("abrir (simulado):", val)
        elif a.get("args"):
            subprocess.Popen([val, *a["args"]])
        else:
            os.startfile(val)
    elif tipo == "comando":
        if not IS_WIN:
            log("comando (simulado):", val)
        else:
            subprocess.Popen(val, shell=True, creationflags=0 if a.get("mostrar_janela") else NOWIN)
    else:
        raise ValueError(f"tipo de atalho desconhecido: {tipo}")


def energia(c):
    if not IS_WIN:
        log("energia (simulado):", c)
        return
    if c == "lock":
        ctypes.windll.user32.LockWorkStation()
    elif c == "monitor_off":
        ctypes.windll.user32.PostMessageW(0xFFFF, 0x0112, 0xF170, 2)
    elif c == "sleep":
        ctypes.windll.powrprof.SetSuspendState(0, 1, 0)
    elif c == "restart":
        subprocess.Popen(["shutdown", "/r", "/t", "0"], creationflags=NOWIN)
    elif c == "shutdown":
        subprocess.Popen(["shutdown", "/s", "/t", "0"], creationflags=NOWIN)


# --------------------------------------------------------------------------- uso do Claude Code

_claude_cache = {}  # arquivo -> (mtime, tamanho, entradas)


def claude_dirs():
    dirs = []
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    if env:
        dirs += [Path(p) / "projects" for p in env.split(",") if p]
    dirs += [Path.home() / ".claude" / "projects", Path.home() / ".config" / "claude" / "projects"]
    return [d for d in dirs if d.is_dir()]


def _parse_claude(f):
    ents = []
    with open(f, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            if '"usage"' not in line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            m = o.get("message")
            u = m.get("usage") if isinstance(m, dict) else None
            if not isinstance(u, dict):
                continue
            try:
                t = datetime.fromisoformat(o["timestamp"].replace("Z", "+00:00")).timestamp()
            except Exception:
                continue
            io = (u.get("input_tokens") or 0) + (u.get("output_tokens") or 0)
            cache = (u.get("cache_creation_input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
            ents.append((t, io, cache, (m.get("id"), o.get("requestId"))))
    return ents


def claude_usage():
    limite = (CFG.get("claude") or {}).get("limite_tokens_sessao") or 0
    if DEMO:
        ini = time.time() - 2.2 * 3600
        ini -= ini % 3600
        return dict(disponivel=True, sessao=dict(ativa=True, inicio=ini, fim=ini + 5 * 3600, tokens=412_300,
                                                   cache=8_900_000, msgs=184), hoje=903_000, semana=4_870_000, limite=limite)
    dirs = claude_dirs()
    if not dirs:
        return dict(disponivel=False)
    cutoff = time.time() - 8 * 86400
    vivos = set()
    for d in dirs:
        for f in d.glob("**/*.jsonl"):
            try:
                st = f.stat()
            except OSError:
                continue
            if st.st_mtime < cutoff:
                continue
            vivos.add(f)
            c = _claude_cache.get(f)
            if not c or c[0] != st.st_mtime or c[1] != st.st_size:
                try:
                    _claude_cache[f] = (st.st_mtime, st.st_size, _parse_claude(f))
                except OSError:
                    continue
    for f in list(_claude_cache):
        if f not in vivos:
            del _claude_cache[f]
    seen, ents = set(), []
    for _, _, lst in _claude_cache.values():
        for e in lst:
            if e[3][0]:
                if e[3] in seen:
                    continue
                seen.add(e[3])
            ents.append(e)
    ents.sort(key=lambda e: e[0])
    # Sessões de 5 h: começam na hora cheia da primeira mensagem depois que a anterior acabou.
    ini, blk, last = None, [0, 0, 0], None
    for t, io, cache, _ in ents:
        if ini is None or t >= ini + 5 * 3600 or (last is not None and t - last >= 5 * 3600):
            ini, blk = t - (t % 3600), [0, 0, 0]
        blk[0] += io
        blk[1] += cache
        blk[2] += 1
        last = t
    now = time.time()
    ativa = ini is not None and now < ini + 5 * 3600
    meia_noite = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return dict(
        disponivel=True,
        sessao=dict(ativa=ativa, inicio=ini if ativa else None, fim=ini + 5 * 3600 if ativa else None,
                    tokens=blk[0] if ativa else 0, cache=blk[1] if ativa else 0, msgs=blk[2] if ativa else 0),
        hoje=sum(e[1] for e in ents if e[0] >= meia_noite),
        semana=sum(e[1] for e in ents if e[0] >= now - 7 * 86400),
        limite=limite,
    )



# --------------------------------------------------------------------------- FPS (PresentMon, da Intel)

_JOB = None


def job_assign(pid):
    """Prende o processo filho ao painel: se o painel fechar (mesmo à força), o Windows fecha o filho junto."""
    global _JOB
    if not IS_WIN:
        return
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = ctypes.c_void_p
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        if _JOB is None:
            class BASIC(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32),
                            ("SchedulingClass", ctypes.c_uint32)]

            class IOC(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

            class EXT(ctypes.Structure):
                _fields_ = [("Basic", BASIC), ("Io", IOC), ("ProcessMemoryLimit", ctypes.c_size_t),
                            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                            ("PeakJobMemoryUsed", ctypes.c_size_t)]

            job = k32.CreateJobObjectW(None, None)
            info = EXT()
            info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
            _JOB = job
        h = k32.OpenProcess(0x0001 | 0x0100, False, pid)  # PROCESS_TERMINATE | PROCESS_SET_QUOTA
        if h:
            k32.AssignProcessToJobObject(_JOB, h)
            k32.CloseHandle(h)
    except Exception as e:
        log("Aviso (job):", e)


def pc_ocioso_seg():
    """Há quantos segundos ninguém mexe no teclado/mouse do PC (controle de videogame/volante não conta)."""
    if DEMO:
        return int(os.environ.get("PM_DEMO_OCIOSO", "0"))
    if not IS_WIN:
        return 0
    try:
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        li = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
            return 0
        return ((ctypes.windll.kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF) // 1000
    except Exception:
        return 0


def foreground_pid():
    if not IS_WIN:
        return None
    try:
        u32 = ctypes.WinDLL("user32")
        u32.GetForegroundWindow.restype = ctypes.c_void_p
        u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        hwnd = u32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = ctypes.c_ulong(0)
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value or None
    except Exception:
        return None


class Fps:
    """Lê o tempo de cada quadro com o PresentMon (sem tocar no jogo) e calcula o FPS do programa em foco."""
    COLS = ("MsBetweenPresents", "msBetweenPresents", "FrameTime", "MsBetweenDisplayChange")

    def __init__(self):
        self.estado = "desligado"  # desligado | sem_presentmon | sem_permissao | ok | erro
        self.frames = {}  # pid -> deque[(monotonic, ms)]
        self.nomes = {}
        self.detalhe = ""
        self.proc = None

    def parar(self):
        try:
            if self.proc and self.proc.returncode is None:
                self.proc.kill()
        except Exception:
            pass

    def exe(self):
        p = CFG.get("presentmon")
        if p and Path(p).is_file():
            return Path(p)
        tools = BASE / "tools"
        cand = sorted(tools.glob("PresentMon*.exe")) if tools.is_dir() else []
        return cand[-1] if cand else None

    async def run(self):
        if DEMO:
            self.estado = "ok"
            return
        if not IS_WIN:
            return
        while True:
            if CFG.get("fps") is False:
                self.estado = "desligado"
                await asyncio.sleep(3)
                continue
            exe = self.exe()
            if not exe:
                self.estado = "sem_presentmon"
                await asyncio.sleep(30)
                continue
            erros = []
            try:
                proc = await asyncio.create_subprocess_exec(
                    str(exe), "--output_stdout", "--no_console_stats", "--stop_existing_session",
                    "--session_name", "PainelM", "--exclude", "dwm.exe",
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, creationflags=NOWIN)
                self.proc = proc
                job_assign(proc.pid)
                idx, col = None, None
                while True:
                    line = await proc.stdout.readline()
                    if not line:
                        break
                    txt = line.decode("utf-8", "ignore").strip()
                    if idx is None:
                        if txt.startswith("Application,"):
                            head = txt.split(",")
                            idx = {n: i for i, n in enumerate(head)}
                            col = next((c for c in self.COLS if c in idx), None)
                            if col is None or "ProcessID" not in idx:
                                erros.append("colunas inesperadas: " + txt[:200])
                                proc.kill()
                                break
                            self.estado = "ok"
                            log("FPS: PresentMon funcionando")
                        elif txt:
                            erros.append(txt)
                        continue
                    parts = txt.split(",")
                    try:
                        pid = int(parts[idx["ProcessID"]])
                        ms = float(parts[idx[col]])
                    except (ValueError, IndexError):
                        continue
                    if ms <= 0:
                        continue
                    dq = self.frames.get(pid)
                    if dq is None:
                        dq = self.frames[pid] = deque(maxlen=3000)
                        self.nomes[pid] = parts[idx["Application"]]
                    dq.append((time.monotonic(), ms))
                await proc.wait()
            except Exception as e:
                erros.append(repr(e))
            if CFG.get("fps") is False:
                continue
            msg = " | ".join(erros)[-400:]
            low = msg.lower()
            if any(k in low for k in ("access", "acesso", "admin", "privilege", "elevat", "permission")):
                self.estado = "sem_permissao"
            else:
                self.estado = "erro"
            self.detalhe = msg
            log("FPS: PresentMon parou:", msg or "(sem mensagem)")
            await asyncio.sleep(120)

    def snapshot(self):
        if DEMO:
            import random
            if CFG.get("fps") is False:
                return dict(estado="desligado")
            f = random.randint(138, 165)
            return dict(estado="ok", fps=f, low=f - random.randint(25, 40), app="RainbowSix")
        if self.estado != "ok":
            return dict(estado=self.estado, detalhe=self.detalhe[-160:])
        agora = time.monotonic()
        for pid in [p for p, dq in self.frames.items() if not dq or agora - dq[-1][0] > 10]:
            self.frames.pop(pid, None)
            self.nomes.pop(pid, None)
        pid = foreground_pid()
        dq = self.frames.get(pid)
        if not dq or agora - dq[-1][0] > 2:
            return dict(estado="ok", fps=None)
        soma, n, tempos, total = 0.0, 0, [], 0.0
        for _, ms in reversed(dq):
            if soma < 1000:
                soma += ms
                n += 1
            if total >= 5000:
                break
            tempos.append(ms)
            total += ms
        fps = round(n * 1000 / soma) if soma else None
        tempos.sort()
        p99 = tempos[int(len(tempos) * 0.99) - 1] if len(tempos) >= 20 else None
        return dict(estado="ok", fps=fps, low=round(1000 / p99) if p99 else None,
                    app=(self.nomes.get(pid) or "").removesuffix(".exe"))


fps = Fps()

# --------------------------------------------------------------------------- área de transferência

_clip_demo = {"texto": "Texto de exemplo que está copiado no PC"}


def clip_set(texto):
    if not IS_WIN:
        _clip_demo["texto"] = texto
        return
    u32, k32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    k32.GlobalFree.argtypes = [ctypes.c_void_p]
    u32.OpenClipboard.argtypes = [ctypes.c_void_p]
    u32.SetClipboardData.restype = ctypes.c_void_p
    u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    data = texto.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le") + b"\x00\x00"
    for _ in range(20):
        if u32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("a área de transferência do PC está ocupada, tente de novo")
    try:
        u32.EmptyClipboard()
        h = k32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
        ptr = k32.GlobalLock(h)
        ctypes.memmove(ptr, data, len(data))
        k32.GlobalUnlock(h)
        if not u32.SetClipboardData(13, h):  # CF_UNICODETEXT
            k32.GlobalFree(h)
            raise RuntimeError("não consegui copiar no PC")
    finally:
        u32.CloseClipboard()


def clip_get():
    if not IS_WIN:
        return _clip_demo["texto"]
    u32, k32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    u32.OpenClipboard.argtypes = [ctypes.c_void_p]
    u32.GetClipboardData.restype = ctypes.c_void_p
    u32.GetClipboardData.argtypes = [ctypes.c_uint]
    for _ in range(20):
        if u32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("a área de transferência do PC está ocupada, tente de novo")
    try:
        h = u32.GetClipboardData(13)
        if not h:
            return ""
        ptr = k32.GlobalLock(h)
        try:
            return ctypes.wstring_at(ptr)[:100_000] if ptr else ""
        finally:
            k32.GlobalUnlock(h)
    finally:
        u32.CloseClipboard()


# --------------------------------------------------------------------------- teclado e mouse virtual

CONTROLE = {"ativo": False, "ultimo": 0.0, "aviso": 0.0}
CONTROLE_MINUTOS = 10  # desliga sozinho depois de 10 min sem uso

if IS_WIN:
    from ctypes import wintypes as _wt

    class _KI(ctypes.Structure):
        _fields_ = [("wVk", _wt.WORD), ("wScan", _wt.WORD), ("dwFlags", _wt.DWORD), ("time", _wt.DWORD),
                    ("dwExtraInfo", ctypes.c_size_t)]

    class _MI(ctypes.Structure):
        _fields_ = [("dx", _wt.LONG), ("dy", _wt.LONG), ("mouseData", _wt.DWORD), ("dwFlags", _wt.DWORD),
                    ("time", _wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _HI(ctypes.Structure):
        _fields_ = [("uMsg", _wt.DWORD), ("wParamL", _wt.WORD), ("wParamH", _wt.WORD)]

    class _IU(ctypes.Union):
        _fields_ = [("ki", _KI), ("mi", _MI), ("hi", _HI)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", _wt.DWORD), ("u", _IU)]

    _U32 = ctypes.WinDLL("user32")
    _U32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int]
    _U32.SendInput.restype = ctypes.c_uint


def _send(items):
    if not IS_WIN or not items:
        return
    arr = (_INPUT * len(items))(*items)
    _U32.SendInput(len(items), arr, ctypes.sizeof(_INPUT))


def _mouse(dx=0, dy=0, data=0, flags=0):
    i = _INPUT(type=0)
    i.u.mi = _MI(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
    return i


def _key(vk=0, scan=0, flags=0):
    i = _INPUT(type=1)
    i.u.ki = _KI(vk, scan, flags, 0, 0)
    return i


def mouse_move(dx, dy):
    dx, dy = max(-500, min(500, int(dx))), max(-500, min(500, int(dy)))
    if IS_WIN:
        _send([_mouse(dx, dy, 0, 0x0001)])


BOTOES = {"l": (0x0002, 0x0004), "r": (0x0008, 0x0010), "m": (0x0020, 0x0040)}


def mouse_btn(b, acao):
    down, up = BOTOES.get(b, BOTOES["l"])
    if not IS_WIN:
        log("mouse (simulado):", b, acao)
        return
    if acao == "down":
        _send([_mouse(flags=down)])
    elif acao == "up":
        _send([_mouse(flags=up)])
    else:
        _send([_mouse(flags=down), _mouse(flags=up)])


def mouse_wheel(dy=0, dx=0):
    if not IS_WIN:
        return
    itens = []
    if dy:
        itens.append(_mouse(data=max(-1200, min(1200, int(-dy))), flags=0x0800))  # roda vertical
    if dx:
        itens.append(_mouse(data=max(-1200, min(1200, int(dx))), flags=0x1000))  # roda horizontal
    _send(itens)


def type_text(texto, backspaces=0):
    texto = str(texto or "")[:2000]
    backspaces = max(0, min(200, int(backspaces or 0)))
    if not IS_WIN:
        log(f"teclado (simulado): {backspaces}x apagar + {texto!r}")
        return
    itens = []
    for _ in range(backspaces):
        itens += [_key(0x08), _key(0x08, flags=0x0002)]
    for ch in texto:
        if ch == "\n":
            itens += [_key(0x0D), _key(0x0D, flags=0x0002)]
            continue
        u = ch.encode("utf-16-le")
        for k in range(0, len(u), 2):
            code = int.from_bytes(u[k:k + 2], "little")
            itens += [_key(0, code, 0x0004), _key(0, code, 0x0004 | 0x0002)]  # KEYEVENTF_UNICODE
    _send(itens)


# --------------------------------------------------------------------------- arquivos recebidos do celular

def pasta_recebidos():
    p = CFG.get("pasta_recebidos")
    return Path(p) if p else Path.home() / "Downloads" / "PainelM"


RESERVADOS = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def nome_seguro(nome):
    nome = Path(str(nome or "").replace("\\", "/")).name
    nome = "".join("_" if c in '<>:"/\\|?*' or ord(c) < 32 else c for c in nome).strip(" .")
    if not nome:
        nome = "arquivo"
    base, ext = os.path.splitext(nome)
    if base.lower() in RESERVADOS:
        base = "_" + base
    return base[:150] + ext[:20]


def destino_livre(pasta, nome):
    alvo = pasta / nome
    base, ext = os.path.splitext(nome)
    n = 1
    while alvo.exists() or alvo.with_name(alvo.name + ".parcial").exists():
        alvo = pasta / f"{base} ({n}){ext}"
        n += 1
    return alvo


async def upload(req):
    if not _chave_ok(req):
        return web.json_response({"erro": "chave inválida"}, status=401)
    limite = int(CFG.get("limite_arquivo_mb") or 4096) * 1024 * 1024
    pasta = pasta_recebidos()
    pasta.mkdir(parents=True, exist_ok=True)
    salvos = []
    reader = await req.multipart()
    while True:
        part = await reader.next()
        if part is None:
            break
        if part.name != "f" or not part.filename:
            continue
        dest = destino_livre(pasta, nome_seguro(part.filename))
        tmp = dest.with_name(dest.name + ".parcial")
        tam = 0
        try:
            with open(tmp, "wb") as f:
                while True:
                    chunk = await part.read_chunk(1 << 20)
                    if not chunk:
                        break
                    tam += len(chunk)
                    if tam > limite:
                        raise ValueError(f"arquivo maior que {limite // 1048576} MB")
                    f.write(chunk)
            tmp.replace(dest)
        except Exception as e:
            try:
                tmp.unlink()
            except OSError:
                pass
            return web.json_response({"erro": str(e)[:200]}, status=400)
        salvos.append(dest.name)
        log(f"Arquivo recebido: {dest} ({tam // 1024} KB)")
    return web.json_response({"ok": True, "salvos": salvos, "pasta": str(pasta)})


def abrir_pasta_recebidos():
    pasta = pasta_recebidos()
    pasta.mkdir(parents=True, exist_ok=True)
    if IS_WIN:
        os.startfile(str(pasta))
    else:
        log("abrir pasta (simulado):", pasta)




# --------------------------------------------------------------------------- arquivos do PC para o celular

EXT_FOTO = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}


def pasta_para_celular():
    return pasta_recebidos() / "Para o celular"


def lista_para_celular():
    pasta = pasta_para_celular()
    itens = []
    try:
        for e in os.scandir(pasta):
            if not e.is_file() or e.name.startswith(".") or e.name.endswith((".parcial", ".tmp")) or e.name.lower() == "desktop.ini":
                continue
            st = e.stat()
            itens.append({"nome": e.name, "tamanho": st.st_size, "data": st.st_mtime,
                          "foto": os.path.splitext(e.name)[1].lower() in EXT_FOTO})
    except OSError:
        pass
    itens.sort(key=lambda x: x["data"], reverse=True)
    return itens[:300]


def arquivo_da_pasta(nome):
    """Só deixa pegar arquivos que estão direto na pasta "Para o celular" (nada fora dela)."""
    nome = str(nome or "")
    pasta = pasta_para_celular().resolve()
    alvo = (pasta / nome).resolve()
    if not nome or Path(nome).name != nome or alvo.parent != pasta or not alvo.is_file():
        raise web.HTTPNotFound(text="Arquivo não encontrado (talvez já tenha sido apagado).")
    return alvo


def _chave_ok(req):
    return quem(req.query.get("k", ""), is_local(req)) is not None


async def baixar(req):
    if not _chave_ok(req):
        raise web.HTTPForbidden(text="chave inválida")
    alvo = arquivo_da_pasta(req.query.get("nome"))
    from urllib.parse import quote
    modo = "inline" if req.query.get("ver") else "attachment"
    return web.FileResponse(alvo, headers={"Content-Disposition": f"{modo}; filename*=UTF-8''{quote(alvo.name)}",
                                           "Cache-Control": "no-store"})


def _miniatura(alvo):
    from PIL import Image, ImageOps
    import io
    with Image.open(alvo) as im:
        im = ImageOps.exif_transpose(im)
        im.thumbnail((240, 240))
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        b = io.BytesIO()
        im.save(b, "JPEG", quality=75)
        return b.getvalue()


async def miniatura(req):
    if not _chave_ok(req):
        raise web.HTTPForbidden(text="chave inválida")
    alvo = arquivo_da_pasta(req.query.get("nome"))
    try:
        dados = await asyncio.get_running_loop().run_in_executor(POOL, _miniatura, alvo)
    except Exception:
        raise web.HTTPNotFound(text="sem miniatura")
    return web.Response(body=dados, content_type="image/jpeg", headers={"Cache-Control": "max-age=300"})


def para_lixeira(alvo):
    """Manda para a Lixeira do Windows (dá para recuperar), em vez de apagar de vez."""
    if not IS_WIN:
        alvo.unlink()
        return
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    op = SHFILEOPSTRUCTW(None, 3, str(alvo) + "\0", None, 0x40 | 0x10 | 0x04 | 0x400, False, None, None)
    if ctypes.WinDLL("shell32").SHFileOperationW(ctypes.byref(op)) != 0 or alvo.exists():
        raise RuntimeError("não consegui mandar para a Lixeira")


def abrir_pasta_celular():
    pasta = pasta_para_celular()
    pasta.mkdir(parents=True, exist_ok=True)
    if IS_WIN:
        os.startfile(str(pasta))
    else:
        log("abrir pasta (simulado):", pasta)


def garantir_enviar_para():
    """Cria o item "Enviar para → PainelM (celular)" do botão direito do Windows, se ainda não existir."""
    if not IS_WIN or DEMO:
        return
    try:
        pasta_para_celular().mkdir(parents=True, exist_ok=True)
        sendto = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "SendTo"
        lnk = sendto / "PainelM (celular).lnk"
        if sendto.is_dir() and not lnk.exists():
            criar_atalho_windows(lnk, pythonw(), f'"{BASE / "enviar_para.py"}"', BASE, WEB / "assets" / "icon.ico")
            log('Criado o "Enviar para → PainelM (celular)"')
        menu = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "PainelM - Atalhos.lnk"
        if menu.parent.is_dir() and not menu.exists():
            criar_atalho_windows(menu, pythonw(), f'"{BASE / "agent.py"}" --editor', BASE, WEB / "assets" / "icon.ico")
            log('Criado "PainelM - Atalhos" no menu Iniciar')
    except Exception as e:
        log("Enviar para:", e)


# --------------------------------------------------------------------------- HWiNFO (opcional): temperatura do processador e mais sensores

class HWiNFO:
    """Lê a "memória compartilhada" do HWiNFO quando ele está aberto com Shared Memory Support ligado.
    O PainelM só lê; não instala nada nem abre o HWiNFO."""
    NOMES = ("Global\\HWiNFO_SENS_SM2", "HWiNFO_SENS_SM2")
    MAGIC_OK, MAGIC_MORTO = 0x53695748, 0x44414544   # "HWiS" e "DEAD"
    TIPOS = {1: "temp", 3: "fan", 5: "power"}
    UN = {"temp": "°C", "fan": "RPM", "power": "W"}
    CPU_TEMP = ("cpu (tctl/tdie)", "cpu die (average)", "cpu package", "cpu ccd1 (tdie)", "core max", "cpu")

    def __init__(self):
        self.estado = "desligado"

    @staticmethod
    def analisar(buf):
        """Bytes da memória compartilhada -> (estado, idade em segundos, sensores, temperatura da CPU, watts da CPU)."""
        import struct
        if len(buf) < 44:
            return "fechado", None, [], None, None
        magic, _v1, _v2, ultimo, s_off, s_tam, s_n, e_off, e_tam, e_n = struct.unpack_from("<IIIqIIIIII", buf, 0)
        if magic == HWiNFO.MAGIC_MORTO:
            return "parado", None, [], None, None
        if magic != HWiNFO.MAGIC_OK or s_tam < 264 or e_tam < 316:
            return "fechado", None, [], None, None
        txt = lambda b: b.split(b"\0", 1)[0].decode("latin-1", "ignore").strip()
        nomes = []
        for i in range(min(s_n, 256)):
            o = s_off + i * s_tam
            if o + 264 > len(buf):
                break
            nomes.append(txt(buf[o + 136:o + 264]) or txt(buf[o + 8:o + 136]))
        sensores, temps, cpu_w = [], {}, None
        for i in range(min(e_n, 4096)):
            o = e_off + i * e_tam
            if o + 316 > len(buf):
                break
            tipo, idx, _id = struct.unpack_from("<III", buf, o)
            rotulo = txt(buf[o + 140:o + 268]) or txt(buf[o + 12:o + 140])
            valor = struct.unpack_from("<d", buf, o + 284)[0]
            g = HWiNFO.TIPOS.get(tipo)
            if not g or valor != valor:   # ignora outros tipos e NaN
                continue
            dono = nomes[idx] if idx < len(nomes) else "HWiNFO"
            if g == "temp" and 0 < valor < 150:
                temps.setdefault(rotulo.lower(), valor)
            if g == "power" and rotulo.lower() in ("cpu package power", "cpu ppt"):
                cpu_w = cpu_w if cpu_w is not None else valor
            if len(sensores) < 80 and (g != "temp" or 0 < valor < 150):
                sensores.append(dict(hw="HWiNFO · " + dono, g=g, nome=rotulo, v=round(valor, 1), un=HWiNFO.UN[g]))
        cpu_t = next((temps[k] for k in HWiNFO.CPU_TEMP if k in temps), None)
        if cpu_t is None:
            cpu_t = next((v for k, v in temps.items() if k.startswith("cpu")), None)
        idade = max(0, time.time() - ultimo) if ultimo > 0 else None
        return "ok", idade, sensores, cpu_t, cpu_w

    def _ler_memoria(self):
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.OpenFileMappingW.restype = wintypes.HANDLE
        k32.MapViewOfFile.restype = ctypes.c_void_p
        k32.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
        k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

        class MBI(ctypes.Structure):
            _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p), ("AllocationProtect", wintypes.DWORD),
                        ("PartitionId", wintypes.WORD), ("RegionSize", ctypes.c_size_t), ("State", wintypes.DWORD),
                        ("Protect", wintypes.DWORD), ("Type", wintypes.DWORD)]
        k32.VirtualQuery.argtypes = [ctypes.c_void_p, ctypes.POINTER(MBI), ctypes.c_size_t]
        for nome in self.NOMES:
            h = k32.OpenFileMappingW(0x0004, False, nome)   # FILE_MAP_READ
            if h:
                break
        else:
            return b""
        try:
            p = k32.MapViewOfFile(h, 0x0004, 0, 0, 0)
            if not p:
                return b""
            try:
                mbi = MBI()
                k32.VirtualQuery(p, ctypes.byref(mbi), ctypes.sizeof(mbi))
                total = min(int(mbi.RegionSize), 8 * 1024 * 1024)   # nunca lê além do que foi mapeado
                return ctypes.string_at(p, total)
            finally:
                k32.UnmapViewOfFile(p)
        finally:
            k32.CloseHandle(h)

    def ler(self):
        if CFG.get("hwinfo") is not True:
            self.estado = "desligado"
            return {"estado": "desligado"}
        if DEMO:
            import random
            self.estado = "ok"
            return {"estado": "ok", "cpu_temp": random.randint(52, 78), "cpu_watts": random.randint(30, 88),
                    "sensores": [dict(hw="HWiNFO · CPU [#0]: AMD Ryzen 5 9600X", g="temp", nome="CPU (Tctl/Tdie)", v=random.randint(52, 78), un="°C"),
                                 dict(hw="HWiNFO · Placa-mãe", g="fan", nome="CPU", v=1210, un="RPM")]}
        if not IS_WIN:
            return {"estado": "fechado"}
        try:
            estado, idade, sensores, cpu_t, cpu_w = self.analisar(self._ler_memoria())
        except Exception as e:
            log("HWiNFO: erro ao ler:", repr(e))
            estado, idade, sensores, cpu_t, cpu_w = "fechado", None, [], None, None
        if estado == "ok" and idade is not None and idade > 30:
            estado = "parado"   # parou de atualizar (ex.: o limite de 12 h da versão grátis)
        self.estado = estado
        if estado != "ok":
            return {"estado": estado}
        return {"estado": "ok", "cpu_temp": cpu_t, "cpu_watts": cpu_w, "sensores": sensores}


hwinfo = HWiNFO()


# --------------------------------------------------------------------------- placa AMD: temperaturas direto do driver

class AmdDriver:
    """Temperatura, hotspot, ventoinha e consumo da placa AMD, lidos do próprio driver (biblioteca ADL).
    A leitura roda num processo separado (amd_gpu.py): se o driver recusar algo, só ele fecha."""

    def __init__(self):
        self.estado = "desligado"   # desligado | iniciando | ok | sem_amd | sem_suporte | erro
        self.detalhe = ""
        self.dados = {}
        self.quando = 0.0
        self.proc = None

    def parar(self):
        try:
            if self.proc and self.proc.returncode is None:
                self.proc.kill()
        except Exception:
            pass

    def snapshot(self):
        if CFG.get("amd_driver") is False:
            return {"estado": "desligado"}
        if DEMO:
            import random
            return {"estado": "ok", "nome": "AMD Radeon RX 7900 XT", "temp": random.randint(48, 62), "hotspot": random.randint(52, 75),
                    "mem_temp": 50, "fan_rpm": 0, "watts": random.randint(21, 140), "uso": random.randint(4, 60)}
        if self.estado == "ok" and time.time() - self.quando > 8:
            return {"estado": "erro", "detalhe": "sem resposta do driver"}
        return {"estado": self.estado, "detalhe": self.detalhe, **(self.dados if self.estado == "ok" else {})}

    async def run(self):
        if DEMO or not IS_WIN:
            return
        falhas = 0
        while True:
            if CFG.get("amd_driver") is False:
                self.estado = "desligado"
                await asyncio.sleep(3)
                continue
            self.estado = "iniciando"
            final = None
            try:
                py = Path(sys.executable).with_name("python.exe")  # python.exe (não pythonw) para a saída funcionar
                proc = await asyncio.create_subprocess_exec(
                    str(py if py.exists() else sys.executable), str(BASE / "amd_gpu.py"), stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL, creationflags=NOWIN, cwd=str(BASE))
                self.proc = proc
                job_assign(proc.pid)
                while True:
                    linha = await proc.stdout.readline()
                    if not linha:
                        break
                    try:
                        d = json.loads(linha.decode("utf-8", "ignore"))
                    except ValueError:
                        continue
                    final = d.get("estado")
                    if final == "ok":
                        falhas = 0
                        self.estado, self.detalhe, self.quando = "ok", "", time.time()
                        self.dados = {k: v for k, v in d.items() if k != "estado"}
                    else:
                        self.estado, self.detalhe = final or "erro", str(d.get("detalhe") or "")
                await proc.wait()
            except Exception as e:
                self.estado, self.detalhe = "erro", repr(e)[:160]
            if CFG.get("amd_driver") is False:
                continue
            if final in ("sem_amd", "sem_suporte"):
                log("Placa AMD:", final)
                await asyncio.sleep(3600)  # não tem o que ler: tenta de novo daqui a 1 hora
                continue
            falhas += 1
            if self.estado == "ok":
                self.estado, self.detalhe = "erro", "a leitura do driver fechou"
            log(f"Placa AMD: leitura parou ({self.detalhe or 'sem mensagem'}); tentativa {falhas}")
            await asyncio.sleep(min(300, 5 * 2 ** min(falhas, 6)))


amd = AmdDriver()


def juntar_amd(a, gpus, sens):
    """Completa a placa de vídeo com o que o driver da AMD informa (temperatura, hotspot, ventoinha, consumo)."""
    if not a or a.get("estado") != "ok":
        return gpus, sens
    if gpus:
        g = dict(gpus[0])
        for k in ("temp", "watts", "uso", "clock", "fan"):
            if g.get(k) is None and a.get(k) is not None:
                g[k] = a[k]
        g["hotspot"], g["fan_rpm"], g["mem_temp"] = a.get("hotspot"), a.get("fan_rpm"), a.get("mem_temp")
        if a.get("nome") and (not g.get("nome") or g["nome"] == "Placa de vídeo"):
            g["nome"] = a["nome"]
        gpus = [g] + list(gpus[1:])
    else:
        gpus = [dict(nome=a.get("nome") or "AMD Radeon", uso=a.get("uso"), temp=a.get("temp"), watts=a.get("watts"),
                     mem_usada=None, mem_total=None, fan=a.get("fan"), clock=a.get("clock"), hotspot=a.get("hotspot"),
                     fan_rpm=a.get("fan_rpm"), mem_temp=a.get("mem_temp"))]
    extra = []
    for k, nome, g, un in (("temp", "GPU", "temp", "°C"), ("hotspot", "GPU hotspot", "temp", "°C"),
                           ("mem_temp", "Memória da GPU", "temp", "°C"), ("fan_rpm", "Ventoinha da GPU", "fan", "RPM"),
                           ("watts", "GPU", "power", "W"), ("cpu_temp", "Processador (CPU)", "temp", "°C"),
                           ("cpu_watts", "Processador (CPU)", "power", "W"),
                           ("igpu_temp", "Gráfico integrado (dentro do processador)", "temp", "°C")):
        if a.get(k) is not None:
            extra.append(dict(hw=a.get("nome") or "AMD", g=g, nome=nome, v=a[k], un=un))
    return gpus, list(sens) + extra


# --------------------------------------------------------------------------- criar atalhos: janelas do Windows e gravar teclas

def _powershell_sta(script, timeout=600):
    """Roda um trecho de PowerShell que abre janela do Windows (precisa de modo STA) e devolve o texto."""
    r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command",
                        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script],
                       capture_output=True, timeout=timeout, creationflags=NOWIN)
    return r.stdout.decode("utf-8", "ignore").strip()


def escolher_arquivo():
    if DEMO or not IS_WIN:
        return "C:\\Jogos\\Exemplo\\jogo.exe"
    ini = str(Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return _powershell_sta(
        "Add-Type -AssemblyName System.Windows.Forms; $d=New-Object System.Windows.Forms.OpenFileDialog; "
        "$d.Title='PainelM: escolha o programa ou jogo'; "
        "$d.Filter='Programas, jogos e atalhos|*.exe;*.lnk;*.url;*.bat;*.cmd|Todos os arquivos|*.*'; "
        f"$d.InitialDirectory='{ini}'; $d.DereferenceLinks=$false; "
        "$f=New-Object System.Windows.Forms.Form -Property @{TopMost=$true}; "
        "if($d.ShowDialog($f) -eq 'OK'){ $d.FileName }")


def escolher_pasta():
    if DEMO or not IS_WIN:
        return "C:\\Users\\Exemplo\\Documents\\Projetos"
    return _powershell_sta(
        "Add-Type -AssemblyName System.Windows.Forms; $d=New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$d.Description='PainelM: escolha a pasta'; $d.ShowNewFolderButton=$false; "
        "$f=New-Object System.Windows.Forms.Form -Property @{TopMost=$true}; "
        "if($d.ShowDialog($f) -eq 'OK'){ $d.SelectedPath }")


_PASTAS_CACHE = {}


def pastas_rapidas():
    if _PASTAS_CACHE:
        return _PASTAS_CACHE["lista"]
    nomes = [("Área de trabalho", "🖥️", "Desktop"), ("Documentos", "📄", "MyDocuments"), ("Downloads", "⬇️", "downloads"),
             ("Imagens", "🖼️", "MyPictures"), ("Vídeos", "🎬", "MyVideos"), ("Músicas", "🎵", "MyMusic")]
    caminhos = {}
    if IS_WIN and not DEMO:
        ps = ("$o=@{}; foreach($n in 'Desktop','MyDocuments','MyPictures','MyVideos','MyMusic'){ $o[$n]=[Environment]::GetFolderPath($n) }; "
              "try { $o['downloads']=(New-Object -ComObject Shell.Application).NameSpace('shell:Downloads').Self.Path } catch {}; "
              "$o | ConvertTo-Json -Compress")
        try:
            caminhos = json.loads(_powershell_sta(ps, 30) or "{}")
        except (ValueError, subprocess.SubprocessError, OSError):
            caminhos = {}
    else:
        h = Path.home()
        caminhos = {"Desktop": h / "Desktop", "MyDocuments": h / "Documents", "downloads": h / "Downloads",
                    "MyPictures": h / "Pictures", "MyVideos": h / "Videos", "MyMusic": h / "Music"}
    lista = [{"nome": n, "icone": i, "valor": str(caminhos[k])} for n, i, k in nomes if caminhos.get(k)]
    lista.append({"nome": "Para o celular", "icone": "📱", "valor": str(pasta_para_celular())})
    _PASTAS_CACHE["lista"] = lista
    return lista


NOME_VK = {v: k for k, v in VK.items() if k in (
    "tab", "esc", "enter", "space", "backspace", "delete", "insert", "up", "down", "left", "right", "home", "end",
    "pgup", "pgdn", "printscreen", "capslock", "volup", "voldown", "volmute", "playpause", "nexttrack", "prevtrack", "stop")}
MOD_VK = {0xA2: "ctrl", 0xA3: "rctrl", 0xA4: "alt", 0xA5: "ralt", 0xA0: "shift", 0xA1: "rshift", 0x5B: "win", 0x5C: "win"}
ORDEM_MOD = ["ctrl", "rctrl", "shift", "rshift", "alt", "ralt", "win"]


def gravar_teclas(segundos=10):
    """Espera você apertar uma combinação no teclado do PC e devolve, ex.: "rctrl+ralt+m".
    Só observa durante esses segundos, e só quando você pede."""
    if DEMO or not IS_WIN:
        time.sleep(1)
        return "rctrl+ralt+m"
    u32 = ctypes.windll.user32
    candidatos = [vk for vk in range(0x08, 0xFF) if vk not in (0x10, 0x11, 0x12, 0x15, 0x19, 0xE5) and not 0x01 <= vk <= 0x06]
    fim = time.time() + segundos
    maior, apertou = set(), False
    for vk in candidatos:  # limpa o estado "foi apertada desde a última vez"
        u32.GetAsyncKeyState(vk)
    while time.time() < fim:
        agora = {vk for vk in candidatos if u32.GetAsyncKeyState(vk) & 0x8000}
        if agora:
            apertou = True
            if len(agora) >= len(maior):
                maior = agora
        elif apertou:
            break
        time.sleep(0.015)
    if not maior:
        return ""
    mods = sorted({MOD_VK[vk] for vk in maior if vk in MOD_VK}, key=ORDEM_MOD.index)
    outras = []
    for vk in maior:
        if vk in MOD_VK:
            continue
        if 0x41 <= vk <= 0x5A or 0x30 <= vk <= 0x39:
            outras.append(chr(vk).lower())
        elif 0x70 <= vk <= 0x87:
            outras.append(f"f{vk - 0x6F}")
        elif vk in NOME_VK:
            outras.append(NOME_VK[vk])
    return "+".join(mods + outras[:2])

# --------------------------------------------------------------------------- segurança: um acesso por aparelho, PIN, confirmação no PC

APARELHO_DIAS = 30      # aparelho "sempre" não expira; os temporários duram ACESSO_TEMP_HORAS (ou até o PainelM desligar)
ACESSO_TEMP_HORAS = 12
PIN_MINUTOS = 5         # depois de digitar o PIN, ele vale por esse tempo naquele aparelho
PIN_OK = {}             # id do aparelho -> até quando o PIN vale
PIN_ERROS = {"n": 0, "bloqueado_ate": 0.0}
PEDIDOS = {}            # pareamentos esperando a confirmação no PC
CONVITE = {"valor": "", "criado": 0.0}   # o QR code leva um convite de uso único (não a chave)


def _hash(t):
    return hashlib.sha256(str(t).encode()).hexdigest()


def lista_aparelhos():
    return CFG.setdefault("aparelhos", [])


def quem(chave, local):
    """'pc' para o próprio PC, o aparelho (dict) dono da chave, ou None."""
    if not chave:
        return None
    if local and secrets.compare_digest(chave, CFG["token"]):
        return "pc"
    h = _hash(chave)
    for d in lista_aparelhos():
        if secrets.compare_digest(h, d.get("hash", "")):
            if d.get("tipo") == "temporario" and (d.get("expira") or 0) < time.time():
                return None
            return d
    return None


def nome_do_aparelho(ua):
    ua = ua or ""
    nome = "Aparelho"
    m = re.search(r"Android [\d.]+; ([^;)]+?)(?: Build|\))", ua)
    if m and m.group(1).strip() not in ("K", "wv"):
        nome = m.group(1).strip()
    elif "Android" in ua:
        nome = "Android"
    elif "iPhone" in ua:
        nome = "iPhone"
    elif "iPad" in ua:
        nome = "iPad"
    elif "Windows" in ua:
        nome = "PC com Windows"
    elif "Mac OS" in ua:
        nome = "Mac"
    nav = next((n for k, n in (("Edg/", "Edge"), ("SamsungBrowser", "Samsung"), ("Firefox", "Firefox"),
                               ("Chrome", "Chrome"), ("Safari", "Safari")) if k in ua), "")
    return (nome + (f" · {nav}" if nav else ""))[:40]


def convite_atual():
    if not CONVITE["valor"] or time.time() - CONVITE["criado"] > CODIGO_MINUTOS * 60:
        CONVITE["valor"], CONVITE["criado"] = secrets.token_urlsafe(12), time.time()
    return CONVITE["valor"]


def link_qr():
    return f"{url_simples()}/?c={convite_atual()}"


def aparelho_online(aid):
    return any(getattr(c, "_pm_dev", None) == aid for c in CLIENTS)


def aparelhos_para_tela():
    return [dict(id=d["id"], nome=d.get("nome") or "Aparelho", criado=d.get("criado"), visto=d.get("visto"), ip=d.get("ip") or "",
                 tipo=d.get("tipo") or "sempre", expira=d.get("expira"),
                 online=aparelho_online(d["id"])) for d in sorted(lista_aparelhos(), key=lambda d: -(d.get("visto") or 0))]


def limpar_aparelhos_velhos(ao_ligar=False):
    """Tira os acessos temporários vencidos (todos, quando o PainelM liga). Acesso "sempre" não vence."""
    agora = time.time()
    velhos = [d for d in lista_aparelhos() if d.get("tipo") == "temporario"
              and (ao_ligar or (d.get("expira") or 0) < agora)]
    if velhos:
        CFG["aparelhos"] = [d for d in lista_aparelhos() if d not in velhos]
        save_cfg(CFG)
        log("Acesso temporário encerrado:", ", ".join(d.get("nome", "?") for d in velhos))


async def broadcast_pc(msg):
    """Só para as janelas abertas no próprio PC (a lista de aparelhos não aparece nos celulares)."""
    for c in list(CLIENTS):
        if getattr(c, "_pm_dev", None) == "pc":
            try:
                await c.send_json(msg)
            except Exception:
                pass


def so_no_pc(ws):
    if getattr(ws, "_pm_dev", None) != "pc":
        raise RuntimeError("Por segurança, isso só dá para fazer no PC (ícone perto do relógio → Aparelhos e segurança).")


async def desconectar_aparelho(aid, motivo="removido"):
    for c in list(CLIENTS):
        if aid is None or getattr(c, "_pm_dev", None) == aid:
            try:
                await c.send_json({"t": "auth", "motivo": motivo})
                await c.close()
            except Exception:
                pass


def avisar_pc(texto, titulo="PainelM"):
    """Balão perto do relógio do PC."""
    if TRAY["icon"] is None:
        log("aviso:", titulo, "-", texto)
        return
    try:
        TRAY["icon"].notify(texto, titulo)
    except Exception:
        pass


_PS_PERMITIR = r"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()
$f = New-Object System.Windows.Forms.Form
$f.Text = 'PainelM - novo aparelho'
$f.TopMost = $true
$f.StartPosition = 'CenterScreen'
$f.FormBorderStyle = 'FixedDialog'
$f.MaximizeBox = $false
$f.MinimizeBox = $false
$f.ShowInTaskbar = $true
$f.Font = New-Object System.Drawing.Font('Segoe UI', 10)
$f.ClientSize = New-Object System.Drawing.Size(500, 250)
$l = New-Object System.Windows.Forms.Label
$l.Text = "Um aparelho quer se conectar ao PainelM:`r`n`r`n      $env:PM_NOME`r`n      endereço $env:PM_IP`r`n`r`nSempre: ele entra sozinho daqui pra frente.`r`nSó desta vez: o acesso acaba em $env:PM_HORAS horas ou quando o PainelM desligar.`r`nSe não foi você agora, clique em Não permitir."
$l.SetBounds(16, 12, 470, 160)
$f.Controls.Add($l)
$b1 = New-Object System.Windows.Forms.Button
$b1.Text = 'Permitir sempre'; $b1.SetBounds(16, 190, 150, 42); $b1.DialogResult = 'Yes'
$b2 = New-Object System.Windows.Forms.Button
$b2.Text = 'Só desta vez'; $b2.SetBounds(176, 190, 150, 42); $b2.DialogResult = 'No'
$b3 = New-Object System.Windows.Forms.Button
$b3.Text = 'Não permitir'; $b3.SetBounds(336, 190, 150, 42); $b3.DialogResult = 'Cancel'
$f.Controls.AddRange(@($b1, $b2, $b3))
$f.CancelButton = $b3
$t = New-Object System.Windows.Forms.Timer
$t.Interval = 90000
$t.Add_Tick({ $f.Close() })
$t.Start()
$f.Add_Shown({ $f.Activate(); $b3.Focus() })
$r = $f.ShowDialog()
if ($r -eq 'Yes') { exit 11 } elseif ($r -eq 'No') { exit 12 } else { exit 10 }
"""


def _caixa_permitir(nome, ip):
    """Janela no PC: Permitir sempre / Só desta vez / Não permitir. Fecha sozinha (negando) depois de 90 segundos.
    Devolve "sempre", "temporario" ou None."""
    if DEMO or not IS_WIN:
        log(f"(simulado) aparelho permitido: {nome} {ip}")
        return "sempre"
    import base64
    env = dict(os.environ, PM_NOME=nome, PM_IP=str(ip), PM_HORAS=str(ACESSO_TEMP_HORAS))
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-EncodedCommand",
                            base64.b64encode(_PS_PERMITIR.encode("utf-16-le")).decode()],
                           env=env, timeout=120, creationflags=NOWIN, capture_output=True)
        if r.returncode in (10, 11, 12):
            return {11: "sempre", 12: "temporario"}.get(r.returncode)
        log("Janela de permitir falhou (código", r.returncode, "); usando a janela simples")
    except Exception as e:
        log("Janela de permitir falhou:", repr(e), "; usando a janela simples")
    from ctypes import wintypes
    txt = (f"Um aparelho quer se conectar ao PainelM:\n\n    {nome}\n    endereço {ip}\n\n"
           "Permitir sempre?\n\nSe não foi você que digitou o código ou leu o QR code agora, clique em Não.")
    flags = 0x4 | 0x20 | 0x40000 | 0x10000 | 0x1000
    u = ctypes.windll.user32
    try:
        f = u.MessageBoxTimeoutW
        f.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT, wintypes.WORD, wintypes.DWORD]
        f.restype = ctypes.c_int
        resp = f(None, txt, "PainelM · novo aparelho", flags, 0, 90_000)
    except AttributeError:
        resp = u.MessageBoxW(None, txt, "PainelM · novo aparelho", flags)
    return "sempre" if resp == 6 else None


async def confirmar_pareamento(pid):
    p = PEDIDOS.get(pid)
    if not p:
        return
    tipo = "sempre" if p["local"] else await asyncio.get_running_loop().run_in_executor(None, _caixa_permitir, p["nome"], p["ip"])
    if pid not in PEDIDOS:
        return
    if not tipo:
        p["estado"] = "negado"
        log("Pareamento negado no PC:", p["nome"], p["ip"])
        return
    chave = secrets.token_urlsafe(24)
    agora = time.time()
    novo = {"id": secrets.token_hex(4), "hash": _hash(chave), "nome": p["nome"], "criado": agora, "visto": agora,
            "ip": p["ip"], "tipo": tipo}
    if tipo == "temporario":
        novo["expira"] = agora + ACESSO_TEMP_HORAS * 3600
    lista_aparelhos().append(novo)
    save_cfg(CFG)
    p["estado"], p["token"] = "ok", chave
    log("Aparelho novo permitido:", p["nome"], p["ip"], "·", tipo)
    await broadcast_pc({"t": "aparelhos", "lista": aparelhos_para_tela()})


def _este_aparelho(dev):
    d = next((x for x in lista_aparelhos() if x["id"] == dev), None)
    if not d:
        return {}
    return {"nome": d.get("nome"), "tipo": d.get("tipo") or "sempre", "expira": d.get("expira")}


def pin_definido():
    return bool(CFG.get("pin"))


def _pin_gerar(pin):
    sal = secrets.token_bytes(16)
    return sal.hex() + "$" + hashlib.pbkdf2_hmac("sha256", pin.encode(), sal, 200_000).hex()


def _pin_confere(pin):
    try:
        sal, h = CFG["pin"].split("$")
        return secrets.compare_digest(hashlib.pbkdf2_hmac("sha256", str(pin).encode(), bytes.fromhex(sal), 200_000).hex(), h)
    except Exception:
        return False


def acao_perigosa(m):
    a = m.get("a")
    if a == "energia":
        return m.get("cmd") in ("sleep", "restart", "shutdown")
    if a in ("controle", "macro_liberar"):
        return bool(m.get("ativo"))
    return a in ("matar", "apagar_pc", "desligar_painel", "atualizar_agora")


def precisa_pin(ws, m):
    dev = getattr(ws, "_pm_dev", None)
    return pin_definido() and dev != "pc" and acao_perigosa(m) and PIN_OK.get(dev, 0) < time.time()


async def conferir_pin(ws, pin):
    """True se o PIN está certo (e libera o aparelho por alguns minutos)."""
    agora = time.time()
    if PIN_ERROS["bloqueado_ate"] > agora:
        raise RuntimeError(f"PIN bloqueado por erros. Espere {int(PIN_ERROS['bloqueado_ate'] - agora) // 60 + 1} min.")
    ok = await asyncio.get_running_loop().run_in_executor(POOL, _pin_confere, str(pin or ""))
    if ok:
        PIN_ERROS["n"] = 0
        PIN_OK[getattr(ws, "_pm_dev", None)] = agora + PIN_MINUTOS * 60
        return True
    PIN_ERROS["n"] += 1
    if PIN_ERROS["n"] >= 5:
        PIN_ERROS["n"], PIN_ERROS["bloqueado_ate"] = 0, agora + 300
        log("PIN errado 5 vezes: bloqueado por 5 minutos")
        avisar_pc("Alguém errou o PIN do PainelM 5 vezes. Ele ficou bloqueado por 5 minutos.", "PainelM · segurança")
    return False


# --------------------------------------------------------------------------- registro de bordo (últimos 30 minutos)

BORDO_DIR = RAIZ / "Registros de bordo"
BORDO_ATUAL = BASE / "bordo_atual.json"
BORDO_COLUNAS = [("hora", "Hora"), ("cpu", "CPU uso %"), ("cpu_temp", "CPU °C"), ("gpu", "GPU uso %"), ("gpu_temp", "GPU °C"),
                 ("hotspot", "GPU hotspot °C"), ("mem_temp", "Memória GPU °C"), ("watts", "GPU W"), ("fan_rpm", "Ventoinha GPU RPM"),
                 ("clock", "GPU MHz"), ("ram", "RAM %"), ("fps", "FPS"), ("jogo", "Jogo")]
LIMITES_CRITICOS = {"gpu_temp": 95, "hotspot": 105, "cpu_temp": 95}


class Bordo:
    """Guarda 30 minutos de temperatura/uso (uma amostra a cada 2 s). Quando acontece algo grave
    (placa de vídeo travou, temperatura crítica, PC reiniciou sozinho), salva um arquivo e avisa."""

    def __init__(self):
        self.amostras = deque(maxlen=900)
        self.ultima = 0.0
        self.quentes = {}
        self.ultimo_aviso = {}
        self.visto_eventos = time.time()

    def amostra(self, st):
        agora = time.time()
        if agora - self.ultima < 1.9:
            return
        self.ultima = agora
        g = (st.get("gpus") or [{}])[0] or {}
        f = st.get("fps") or {}
        a = dict(t=round(agora, 1), cpu=st.get("cpu"), cpu_temp=st.get("cpu_temp"), gpu=g.get("uso"), gpu_temp=g.get("temp"),
                 hotspot=g.get("hotspot"), mem_temp=g.get("mem_temp"), watts=g.get("watts"), fan_rpm=g.get("fan_rpm"),
                 clock=g.get("clock"), ram=(st.get("ram") or {}).get("pct"),
                 fps=f.get("fps") if f.get("estado") == "ok" else None, jogo=f.get("app") if f.get("estado") == "ok" else None)
        self.amostras.append(a)
        # temperatura crítica por 3 amostras seguidas (6 s)
        for k, lim in LIMITES_CRITICOS.items():
            v = a.get(k)
            self.quentes[k] = self.quentes.get(k, 0) + 1 if (v is not None and v >= lim) else 0
            if self.quentes[k] == 3:
                nome = {"gpu_temp": "placa de vídeo", "hotspot": "hotspot da placa de vídeo", "cpu_temp": "processador"}[k]
                asyncio.ensure_future(self.incidente(f"temperatura crítica no {nome} ({v:.0f} °C)", chave=k))

    # ---------- arquivos
    def _csv(self, amostras):
        linhas = [";".join(n for _, n in BORDO_COLUNAS)]
        for a in amostras:
            cel = []
            for k, _ in BORDO_COLUNAS:
                if k == "hora":
                    cel.append(datetime.fromtimestamp(a["t"]).strftime("%d/%m/%Y %H:%M:%S"))
                else:
                    v = a.get(k)
                    cel.append("" if v is None else (str(round(v, 1)).replace(".", ",") if isinstance(v, float) else str(v)))
            linhas.append(";".join(cel))
        return "﻿" + "\r\n".join(linhas) + "\r\n"   # ; e vírgula decimal: abre certo no Excel em português

    def salvar_atual(self):
        try:
            tmp = BORDO_ATUAL.with_suffix(".tmp")
            tmp.write_text(json.dumps(list(self.amostras)), encoding="utf-8")
            os.replace(tmp, BORDO_ATUAL)
        except OSError:
            pass

    def _gravar(self, motivo, amostras, quando):
        BORDO_DIR.mkdir(exist_ok=True)
        limpo = re.sub(r'[\\/:*?"<>|()]', "", motivo)[:60].strip()
        nome = f"{datetime.fromtimestamp(quando):%Y-%m-%d %H-%M-%S} {limpo}.csv"
        (BORDO_DIR / nome).write_bytes(self._csv(amostras).encode("utf-8"))   # bytes: o Windows não duplica as quebras de linha
        velhos = sorted(BORDO_DIR.glob("*.csv"))[:-30]   # guarda os 30 mais recentes
        for v in velhos:
            try:
                v.unlink()
            except OSError:
                pass
        return nome

    def lista(self):
        if not BORDO_DIR.is_dir():
            return []
        out = []
        for f in sorted(BORDO_DIR.glob("*.csv"), reverse=True):
            m = re.match(r"(\d{4})-(\d\d)-(\d\d) (\d\d)-(\d\d)-(\d\d) (.*)\.csv$", f.name)
            out.append({"nome": f.name, "quando": f"{m[3]}/{m[2]} {m[4]}:{m[5]}" if m else "", "motivo": m[7] if m else f.stem,
                        "kb": round(f.stat().st_size / 1024)})
        return out

    def dados(self, nome):
        """Série resumida (até ~300 pontos) para o gráfico do celular."""
        f = BORDO_DIR / nome
        if f.parent != BORDO_DIR or not f.is_file() or f.suffix != ".csv":
            raise RuntimeError("Registro não encontrado")
        linhas = [ln for ln in f.read_text(encoding="utf-8-sig").splitlines()[1:] if ln.strip()]   # registros antigos tinham linhas em branco
        chaves = [k for k, _ in BORDO_COLUNAS]
        pts = []
        for ln in linhas:
            c = ln.split(";")
            p = {}
            for k, v in zip(chaves, c):
                if k == "hora":
                    p["h"] = v[11:16]
                elif k != "jogo":
                    try:
                        p[k] = float(v.replace(",", ".")) if v else None
                    except ValueError:
                        p[k] = None
            pts.append(p)
        passo = max(1, len(pts) // 300)
        return pts[::passo]

    # ---------- algo grave aconteceu
    async def incidente(self, motivo, chave=None, amostras=None, quando=None):
        chave = chave or motivo
        agora = time.time()
        if agora - self.ultimo_aviso.get(chave, 0) < 600:   # no máximo um por tipo a cada 10 min
            return
        self.ultimo_aviso[chave] = agora
        quando = quando or agora
        amostras = list(amostras if amostras is not None else self.amostras)
        if not amostras:
            return
        try:
            nome = await asyncio.get_running_loop().run_in_executor(POOL, self._gravar, motivo, amostras, quando)
        except OSError as e:
            log("Não consegui salvar o registro de bordo:", e)
            return
        hora = datetime.fromtimestamp(quando).strftime("%H:%M")
        log("Registro de bordo salvo:", nome)
        avisar_pc(f"{motivo.capitalize()} às {hora}. Registro salvo em \"Registros de bordo\".", "PainelM · alerta")
        await broadcast({"t": "bordo_novo", "motivo": motivo, "hora": hora, "nome": nome, "lista": self.lista()})
        if CFG.get("bordo_webhook"):
            asyncio.ensure_future(enviar_discord(motivo, hora, BORDO_DIR / nome))

    def _eventos_windows(self):
        """Procura no registro do Windows: placa de vídeo parou de responder (TDR)."""
        if not IS_WIN or DEMO:
            return []
        achados = []
        jan = int(min(600, time.time() - self.visto_eventos + 5) * 1000)
        consultas = [
            ("System", f"*[System[Provider[@Name='Display'] and (EventID=4101) and TimeCreated[timediff(@SystemTime) <= {jan}]]]",
             "a placa de vídeo parou de responder (o Windows reiniciou o driver)"),
            ("Application", f"*[System[Provider[@Name='Windows Error Reporting'] and (EventID=1001) and TimeCreated[timediff(@SystemTime) <= {jan}]]]",
             None),
        ]
        for logname, q, motivo in consultas:
            try:
                r = subprocess.run(["wevtutil", "qe", logname, f"/q:{q}", "/f:text", "/c:5", "/rd:true"],
                                   capture_output=True, timeout=20, creationflags=NOWIN)
                txt = r.stdout.decode("utf-8", "ignore") + r.stdout.decode("cp850", "ignore")
            except Exception:
                continue
            if not txt.strip():
                continue
            if motivo:
                achados.append(motivo)
            else:
                for cod in self.travamentos_novos(txt):
                    achados.append(f"a placa de vídeo travou (LiveKernelEvent {cod})")
        self.visto_eventos = time.time()
        return achados

    def travamentos_novos(self, txt, agora=None):
        """Dos relatórios de erro do Windows, só os travamentos de placa que aconteceram AGORA.
        Depois de ligar o PC, o Windows reenvia relatórios antigos: esses têm o arquivo WATCHDOG-AAAAMMDD-HHMM.dmp
        com a data antiga e são ignorados. Cada relatório também só conta uma vez."""
        agora = agora or time.time()
        vistos = self.__dict__.setdefault("relatorios_vistos", set())
        out = []
        for bloco in re.split(r"(?=Event\[\d+\])", txt):
            m = re.search(r"LiveKernelEvent[\s\S]{0,300}?\b(141|117|1a1|1A1|193)\b", bloco)
            if not m:
                continue
            rid = re.search(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", bloco)
            if rid:
                if rid.group(0).lower() in vistos:
                    continue
                vistos.add(rid.group(0).lower())
            d = re.search(r"WATCHDOG-(\d{8})-(\d{4})\.dmp", bloco)
            if d:
                try:
                    quando = datetime.strptime(d.group(1) + d.group(2), "%Y%m%d%H%M").timestamp()
                except ValueError:
                    quando = agora
                if agora - quando > 15 * 60:
                    log("Relatório antigo de travamento reenviado pelo Windows (ignorado):", d.group(0))
                    continue
            out.append(m.group(1))
        return out

    def _pc_reiniciou_sozinho(self):
        """Na hora de ligar: se o PC desligou/reiniciou sem querer enquanto o PainelM gravava, devolve as amostras daquela hora."""
        try:
            antigas = json.loads(BORDO_ATUAL.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not antigas or antigas[-1]["t"] > psutil.boot_time():
            return None
        if IS_WIN and not DEMO:
            try:
                desde = int((time.time() - antigas[-1]["t"] + 60) * 1000)   # só um desligamento inesperado depois da última amostra
                q = f"*[System[Provider[@Name='Microsoft-Windows-Kernel-Power'] and (EventID=41) and TimeCreated[timediff(@SystemTime) <= {desde}]]]"
                r = subprocess.run(["wevtutil", "qe", "System", f"/q:{q}", "/f:text", "/c:1", "/rd:true"],
                                   capture_output=True, timeout=20, creationflags=NOWIN)
                if not r.stdout.strip():
                    return None
            except Exception:
                return None
        else:
            return None
        return antigas

    async def run(self):
        loop = asyncio.get_running_loop()
        antigas = await loop.run_in_executor(POOL, self._pc_reiniciou_sozinho)
        if antigas:
            await asyncio.sleep(20)  # deixa o celular reconectar antes de avisar
            await self.incidente("o PC desligou ou reiniciou sozinho", amostras=antigas, quando=antigas[-1]["t"])
        voltas = 0
        while True:
            await asyncio.sleep(30)
            voltas += 1
            if voltas % 2 == 0:
                await loop.run_in_executor(POOL, self.salvar_atual)
            for motivo in await loop.run_in_executor(POOL, self._eventos_windows):
                await asyncio.sleep(15)   # junta também os segundos depois do problema
                await self.incidente(motivo, chave="gpu_travou")


bordo = Bordo()


async def enviar_discord(motivo, hora, arquivo):
    """Manda o aviso e o arquivo para um canal do Discord (webhook configurado no PC)."""
    url = CFG.get("bordo_webhook") or ""
    if not url:
        return False
    try:
        import aiohttp
        form = aiohttp.FormData()
        form.add_field("payload_json", json.dumps({"content": f"⚠️ **PainelM** ({socket.gethostname()}): {motivo} às {hora}. Registro dos 30 minutos antes em anexo."}))
        if arquivo:
            form.add_field("files[0]", Path(arquivo).read_bytes(), filename=Path(arquivo).name, content_type="text/csv")
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
            async with s.post(url, data=form) as r:
                ok = r.status < 300
                if not ok:
                    log("Discord recusou o aviso:", r.status)
                return ok
    except Exception as e:
        log("Não consegui mandar para o Discord:", repr(e))
        return False


# --------------------------------------------------------------------------- atualizações pelo GitHub

REPO_GITHUB = "Mafar97/PainelM"


def numeros_versao(v):
    """'1.9.2 beta' / 'v1.10-beta' -> (1, 9, 2) para comparar versões."""
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:4])


class Atualizacoes:
    """Procura versão nova nas "Releases" do GitHub do PainelM. Só avisa; instala quando você manda."""

    def __init__(self):
        self.info = {"disponivel": False, "versao": None, "notas": "", "url": None, "erro": "", "verificado": 0,
                     "instalando": False}
        self.avisado = None

    def estado(self):
        return dict(t="atualizacao", atual=VERSAO, repo=REPO_GITHUB, **{k: v for k, v in self.info.items() if k != "url"})

    async def verificar(self, avisar=True):
        if DEMO:
            self.info.update(disponivel=True, versao="9.9 beta", notas="(demonstração) Versão de exemplo.", url="demo",
                             erro="", verificado=time.time())
            await broadcast(self.estado())
            return
        import aiohttp
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
                async with s.get(f"https://api.github.com/repos/{REPO_GITHUB}/releases/latest",
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "PainelM"}) as r:
                    if r.status == 404:
                        self.info.update(disponivel=False, erro="", verificado=time.time())
                        await broadcast(self.estado())
                        return
                    r.raise_for_status()
                    j = await r.json()
        except Exception as e:
            self.info.update(erro="sem conexão com o GitHub", verificado=time.time())
            log("Atualizações: não consegui consultar o GitHub:", repr(e))
            await broadcast(self.estado())
            return
        zipf = next((a for a in j.get("assets") or [] if str(a.get("name", "")).lower().endswith(".zip")), None)
        tag = str(j.get("tag_name") or "")
        nova = numeros_versao(tag) > numeros_versao(VERSAO) and zipf is not None and not j.get("draft") and not j.get("prerelease")
        self.info.update(disponivel=nova, versao=tag.lstrip("vV").replace("-", " ") if tag else None,
                         notas=str(j.get("body") or "")[:1200], url=zipf.get("browser_download_url") if zipf else None,
                         erro="", verificado=time.time())
        await broadcast(self.estado())
        if nova and avisar and self.avisado != tag:
            self.avisado = tag
            log("Versão nova no GitHub:", tag)
            avisar_pc(f"Versão {self.info['versao']} do PainelM disponível. Atualize pelo celular (⚙️ Ajustes).", "PainelM · atualização")

    async def instalar(self):
        if self.info["instalando"]:
            return
        if not self.info.get("url"):
            await self.verificar(avisar=False)
        if not self.info.get("disponivel") or not self.info.get("url"):
            raise RuntimeError("Não tem versão nova para instalar.")
        self.info["instalando"] = True
        await broadcast(self.estado())
        try:
            if DEMO:
                await asyncio.sleep(1)
                log("(demonstração) atualização simulada")
                return
            import aiohttp
            import zipfile
            destino = Path(tempfile.gettempdir()) / f"PainelM-{self.info['versao'].replace(' ', '-')}.zip"
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300)) as s:
                async with s.get(self.info["url"], headers={"User-Agent": "PainelM"}) as r:
                    r.raise_for_status()
                    dados = await r.content.read(60 * 1024 * 1024 + 1)
            if len(dados) > 60 * 1024 * 1024:
                raise RuntimeError("o arquivo da versão nova é grande demais")
            destino.write_bytes(dados)
            with zipfile.ZipFile(destino) as z:
                if not any(n.replace("\\", "/").endswith("app/agent.py") for n in z.namelist()):
                    raise RuntimeError("o arquivo baixado não parece ser do PainelM")
            log("Atualização baixada:", destino, "; abrindo o atualizador")
            # janela minimizada e separada: ela desliga este PainelM, troca os arquivos e liga de novo
            subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Minimized",
                              "-File", str(BASE / "atualizar.ps1"), "-Zip", str(destino), "-Silencioso"],
                             creationflags=0x00000010 | 0x00000200, cwd=str(BASE))   # novo console, novo grupo
        finally:
            self.info["instalando"] = False

    async def run(self):
        await asyncio.sleep(60)
        while True:
            await self.verificar()
            await asyncio.sleep(6 * 3600)


atualizacoes = Atualizacoes()


# --------------------------------------------------------------------------- macro de clique (duas etapas: liberar e ligar)

MACRO_LIBERAR_MIN = 30
MACRO = {"liberado_ate": 0.0, "rodando": False, "cps": 10, "botao": "l", "fim": 0.0, "cliques": 0, "motivo": "", "max": 0,
         "parar": threading.Event()}


def macro_estado():
    agora = time.time()
    lib = MACRO["liberado_ate"] > agora
    return dict(t="macro", liberado=lib, liberado_seg=int(MACRO["liberado_ate"] - agora) if lib else 0,
                rodando=MACRO["rodando"], cps=MACRO["cps"], botao=MACRO["botao"],
                resta=int(MACRO["fim"] - agora) if MACRO["rodando"] else 0, cliques=MACRO["cliques"], motivo=MACRO["motivo"],
                max=MACRO["max"],
                bloqueio=CFG.get("macro_bloqueio") or [])


def programa_em_foco():
    if not IS_WIN or DEMO:
        return ""
    from ctypes import wintypes
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return psutil.Process(pid.value).name().lower() if pid.value else ""
    except Exception:
        return ""


def _cursor():
    if not IS_WIN or DEMO:
        return (0, 0)
    from ctypes import wintypes
    pt = wintypes.POINT()
    return (pt.x, pt.y) if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)) else None


MACRO_VELOCIDADES = (1, 2, 5, 10, 15, 20, 50, 100, 500, 1000)


def _macro_rodar(loop):
    ev = MACRO["parar"]
    # o Windows só "acorda" umas 100 vezes por segundo; acima disso manda os cliques em lotes
    lote = max(1, round(MACRO["cps"] / 100))
    intervalo = lote / MACRO["cps"]
    relogio_fino = IS_WIN and not DEMO and MACRO["cps"] > 20
    if relogio_fino:
        try:
            ctypes.windll.winmm.timeBeginPeriod(1)  # espera de 1 ms em vez de ~16 ms
        except Exception:
            relogio_fino = False
    inicio = _cursor()
    bloqueio = {x.lower() for x in CFG.get("macro_bloqueio") or []}
    proximo, ultimo_foco, motivo = time.perf_counter(), 0.0, "você parou"
    while not ev.is_set():
        agora = time.time()
        if MACRO["max"] and MACRO["cliques"] >= MACRO["max"]:
            motivo = f"fez os {MACRO['max']} cliques"
            break
        if agora >= MACRO["fim"]:
            motivo = "acabou o tempo"
            break
        if agora >= MACRO["liberado_ate"]:
            motivo = "a permissão de 30 min acabou"
            break
        if IS_WIN and not DEMO:
            if ctypes.windll.user32.GetAsyncKeyState(0x77) & 0x8000:  # F8
                motivo = "você apertou F8"
                break
            pos = _cursor()
            if pos and inicio and abs(pos[0] - inicio[0]) + abs(pos[1] - inicio[1]) > 30:
                motivo = "você mexeu o mouse"
                break
            if agora - ultimo_foco > 0.4:
                ultimo_foco = agora
                foco = programa_em_foco()
                if foco in bloqueio:
                    motivo = f"{foco} apareceu na tela (bloqueado)"
                    break
        for _ in range(lote):
            if MACRO["max"] and MACRO["cliques"] >= MACRO["max"]:
                break
            if IS_WIN and not DEMO:
                mouse_btn(MACRO["botao"], "click")
            MACRO["cliques"] += 1
        proximo += intervalo
        espera = proximo - time.perf_counter()
        if espera > 0:
            ev.wait(espera)
        else:
            proximo = time.perf_counter()
    if relogio_fino:
        try:
            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass
    MACRO["rodando"], MACRO["motivo"] = False, motivo
    log(f"Macro de clique parou: {motivo} ({MACRO['cliques']} cliques)")
    asyncio.run_coroutine_threadsafe(broadcast(macro_estado()), loop)


def macro_parar():
    MACRO["parar"].set()


async def loop_macro():
    """Mostra a contagem no celular enquanto roda e avisa quando a permissão acaba."""
    liberado_antes = False
    while True:
        await asyncio.sleep(1)
        lib = MACRO["liberado_ate"] > time.time()
        if MACRO["rodando"] or lib != liberado_antes:
            if not lib and liberado_antes:
                MACRO["motivo"] = MACRO["motivo"] or "a permissão de 30 min acabou"
            await broadcast(macro_estado())
        liberado_antes = lib


# --------------------------------------------------------------------------- conectar com código de 6 dígitos

PAREAR = {"codigo": "", "criado": 0.0, "tentativas": {}, "global": []}
CODIGO_MINUTOS = 15


def novo_codigo():
    PAREAR["codigo"] = f"{secrets.randbelow(10 ** 6):06d}"
    PAREAR["criado"] = time.time()
    return PAREAR["codigo"]


def codigo_atual():
    if not PAREAR["codigo"] or time.time() - PAREAR["criado"] > CODIGO_MINUTOS * 60:
        novo_codigo()
    return PAREAR["codigo"]


def is_local(req):
    return (req.remote or "") in ("127.0.0.1", "::1", "localhost")


def url_simples():
    return f"http://{lan_ip()}:{int(CFG.get('porta', 8777))}"


async def parear(req):
    """Código de 6 números (ou convite do QR code) -> pedido que espera o 'Permitir' no PC."""
    ip = req.remote or "?"
    agora = time.time()
    hist = [t for t in PAREAR["tentativas"].get(ip, []) if agora - t < 60]
    PAREAR["global"] = [t for t in PAREAR["global"] if agora - t < 60]
    if len(hist) >= 5 or len(PAREAR["global"]) >= 20:
        return web.json_response({"erro": "Muitas tentativas. Espere 1 minuto e tente de novo."}, status=429)
    try:
        dados = await req.json()
    except Exception:
        dados = {}
    cod = "".join(ch for ch in str(dados.get("codigo", "")) if ch.isdigit())
    conv = str(dados.get("convite", ""))[:64]
    valido = False
    if len(cod) == 6 and secrets.compare_digest(cod, codigo_atual()):
        novo_codigo()  # cada código vale uma vez só
        valido = True
    elif conv and CONVITE["valor"] and time.time() - CONVITE["criado"] <= CODIGO_MINUTOS * 60 \
            and secrets.compare_digest(conv, CONVITE["valor"]):
        CONVITE["valor"] = ""  # o QR code também vale uma vez só (a página do PC mostra um novo)
        valido = True
    if valido:
        PAREAR["tentativas"].pop(ip, None)
        for k in [k for k, p in PEDIDOS.items() if agora - p["criado"] > 180]:
            PEDIDOS.pop(k, None)
        pid = secrets.token_urlsafe(12)
        PEDIDOS[pid] = {"estado": "esperando", "criado": agora, "ip": ip, "local": is_local(req),
                        "nome": nome_do_aparelho(req.headers.get("User-Agent"))}
        log("Pedido de conexão:", PEDIDOS[pid]["nome"], ip)
        asyncio.ensure_future(confirmar_pareamento(pid))
        return web.json_response({"pedido": pid, "nome": PEDIDOS[pid]["nome"]})
    hist.append(agora)
    PAREAR["tentativas"][ip] = hist
    PAREAR["global"].append(agora)
    if conv and not cod:
        return web.json_response({"erro": "Esse QR code já foi usado ou venceu. No PC, abra \"Conectar um celular\" de novo.",
                                  "restantes": max(0, 5 - len(hist))}, status=403)
    return web.json_response({"erro": "Código errado. Confira os 6 números que aparecem no PC.",
                              "restantes": max(0, 5 - len(hist))}, status=403)


async def bordo_arquivo(req):
    from urllib.parse import quote
    if not _chave_ok(req):
        raise web.HTTPForbidden()
    f = BORDO_DIR / req.query.get("nome", "")
    if f.parent != BORDO_DIR or f.suffix != ".csv" or not f.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(f, headers={"Content-Disposition": f"attachment; filename=\"registro-de-bordo.csv\"; filename*=UTF-8''{quote(f.name)}",
                                        "Cache-Control": "no-store"})


async def parear_estado(req):
    p = PEDIDOS.get(req.query.get("id", ""))
    if not p or time.time() - p["criado"] > 180:
        return web.json_response({"estado": "expirou"})
    if p["estado"] == "ok":
        PEDIDOS.pop(req.query["id"], None)  # a chave só é entregue uma vez
        return web.json_response({"estado": "ok", "token": p["token"]})
    return web.json_response({"estado": p["estado"]})


async def api_codigo(req):
    if not is_local(req):
        return web.json_response({"erro": "só no próprio PC"}, status=403)
    return web.json_response({"codigo": codigo_atual(), "url": url_simples(), "link": link_qr(),
                              "expira": int(PAREAR["criado"] + CODIGO_MINUTOS * 60 - time.time()),
                              "celulares": len([c for c in CLIENTS if not getattr(c, "_pm_local", False)])})


def qr_svg(texto):
    try:
        import qrcode
        import qrcode.image.svg
        raw = qrcode.make(texto, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2).to_string()
        svg = raw.decode() if isinstance(raw, bytes) else raw
        return svg[svg.find("<svg"):]
    except Exception as e:
        log("QR code:", e)
        return ""


async def api_qr(req):
    """QR code do link com a chave atual (só no PC). A página de conectar recarrega quando a chave muda."""
    if not is_local(req):
        raise web.HTTPForbidden(text="só no próprio PC")
    return web.Response(text=qr_svg(link_qr()), content_type="image/svg+xml",
                        headers={"Cache-Control": "no-store"})


async def pagina_editor(req):
    """Mini janela de atalhos (só no próprio PC)."""
    if not is_local(req):
        raise web.HTTPForbidden(text="O editor de atalhos só abre no próprio PC.")
    html = (WEB / "editor.html").read_text(encoding="utf-8").replace("{{TOKEN}}", CFG["token"])
    return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-store"})


def abrir_janela_app(caminho, largura=1180, altura=800):
    """Abre uma página do PainelM numa janela própria, sem barra de navegador (Edge/Chrome modo app)."""
    url = f"http://127.0.0.1:{int(CFG.get('porta', 8777))}{caminho}"
    if IS_WIN and not DEMO:
        for exe in (Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                    Path(os.environ.get("ProgramFiles", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                    Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
                    Path(os.environ.get("ProgramFiles", "")) / "Google" / "Chrome" / "Application" / "chrome.exe"):
            if exe.is_file():
                try:
                    subprocess.Popen([str(exe), f"--app={url}", f"--window-size={largura},{altura}"])
                    return
                except OSError:
                    pass
    if DEMO:
        log("abrir janela (simulado):", url)
        return
    webbrowser.open(url)


async def pagina_conectar(req):
    """Página que abre no PC (só no PC) com o código de 6 dígitos e o QR code."""
    if not is_local(req):
        raise web.HTTPForbidden(text="Esta página só abre no próprio PC.")
    cod = codigo_atual()
    url = url_simples()
    html = (WEB / "conectar.html").read_text(encoding="utf-8")
    html = (html.replace("{{CODIGO}}", f"{cod[:3]} {cod[3:]}").replace("{{URL}}", url)
            .replace("{{QR}}", qr_svg(link_qr())).replace("{{VERSAO}}", VERSAO))
    return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-store"})


# --------------------------------------------------------------------------- ajustes (feitos pelo celular)

PAGINAS_OCULTAVEIS = ["Hardware", "Som", "Atalhos", "Controle", "Enviar"]


def validar_atalho(a, existentes, local):
    if not isinstance(a, dict):
        raise ValueError("atalho inválido")
    nome = str(a.get("nome", "")).strip()[:30]
    if not nome:
        raise ValueError("Todo atalho precisa de um nome.")
    tipo = a.get("tipo")
    if tipo not in ("abrir", "teclas", "comando"):
        raise ValueError(f"Escolha o tipo do atalho \"{nome}\".")
    valor = str(a.get("valor", "")).strip()[:600]
    if not valor:
        raise ValueError(f"O atalho \"{nome}\" está sem o que fazer.")
    if tipo == "teclas":
        try:
            parse_keys(valor)
        except ValueError as e:
            raise ValueError(f"\"{nome}\": {e}. Veja a lista de teclas no guia.")
    if tipo == "comando" and not local:
        antigos = {(e.get("valor"), bool(e.get("mostrar_janela"))) for e in existentes if e.get("tipo") == "comando"}
        if (valor, bool(a.get("mostrar_janela"))) not in antigos:
            raise ValueError("Por segurança, atalhos de comando só podem ser criados ou mudados no próprio PC "
                             "(ícone do PainelM perto do relógio > Abrir o painel no PC).")
    out = {"nome": nome, "icone": (str(a.get("icone") or "⚡").strip() or "⚡")[:8], "tipo": tipo, "valor": valor}
    if isinstance(a.get("args"), list):
        out["args"] = [str(x)[:200] for x in a["args"][:10]]
    if a.get("mostrar_janela"):
        out["mostrar_janela"] = True
    app = a.get("app")
    if isinstance(app, list):
        app = [norm_app(x) for x in app if str(x).strip()][:5]
    elif app:
        app = norm_app(app)
    if app:
        out["app"] = app
    aba = str(a.get("aba") or "").strip()[:20]
    if aba and aba.lower() != "geral":
        out["aba"] = aba
    return out


def aplicar_ajustes(dados, local):
    if not isinstance(dados, dict):
        raise ValueError("ajustes inválidos")
    novo = {}
    if "clima" in dados:
        c = dados["clima"] or {}
        lat, lon = float(c.get("lat")), float(c.get("lon"))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("Cidade inválida.")
        novo["clima"] = {"cidade": str(c.get("cidade") or "")[:40], "lat": round(lat, 4), "lon": round(lon, 4)}
    if "alerta" in dados:
        al = dados["alerta"] or {}
        novo["alerta"] = {"cpu": max(30, min(100, int(al.get("cpu", 90)))), "gpu": max(30, min(100, int(al.get("gpu", 90)))),
                          "temp": max(50, min(110, int(al.get("temp", 85))))}
    if "paginas_ocultas" in dados:
        novo["paginas_ocultas"] = [p for p in PAGINAS_OCULTAVEIS if p in (dados["paginas_ocultas"] or [])]
    if "fps" in dados:
        novo["fps"] = bool(dados["fps"])
    if "amd_driver" in dados:
        novo["amd_driver"] = bool(dados["amd_driver"])
    if "hwinfo" in dados:
        novo["hwinfo"] = bool(dados["hwinfo"])
    if "atalhos" in dados:
        lst = dados["atalhos"]
        if not isinstance(lst, list) or len(lst) > 80:
            raise ValueError("Lista de atalhos inválida.")
        existentes = CFG.get("atalhos") or []
        novo["atalhos"] = [validar_atalho(a, existentes, local) for a in lst]
    if not novo:
        return False
    CFG.update(novo)
    save_cfg(CFG)
    if "fps" in novo and not novo["fps"]:
        fps.parar()
    if "amd_driver" in novo and not novo["amd_driver"]:
        amd.parar()
    return True


def listar_programas():
    """Programas do menu Iniciar (os mesmos atalhos que você vê ao abrir o Iniciar)."""
    if DEMO or not IS_WIN:
        return [{"nome": n, "valor": f"C:\\Exemplo\\{n}.lnk", "grupo": g} for n, g in
                [("Discord", "Discord Inc"), ("Spotify", ""), ("Steam", "Steam"), ("Tom Clancy's Rainbow Six Siege", "Steam"),
                 ("Ubisoft Connect", "Ubisoft"), ("OBS Studio", "OBS Studio"), ("Brave", ""), ("Bloco de Notas", "")]]
    pastas = [Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
              Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"]
    ruins = ("uninstall", "desinstal", "remover", "readme", "leia", "help", "ajuda", "website", "site da", "manual", "license")
    vistos = {}
    for base in pastas:
        if not base.is_dir():
            continue
        for f in base.rglob("*"):
            if f.suffix.lower() not in (".lnk", ".url") or f.parent.name.lower() == "startup":
                continue
            nome = f.stem
            if any(k in nome.lower() for k in ruins):
                continue
            vistos.setdefault(nome.lower(), {"nome": nome, "valor": str(f), "grupo": "" if f.parent == base else f.parent.name})
    return sorted(vistos.values(), key=lambda x: x["nome"].lower())[:500]


def processos_abertos():
    """Nomes dos programas abertos agora, para escolher em "só mostrar quando este programa estiver aberto"."""
    if DEMO:
        return ["discord.exe", "obs64.exe", "rainbowsix.exe", "spotify.exe", "steam.exe"]
    nomes = set()
    for p in psutil.process_iter(["name"]):
        n = (p.info.get("name") or "").lower()
        if n.endswith(".exe") and n not in PROTEGIDOS:
            nomes.add(n)
    return sorted(nomes)


# --------------------------------------------------------------------------- iniciar com o Windows / atalhos

STARTUP = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
_autostart_demo = {"on": False}


def pythonw():
    w = Path(sys.executable).with_name("pythonw.exe")
    return str(w if w.exists() else sys.executable)


def criar_atalho_windows(lnk, alvo, args, pasta, icone):
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:PM_LNK); $s.TargetPath=$env:PM_ALVO; "
          "$s.Arguments=$env:PM_ARGS; $s.WorkingDirectory=$env:PM_DIR; $s.IconLocation=$env:PM_ICO; "
          "$s.Description='PainelM'; $s.Save()")
    env = {**os.environ, "PM_LNK": str(lnk), "PM_ALVO": str(alvo), "PM_ARGS": args, "PM_DIR": str(pasta), "PM_ICO": str(icone)}
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, creationflags=NOWIN, timeout=30,
                   capture_output=True)


def autostart_ativo():
    if DEMO or not IS_WIN:
        return _autostart_demo["on"]
    return (STARTUP / "PainelM.lnk").exists()


def set_autostart(on):
    if DEMO or not IS_WIN:
        _autostart_demo["on"] = bool(on)
        log("iniciar com o Windows (simulado):", on)
        return
    for velho in ("MeuPainel.lnk",):
        try:
            (STARTUP / velho).unlink()
        except OSError:
            pass
    lnk = STARTUP / "PainelM.lnk"
    if on:
        criar_atalho_windows(lnk, pythonw(), f'"{BASE / "agent.py"}" --silencioso', BASE, WEB / "assets" / "icon.ico")
    else:
        try:
            lnk.unlink()
        except OSError:
            pass


# --------------------------------------------------------------------------- ícone perto do relógio (bandeja)

TRAY = {"icon": None}


def encerrar(codigo=0):
    log("PainelM desligado" if codigo == 0 else "PainelM reiniciando")
    try:
        if codigo == 0:
            BORDO_ATUAL.unlink(missing_ok=True)   # desligou de propósito: não é "reiniciou sozinho"
        else:
            bordo.salvar_atual()
    except Exception:
        pass
    try:
        if TRAY["icon"]:
            TRAY["icon"].stop()
    except Exception:
        pass
    os._exit(codigo)


def abrir_no_navegador(caminho):
    webbrowser.open(f"http://127.0.0.1:{int(CFG.get('porta', 8777))}{caminho}")


def iniciar_bandeja(loop, silencioso):
    if not IS_WIN or DEMO:
        return
    try:
        import pystray
        from PIL import Image
    except Exception as e:
        log("Ícone perto do relógio indisponível:", e)
        return

    def conectar(icon=None, item=None):
        abrir_no_navegador("/conectar")

    def painel(icon=None, item=None):
        abrir_no_navegador(f"/?k={CFG['token']}")

    def guia(icon=None, item=None):
        if GUIA.exists():
            os.startfile(str(GUIA))
        else:
            abrir_no_navegador("/guia")

    def auto(icon, item):
        set_autostart(not autostart_ativo())

    def sair(icon, item):
        loop.call_soon_threadsafe(encerrar)

    menu = pystray.Menu(
        pystray.MenuItem(f"PainelM {VERSAO} · ligado", lambda icon, item: None, enabled=False),
        pystray.MenuItem("Conectar um celular", conectar, default=True),
        pystray.MenuItem("Criar e editar atalhos", lambda icon, item: abrir_janela_app("/editor")),
        pystray.MenuItem("Aparelhos e segurança", lambda icon, item: abrir_janela_app("/editor#seguranca")),
        pystray.MenuItem("Atualizar PainelM (GitHub)", lambda icon, item: subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(BASE / "atualizar.ps1")],
            creationflags=0x00000010, cwd=str(BASE))),
        pystray.MenuItem("Abrir o painel no PC", painel),
        pystray.MenuItem("Iniciar junto com o Windows", auto, checked=lambda item: autostart_ativo()),
        pystray.MenuItem("Guia de uso", guia),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Desligar o PainelM", sair),
    )
    try:
        icon = pystray.Icon("PainelM", Image.open(WEB / "assets" / "icon-192.png"),
                            f"PainelM ligado · {url_simples()}", menu)
        icon.run_detached()
        TRAY["icon"] = icon
    except Exception as e:
        log("Não consegui criar o ícone perto do relógio:", e)
        return
    if not silencioso:
        def avisar():
            try:
                icon.notify(f"No celular, abra {url_simples()} e digite o código {codigo_atual()}.", "PainelM ligado")
            except Exception:
                pass
        threading.Timer(2.5, avisar).start()


# --------------------------------------------------------------------------- servidor

CLIENTS = set()
STATE = {"stats": None, "media": None, "capa": None, "mixer": None, "claude": None, "lista_pc": None}
media = Media()
mixer = Mixer()


async def broadcast(msg):
    if not CLIENTS:
        return
    data = json.dumps(msg, ensure_ascii=False, separators=(",", ":"))
    for ws in list(CLIENTS):
        try:
            await ws.send_str(data)
        except Exception:
            CLIENTS.discard(ws)


async def loop_stats():
    loop = asyncio.get_running_loop()
    psutil.cpu_percent(percpu=True)
    net0, dk0, t0 = psutil.net_io_counters(), psutil.disk_io_counters(), time.time()
    tick, gpus, procs, procs_ram, abertos, nproc, ping, disks, sens = 0, [], [], [], [], 0, None, [], []
    amd_st = {"estado": "desligado"}
    hw_st = {"estado": "desligado"}
    zonas = []
    hist = []
    async with ClientSession() as http:
        while True:
            await asyncio.sleep(1)
            try:
                now = time.time()
                dt = max(now - t0, 0.001)
                t0 = now
                cores = psutil.cpu_percent(percpu=True)
                vm, sw = psutil.virtual_memory(), psutil.swap_memory()
                net, dk = psutil.net_io_counters(), psutil.disk_io_counters()
                if tick % 2 == 0:
                    sens = await lhm_read(http)
                    gpus = await loop.run_in_executor(POOL, nvidia) or lhm_gpu(sens) or await wingpu.read()
                    amd_st = amd.snapshot()
                    hw_st = await loop.run_in_executor(POOL, hwinfo.ler)
                    zonas = await wingpu.zonas() if not DEMO else [("TZ00", 41.0)]
                    nproc, procs, procs_ram, abertos = await loop.run_in_executor(POOL, top_procs)
                if CONTROLE["ativo"] and time.time() - CONTROLE["ultimo"] > CONTROLE_MINUTOS * 60:
                    CONTROLE["ativo"] = False
                    log("Controle de teclado/mouse desligado por falta de uso")
                    await broadcast({"t": "controle", "ativo": False, "motivo": "desligado por falta de uso"})
                if tick % 3 == 0:  # pasta "Para o celular": avisa o celular quando muda
                    lst = await loop.run_in_executor(POOL, lista_para_celular)
                    if STATE["lista_pc"] is None or lst != STATE["lista_pc"]["lista"]:
                        STATE["lista_pc"] = {"t": "lista_pc", "lista": lst, "pasta": str(pasta_para_celular())}
                        await broadcast(STATE["lista_pc"])
                if tick % 5 == 0:
                    ping = await ping_ms()
                    disks = await loop.run_in_executor(POOL, disk_list)
                tick += 1
                freq = psutil.cpu_freq()
                bat = psutil.sensors_battery()
                cpu = round(sum(cores) / len(cores), 1) if cores else 0
                hist = (hist + [cpu])[-60:]
                gpus_v, sens_v = juntar_amd(amd_st, gpus, sens)
                cpu_temp = pick_cpu_temp(sens)
                if hw_st.get("estado") == "ok":
                    sens_v = sens_v + hw_st.get("sensores", [])
                    if cpu_temp is None and hw_st.get("cpu_temp") is not None:
                        cpu_temp = round(hw_st["cpu_temp"], 1)
                if cpu_temp is None and amd_st.get("estado") == "ok" and amd_st.get("cpu_temp") is not None:
                    cpu_temp = amd_st["cpu_temp"]
                sens_v = sens_v + [dict(hw="Windows (zona térmica)", g="temp", nome="Placa-mãe " + z, v=t, un="°C") for z, t in zonas]
                STATE["stats"] = dict(
                    t="stats",
                    cpu=cpu, cores=cores, freq=round(freq.current) if freq else None, cpu_temp=cpu_temp,
                    ram=dict(usado=vm.total - vm.available, total=vm.total, pct=vm.percent),
                    swap=dict(usado=sw.used, total=sw.total, pct=sw.percent),
                    rede=dict(down=(net.bytes_recv - net0.bytes_recv) / dt, up=(net.bytes_sent - net0.bytes_sent) / dt,
                              total_down=net.bytes_recv, total_up=net.bytes_sent, ping=ping),
                    io=dict(ler=(dk.read_bytes - dk0.read_bytes) / dt, escrever=(dk.write_bytes - dk0.write_bytes) / dt)
                    if dk and dk0 else None,
                    discos=disks, gpus=gpus_v, sensores=[s for s in sens_v if s["g"] in ("temp", "fan", "power")],
                    amd={k: amd_st.get(k) for k in ("estado", "detalhe", "nome")},
                    hwinfo={"estado": hw_st.get("estado"), "n": len(hw_st.get("sensores") or [])},
                    procs=procs, procs_ram=procs_ram, abertos=abertos, fps=fps.snapshot(), ocioso=pc_ocioso_seg(),
                    nproc=nproc, uptime=now - STATIC["boot"],
                    bateria=dict(pct=round(bat.percent), carregando=bool(bat.power_plugged),
                                 restante=bat.secsleft if bat.secsleft and bat.secsleft > 0 else None) if bat else None,
                )
                net0, dk0 = net, dk
                await broadcast(STATE["stats"])
                bordo.amostra(STATE["stats"])
            except Exception as e:
                log("Erro ao ler hardware:", repr(e))


async def loop_media():
    while True:
        try:
            info, capa = await media.read()
            if info is not None:
                STATE["media"] = dict(t="media", **info)
                await broadcast(STATE["media"])
            if capa is not None:
                STATE["capa"] = dict(t="capa", src=capa)
                await broadcast(STATE["capa"])
        except Exception as e:
            log("Erro na mídia:", repr(e))
        await asyncio.sleep(1)


async def push_mixer():
    m = await mixer.read()
    if m is not None:
        STATE["mixer"] = dict(t="mixer", **m)
        await broadcast(STATE["mixer"])


async def loop_mixer():
    while True:
        if mixer.au is None:
            gc_here()  # sem mesa de som, a coleta de lixo roda aqui mesmo
        try:
            await push_mixer()
        except Exception as e:
            log("Erro na mesa de som:", repr(e))
        await asyncio.sleep(1.5)


async def loop_claude():
    loop = asyncio.get_running_loop()
    while True:
        try:
            STATE["claude"] = dict(t="claude", **await loop.run_in_executor(POOL, claude_usage))
            await broadcast(STATE["claude"])
        except Exception as e:
            log("Erro ao ler uso do Claude:", repr(e))
        await asyncio.sleep(60)


async def index(_req):
    return web.FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})


async def handle(ws, m):
    loop = asyncio.get_running_loop()
    a = m.get("a")
    if a == "atalho":
        lst = CFG.get("atalhos") or []
        i = int(m.get("i", -1))
        if 0 <= i < len(lst):  # o celular só escolhe um atalho da lista; nunca manda um comando livre
            await loop.run_in_executor(POOL, run_atalho, lst[i])
            await ws.send_json({"t": "ok", "msg": lst[i].get("nome", "Feito")})
    elif a in ("media", "media_sel"):
        if a == "media_sel":
            media.select(str(m.get("id") or ""))
        else:
            await media.cmd(str(m.get("cmd")), m.get("id"))
        await asyncio.sleep(0.3)
        info, capa = await media.read()
        if info:
            STATE["media"] = dict(t="media", **info)
            await broadcast(STATE["media"])
        if capa is not None:
            STATE["capa"] = dict(t="capa", src=capa)
            await broadcast(STATE["capa"])
    elif a == "vol":
        v = float(m["v"]) if m.get("v") is not None else None
        mudo = bool(m["mudo"]) if m.get("mudo") is not None else None
        await mixer.set(str(m.get("alvo")), v, mudo)
        if mudo is not None or m.get("fim"):
            await push_mixer()
    elif a == "atualizar_buscar":
        await atualizacoes.verificar(avisar=False)
        e = atualizacoes.info
        await ws.send_json({"t": "ok" if not e["erro"] else "erro",
                            "msg": e["erro"] or (f"Versão {e['versao']} disponível" if e["disponivel"] else f"Você já está na versão mais nova ({VERSAO})")})
    elif a == "atualizar_agora":
        await ws.send_json({"t": "ok", "msg": "Baixando a versão nova… o PainelM vai reiniciar sozinho em instantes"})
        try:
            await atualizacoes.instalar()
        except Exception as e:
            await ws.send_json({"t": "erro", "msg": f"Não consegui atualizar: {e}"})
            await broadcast(atualizacoes.estado())
    elif a == "som_protegidos":
        lst = m.get("lista")
        if not isinstance(lst, list):
            raise RuntimeError("Lista inválida")
        limpa = []
        for x in lst[:30]:
            x = str(x).strip().lower()[:60]
            if x and re.fullmatch(r"[\w .()\-]+", x):
                limpa.append(x if x.endswith(".exe") else x + ".exe")
        CFG["som_protegidos"] = list(dict.fromkeys(limpa))
        save_cfg(CFG)
        mixer._rotas = {k: v for k, v in mixer._rotas.items() if not som_protegido(k)}
        await ws.send_json({"t": "ok", "msg": "Lista salva"})
        await push_mixer()
    elif a == "bordo_lista":
        await ws.send_json({"t": "bordo_lista", "lista": bordo.lista(), "amostras": len(bordo.amostras),
                            "discord": bool(CFG.get("bordo_webhook"))})
    elif a == "bordo_dados":
        pts = await loop.run_in_executor(POOL, bordo.dados, str(m.get("nome") or ""))
        await ws.send_json({"t": "bordo_dados", "nome": m.get("nome"), "pts": pts})
    elif a == "bordo_salvar":
        bordo.ultimo_aviso.pop("salvo por você", None)
        await bordo.incidente("salvo por você")
    elif a == "bordo_webhook":
        so_no_pc(ws)
        url = str(m.get("url") or "").strip()
        if url and not re.fullmatch(r"https://(discord|discordapp)\.com/api/webhooks/\d+/[\w-]+", url):
            raise RuntimeError("Esse não parece um link de webhook do Discord (começa com https://discord.com/api/webhooks/).")
        CFG["bordo_webhook"] = url
        save_cfg(CFG)
        await ws.send_json({"t": "ok", "msg": "Link do Discord salvo" if url else "Envio para o Discord desligado"})
        await broadcast_hello()
    elif a == "bordo_testar":
        so_no_pc(ws)
        ok = await enviar_discord("teste do registro de bordo (pode ignorar)", datetime.now().strftime("%H:%M"), None)
        await ws.send_json({"t": "ok" if ok else "erro", "msg": "Mensagem de teste enviada para o Discord" if ok else "O Discord não aceitou. Confira o link."})
    elif a == "rotas":  # a página Som está aberta: pode consultar a saída de cada programa
        mixer.quer_rotas_ate = time.time() + 15
    elif a == "rota":
        fluxo = 1 if m.get("fluxo") == "entrada" else 0
        dev = str(m.get("id") or "")
        if dev and not re.fullmatch(r"\{[0-9.]+\}\.\{[0-9a-fA-F-]{36}\}|[io]\d", dev):
            await ws.send_json({"t": "erro", "msg": "Dispositivo inválido"})
            return
        try:
            await mixer.set_rota(str(m.get("app") or ""), fluxo, dev)
            await ws.send_json({"t": "ok", "msg": "Pronto. Se não mudar, feche e abra o programa de novo"})
        except Exception as e:
            await ws.send_json({"t": "erro", "msg": f"Não consegui trocar: {e}"})
        await push_mixer()
    elif a == "disp":
        await mixer.set_default(str(m.get("id") or ""))
        await push_mixer()
        await ws.send_json({"t": "ok", "msg": "Dispositivo trocado"})
    elif a == "energia":
        c = m.get("cmd")
        if c in ("lock", "monitor_off", "sleep", "restart", "shutdown"):
            await ws.send_json({"t": "ok", "msg": "Comando enviado"})
            await loop.run_in_executor(POOL, energia, c)
    elif a == "claude":
        STATE["claude"] = dict(t="claude", **await loop.run_in_executor(POOL, claude_usage))
        await ws.send_json(STATE["claude"])
    elif a == "matar":
        n = await loop.run_in_executor(POOL, matar, m.get("nome"))
        await ws.send_json({"t": "ok", "msg": f"{m.get('nome')} fechado" + (f" ({n} processos)" if n > 1 else "")})
    elif a == "clip_set":
        await loop.run_in_executor(POOL, clip_set, str(m.get("texto") or "")[:100_000])
        await ws.send_json({"t": "ok", "msg": "Copiado no PC, é só dar Ctrl+V"})
    elif a == "clip_get":
        await ws.send_json({"t": "clip", "texto": await loop.run_in_executor(POOL, clip_get)})
    elif a == "abrir_pasta_celular":
        await loop.run_in_executor(POOL, abrir_pasta_celular)
        await ws.send_json({"t": "ok", "msg": "Pasta aberta no PC"})
    elif a == "apagar_pc":
        try:
            alvo = arquivo_da_pasta(m.get("nome"))
        except web.HTTPNotFound:
            raise RuntimeError("Esse arquivo já não está mais no PC.")
        await loop.run_in_executor(POOL, para_lixeira, alvo)
        STATE["lista_pc"] = {"t": "lista_pc", "lista": await loop.run_in_executor(POOL, lista_para_celular),
                             "pasta": str(pasta_para_celular())}
        await broadcast(STATE["lista_pc"])
        await ws.send_json({"t": "ok", "msg": f"{alvo.name} foi para a Lixeira do PC"})
    elif a == "abrir_recebidos":
        await loop.run_in_executor(POOL, abrir_pasta_recebidos)
        await ws.send_json({"t": "ok", "msg": "Pasta aberta no PC"})
    elif a == "controle":
        CONTROLE["ativo"] = bool(m.get("ativo"))
        CONTROLE["ultimo"] = time.time()
        log("Controle de teclado/mouse", "LIGADO" if CONTROLE["ativo"] else "desligado")
        await broadcast({"t": "controle", "ativo": CONTROLE["ativo"]})
    elif a in ("m", "mb", "mw", "tx", "k"):
        if not CONTROLE["ativo"]:  # o servidor ignora teclado/mouse com o controle desligado
            if time.time() - CONTROLE["aviso"] > 3:
                CONTROLE["aviso"] = time.time()
                await ws.send_json({"t": "erro", "msg": "Ligue o controle primeiro"})
            return
        CONTROLE["ultimo"] = time.time()
        if a == "m":
            mouse_move(m.get("dx", 0), m.get("dy", 0))
        elif a == "mb":
            mouse_btn(str(m.get("b", "l")), str(m.get("acao", "click")))
        elif a == "mw":
            mouse_wheel(m.get("dy", 0), m.get("dx", 0))
        elif a == "tx":
            type_text(m.get("texto", ""), m.get("bs", 0))
        elif a == "k":
            await loop.run_in_executor(POOL, press_keys, str(m.get("teclas", "")))


def hello_msg(local, dev=None):
    return dict(
        t="hello", info=STATIC, clima=CFG.get("clima"), demo=DEMO, versao=VERSAO, local=local,
        seguranca=dict(pin=pin_definido(), avisar=CFG.get("avisar_conexao") is not False, este=dev,
                       discord=CFG.get("bordo_webhook", "")[:60] + "…" if dev == "pc" and CFG.get("bordo_webhook") else "",
                       pin_ok=dev == "pc" or PIN_OK.get(dev, 0) > time.time(), **_este_aparelho(dev)),
        macro=macro_estado(), atualizacao=atualizacoes.estado(),
        atalhos=[dict(nome=a.get("nome", "?"), icone=a.get("icone", "⚡"), tipo=a.get("tipo"), aba=a.get("aba"),
                      app=[norm_app(x) for x in (a["app"] if isinstance(a.get("app"), list) else [a["app"]])]
                      if a.get("app") else None) for a in CFG.get("atalhos") or []],
        lhm=bool(CFG.get("libre_hardware_monitor")),
        alerta=CFG.get("alerta") or {}, ocultas=CFG.get("paginas_ocultas") or [],
        pasta_recebidos=str(pasta_recebidos()), controle=CONTROLE["ativo"], fps_ligado=CFG.get("fps") is not False,
        autostart=autostart_ativo(), avisos=CFG_AVISO,
        # cópia completa só para a página Ajustes poder editar
        ajustes=dict(atalhos=CFG.get("atalhos") or [], alerta=CFG.get("alerta") or {}, clima=CFG.get("clima") or {},
                     paginas_ocultas=CFG.get("paginas_ocultas") or [], fps=CFG.get("fps") is not False,
                     amd_driver=CFG.get("amd_driver") is not False, hwinfo=CFG.get("hwinfo") is True),
    )


async def broadcast_hello():
    for ws in list(CLIENTS):
        try:
            await ws.send_json(hello_msg(getattr(ws, "_pm_local", False), getattr(ws, "_pm_dev", None)))
        except Exception:
            CLIENTS.discard(ws)


async def handle_extra(ws, m, a):
    """Ações da página Ajustes."""
    loop = asyncio.get_running_loop()
    local = getattr(ws, "_pm_local", False)
    if a == "cfg_set":
        if aplicar_ajustes(m.get("dados"), local):
            await broadcast_hello()
            await ws.send_json({"t": "ok", "msg": m.get("msg") or "Ajuste salvo"})
        else:
            await ws.send_json({"t": "erro", "msg": "O PainelM do PC não reconheceu esse ajuste. Reinicie o PainelM no PC."})
    elif a == "programas":
        await ws.send_json({"t": "programas", "lista": await loop.run_in_executor(POOL, listar_programas)})
    elif a == "processos":
        await ws.send_json({"t": "processos", "lista": await loop.run_in_executor(POOL, processos_abertos)})
    elif a == "autostart":
        await loop.run_in_executor(POOL, set_autostart, bool(m.get("ativo")))
        await broadcast_hello()
        await ws.send_json({"t": "ok", "msg": "Vai ligar junto com o Windows" if autostart_ativo() else "Não vai mais ligar com o Windows"})
    elif a == "abrir_editor_pc":
        await loop.run_in_executor(POOL, abrir_janela_app, "/editor")
        await ws.send_json({"t": "ok", "msg": "Abri o editor de atalhos no PC"})
    elif a == "escolher_arquivo":
        caminho = await loop.run_in_executor(POOL, escolher_arquivo)
        await ws.send_json({"t": "escolhido", "tipo": "arquivo", "valor": caminho})
    elif a == "escolher_pasta":
        caminho = await loop.run_in_executor(POOL, escolher_pasta)
        await ws.send_json({"t": "escolhido", "tipo": "pasta", "valor": caminho})
    elif a == "pastas_rapidas":
        await ws.send_json({"t": "pastas_rapidas", "lista": await loop.run_in_executor(POOL, pastas_rapidas)})
    elif a == "gravar_teclas":
        combo = await loop.run_in_executor(POOL, gravar_teclas)
        await ws.send_json({"t": "teclas_gravadas", "combo": combo})
    elif a == "testar_atalho":
        await loop.run_in_executor(POOL, run_atalho, validar_atalho(m.get("atalho"), CFG.get("atalhos") or [], local))
        await ws.send_json({"t": "ok", "msg": "Atalho testado"})
    elif a == "desligar_painel":
        await broadcast({"t": "bye"})
        loop.call_later(0.6, encerrar)
    elif a == "novo_token":  # remover todos os aparelhos
        so_no_pc(ws)
        CFG["aparelhos"] = []
        CFG["token"] = secrets.token_urlsafe(16)
        save_cfg(CFG)
        novo_codigo()
        CONVITE["valor"] = ""
        log("Todos os aparelhos removidos: precisam conectar de novo")
        await desconectar_aparelho(None, "trocada")
    elif a == "aparelhos":
        so_no_pc(ws)
        await ws.send_json({"t": "aparelhos", "lista": aparelhos_para_tela()})
    elif a in ("aparelho_nome", "aparelho_remover", "aparelho_tipo"):
        so_no_pc(ws)
        alvo = next((d for d in lista_aparelhos() if d["id"] == str(m.get("id"))), None)
        if not alvo:
            raise RuntimeError("Esse aparelho não está mais na lista.")
        if a == "aparelho_nome":
            nome = re.sub(r"[\x00-\x1f<>]", "", str(m.get("nome") or "")).strip()[:40]
            if not nome:
                raise RuntimeError("Escreva um nome.")
            alvo["nome"] = nome
            msg = "Nome trocado"
        elif a == "aparelho_tipo":
            if m.get("tipo") == "temporario":
                alvo["tipo"], alvo["expira"] = "temporario", time.time() + ACESSO_TEMP_HORAS * 3600
                msg = f"{alvo.get('nome')}: acesso só por {ACESSO_TEMP_HORAS} horas"
            else:
                alvo["tipo"] = "sempre"
                alvo.pop("expira", None)
                msg = f"{alvo.get('nome')}: acesso fixo"
        else:
            CFG["aparelhos"] = [d for d in lista_aparelhos() if d is not alvo]
            PIN_OK.pop(alvo["id"], None)
            msg = f"{alvo.get('nome')} removido"
            log("Aparelho removido:", alvo.get("nome"))
        save_cfg(CFG)
        await ws.send_json({"t": "ok", "msg": msg})
        if a == "aparelho_remover":
            await desconectar_aparelho(alvo["id"])
        await broadcast_pc({"t": "aparelhos", "lista": aparelhos_para_tela()})
    elif a == "pin":
        if await conferir_pin(ws, m.get("pin")):
            await ws.send_json({"t": "pin_ok"})
            depois = m.get("depois")
            if isinstance(depois, dict) and depois.get("a") not in ("pin", None):
                await despachar(ws, depois)
        else:
            await ws.send_json({"t": "pin_erro", "msg": "PIN errado", "restantes": 5 - PIN_ERROS["n"]})
    elif a == "pin_definir":
        so_no_pc(ws)
        novo = str(m.get("novo") or "")
        if not re.fullmatch(r"\d{4,8}", novo):
            raise RuntimeError("O PIN tem de 4 a 8 números.")
        dev = getattr(ws, "_pm_dev", None)
        if pin_definido() and dev != "pc" and PIN_OK.get(dev, 0) < time.time() and not await conferir_pin(ws, m.get("atual")):
            await ws.send_json({"t": "pin_erro", "msg": "O PIN atual está errado", "restantes": 5 - PIN_ERROS["n"]})
            return True
        CFG["pin"] = await loop.run_in_executor(POOL, _pin_gerar, novo)
        save_cfg(CFG)
        PIN_OK[dev] = time.time() + PIN_MINUTOS * 60
        log("PIN do PainelM definido")
        await broadcast_hello()
        await ws.send_json({"t": "ok", "msg": "PIN salvo"})
    elif a == "pin_remover":
        so_no_pc(ws)
        CFG["pin"] = ""
        save_cfg(CFG)
        PIN_OK.clear()
        log("PIN do PainelM removido")
        await broadcast_hello()
        await ws.send_json({"t": "ok", "msg": "PIN removido"})
    elif a == "avisar_conexao":
        so_no_pc(ws)
        CFG["avisar_conexao"] = bool(m.get("ativo"))
        save_cfg(CFG)
        await broadcast_hello()
        await ws.send_json({"t": "ok", "msg": "Ajuste salvo"})
    elif a == "macro_liberar":
        if m.get("ativo"):
            MACRO["liberado_ate"], MACRO["motivo"] = time.time() + MACRO_LIBERAR_MIN * 60, ""
            log("Macro de clique liberado por", MACRO_LIBERAR_MIN, "minutos")
        else:
            MACRO["liberado_ate"] = 0.0
            macro_parar()
        await broadcast(macro_estado())
    elif a == "macro_iniciar":
        if MACRO["liberado_ate"] <= time.time():
            raise RuntimeError("Primeiro libere o macro em ⚙️ Ajustes.")
        if MACRO["rodando"]:
            return True
        foco = programa_em_foco()
        if foco and foco in {x.lower() for x in CFG.get("macro_bloqueio") or []}:
            raise RuntimeError(f"{foco} está na tela, e o macro não roda nele (proteção do anti-cheat).")
        try:
            cps = int(m.get("cps") or 10)
            minutos = max(0, min(MACRO_LIBERAR_MIN, int(m.get("minutos") or 0)))
            maximo = int(m.get("cliques") or 0)
        except (TypeError, ValueError):
            raise RuntimeError("Valores inválidos")
        if cps not in MACRO_VELOCIDADES:
            raise RuntimeError("Velocidade inválida")
        if maximo not in (0, 50, 100, 500, 1000):
            raise RuntimeError("Quantidade de cliques inválida")
        MACRO.update(cps=cps, botao="r" if m.get("botao") == "r" else "l", cliques=0, motivo="", rodando=True, max=maximo,
                     fim=min(MACRO["liberado_ate"], time.time() + (minutos * 60 if minutos else 10 ** 6)))
        MACRO["parar"] = threading.Event()
        log(f"Macro de clique ligado: {cps}/s, botão {MACRO['botao']}")
        threading.Thread(target=_macro_rodar, args=(loop,), daemon=True).start()
        await broadcast(macro_estado())
    elif a == "macro_parar":
        macro_parar()
    elif a == "macro_bloqueio":
        lst = m.get("lista")
        if not isinstance(lst, list):
            raise RuntimeError("Lista inválida")
        limpa = []
        for x in lst[:20]:
            x = str(x).strip().lower()[:60]
            if x and re.fullmatch(r"[\w .()\-]+", x):
                limpa.append(x if x.endswith(".exe") else x + ".exe")
        CFG["macro_bloqueio"] = list(dict.fromkeys(limpa))
        save_cfg(CFG)
        await broadcast(macro_estado())
        await ws.send_json({"t": "ok", "msg": "Lista salva"})
    else:
        return False
    return True


async def despachar(ws, m):
    if precisa_pin(ws, m):
        await ws.send_json({"t": "pin_pede", "pendente": m})
        return
    if not await handle_extra(ws, m, m.get("a")):
        await handle(ws, m)


async def ws_handler(req):
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1024 * 1024)
    await ws.prepare(req)
    ws._pm_local = is_local(req)
    dono = quem(req.query.get("k", ""), ws._pm_local)
    if dono is None:
        await ws.send_json({"t": "auth"})
        await ws.close()
        return ws
    ws._pm_dev = "pc" if dono == "pc" else dono["id"]
    CLIENTS.add(ws)
    ip = req.remote
    if dono != "pc":
        agora = time.time()
        antes = dono.get("visto") or 0
        dono["ip"] = ip or ""
        if agora - antes > 600:  # não estava usando há mais de 10 minutos
            dono["visto"] = agora
            save_cfg(CFG)
            if CFG.get("avisar_conexao") is not False and agora - (dono.get("criado") or 0) > 120:
                avisar_pc(f"{dono.get('nome', 'Um aparelho')} se conectou ({ip}).", "PainelM")
    log("Conectado:", "PC" if dono == "pc" else dono.get("nome"), ip)
    try:
        await ws.send_json(hello_msg(ws._pm_local, ws._pm_dev))
        if dono != "pc":
            await broadcast_pc({"t": "aparelhos", "lista": aparelhos_para_tela()})
        for k in ("stats", "media", "capa", "mixer", "claude", "lista_pc"):
            if STATE[k]:
                await ws.send_json(STATE[k])
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                m = json.loads(msg.data)
                if isinstance(m, dict):
                    await despachar(ws, m)
            except Exception as e:
                log("Erro na ação:", repr(e))
                try:
                    await ws.send_json({"t": "erro", "msg": str(e)[:240]})
                except Exception:
                    pass
    finally:
        CLIENTS.discard(ws)
        if dono != "pc" and dono in lista_aparelhos():
            dono["visto"] = time.time()
            save_cfg(CFG)
            await broadcast_pc({"t": "aparelhos", "lista": aparelhos_para_tela()})
        log("Desconectado:", ip)
    return ws


async def manifest(_req):
    return web.json_response({
        "name": "PainelM", "short_name": "PainelM", "start_url": "/", "display": "fullscreen",
        "orientation": "any", "background_color": "#0a0c11", "theme_color": "#0a0c11",
        "icons": [{"src": "/assets/icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/assets/icon-512.png", "sizes": "512x512", "type": "image/png"}]})


async def guia(_req):
    if GUIA.exists():
        return web.FileResponse(GUIA, headers={"Cache-Control": "no-store"})
    raise web.HTTPNotFound(text="Guia não encontrado")


async def loop_auto_reinicio():
    """Se os arquivos do PainelM forem trocados (atualização), ele se reinicia sozinho com a versão nova."""
    def marca():
        try:
            return (BASE / "agent.py").stat().st_mtime
        except OSError:
            return None
    inicial = marca()
    voltas = 0
    while True:
        await asyncio.sleep(5)
        voltas += 1
        if voltas % 12 == 0:  # a cada minuto: acessos temporários vencidos
            antes = {d["id"] for d in lista_aparelhos()}
            limpar_aparelhos_velhos()
            for aid in antes - {d["id"] for d in lista_aparelhos()}:
                await desconectar_aparelho(aid, "vencido")
        atual = marca()
        if inicial and atual and atual != inicial:
            await asyncio.sleep(3)  # espera a cópia dos arquivos terminar
            log("Arquivos do PainelM foram atualizados: reiniciando com a versão nova")
            await broadcast({"t": "reiniciando"})
            try:
                subprocess.Popen([pythonw() if IS_WIN else sys.executable, str(BASE / "agent.py"), "--silencioso", "--esperar-porta",
                                  *(["--demo"] if DEMO else [])], cwd=str(BASE), creationflags=NOWIN)
            except OSError as e:
                log("Não consegui reiniciar sozinho:", e)
                inicial = atual
                continue
            encerrar(SAIDA_ATUALIZACAO)


def ja_aberto(porta):
    """Se o PainelM já está ligado, só mostra a página de conectar dele e sai."""
    try:
        with socket.create_connection(("127.0.0.1", porta), timeout=1):
            return True
    except OSError:
        return False


async def main():
    porta = int(CFG.get("porta", 8777))
    silencioso = "--silencioso" in sys.argv
    if "--esperar-porta" in sys.argv:  # reinício automático: espera a versão antiga liberar a porta
        for _ in range(40):
            if not ja_aberto(porta):
                break
            await asyncio.sleep(0.25)
    if ja_aberto(porta):
        log("O PainelM já estava ligado.")
        if "--editor" in sys.argv:
            abrir_janela_app("/editor")
        elif not silencioso:
            abrir_no_navegador("/conectar")
        return
    build_static()
    await media.init()
    await mixer.init()
    await wingpu.init()
    app = web.Application()
    app.add_routes([
        web.get("/", index), web.get("/ws", ws_handler), web.post("/upload", upload),
        web.get("/baixar", baixar), web.get("/miniatura", miniatura),
        web.post("/parear", parear), web.get("/parear/estado", parear_estado), web.get("/bordo", bordo_arquivo), web.get("/conectar", pagina_conectar), web.get("/editor", pagina_editor), web.get("/api/codigo", api_codigo), web.get("/api/qr.svg", api_qr),
        web.get("/manifest.json", manifest), web.get("/guia", guia),
        web.static("/assets", WEB / "assets"),
    ])
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "0.0.0.0", porta).start()
    except OSError:
        log(f"A porta {porta} está sendo usada por outro programa. Troque \"porta\" no config.json.")
        return
    cod = codigo_atual()
    print(f"\n  PainelM {VERSAO} ligado!" + ("  [modo demonstração]" if DEMO else ""))
    print(f"  No celular (mesmo Wi-Fi), abra:  {url_simples()}")
    print(f"  e digite o código:  {cod[:3]} {cod[3:]}\n", flush=True)
    iniciar_bandeja(asyncio.get_running_loop(), silencioso)
    threading.Thread(target=garantir_enviar_para, daemon=True).start()
    if "--editor" in sys.argv:
        abrir_janela_app("/editor")
    elif CFG.get("primeira_execucao", True) and not silencioso and not DEMO:
        abrir_no_navegador("/conectar")
    if CFG.get("primeira_execucao", True):
        CFG["primeira_execucao"] = False
        save_cfg(CFG)
    limpar_aparelhos_velhos(ao_ligar=True)
    await asyncio.gather(loop_stats(), loop_media(), loop_mixer(), fps.run(), amd.run(), loop_auto_reinicio(), loop_macro(), bordo.run(), atualizacoes.run())


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
