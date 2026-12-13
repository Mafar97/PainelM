@echo off
cd /d "%~dp0"
if not exist "%~dp0app\.venv\Scripts\pythonw.exe" (
  echo  O PainelM ainda nao foi instalado. Dando dois cliques em "Instalar PainelM"...
  call "%~dp0Instalar PainelM.bat"
  exit /b
)
start "" "%~dp0app\.venv\Scripts\pythonw.exe" "%~dp0app\agent.py"
