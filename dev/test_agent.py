"""Testes do servidor do PainelM (rodam fora do Windows, em modo de demonstração)."""
import asyncio
import json
import time
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "app"


def carregar_agent(pasta):
    """Importa uma cópia isolada do agent.py numa pasta temporária (cada teste com seu config)."""
    import importlib.util
    sys.argv = ["agent.py", "--demo"]
    spec = importlib.util.spec_from_file_location(f"agent_{id(pasta)}", pasta / "app" / "agent.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def nova_pasta(config=None, config_raiz=None):
    d = Path(tempfile.mkdtemp())
    shutil.copytree(SRC, d / "app", ignore=shutil.ignore_patterns("config.json*", "__pycache__", ".venv"))
    if config is not None:
        (d / "app" / "config.json").write_text(config, encoding="utf-8")
    if config_raiz is not None:
        (d / "config.json").write_text(config_raiz, encoding="utf-8")
    return d


class Config(unittest.TestCase):
    def test_config_novo_tem_token_e_atalhos(self):
        ag = carregar_agent(nova_pasta())
        self.assertTrue(ag.CFG["token"])
        self.assertTrue(any(a.get("app") == "discord.exe" for a in ag.CFG["atalhos"]))

    def test_json_quebrado_nao_derruba_e_usa_backup(self):
        d = nova_pasta(config="{ isto não é json ")
        (d / "app" / "config.json.bak").write_text(json.dumps({"token": "abc", "porta": 9999}), encoding="utf-8")
        ag = carregar_agent(d)
        self.assertEqual(ag.CFG["porta"], 9999)
        self.assertIsNotNone(ag.quem("abc", False))
        self.assertTrue(ag.CFG_AVISO)
        self.assertTrue(list((d / "app").glob("config-com-erro-*.json")))

    def test_json_quebrado_sem_backup_volta_ao_padrao(self):
        ag = carregar_agent(nova_pasta(config="[1,2,"))
        self.assertEqual(ag.CFG["porta"], 8777)
        self.assertTrue(ag.CFG_AVISO)

    def test_importa_config_antigo_da_raiz_e_migra_atalhos(self):
        antigo = {"token": "velho", "atalhos": [{"nome": "Meu", "icone": "⭐", "tipo": "abrir", "valor": "calc.exe"}]}
        d = nova_pasta(config_raiz=json.dumps(antigo))
        ag = carregar_agent(d)
        self.assertIsNotNone(ag.quem("velho", False))  # a chave antiga virou um aparelho
        nomes = [a["nome"] for a in ag.CFG["atalhos"]]
        self.assertIn("Meu", nomes)
        self.assertIn("Mutar", nomes)  # atalhos novos adicionados
        self.assertFalse((d / "config.json").exists())


class Ajustes(unittest.TestCase):
    def setUp(self):
        self.ag = carregar_agent(nova_pasta())

    def test_comando_novo_bloqueado_pelo_celular(self):
        a = {"nome": "X", "tipo": "comando", "valor": "del C:\\\\*"}
        with self.assertRaises(ValueError):
            self.ag.validar_atalho(a, self.ag.CFG["atalhos"], local=False)
        self.ag.validar_atalho(a, self.ag.CFG["atalhos"], local=True)  # no próprio PC pode

    def test_comando_existente_pode_ser_mantido_pelo_celular(self):
        exist = [a for a in self.ag.CFG["atalhos"] if a["tipo"] == "comando"][0]
        out = self.ag.validar_atalho(dict(exist, nome="Renomeado"), self.ag.CFG["atalhos"], local=False)
        self.assertEqual(out["nome"], "Renomeado")

    def test_teclas_invalidas(self):
        with self.assertRaises(ValueError):
            self.ag.validar_atalho({"nome": "T", "tipo": "teclas", "valor": "ctrl+banana"}, [], False)
        ok = self.ag.validar_atalho({"nome": "T", "tipo": "teclas", "valor": "rctrl+ralt+m"}, [], False)
        self.assertEqual(ok["valor"], "rctrl+ralt+m")

    def test_sem_nome_ou_valor(self):
        for a in ({"nome": "", "tipo": "abrir", "valor": "x"}, {"nome": "a", "tipo": "abrir", "valor": ""}, {"nome": "a", "tipo": "?", "valor": "x"}):
            with self.assertRaises(ValueError):
                self.ag.validar_atalho(a, [], False)

    def test_app_e_aba(self):
        out = self.ag.validar_atalho({"nome": "M", "tipo": "teclas", "valor": "f5", "app": "Discord", "aba": "Discord"}, [], False)
        self.assertEqual(out["app"], "discord.exe")
        out = self.ag.validar_atalho({"nome": "M", "tipo": "teclas", "valor": "f5", "aba": "Geral"}, [], False)
        self.assertNotIn("aba", out)

    def test_aplicar_ajustes_salva_e_limita(self):
        self.ag.aplicar_ajustes({"alerta": {"cpu": 5, "gpu": 500}, "paginas_ocultas": ["Som", "Painel", "Hack"],
                                 "clima": {"cidade": "Toyota", "lat": 35.08, "lon": 137.15}}, local=False)
        cfg = json.loads(self.ag.CFG_PATH.read_text(encoding="utf-8"))
        self.assertEqual(cfg["alerta"]["cpu"], 30)
        self.assertEqual(cfg["alerta"]["gpu"], 100)
        self.assertEqual(cfg["paginas_ocultas"], ["Som"])
        self.assertEqual(cfg["clima"]["cidade"], "Toyota")
        with self.assertRaises(ValueError):
            self.ag.aplicar_ajustes({"clima": {"lat": 999, "lon": 0}}, local=False)

    def test_nome_de_arquivo_seguro(self):
        self.assertEqual(self.ag.nome_seguro("../../Windows/system32/x.exe"), "x.exe")
        self.assertEqual(self.ag.nome_seguro("CON.txt"), "_CON.txt")
        self.assertEqual(self.ag.nome_seguro('a<b>:c?.jpg'), "a_b__c_.jpg")
        self.assertEqual(self.ag.nome_seguro("   "), "arquivo")


class PlacaAmd(unittest.TestCase):
    def test_mapear_sensores_do_driver(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("amd_gpu", SRC / "amd_gpu.py")
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        sens = [(0, 0)] * 256
        sens[8], sens[27], sens[9], sens[14], sens[19], sens[23], sens[73] = (1, 51), (1, 54), (1, 52), (1, 0), (1, 5), (1, 20), (1, 26)
        d = m.mapear(sens)
        self.assertEqual((d["temp"], d["hotspot"], d["mem_temp"], d["fan_rpm"], d["uso"], d["watts"]), (51, 54, 52, 0, 5, 26))
        sens[73] = (0, 0)
        self.assertEqual(m.mapear(sens)["watts"], 20)          # sem potência da placa: usa a do chip
        self.assertNotIn("clock", m.mapear(sens))              # sensor não suportado não aparece
        sens[32] = (1, 58)
        self.assertEqual(m.mapear(sens)["cpu_temp"], 58)       # temperatura do processador, quando o driver informa

    def test_processo_separado_e_juntar(self):
        d = nova_pasta()
        (d / "app" / "amd_gpu.py").write_text(
            'import json,sys,time\n'
            'print(json.dumps({"estado":"ok","nome":"AMD Radeon RX Teste","temp":50,"hotspot":55,"watts":30,"uso":7}),flush=True)\n'
            'time.sleep(0.3)\n'
            'print(json.dumps({"estado":"ok","nome":"AMD Radeon RX Teste","temp":51,"hotspot":56,"watts":31,"uso":8}),flush=True)\n'
            'time.sleep(5)\n', encoding="utf-8")
        ag = carregar_agent(d); ag.DEMO = False; ag.IS_WIN = True
        async def roda():
            t = asyncio.ensure_future(ag.amd.run())
            await asyncio.sleep(1.2)
            snap = ag.amd.snapshot()
            ag.amd.parar(); t.cancel()
            return snap
        snap = asyncio.run(roda())
        self.assertEqual((snap["estado"], snap["temp"], snap["hotspot"]), ("ok", 51, 56))
        g, s = ag.juntar_amd(snap, [dict(nome="Placa de vídeo", uso=12.0, temp=None, watts=None, mem_usada=2000, mem_total=8000)], [])
        self.assertEqual((g[0]["nome"], g[0]["temp"], g[0]["uso"], g[0]["hotspot"]), ("AMD Radeon RX Teste", 51, 12.0, 56))
        self.assertTrue(any(x["nome"] == "GPU hotspot" for x in s))
        ag.CFG["amd_driver"] = False
        self.assertEqual(ag.amd.snapshot()["estado"], "desligado")


class Pareamento(unittest.TestCase):
    def test_codigo_confirmacao_e_limite(self):
        ag = carregar_agent(nova_pasta())
        from aiohttp.test_utils import TestClient, TestServer
        from aiohttp import web

        async def roda():
            app = web.Application()
            app.add_routes([web.post("/parear", ag.parear), web.get("/parear/estado", ag.parear_estado),
                            web.get("/api/codigo", ag.api_codigo)])
            async with TestClient(TestServer(app)) as c:
                cod = ag.codigo_atual()
                r = await c.post("/parear", json={"codigo": "000000" if cod != "000000" else "111111"})
                self.assertEqual(r.status, 403)
                r = await c.post("/parear", json={"codigo": cod[:3] + " " + cod[3:]},
                                 headers={"User-Agent": "Mozilla/5.0 (Linux; Android 10; SM-G960F) Chrome/120"})
                self.assertEqual(r.status, 200)
                pid = (await r.json())["pedido"]
                await asyncio.sleep(0.2)          # no modo demonstração o PC "permite" sozinho
                e = await (await c.get("/parear/estado", params={"id": pid})).json()
                self.assertEqual(e["estado"], "ok")
                chave = e["token"]
                self.assertNotEqual(chave, ag.CFG["token"])          # cada aparelho tem a sua chave
                d = ag.quem(chave, False)
                self.assertEqual(d["nome"], "SM-G960F · Chrome")
                self.assertNotIn(chave, json.dumps(ag.CFG))          # só o resumo (hash) fica guardado
                e = await (await c.get("/parear/estado", params={"id": pid})).json()
                self.assertEqual(e["estado"], "expirou")            # a chave é entregue uma vez só
                self.assertNotEqual(ag.codigo_atual(), cod)          # código vale uma vez
                r = await c.post("/parear", json={"codigo": cod})
                self.assertEqual(r.status, 403)
                for _ in range(5):
                    r = await c.post("/parear", json={"codigo": "999999"})
                self.assertEqual(r.status, 429)
                r = await c.get("/api/codigo")
                self.assertEqual(r.status, 200)

        asyncio.run(roda())

    def test_convite_do_qr_vale_uma_vez_e_negado(self):
        ag = carregar_agent(nova_pasta())
        from aiohttp.test_utils import TestClient, TestServer
        from aiohttp import web
        ag._caixa_permitir = lambda nome, ip: None  # alguém clicou em "Não permitir" no PC

        async def roda():
            app = web.Application()
            app.add_routes([web.post("/parear", ag.parear), web.get("/parear/estado", ag.parear_estado)])
            async with TestClient(TestServer(app)) as c:
                conv = ag.convite_atual()
                self.assertIn("?c=" + conv, ag.link_qr())
                self.assertNotIn(ag.CFG["token"], ag.link_qr())     # o QR não leva mais a chave
                r = await c.post("/parear", json={"convite": conv})
                pid = (await r.json())["pedido"]
                r = await c.post("/parear", json={"convite": conv})
                self.assertEqual(r.status, 403)
                ag.PEDIDOS[pid]["local"] = False
                await ag.confirmar_pareamento(pid)
                e = await (await c.get("/parear/estado", params={"id": pid})).json()
                self.assertEqual(e["estado"], "negado")

        asyncio.run(roda())


class Seguranca(unittest.TestCase):
    def test_migra_chave_antiga_para_aparelho(self):
        ag = carregar_agent(nova_pasta(config=json.dumps({"token": "chave-antiga-123"})))
        self.assertEqual(len(ag.CFG["aparelhos"]), 1)
        self.assertIsNotNone(ag.quem("chave-antiga-123", False))   # o celular de antes continua funcionando
        self.assertNotEqual(ag.CFG["token"], "chave-antiga-123")    # o PC ganhou uma chave só dele
        self.assertEqual(ag.quem(ag.CFG["token"], True), "pc")
        self.assertIsNone(ag.quem(ag.CFG["token"], False))          # a chave do PC não vale pela rede
        self.assertIsNone(ag.quem("errada", False))

    def test_pin_e_acoes_perigosas(self):
        ag = carregar_agent(nova_pasta())
        self.assertTrue(ag.acao_perigosa({"a": "energia", "cmd": "shutdown"}))
        self.assertFalse(ag.acao_perigosa({"a": "energia", "cmd": "lock"}))
        self.assertTrue(ag.acao_perigosa({"a": "controle", "ativo": True}))
        self.assertFalse(ag.acao_perigosa({"a": "controle", "ativo": False}))
        class W: _pm_dev = "abc"
        self.assertFalse(ag.precisa_pin(W(), {"a": "matar"}))      # sem PIN definido não pede
        ag.CFG["pin"] = ag._pin_gerar("4321")
        self.assertNotIn("4321", ag.CFG["pin"])
        self.assertTrue(ag.precisa_pin(W(), {"a": "matar"}))
        async def roda():
            self.assertFalse(await ag.conferir_pin(W(), "1111"))
            self.assertTrue(await ag.conferir_pin(W(), "4321"))
        asyncio.run(roda())
        self.assertFalse(ag.precisa_pin(W(), {"a": "matar"}))      # vale por alguns minutos
        class P: _pm_dev = "pc"
        ag.PIN_OK.clear()
        self.assertFalse(ag.precisa_pin(P(), {"a": "matar"}))      # no próprio PC não pede

    def test_pin_bloqueia_depois_de_5_erros(self):
        ag = carregar_agent(nova_pasta())
        ag.CFG["pin"] = ag._pin_gerar("2468")
        class W: _pm_dev = "abc"
        async def roda():
            for _ in range(5):
                await ag.conferir_pin(W(), "0000")
            with self.assertRaises(RuntimeError):
                await ag.conferir_pin(W(), "2468")
        asyncio.run(roda())


class AcessoEPc(unittest.TestCase):
    def test_acesso_temporario_vence_e_some_ao_ligar(self):
        ag = carregar_agent(nova_pasta())
        agora = time.time()
        ag.CFG["aparelhos"] = [
            {"id": "a1", "hash": ag._hash("fixo"), "nome": "Fixo", "tipo": "sempre", "criado": agora - 90 * 86400, "visto": agora - 60 * 86400},
            {"id": "a2", "hash": ag._hash("temp"), "nome": "Temp", "tipo": "temporario", "criado": agora, "visto": agora, "expira": agora + 3600},
            {"id": "a3", "hash": ag._hash("venc"), "nome": "Venc", "tipo": "temporario", "criado": agora, "visto": agora, "expira": agora - 1}]
        self.assertIsNotNone(ag.quem("fixo", False))      # fixo não vence, mesmo sem uso
        self.assertIsNotNone(ag.quem("temp", False))
        self.assertIsNone(ag.quem("venc", False))         # temporário vencido não entra
        ag.limpar_aparelhos_velhos()
        self.assertEqual([d["id"] for d in ag.CFG["aparelhos"]], ["a1", "a2"])
        ag.limpar_aparelhos_velhos(ao_ligar=True)         # PainelM ligou de novo: temporários acabam
        self.assertEqual([d["id"] for d in ag.CFG["aparelhos"]], ["a1"])

    def test_gerenciar_aparelhos_e_pin_so_no_pc(self):
        ag = carregar_agent(nova_pasta())
        class Ws:
            def __init__(self, dev): self._pm_dev = dev; self.msgs = []
            async def send_json(self, m): self.msgs.append(m)
        async def roda():
            cel = Ws("abc")
            for acao in ({"a": "aparelhos"}, {"a": "aparelho_remover", "id": "x"}, {"a": "pin_definir", "novo": "1234"},
                         {"a": "pin_remover"}, {"a": "novo_token"}, {"a": "avisar_conexao", "ativo": False}):
                with self.assertRaises(RuntimeError):
                    await ag.handle_extra(cel, acao, acao["a"])
            pc = Ws("pc")
            await ag.handle_extra(pc, {"a": "pin_definir", "novo": "1234"}, "pin_definir")
            self.assertTrue(ag.pin_definido())
            await ag.handle_extra(pc, {"a": "aparelhos"}, "aparelhos")
            self.assertEqual(pc.msgs[-1]["t"], "aparelhos")
        asyncio.run(roda())


class Vigia(unittest.TestCase):
    def test_reabre_se_cair_e_respeita_desligar(self):
        ag = carregar_agent(nova_pasta())
        dormir, chamar = ag.time.sleep, ag.subprocess.call
        self.addCleanup(setattr, ag.time, "sleep", dormir)
        self.addCleanup(setattr, ag.subprocess, "call", chamar)
        ag.time.sleep = lambda s: None
        for seq, chamadas in (([0xC0000005, 0], 2), ([ag.SAIDA_ATUALIZACAO], 1), ([1] * 10, 6)):
            fila = list(seq)
            feitas = []
            ag.subprocess.call = lambda cmd, **kw: (feitas.append(cmd), fila.pop(0))[1]
            ag._vigiar()
            self.assertEqual(len(feitas), chamadas)
            self.assertIn("--filho", feitas[0])
        self.assertIn("--silencioso", feitas[-1])          # ao reabrir, sem mostrar a página de conectar
        self.assertIn("caiu", (ag.BASE / "agent.log").read_text(encoding="utf-8"))


class RegistroDeBordo(unittest.TestCase):
    def test_guarda_30_min_e_salva_quando_esquenta(self):
        ag = carregar_agent(nova_pasta())
        ag.avisar_pc = lambda *a, **k: None
        async def roda():
            b = ag.Bordo()
            for i in range(1000):   # mais que 30 minutos de amostras
                b.ultima = 0
                b.amostra({"cpu": 20.0, "cpu_temp": 60, "ram": {"pct": 40}, "fps": {"estado": "ok", "fps": 144, "app": "RainbowSix.exe"},
                           "gpus": [{"uso": 90.0, "temp": 70, "hotspot": 80, "watts": 250, "fan_rpm": 1500, "clock": 2500}]})
            self.assertEqual(len(b.amostras), 900)
            for _ in range(3):      # hotspot crítico por 6 segundos
                b.ultima = 0
                b.amostra({"cpu": 20.0, "gpus": [{"temp": 90, "hotspot": 108}]})
            await asyncio.sleep(0.3)
            lst = b.lista()
            self.assertEqual(len(lst), 1)
            self.assertIn("temperatura crítica no hotspot", lst[0]["motivo"])
            csv = (ag.BORDO_DIR / lst[0]["nome"]).read_text(encoding="utf-8-sig")
            self.assertTrue(csv.startswith("Hora;CPU uso %;CPU °C"))
            self.assertIn("RainbowSix.exe", csv)
            pts = b.dados(lst[0]["nome"])
            self.assertLessEqual(len(pts), 320)
            self.assertEqual(pts[-1]["hotspot"], 108)
            with self.assertRaises(RuntimeError):
                b.dados("../config.json")              # não sai da pasta dos registros
            raw = (ag.BORDO_DIR / lst[0]["nome"]).read_bytes()
            self.assertNotIn(b"\r\r\n", raw)                  # sem linha em branco entre as linhas
            (ag.BORDO_DIR / "2026-12-12 07-49-00 velho.csv").write_bytes(raw.replace(b"\r\n", b"\r\r\n"))   # como a 1.9 gravava no Windows
            velho = b.dados("2026-12-12 07-49-00 velho.csv")
            self.assertTrue(all(p.get("gpu_temp") is not None for p in velho))   # o registro antigo abre certo
            await b.incidente("salvo por você")
            await b.incidente("salvo por você")        # o mesmo tipo não repete em 10 minutos
            self.assertEqual(len(b.lista()), 3)
        asyncio.run(roda())

    def test_ignora_relatorio_antigo_reenviado(self):
        ag = carregar_agent(nova_pasta())
        b = ag.Bordo()
        agora = __import__("datetime").datetime(2026, 12, 12, 6, 29).timestamp()
        antigo = ("Event[0]\n  Log Name: Application\n  Source: Windows Error Reporting\n  Description:\nBucket de falhas , tipo 0\n"
                  "Nome do Evento: LiveKernelEvent\nResposta: Não disponível\nP1: 141\nP2: ffff\n"
                  "Arquivos anexados:\n\\\\?\\C:\\Windows\\LiveKernelReports\\WATCHDOG\\WATCHDOG-20261211-1225.dmp\n"
                  "ID do Relatório: 795252ec-26e1-48c7-b0c3-a2200af93c2b\n")
        self.assertEqual(b.travamentos_novos(antigo, agora), [])           # reenvio de ontem: ignora
        novo = antigo.replace("20261211-1225", "20261212-0625").replace("795252ec", "11111111")
        self.assertEqual(b.travamentos_novos(novo, agora), ["141"])        # de 4 minutos atrás: conta
        self.assertEqual(b.travamentos_novos(novo, agora), [])             # o mesmo relatório não conta de novo
        self.assertEqual(b.travamentos_novos("Event[0] Nome do Evento: APPCRASH P1: 141", agora), [])

    def test_webhook_so_aceita_discord_e_so_no_pc(self):
        ag = carregar_agent(nova_pasta())
        class Ws:
            def __init__(self, dev): self._pm_dev = dev; self.msgs = []
            async def send_json(self, m): self.msgs.append(m)
        async def roda():
            with self.assertRaises(RuntimeError):
                await ag.handle(Ws("abc"), {"a": "bordo_webhook", "url": "https://discord.com/api/webhooks/1/x"})
            with self.assertRaises(RuntimeError):
                await ag.handle(Ws("pc"), {"a": "bordo_webhook", "url": "https://exemplo.com/roubar"})
            await ag.handle(Ws("pc"), {"a": "bordo_webhook", "url": "https://discord.com/api/webhooks/123/abc-DEF_1"})
            self.assertTrue(ag.CFG["bordo_webhook"].startswith("https://discord.com/api/webhooks/123/"))
        asyncio.run(roda())


class SomProtegido(unittest.TestCase):
    def test_r6_nao_aparece_e_nao_muda(self):
        ag = carregar_agent(nova_pasta())
        ag.DEMO = True
        async def roda():
            m = await ag.mixer.read()
            self.assertNotIn("rainbowsix.exe", [a["id"] for a in m["apps"]])
            self.assertIn("RainbowSix.exe", m["protegidos"])
            with self.assertRaises(RuntimeError):
                await ag.mixer.set("rainbowsix.exe", 0.1)
            with self.assertRaises(RuntimeError):
                await ag.mixer.set_rota("RainbowSix.exe", 0, "o2")
            await ag.mixer.set("spotify.exe", 0.3)         # os outros continuam funcionando
            ag.CFG["som_protegidos"] = []
            m = await ag.mixer.read()
            self.assertIn("rainbowsix.exe", [a["id"] for a in m["apps"]])
        asyncio.run(roda())


class LeituraHWiNFO(unittest.TestCase):
    @staticmethod
    def memoria(magic=0x53695748, ultimo=None, leituras=()):
        import struct
        sens = [b"CPU [#0]: AMD Ryzen 5 9600X", b"ASUS B650 (Nuvoton)"]
        s_off, s_tam = 44, 264 + 128
        e_off, e_tam = s_off + s_tam * len(sens), 316 + 144
        buf = bytearray(e_off + e_tam * len(leituras))
        struct.pack_into("<IIIqIIIIII", buf, 0, magic, 2, 1, int(ultimo if ultimo is not None else time.time()),
                         s_off, s_tam, len(sens), e_off, e_tam, len(leituras))
        for i, n in enumerate(sens):
            buf[s_off + i * s_tam + 8:s_off + i * s_tam + 8 + len(n)] = n
        for i, (tipo, idx, rot, un, v) in enumerate(leituras):
            o = e_off + i * e_tam
            struct.pack_into("<III", buf, o, tipo, idx, i)
            buf[o + 12:o + 12 + len(rot)] = rot
            buf[o + 268:o + 268 + len(un)] = un
            struct.pack_into("<d", buf, o + 284, v)
        return bytes(buf)

    def test_le_cpu_e_sensores(self):
        ag = carregar_agent(nova_pasta())
        buf = self.memoria(leituras=[(1, 0, b"Core Max", b"C", 71.0), (1, 0, b"CPU (Tctl/Tdie)", b"C", 68.5),
                                     (5, 0, b"CPU Package Power", b"W", 77.2), (3, 1, b"CPU", b"RPM", 1180.0),
                                     (2, 0, b"Vcore", b"V", 1.2), (1, 1, b"Desligado", b"C", -100.0)])
        estado, idade, sens, cpu_t, cpu_w = ag.HWiNFO.analisar(buf)
        self.assertEqual((estado, cpu_t, cpu_w), ("ok", 68.5, 77.2))     # Tctl/Tdie tem prioridade
        self.assertLess(idade, 5)
        self.assertEqual({x["g"] for x in sens}, {"temp", "power", "fan"})   # voltagem fica de fora
        self.assertTrue(all(x["hw"].startswith("HWiNFO · ") for x in sens))
        self.assertNotIn("Desligado", [x["nome"] for x in sens])            # valor absurdo ignorado

    def test_fechado_parado_e_lixo(self):
        ag = carregar_agent(nova_pasta())
        self.assertEqual(ag.HWiNFO.analisar(b"")[0], "fechado")
        self.assertEqual(ag.HWiNFO.analisar(self.memoria(magic=0x44414544))[0], "parado")
        self.assertEqual(ag.HWiNFO.analisar(b"x" * 500)[0], "fechado")
        velho = ag.HWiNFO.analisar(self.memoria(ultimo=time.time() - 120, leituras=[(1, 0, b"CPU", b"C", 60.0)]))
        self.assertGreater(velho[1], 100)                                     # idade alta = parou de atualizar
        cortado = self.memoria(leituras=[(1, 0, b"CPU", b"C", 60.0)] * 3)[:-200]
        self.assertEqual(len(ag.HWiNFO.analisar(cortado)[2]), 2)             # não lê além do fim


class AtualizacaoGitHub(unittest.TestCase):
    def test_compara_versoes(self):
        ag = carregar_agent(nova_pasta())
        n = ag.numeros_versao
        self.assertGreater(n("v2.0-beta"), n("1.9.2 beta"))
        self.assertGreater(n("v1.10"), n("1.9.2 beta"))
        self.assertEqual(n("v1.9.2-beta"), n("1.9.2 beta"))
        self.assertLess(n("v1.9"), n("1.9.2 beta"))

    def test_avisa_e_instala_na_demonstracao(self):
        ag = carregar_agent(nova_pasta())
        ag.DEMO = True
        async def roda():
            await ag.atualizacoes.verificar()
            e = ag.atualizacoes.estado()
            self.assertTrue(e["disponivel"])
            self.assertNotIn("url", e)                     # o link de download não vai para o celular
            await ag.atualizacoes.instalar()
            self.assertFalse(ag.atualizacoes.info["instalando"])
        asyncio.run(roda())
        self.assertTrue(ag.acao_perigosa({"a": "atualizar_agora"}))   # com PIN ligado, atualizar pede o PIN


class Macro(unittest.TestCase):
    def test_macro_respeita_tempo_e_permissao(self):
        ag = carregar_agent(nova_pasta())
        async def roda():
            loop = asyncio.get_running_loop()
            ag.MACRO.update(liberado_ate=time.time() + 60, cps=20, botao="l", cliques=0, rodando=True, fim=time.time() + 0.5)
            ag.MACRO["parar"] = __import__("threading").Event()
            await loop.run_in_executor(None, ag._macro_rodar, loop)
            self.assertFalse(ag.MACRO["rodando"])
            self.assertEqual(ag.MACRO["motivo"], "acabou o tempo")
            self.assertTrue(5 <= ag.MACRO["cliques"] <= 12)
            ag.MACRO.update(liberado_ate=time.time() - 1, rodando=True, fim=time.time() + 60, cliques=0)
            await loop.run_in_executor(None, ag._macro_rodar, loop)
            self.assertEqual(ag.MACRO["cliques"], 0)                 # sem permissão não clica
            ag.MACRO.update(liberado_ate=time.time() + 60, cps=20, rodando=True, fim=time.time() + 60, cliques=0, max=7)
            ag.MACRO["parar"] = __import__("threading").Event()
            await loop.run_in_executor(None, ag._macro_rodar, loop)
            self.assertEqual((ag.MACRO["cliques"], ag.MACRO["motivo"]), (7, "fez os 7 cliques"))   # para na quantidade
            ag.MACRO.update(liberado_ate=time.time() + 60, cps=1000, rodando=True, fim=time.time() + 0.5, cliques=0, max=0)
            ag.MACRO["parar"] = __import__("threading").Event()
            await loop.run_in_executor(None, ag._macro_rodar, loop)
            self.assertTrue(350 <= ag.MACRO["cliques"] <= 560, ag.MACRO["cliques"])   # ~1000 por segundo, em lotes
            ag.MACRO.update(liberado_ate=time.time() + 60, cps=500, rodando=True, fim=time.time() + 60, cliques=0, max=50)
            ag.MACRO["parar"] = __import__("threading").Event()
            await loop.run_in_executor(None, ag._macro_rodar, loop)
            self.assertEqual(ag.MACRO["cliques"], 50)                # rápido e mesmo assim exato na quantidade
        asyncio.run(roda())


if __name__ == "__main__":
    unittest.main(verbosity=2)
