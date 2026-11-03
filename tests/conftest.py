"""Pruebas sin pantalla: Qt en modo offscreen y una sola QApplication."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    from vo_tools.ui import theme

    app = QApplication.instance() or QApplication([])
    theme.aplicar_tema(app, "claro")  # tema fijado: las pruebas no dependen de Windows
    return app


@pytest.fixture
def esperar_hilos(qapp):
    """Espera a que acaben las tareas de run_in_thread y procesa sus señales."""
    from PySide6.QtCore import QThreadPool

    def _esperar():
        QThreadPool.globalInstance().waitForDone(5000)
        for _ in range(5):
            qapp.processEvents()

    return _esperar
