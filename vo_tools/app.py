"""Punto de arranque: ``python -m vo_tools`` (o VOTools.exe).

1. Ajusta Windows (id de la app para la barra de tareas) y la salida de texto.
   En macOS no hace falta nada: el .app ya lleva su nombre e icono.
2. Crea la aplicación Qt con el tema guardado.
3. Restaura las credenciales compartidas que falten (paquete del instalador).
4. Si el PC no tiene usuario del CRM, pide el login una sola vez.
5. Abre la ventana principal con el primer módulo y consulta en segundo
   plano los pendientes de cada plataforma (solo lectura).

``--comprobar`` abre la ventana y sale enseguida (sin login ni red): sirve
para verificar que un .exe recién compilado arranca.
"""

from __future__ import annotations

import os
import sys

from vo_tools import APP_NOMBRE, __version__


def _ruta_registro():
    from src.lib.credencials import appdata_dir
    return appdata_dir() / "votools_errores.log"


def _preparar_salida() -> None:
    """En el .exe sin consola sys.stdout/stderr son None y cualquier print del
    núcleo (p.ej. los [--dry-run]) petaría. stdout va a nul; stderr y las
    trazas de fallos graves (faulthandler) van a votools_errores.log, para
    poder diagnosticar un cierre inesperado en el PC de un compañero."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        try:
            sys.stderr = open(_ruta_registro(), "a", encoding="utf-8", buffering=1)  # noqa: SIM115
            import faulthandler
            faulthandler.enable(file=sys.stderr)
        except OSError:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    for flujo in (sys.stdout, sys.stderr):
        try:
            flujo.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def _ajustar_windows() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            f"Recomotor.{APP_NOMBRE}.{__version__}")
    except (AttributeError, OSError):
        pass


def _restaurar_credenciales() -> None:
    from vo_tools import credenciales_bundle
    try:
        credenciales_bundle.restaurar()
    except Exception as e:  # noqa: BLE001 — sin paquete válido la app abre igual
        print(f"Aviso: no se han podido restaurar las credenciales compartidas: {e}",
              file=sys.stderr)


def _ruta_icono():
    from pathlib import Path
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / "votools.ico"


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    comprobar = "--comprobar" in argv
    if comprobar:
        # Verificar el .exe no es usar la app: ni registro de uso ni subida a Drive.
        from src.ia.almacen import SIN_DATOS
        os.environ[SIN_DATOS] = "1"
    _preparar_salida()
    _ajustar_windows()

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from vo_tools.launcher import MainWindow
    from vo_tools.ui import theme

    app = QApplication(argv)
    app.setApplicationName(APP_NOMBRE)
    app.setApplicationVersion(__version__)
    app.setOrganizationName("RecomotorAHK")
    if _ruta_icono().is_file():
        app.setWindowIcon(QIcon(str(_ruta_icono())))
    theme.aplicar_tema(app, theme.cargar_preferencia())

    if not comprobar:
        _restaurar_credenciales()
        from vo_tools.cloudflare_solver import setup as _setup_cf
        _setup_cf()
        from vo_tools.login_crm import DialogoLogin, necesita_login
        if necesita_login() and DialogoLogin().exec() != DialogoLogin.DialogCode.Accepted:
            return 0

    ventana = MainWindow()
    ventana.show()
    if not comprobar:
        from vo_tools import uso
        uso.registrar("inicio")
        # Pendientes de cada plataforma en segundo plano (solo lectura).
        QTimer.singleShot(0, ventana.consultar_pendientes)
    if comprobar:
        # Lo que los clientes cargan con try/except no salta al abrir módulos:
        # si falta, el .exe compilado no vale (p.ej. Ecooparts sin curl_cffi).
        faltan = dependencias_que_faltan()
        if faltan:
            print("Faltan en el .exe: " + ", ".join(faltan), file=sys.stderr)
            _cerrar_limpio(app, ventana)
            return 3
        # Abrir cada módulo detecta en el .exe cualquier import que falte.
        from vo_tools.modules import modulos_visibles
        for m in modulos_visibles():
            ventana.abrir(m.key)
        QTimer.singleShot(800, app.quit)
    elif getattr(sys, "frozen", False):
        # Solo en el .exe: desde el código fuente se actualiza con git pull.
        QTimer.singleShot(2000, ventana.buscar_actualizaciones)
    codigo = app.exec()
    if not comprobar:
        from vo_tools import uso
        uso.registrar("cierre")
    _cerrar_limpio(app, ventana)
    return codigo


DEPENDENCIAS_OBLIGATORIAS = ("curl_cffi.requests", "httpx", "bs4", "cryptography",
                             "anthropic")


def dependencias_que_faltan() -> list[str]:
    import importlib
    faltan = []
    for modulo in DEPENDENCIAS_OBLIGATORIAS:
        try:
            importlib.import_module(modulo)
        except ImportError:
            faltan.append(modulo)
    return faltan


def _cerrar_limpio(app, ventana) -> None:
    """Destruye la ventana mientras QApplication sigue viva. Sin esto Python
    libera los objetos de Qt en cualquier orden al salir y Windows corta a veces
    con «access violation» (visto 03/11/2026: 4 de 8 cierres, también fuera
    del .exe)."""
    from PySide6.QtCore import QCoreApplication, QEvent, QThreadPool

    QThreadPool.globalInstance().waitForDone(3000)
    ventana.close()
    ventana.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
