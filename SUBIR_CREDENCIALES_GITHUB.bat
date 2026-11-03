@echo off
rem Cifra las credenciales compartidas de ESTE ordenador y las sube como secreto
rem CREDENCIALES_BIN_B64 del repo, para que GitHub Actions las meta en el
rem instalador. Volver a lanzarlo solo si cambia alguna cuenta compartida o el
rem token de actualizaciones. Necesita GitHub CLI (gh) con sesion iniciada.
cd /d "%~dp0"

echo === Subir credenciales compartidas a GitHub ===
echo.
if not exist "%APPDATA%\RecomotorAHK\cred_actualizaciones.json" (
    echo AVISO: falta el token de actualizaciones. Lanza antes set_Credenciales_Actualizaciones.bat
    goto :error
)
python -m vo_tools.credenciales_bundle empaquetar
if errorlevel 1 goto :error

echo.
powershell -NoProfile -Command "[Convert]::ToBase64String([IO.File]::ReadAllBytes('assets\credenciales.bin')) | gh secret set CREDENCIALES_BIN_B64 --repo cunyatt/Recomotor_VOTools"
if errorlevel 1 goto :error
echo.
echo Listo: secreto CREDENCIALES_BIN_B64 actualizado.
pause
exit /b 0

:error
echo.
echo ERROR: no se ha subido el secreto. Revisa el mensaje de arriba.
pause
exit /b 1
