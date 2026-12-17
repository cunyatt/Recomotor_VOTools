#!/bin/bash
# macOS: compila VOTools.app y el zip que se reparte (equivale a COMPILAR_APP.bat).
# Pruebas, paquete cifrado de credenciales, VOTools.app con PyInstaller,
# comprobación de arranque y Output/VOTools_macOS.zip. Ver EMPAQUETADO_VOTools.md.
cd "$(dirname "$0")" || exit 1

error() {
    echo
    echo "ERROR: se ha parado la compilación. Revisa el mensaje de arriba."
    read -r -p "Pulsa Intro para cerrar..."
    exit 1
}

echo "=== VOTools: compilar para macOS ==="
if [ ! -x .venv/bin/python ]; then
    python3 -m venv .venv || error
fi
PY=.venv/bin/python

echo; echo "--- Dependencias ---"
"$PY" -m pip install -r requirements-dev.txt || error

echo; echo "--- Pruebas ---"
"$PY" -m pytest -q || error

echo; echo "--- Paquete cifrado de credenciales compartidas ---"
echo "(se cogen los cred_*.json de ESTE ordenador: irán dentro de la app)"
"$PY" -m vo_tools.credenciales_bundle empaquetar || error

echo; echo "--- PyInstaller ---"
"$PY" -m PyInstaller VOTools.spec --noconfirm --clean || error

echo; echo "--- Comprobación de arranque de VOTools.app ---"
dist/VOTools.app/Contents/MacOS/VOTools --comprobar || error
echo "La app arranca bien: dist/VOTools.app"

echo; echo "--- Zip para repartir ---"
mkdir -p Output
rm -f Output/VOTools_macOS.zip
# ditto conserva los enlaces y la firma del .app (zip a secas los rompe).
ditto -c -k --sequesterRsrc --keepParent dist/VOTools.app Output/VOTools_macOS.zip || error
echo; echo "Listo: Output/VOTools_macOS.zip"
read -r -p "Pulsa Intro para cerrar..."
