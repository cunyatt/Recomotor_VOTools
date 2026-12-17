#!/bin/bash
# macOS: abre la app desde el código fuente (equivale a Iniciar_App.bat).
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then
    echo "Falta el entorno de Python. Ejecuta antes Instalar_macOS.command."
    read -r -p "Pulsa Intro para cerrar..."
    exit 1
fi
nohup .venv/bin/python -m vo_tools >/dev/null 2>&1 &
