@echo off
rem Compila VOTools: pruebas, paquete cifrado de credenciales, .exe y (si Inno
rem Setup está instalado) el instalador. Ver EMPAQUETADO_VOTools.md.
cd /d "%~dp0"

echo === VOTools: compilar ===
echo.
echo --- Dependencias ---
python -m pip install -r requirements-dev.txt
if errorlevel 1 goto :error

echo.
echo --- Pruebas ---
python -m pytest -q
if errorlevel 1 goto :error

echo.
echo --- Paquete cifrado de credenciales compartidas ---
echo (se cogen los cred_*.json de ESTE ordenador: iran dentro del instalador)
python -m vo_tools.credenciales_bundle empaquetar
if errorlevel 1 goto :error

echo.
echo --- PyInstaller ---
python -m PyInstaller VOTools.spec --noconfirm --clean
if errorlevel 1 goto :error

echo.
echo --- Comprobacion de arranque del .exe ---
start "" /wait "dist\VOTools\VOTools.exe" --comprobar
if errorlevel 1 goto :error
echo El .exe arranca bien: dist\VOTools\VOTools.exe

rem Inno Setup 7 (recomendado) o 6, instalado para todos o solo para este usuario.
set "ISCC="
for %%D in ("%ProgramFiles%\Inno Setup 7" "%ProgramFiles(x86)%\Inno Setup 7" "%LOCALAPPDATA%\Programs\Inno Setup 7" "%ProgramFiles(x86)%\Inno Setup 6" "%ProgramFiles%\Inno Setup 6" "%LOCALAPPDATA%\Programs\Inno Setup 6") do (
    if not defined ISCC if exist "%%~D\ISCC.exe" set "ISCC=%%~D\ISCC.exe"
)
if not defined ISCC for /f "delims=" %%I in ('where ISCC.exe 2^>nul') do if not defined ISCC set "ISCC=%%I"
rem Fuera del bloque: la ruta puede llevar "(x86)" y cerraria el parentesis.
if defined ISCC echo Inno Setup: "%ISCC%"
if defined ISCC (
    echo.
    echo --- Inno Setup ---
    "%ISCC%" VOTools.iss
    if errorlevel 1 goto :error
    echo.
    echo Listo: Output\VOTools_Setup.exe
) else (
    echo.
    echo No se encuentra Inno Setup 7 ni 6. Instalalo y abre VOTools.iss -^> Compile,
    echo o vuelve a lanzar este .bat: saldra Output\VOTools_Setup.exe
)
echo.
pause
exit /b 0

:error
echo.
echo ERROR: se ha parado la compilacion. Revisa el mensaje de arriba.
pause
exit /b 1
