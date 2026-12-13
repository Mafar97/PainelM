"""PainelM - leitura da placa de vídeo AMD direto do driver (biblioteca ADL, atiadlxx.dll).

Roda como um processo separado do PainelM: se o driver recusar alguma chamada, só este processo fecha.
Escreve uma linha JSON a cada 2 segundos na saída padrão.
Não instala nada: usa a mesma biblioteca que vem com o driver da AMD (a que o Adrenalin usa).
"""
import ctypes
import json
import sys
import time

ADL_MAX_PATH = 256
ADL_PMLOG_MAX_SENSORS = 256

# números dos sensores (enum ADL_PMLOG_SENSORS do adl_defines.h da AMD)
S_GFXCLK, S_MEMCLK = 1, 2
S_TEMP_EDGE, S_TEMP_MEM = 8, 9
S_FAN_RPM, S_FAN_PCT = 14, 15
S_ACTIVITY_GFX, S_ACTIVITY_MEM = 19, 20
S_ASIC_POWER = 23
S_TEMP_HOTSPOT = 27
S_BOARD_POWER = 73
S_TEMP_CPU, S_CPU_POWER = 32, 33


class AdapterInfo(ctypes.Structure):
    _fields_ = [("iSize", ctypes.c_int), ("iAdapterIndex", ctypes.c_int), ("strUDID", ctypes.c_char * ADL_MAX_PATH),
                ("iBusNumber", ctypes.c_int), ("iDeviceNumber", ctypes.c_int), ("iFunctionNumber", ctypes.c_int),
                ("iVendorID", ctypes.c_int), ("strAdapterName", ctypes.c_char * ADL_MAX_PATH),
                ("strDisplayName", ctypes.c_char * ADL_MAX_PATH), ("iPresent", ctypes.c_int),
                ("iExist", ctypes.c_int), ("strDriverPath", ctypes.c_char * ADL_MAX_PATH),
                ("strDriverPathExt", ctypes.c_char * ADL_MAX_PATH), ("strPNPString", ctypes.c_char * ADL_MAX_PATH),
                ("iOSDisplayIndex", ctypes.c_int)]


class ADLSingleSensorData(ctypes.Structure):
    _fields_ = [("supported", ctypes.c_int), ("value", ctypes.c_int)]


class ADLPMLogDataOutput(ctypes.Structure):
    _fields_ = [("size", ctypes.c_int), ("sensors", ADLSingleSensorData * ADL_PMLOG_MAX_SENSORS)]


def mapear(sensores):
    """sensores: lista de (supported, value) por número do sensor -> dicionário do PainelM."""
    def v(i):
        if i < len(sensores) and sensores[i][0]:
            return sensores[i][1]
        return None
    potencia = v(S_BOARD_POWER)
    if potencia is None:
        potencia = v(S_ASIC_POWER)
    d = {"temp": v(S_TEMP_EDGE), "hotspot": v(S_TEMP_HOTSPOT), "mem_temp": v(S_TEMP_MEM), "fan_rpm": v(S_FAN_RPM),
         "fan": v(S_FAN_PCT), "uso": v(S_ACTIVITY_GFX), "watts": potencia, "clock": v(S_GFXCLK),
         "cpu_temp": v(S_TEMP_CPU), "cpu_watts": v(S_CPU_POWER)}
    return {k: x for k, x in d.items() if x is not None}


def saida(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main():
    try:
        adl = ctypes.WinDLL("atiadlxx.dll")
    except OSError:
        saida({"estado": "sem_amd"})
        return 0
    msvcrt = ctypes.CDLL("msvcrt")
    msvcrt.malloc.restype = ctypes.c_void_p
    msvcrt.malloc.argtypes = [ctypes.c_size_t]
    ALLOC = ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_int)
    alloc = ALLOC(lambda tamanho: msvcrt.malloc(tamanho))

    ctx = ctypes.c_void_p()
    adl.ADL2_Main_Control_Create.argtypes = [ALLOC, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
    adl.ADL2_Adapter_NumberOfAdapters_Get.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
    adl.ADL2_Adapter_AdapterInfo_Get.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
    adl.ADL2_New_QueryPMLogData_Get.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ADLPMLogDataOutput)]
    for f in ("ADL2_Main_Control_Create", "ADL2_Adapter_NumberOfAdapters_Get", "ADL2_Adapter_AdapterInfo_Get",
              "ADL2_New_QueryPMLogData_Get"):
        getattr(adl, f).restype = ctypes.c_int

    if adl.ADL2_Main_Control_Create(alloc, 1, ctypes.byref(ctx)) != 0:
        saida({"estado": "erro", "detalhe": "o driver da AMD não iniciou"})
        return 2
    n = ctypes.c_int(0)
    if adl.ADL2_Adapter_NumberOfAdapters_Get(ctx, ctypes.byref(n)) != 0 or n.value <= 0:
        saida({"estado": "sem_amd"})
        return 0
    infos = (AdapterInfo * n.value)()
    for i in range(n.value):
        infos[i].iSize = ctypes.sizeof(AdapterInfo)
    if adl.ADL2_Adapter_AdapterInfo_Get(ctx, infos, ctypes.sizeof(infos)) != 0:
        saida({"estado": "erro", "detalhe": "não consegui listar as placas AMD"})
        return 2

    # cada placa aparece várias vezes (uma por saída de vídeo): escolhe uma por barramento
    candidatos, vistos = [], set()
    for a in infos:
        if a.iVendorID != 1002 or a.iBusNumber in vistos:
            continue
        vistos.add(a.iBusNumber)
        candidatos.append((a.iAdapterIndex, a.strAdapterName.decode("utf-8", "ignore").strip()))

    def ler(indice):
        out = ADLPMLogDataOutput()
        if adl.ADL2_New_QueryPMLogData_Get(ctx, indice, ctypes.byref(out)) != 0:
            return None
        return mapear([(out.sensors[i].supported, out.sensors[i].value) for i in range(ADL_PMLOG_MAX_SENSORS)])

    escolhido = None
    for indice, nome in candidatos:
        d = ler(indice)
        if d and ("temp" in d or "hotspot" in d):
            escolhido = (indice, nome)
            break
    if not escolhido:
        saida({"estado": "sem_suporte", "placas": [c[1] for c in candidatos]})
        return 0

    indice, nome = escolhido
    # as outras placas AMD (ex.: o gráfico integrado dos Ryzen 7000/9000, que fica dentro do processador)
    outras = [c for c in candidatos if c[0] != indice]
    falhas = 0
    while True:
        d = ler(indice)
        if d:
            falhas = 0
            extra = {}
            for i2, n2 in outras:
                d2 = ler(i2)
                if not d2:
                    continue
                if d2.get("cpu_temp") is not None and d.get("cpu_temp") is None:
                    extra["cpu_temp"] = d2["cpu_temp"]
                if d2.get("cpu_watts") is not None and d.get("cpu_watts") is None:
                    extra["cpu_watts"] = d2["cpu_watts"]
                t2 = d2.get("temp") if d2.get("temp") is not None else d2.get("hotspot")
                if t2 is not None:
                    extra["igpu_temp"], extra["igpu_nome"] = t2, n2
            saida({"estado": "ok", "nome": nome, **d, **extra})
        else:
            falhas += 1
            if falhas >= 5:
                saida({"estado": "erro", "detalhe": "o driver parou de responder"})
                return 2
        time.sleep(2)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # nunca deixa uma exceção sem resposta
        saida({"estado": "erro", "detalhe": repr(e)[:200]})
        sys.exit(2)
