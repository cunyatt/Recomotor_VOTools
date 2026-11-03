# -*- mode: python ; coding: utf-8 -*-
# Receta de PyInstaller para dist\VOTools\VOTools.exe (carpeta, sin consola).
# Se lanza desde COMPILAR_APP.bat; ver EMPAQUETADO_VOTools.md.
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

raiz = Path(SPECPATH)
# VOTOOLS_CONSOLA=1 compila con ventana de consola para ver errores al diagnosticar.
consola = os.environ.get("VOTOOLS_CONSOLA") == "1"
icono = raiz / "assets" / "votools.ico"
paquete = raiz / "assets" / "credenciales.bin"

datas = [(str(icono), "assets")]
if paquete.is_file():
    datas.append((str(paquete), "assets"))
else:
    print("AVISO: falta assets/credenciales.bin; el .exe no llevará credenciales compartidas.")

# Los módulos de la app se importan al abrirlos (modules.py): se incluyen todos.
hiddenimports = collect_submodules("vo_tools") + collect_submodules("src")

# curl_cffi (Ecooparts/Cloudflare) lleva una DLL de libcurl y certificados propios.
datas_curl, binarios_curl, imports_curl = collect_all("curl_cffi")
datas += datas_curl
hiddenimports += imports_curl

# Partes de Qt que la app no usa: el .exe pesa bastante menos sin ellas.
excludes = [
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtQml",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.QtMultimedia",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtPdf",
    "PySide6.QtBluetooth", "PySide6.QtPositioning", "PySide6.QtSensors",
    "tkinter", "pytest",
]

a = Analysis(
    [str(raiz / "lanzar_votools.py")],
    pathex=[str(raiz)],
    binaries=binarios_curl,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="VOTools",
    console=consola,
    icon=str(icono),
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="VOTools", upx=False)
