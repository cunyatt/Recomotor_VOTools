@echo off
cd /d "%~dp0"
rem Abre la app con ventana (VOTools). El menú de consola sigue en Iniciar.bat.
start "" pythonw -m vo_tools
if errorlevel 1 (
    echo.
    echo No se ha podido abrir la app. Ejecuta antes Instalar.bat.
    pause
)
