"""Punto de arranque: ``python -m vo_tools``.

1. Ajusta Windows (id de la app para la barra de tareas) y la salida de texto.
2. Crea la aplicación Qt con el tema guardado.
3. Abre la ventana principal con el primer módulo.
"""

from __future__ import annotations

import os
import sys

from vo_tools import APP_NOMBRE, __version__


def _preparar_salida() -> None:
    # En el .exe sin consola sys.stdout es None y cualquier print del núcleo
    # (p.ej. los [--dry-run]) petaría: se manda a nul.
    for nombre in ("stdout", "stderr"):
        flujo = getattr(sys, nombre)
        if flujo is None:
            setattr(sys, nombre, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115
        else:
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


def main(argv: list[str] | None = None) -> int:
    _preparar_salida()
    _ajustar_windows()

    from PySide6.QtWidgets import QApplication

    from vo_tools.launcher import MainWindow
    from vo_tools.ui import theme

    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NOMBRE)
    app.setApplicationVersion(__version__)
    app.setOrganizationName("RecomotorAHK")
    theme.aplicar_tema(app, theme.cargar_preferencia())

    ventana = MainWindow()
    ventana.show()
    return app.exec()
