@echo off
cd /d "%~dp0"
python menu.py
if errorlevel 1 (
    echo.
    echo Si esto es la primera vez que lo usas, ejecuta antes Instalar.bat
    echo y despues set_Credenciales_Opisto.bat / set_Credenciales_VO.bat.
    pause
)
