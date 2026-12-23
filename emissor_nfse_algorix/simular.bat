@echo off
cd /d "%~dp0"
set /p PLAN=Arraste aqui a planilha do mes e tecle Enter: 
python emitir_nfse.py %PLAN%
pause
