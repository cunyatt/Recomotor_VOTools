"""Pruebas sin pantalla: Qt en modo offscreen y una sola QApplication."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Las pruebas nunca registran uso ni suben a Drive (salvo las que lo activan).
os.environ["VOTOOLS_SIN_DATOS_IA"] = "1"


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    from vo_tools.ui import theme

    app = QApplication.instance() or QApplication([])
    theme.aplicar_tema(app, "claro")  # tema fijado: las pruebas no dependen de Windows
    yield app
    _cerrar_qt(app)


def _cerrar_qt(app) -> None:
    """Destruye las ventanas de las pruebas con QApplication aún viva. Sin esto
    Python libera los objetos de Qt en cualquier orden al salir y el proceso
    revienta al final (Segmentation fault / exit 1 en GitHub Actions, visto
    04/11/2026 con 469 pruebas en verde). Lo mismo que hace la app al cerrar."""
    import gc

    from PySide6.QtCore import QCoreApplication, QEvent, Qt, QThreadPool
    from PySide6.QtWidgets import QApplication

    QThreadPool.globalInstance().waitForDone(5000)
    for w in QApplication.topLevelWidgets():
        w.close()
        # Los desplegables (p. ej. el de un QCompleter) los borra su dueño: borrarlos
        # aparte los borraba dos veces y Qt abortaba al salir (visto 07/11/2026).
        if w.windowType() != Qt.WindowType.Popup:
            w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    gc.collect()


@pytest.fixture(autouse=True)
def _datos_ia_en_temporal(tmp_path, tmp_path_factory):
    """Ejemplos y registro de uso a una carpeta temporal: las pruebas no escriben en
    el %APPDATA% de verdad. Al acabar tampoco vuelve al de verdad (un temporizador
    que salte después escribiría allí)."""
    from src.ia import almacen
    almacen.usar(almacen.Almacen(tmp_path / "datos_ia", pc="PRUEBAS"))
    yield
    almacen.usar(almacen.Almacen(tmp_path_factory.getbasetemp() / "datos_ia_fin", pc="PRUEBAS"))


@pytest.fixture(autouse=True)
def _credenciales_en_temporal(tmp_path, monkeypatch):
    """Ninguna prueba lee las credenciales de verdad del PC. Desde
    recomotor-conectors 0.2 los clientes leen con ``credencials.leer_cred``
    (variables ``CRED_*`` y luego ``%APPDATA%``): sustituir ``leer_json`` o
    ``appdata_dir`` en el módulo del cliente ya no basta, y en un PC con los
    ``cred_*.json`` las pruebas de «sin credenciales» los encontraban."""
    from recomotor_conectors import credencials
    # Misma carpeta que ya usan las pruebas al sustituir ``appdata_dir`` del cliente.
    monkeypatch.setattr(credencials, "appdata_dir", lambda: tmp_path)
    for clave in list(os.environ):
        if clave.upper().startswith("CRED_"):
            monkeypatch.delenv(clave, raising=False)


@pytest.fixture
def datos_ia_activos(monkeypatch):
    """Para las pruebas del propio registro: lo activa (en la carpeta temporal)."""
    monkeypatch.delenv("VOTOOLS_SIN_DATOS_IA", raising=False)


@pytest.fixture(autouse=True)
def _pendientes_limpios():
    """Cada prueba empieza sin pendientes de fondo de la anterior."""
    yield
    from vo_tools import pendientes
    pendientes.reiniciar()


@pytest.fixture(autouse=True)
def _sin_presupuestos_vo(monkeypatch):
    """Las tablas buscan el presupuesto de VO en segundo plano: en las pruebas
    nunca sale a la red (las que lo prueban sustituyen ``buscar`` a su vez)."""
    from vo_tools import presupuestos_vo
    presupuestos_vo.olvidar()
    monkeypatch.setattr(presupuestos_vo, "buscar", lambda codigos, **kw: {})
    yield
    presupuestos_vo.olvidar()


@pytest.fixture
def esperar_hilos(qapp):
    """Espera a que acaben las tareas de run_in_thread y procesa sus señales."""
    from PySide6.QtCore import QThreadPool

    def _esperar():
        QThreadPool.globalInstance().waitForDone(5000)
        for _ in range(5):
            qapp.processEvents()

    return _esperar


@pytest.fixture
def pantalla_lote(qapp, monkeypatch):
    """Crea una PantallaLote con run_in_thread síncrono y avisos silenciados.
    ``w.lanzadas`` guarda (función, args, kwargs) de cada tarea lanzada."""
    from vo_tools.ui import lote as lote_ui

    lanzadas = []

    def run_sync(fn, *args, on_ok=None, on_error=None, on_progreso=None, **kwargs):
        lanzadas.append((fn, args, kwargs))
        try:
            r = fn(*args, **kwargs)
        except Exception as e:  # noqa: BLE001
            on_error(e)
        else:
            on_ok(r)

    monkeypatch.setattr(lote_ui, "run_in_thread", run_sync)
    monkeypatch.setattr(lote_ui, "avisar", lambda *a, **k: None)

    def crear(clase):
        w = clase()
        w.lanzadas = lanzadas
        return w

    return crear
