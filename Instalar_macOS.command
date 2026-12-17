#!/bin/bash
# macOS: prepara el código fuente para usarlo sin el .app (equivale a Instalar.bat).
# Crea un entorno de Python propio en .venv (macOS no deja instalar en el del sistema).
cd "$(dirname "$0")" || exit 1

PY=""
for c in python3.14 python3.13 python3.12 python3; do
    if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi
done
if [ -z "$PY" ] || ! "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
    echo
    echo "No se encuentra Python 3.11 o más nuevo en este Mac."
    echo
    echo "  1. Ve a https://www.python.org/downloads/macos/"
    echo "  2. Descarga e instala la última versión."
    echo "  3. Vuelve a abrir este Instalar_macOS.command."
    echo
    read -r -p "Pulsa Intro para cerrar..."
    exit 1
fi

echo "Instalando dependencias en .venv, puede tardar unos minutos..."
"$PY" -m venv .venv || exit 1
.venv/bin/python -m pip install --upgrade pip >/dev/null 2>&1
if ! .venv/bin/python -m pip install -r requirements.txt; then
    echo
    echo "ERROR al instalar las dependencias. Copia el mensaje de arriba"
    echo "y pídele ayuda a quien te dio este programa."
    read -r -p "Pulsa Intro para cerrar..."
    exit 1
fi

echo
echo "Listo. Abre la app con Iniciar_App.command."
read -r -p "Pulsa Intro para cerrar..."
