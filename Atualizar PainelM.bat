@echo off
rem Abre o atualizador numa janela separada (assim este arquivo pode ser trocado durante a atualização)
start "Atualizar PainelM" powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0app\atualizar.ps1" -Zip "%~1"
