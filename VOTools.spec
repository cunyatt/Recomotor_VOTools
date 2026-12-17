# -*- mode: python ; coding: utf-8 -*-
# Receta de PyInstaller (carpeta, sin consola):
# - Windows: dist\VOTools\VOTools.exe (COMPILAR_APP.bat).
# - macOS: dist/VOTools.app (COMPILAR_APP_macOS.command).
# Ver EMPAQUETADO_VOTools.md.
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

raiz = Path(SPECPATH)
# VOTOOLS_CONSOLA=1 compila con ventana de consola para ver errores al diagnosticar.
consola = os.environ.get("VOTOOLS_CONSOLA") == "1"
es_mac = sys.platform == "darwin"
icono = raiz / "assets" / "votools.ico"
# macOS quiere .icns para el .app (el .ico sigue yendo dentro para la ventana).
icono_ejecutable = raiz / "assets" / ("votools.icns" if es_mac else "votools.ico")
paquete = raiz / "assets" / "credenciales.bin"

datas = [(str(icono), "assets")]
# Letra Inter del diseño Recomotor (ui/theme.py la carga desde assets/fonts).
datas += [(str(f), "assets/fonts") for f in sorted((raiz / "assets" / "fonts").iterdir())]
if paquete.is_file():
    datas.append((str(paquete), "assets"))
else:
    print("AVISO: falta assets/credenciales.bin; el .exe no llevará credenciales compartidas.")

# Los módulos de la app se importan al abrirlos (modules.py): se incluyen todos.
hiddenimports = collect_submodules("vo_tools") + collect_submodules("src")
# Connectors de xat (paquet recomotor-conectors): molts s'importen dins de funcions.
hiddenimports += collect_submodules("recomotor_conectors")
# El asistente de Chats importa el SDK de Claude solo al pedir un borrador.
hiddenimports += collect_submodules("anthropic")

# curl_cffi (Ecooparts/Cloudflare) lleva una DLL de libcurl y certificados propios.
datas_curl, binarios_curl, imports_curl = collect_all("curl_cffi")
datas += datas_curl
hiddenimports += imports_curl

# Partes de Qt que la app no usa: el .exe pesa bastante menos sin ellas.
# Qt WebEngine SÍ va (WhatsApp Web de «Chats», 08/11/2026) y con él lo que necesitan
# sus DLL: Qt6WebEngineCore → Quick, Qml, Positioning, WebChannel; Qt6WebEngineWidgets
# → QuickWidgets, PrintSupport. QtWebEngineQuick (QML) no hace falta.
excludes = [
    "PySide6.QtWebEngineQuick",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.QtMultimedia",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtPdf",
    "PySide6.QtBluetooth", "PySide6.QtSensors",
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

# Qt WebEngine trae ficheros que la app no usa (~130 MB): los de depuración, las
# herramientas de desarrollador y las traducciones de Chromium a ~50 idiomas (se
# dejan es, ca, en y fr; si falta el del PC, Chromium usa en-US).
_IDIOMAS_WEB = ("es.pak", "ca.pak", "en-US.pak", "en-GB.pak", "fr.pak")


def _sobra(destino: str) -> bool:
    d = destino.replace("\\", "/")
    if d.endswith((".debug.pak", ".debug.bin")) or "qtwebengine_devtools_resources" in d:
        return True
    return "/qtwebengine_locales/" in d and not d.endswith(_IDIOMAS_WEB)


a.datas = [x for x in a.datas if not _sobra(x[0])]
a.binaries = [x for x in a.binaries if not _sobra(x[0])]
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="VOTools",
    console=consola,
    icon=str(icono_ejecutable),
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="VOTools", upx=False)

if es_mac:
    sys.path.insert(0, str(raiz))
    from vo_tools import __version__

    app = BUNDLE(
        coll,
        name="VOTools.app",
        icon=str(icono_ejecutable),
        bundle_identifier="com.recomotor.votools",
        version=__version__,
        info_plist={
            "CFBundleName": "VOTools",
            "CFBundleDisplayName": "VOTools",
            "CFBundleShortVersionString": __version__,
            "CFBundleVersion": __version__,
            "LSMinimumSystemVersion": "12.0",
            "NSHighResolutionCapable": True,
            # Sigue el modo claro/oscuro del sistema (el tema "Como macOS").
            "NSRequiresAquaSystemAppearance": False,
            # WhatsApp Web (Qt WebEngine) puede pedir micro/cámara para notas de voz.
            "NSMicrophoneUsageDescription": "WhatsApp Web puede usar el micrófono para notas de voz.",
            "NSCameraUsageDescription": "WhatsApp Web puede usar la cámara.",
        },
    )
