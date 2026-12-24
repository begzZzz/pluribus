@echo off
rem Abre o Pluribus. Na primeira vez, prepara o ambiente (precisa do Python 3.12 ou mais novo).
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Preparando o Pluribus pela primeira vez. Isso leva alguns minutos...
  py -3 -m venv .venv || goto :falhou
)
".venv\Scripts\python.exe" -c "import importlib.metadata as m, PySide6.QtQuick, PySide6.QtMultimedia, PySide6.QtPdf, mcp, winpty; assert m.version('pluribus') == '1.0.0'" >nul 2>nul
if errorlevel 1 (
  echo Instalando o que falta...
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -e . || goto :falhou
)
start "" ".venv\Scripts\pythonw.exe" -m pluribus.desktop
exit /b 0

:falhou
echo.
echo Nao foi possivel preparar o Pluribus. Confira a internet e se o Python esta instalado (python.org).
pause
exit /b 1
