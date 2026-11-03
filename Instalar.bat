@echo off
cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
    echo.
    echo No se encuentra Python instalado en este ordenador.
    echo.
    echo   1. Ve a https://www.python.org/downloads/
    echo   2. Descarga e instala la ultima version.
    echo   3. IMPORTANTE: en el instalador, marca la casilla
    echo      "Add python.exe to PATH" antes de darle a Install.
    echo   4. Cuando termine, vuelve a ejecutar este Instalar.bat.
    echo.
    pause
    exit /b 1
)

echo Instalando dependencias, puede tardar un minuto...
python -m pip install --upgrade pip >nul 2>&1
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo ERROR al instalar las dependencias. Copia el mensaje de arriba
    echo y pidele ayuda a quien te dio este programa.
    pause
    exit /b 1
)

echo.
echo Listo. Ahora:
echo   1. Ejecuta set_Credenciales_Opisto.bat (una vez, pide el usuario y
echo      contrasena de la cuenta de Opisto Connect).
echo   2. Ejecuta set_Credenciales_VO.bat (una vez, tu propio login de
echo      VentaOnline/CRM).
echo   3. A partir de ahi, usa Iniciar.bat siempre que quieras abrir el
echo      programa.
echo.
pause
