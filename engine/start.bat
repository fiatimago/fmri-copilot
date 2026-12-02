@echo off
REM Inicia el motor local de fMRI Copilot desde Windows (doble clic). Corre dentro de WSL Ubuntu.
REM Deja esta ventana abierta mientras uses la pagina Procesamiento. Ctrl+C para detenerlo.
setlocal
set "HERE=%~dp0"
for /f "usebackq delims=" %%i in (`wsl -e wslpath -a "%HERE:~0,-1%"`) do set "WSLHERE=%%i"
if "%WSLHERE%"=="" (
  echo No pude convertir la ruta para WSL. Revisa que WSL Ubuntu este instalado.
  pause
  exit /b 1
)
wsl -e bash -lc "cd '%WSLHERE%' && bash ./start.sh"
pause
