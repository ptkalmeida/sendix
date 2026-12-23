@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo  Sendix - instalacao
echo ============================================================
echo.
where python >nul 2>nul
if errorlevel 1 (
  echo [ERRO] Python nao encontrado.
  echo Instale o Python 3.12 ou mais novo em https://www.python.org/downloads/
  echo e MARQUE a opcao "Add python.exe to PATH" na primeira tela do instalador.
  echo Depois feche esta janela e rode instalar.bat de novo.
  pause
  exit /b 1
)
python --version
echo.
echo Instalando as bibliotecas (openpyxl, lxml, cryptography, requests)...
python -m pip install --upgrade pip >nul
python -m pip install -r requirements.txt
if errorlevel 1 (
  echo [ERRO] Falha ao instalar as bibliotecas. Verifique a internet e tente de novo.
  pause
  exit /b 1
)
echo.
echo Rodando os testes automaticos (sem internet e sem certificado)...
python -m unittest discover -s tests
if errorlevel 1 (
  echo [ERRO] Algum teste falhou. Envie esta tela para o desenvolvedor.
  pause
  exit /b 1
)
echo.
echo ============================================================
echo  Tudo pronto. Proximo passo: simular.bat
echo ============================================================
pause
