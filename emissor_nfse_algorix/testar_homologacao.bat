@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo  Sendix - teste na PRODUCAO RESTRITA (ambiente de teste do governo)
echo  As notas NAO tem valor fiscal. Envia no maximo 1 nota por vez.
echo ============================================================
echo.
echo Antes: preencha arquivo_pfx no config.ini e deixe 1 nota "A emitir"
echo na planilha, salva no Excel.
echo.
set /p PLAN=Arraste aqui a planilha e tecle Enter:
python emitir_nfse.py %PLAN% --modo homologacao --limite 1
echo.
echo Copie tudo o que apareceu acima e envie para o desenvolvedor.
pause
