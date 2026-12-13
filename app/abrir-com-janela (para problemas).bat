@echo off
chcp 65001 >nul
title PainelM (modo com janela)
cd /d "%~dp0"
".venv\Scripts\python.exe" "%~dp0agent.py"
pause
