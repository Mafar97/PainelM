# PainelM

Painel no celular (Android/iPhone, pelo navegador) para ver e controlar o PC com Windows: temperaturas, FPS, música, mesa de som, atalhos, teclado e mouse, arquivos, macro de clique e registro de bordo. Criado por Mafar. **BETA.**

## Instalar

1. Abra a [última versão](../../releases/latest) e baixe o **PainelM.zip**.
2. Extraia numa pasta (pode ser em qualquer disco).
3. Abra o **Guia do PainelM.html** e siga os passos (começa pelo **Instalar PainelM**).

## Atualizar

O PainelM procura versões novas aqui sozinho e avisa no celular (⚙️ Ajustes → Atualizações). Também dá para usar o **Atualizar PainelM** (ou o ícone perto do relógio → Atualizar PainelM): ele baixa daqui a versão mais nova, guarda uma cópia de segurança e mantém suas configurações.

## Para quem mexe no código

- `app/agent.py`: o servidor que roda no PC. `app/web/`: as páginas do celular e do PC.
- `dev/test_agent.py`: testes (`python dev/test_agent.py`).
- Mudar `VERSAO` em `app/agent.py` e enviar para a `main` publica uma versão nova sozinho (veja `.github/workflows/publicar.yml`). A mensagem do commit vira as novidades da versão.
