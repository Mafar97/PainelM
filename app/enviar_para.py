"""PainelM - "Enviar para → PainelM (celular)" (botão direito do mouse no Windows).

Copia os arquivos escolhidos para a pasta  Downloads\\PainelM\\Para o celular.
Pastas viram um arquivo .zip. O celular vê a lista na página Enviar.
"""
import json
import os
import shutil
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent


def pasta_destino():
    try:
        cfg = json.loads((BASE / "config.json").read_text(encoding="utf-8-sig"))
        p = cfg.get("pasta_recebidos")
    except (OSError, ValueError):
        p = None
    base = Path(p) if p else Path.home() / "Downloads" / "PainelM"
    destino = base / "Para o celular"
    destino.mkdir(parents=True, exist_ok=True)
    return destino


def livre(pasta, nome):
    alvo = pasta / nome
    base, ext = os.path.splitext(nome)
    n = 1
    while alvo.exists():
        alvo = pasta / f"{base} ({n}){ext}"
        n += 1
    return alvo


def aviso(texto, erro=False):
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, texto, "PainelM", 0x10 if erro else 0x40)
    else:
        print(texto)


def main(arquivos):
    if not arquivos:
        aviso('Clique com o botão direito num arquivo e escolha "Enviar para → PainelM (celular)".')
        return
    destino = pasta_destino()
    falhas = []
    for a in arquivos:
        origem = Path(a)
        try:
            if origem.is_dir():
                alvo = livre(destino, origem.name + ".zip")
                shutil.make_archive(str(alvo.with_suffix("")), "zip", root_dir=origem.parent, base_dir=origem.name)
            elif origem.is_file():
                tmp = livre(destino, origem.name + ".tmp")
                shutil.copy2(origem, tmp)  # copia com nome temporário: o celular só vê quando terminar
                tmp.replace(livre(destino, origem.name))
            else:
                falhas.append(origem.name)
        except OSError:
            falhas.append(origem.name)
    if falhas:
        aviso("Não consegui enviar: " + ", ".join(falhas), erro=True)


if __name__ == "__main__":
    main(sys.argv[1:])
