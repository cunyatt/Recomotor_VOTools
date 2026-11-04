"""Pendientes de fondo al abrir la app: Inicio, menú lateral y reutilización
en PantallaLote. Sin red: cada servicio se sustituye con monkeypatch."""

import itertools
import threading
import time

import pytest

import src.marketplaces.ricambipro.client as rp
from vo_tools import lote, pendientes
from vo_tools.ecooparts import service as s_ec
from vo_tools.ecooparts.widget import EcoopartsFacturasWidget
from vo_tools.francecasse import service as s_fc
from vo_tools.francecasse.widget import FranceCasseWidget
from vo_tools.neryus_uwp import pedidos_service as s_np
from vo_tools.neryus_uwp import service as s_ny
from vo_tools.opisto import service as s_op
from vo_tools.ovoko import service as s_ov
from vo_tools.ricambipro import service as s_rp
from vo_tools.ui import lote as lote_ui

_ids = itertools.count(1)


class _C:
    """Clasificación falsa: ``mode``/``modo`` y una clave única en los campos
    que usa cada pantalla; el resto de campos, vacíos."""

    def __init__(self, mode: str = "") -> None:
        n = str(next(_ids))
        self.mode = self.modo = mode
        self.id_order = self.codigo_pedido = self.codigo = self.id = self.pid = n
        self.codis_cancelats: list[str] = []

    def __getattr__(self, nombre):
        return ""


def _sin_credenciales_rp(**_):
    raise rp.SinCredencialesRicambiProError("Faltan las credenciales de RicambiPro.")


# Modos que devuelve cada clasificar falso; _ESPERADOS dice cuántos son procesables.
_MODOS = {
    (s_op, "clasificar_facturas"): ["", "", ""],
    (s_op, "clasificar_envios"): ["enviar", "cancelar", "sin_seguimiento", "fallo"],
    (s_op, "clasificar_para_preparar"): ["preparar", "cancelar", "revisar"],
    (s_ec, "clasificar_envios"): ["enviado_normal", "rotura_total", "avisar"],
    (s_ec, "clasificar_facturas"): ["a_pujar", "avisar"],
    (s_fc, "clasificar_pendientes"): ["ok", "ok", "fallo"],
    (s_ny, "clasificar_pendientes"): ["neryus", "uwp", "avisar"],
    (s_np, "clasificar_pedidos"): ["crear", "no_disponible", "revisar"],
    (s_ov, "clasificar_pendientes"): [],
}
_ESPERADOS = {"opisto_facturas": 3, "opisto_envios": 2, "opisto_preparar": 2, "ecooparts_envios": 2,
              "ecooparts_facturas": 1, "francecasse": 2, "neryus_uwp": 2, "neryus_pedidos": 2,
              "ovoko": 0}

# Funciones que escriben: si alguna se llama, la prueba falla.
_ESCRITURAS = ((s_op, "subir_facturas"), (s_op, "procesar_envios"),
               (s_op, "procesar_para_preparar"),
               (s_ec, "procesar_envios"), (s_ec, "subir_facturas"),
               (s_rp, "marcar_enviados"), (s_fc, "marcar_enviados"),
               (s_ny, "marcar_enviados"), (s_np, "procesar_pedidos"),
               (s_ov, "subir_facturas"))


@pytest.fixture
def servicios(monkeypatch):
    """Clasificar falso en todas las plataformas (RicambiPro sin credenciales).
    Devuelve las llamadas: (función, kwargs)."""
    llamadas = []

    def falso(nombre, modos):
        def fn(**kwargs):
            llamadas.append((nombre, kwargs))
            return [_C(m) for m in modos]
        return fn

    for (modulo, nombre), modos in _MODOS.items():
        monkeypatch.setattr(modulo, nombre, falso(f"{modulo.__name__}.{nombre}", modos))
    monkeypatch.setattr(s_rp, "clasificar_pendientes", _sin_credenciales_rp)
    for modulo, nombre in _ESCRITURAS:
        monkeypatch.setattr(modulo, nombre, lambda *a, **k: pytest.fail("no se escribe nada"))
    return llamadas


def _ejecutar(fn, args, kwargs, on_ok, on_error):
    try:
        r = fn(*args, **kwargs)
    except Exception as e:  # noqa: BLE001
        on_error(e)
    else:
        on_ok(r)


@pytest.fixture
def hilos_sincronos(monkeypatch):
    """run_in_thread de pendientes en el acto (sin hilos)."""
    monkeypatch.setattr(pendientes, "run_in_thread",
                        lambda fn, *a, on_ok=None, on_error=None, **k:
                        _ejecutar(fn, a, k, on_ok, on_error))


@pytest.fixture
def hilos_diferidos(monkeypatch):
    """run_in_thread de pendientes que guarda las tareas; llamar al fixture las acaba."""
    tareas = []
    monkeypatch.setattr(pendientes, "run_in_thread",
                        lambda fn, *a, on_ok=None, on_error=None, **k:
                        tareas.append((fn, a, k, on_ok, on_error)))

    def soltar():
        while tareas:
            _ejecutar(*tareas.pop(0))

    return soltar


def test_cada_fuente_tiene_modulo_y_funciones_reales():
    from vo_tools.modules import MODULOS
    claves = {m.key for m in MODULOS}
    for f in pendientes.FUENTES:
        assert f.modulo in claves
        assert callable(f.fn_clasificar()) and callable(f.fn_procesable())
    assert len({f.key for f in pendientes.FUENTES}) == len(pendientes.FUENTES)


def test_cuenta_solo_procesables_y_aisla_fallos(qapp, servicios, hilos_sincronos):
    r = pendientes.resumen()
    r.actualizar()
    for key, n in _ESPERADOS.items():
        assert r.estado(key).pendientes == n, key
    rp_estado = r.estado("ricambipro")
    assert rp_estado.pendientes is None
    assert "set_Credenciales_Ricambipro.bat" in rp_estado.error
    assert not r.ocupado()
    # Ecooparts facturas: solo los 20 Enviado más recientes, como la pantalla.
    assert ("vo_tools.ecooparts.service.clasificar_facturas", {"limite": 20}) in servicios
    assert r.total_modulo("opisto") == (7, False)  # facturas 3 + envíos 2 + preparar 2
    assert r.total_modulo("ricambipro") == (0, True)


def test_una_plataforma_lenta_no_frena_a_las_demas(qapp, servicios, monkeypatch,
                                                    esperar_hilos):
    suelta = threading.Event()

    def lento(**_):
        suelta.wait(5)
        return [_C("ok")]

    monkeypatch.setattr(s_fc, "clasificar_pendientes", lento)
    r = pendientes.resumen()
    r.actualizar()
    otras = [f.key for f in pendientes.FUENTES if f.key != "francecasse"]
    limite = time.monotonic() + 5
    while any(r.estado(k).cargando for k in otras) and time.monotonic() < limite:
        qapp.processEvents()
        time.sleep(0.01)
    try:
        assert r.estado("opisto_facturas").pendientes == 3
        assert r.estado("ricambipro").error
        assert r.estado("francecasse").cargando and r.ocupado()
    finally:
        suelta.set()
        esperar_hilos()
    assert r.estado("francecasse").pendientes == 1
    assert not r.ocupado()


def test_inicio_y_menu_ensenan_los_pendientes(qapp, servicios, hilos_sincronos):
    from vo_tools.launcher import _ROL_CONTADOR, MainWindow
    win = MainWindow()
    inicio = win.abrir("inicio")
    assert inicio.contadores["opisto_facturas"].text() == "Facturas: Sin consultar"

    win.consultar_pendientes()
    assert inicio.contadores["opisto_facturas"].text() == "Facturas: 3 pendiente(s)"
    assert inicio.contadores["opisto_facturas"].property("tono") == "aviso"
    assert inicio.contadores["ovoko"].text() == "Al día"
    assert inicio.contadores["ovoko"].property("tono") == "ok"
    # Error: solo «Error» en la pastilla; el detalle, en el tooltip.
    assert inicio.contadores["ricambipro"].text() == "Error"
    assert inicio.contadores["ricambipro"].property("tono") == "error"
    assert "set_Credenciales_Ricambipro.bat" in inicio.contadores["ricambipro"].toolTip()
    assert "set_Credenciales" not in inicio.contadores["opisto_facturas"].toolTip()

    opisto, ricambi, ovoko = (win._item_menu(k) for k in ("opisto", "ricambipro", "ovoko"))
    assert opisto.data(_ROL_CONTADOR) == ("7", "cuenta")
    assert "Facturas: 3 pendiente(s)" in opisto.toolTip()
    assert "Envíos: 2 pendiente(s)" in opisto.toolTip()
    assert ricambi.data(_ROL_CONTADOR) == ("!", "error")
    assert ovoko.data(_ROL_CONTADOR) is None
    assert win._item_menu("inicio").data(_ROL_CONTADOR) is None
    # Se pinta abierto y plegado (en la esquina del icono) sin fallar.
    win.show()
    win.menu.viewport().repaint()
    win.set_plegado(True, guardar=False)
    win.menu.viewport().repaint()
    assert win._delegado.plegado
    win.close()


def test_boton_actualizar_vuelve_a_consultar(qapp, servicios, hilos_diferidos, monkeypatch):
    from vo_tools.inicio.widget import InicioWidget
    inicio = InicioWidget()
    inicio.btn_actualizar.click()
    assert not inicio.btn_actualizar.isEnabled()
    assert inicio.contadores["francecasse"].text() == "Consultando…"
    hilos_diferidos()
    assert inicio.btn_actualizar.isEnabled()
    assert inicio.contadores["francecasse"].text() == "2 pendiente(s)"

    monkeypatch.setattr(s_fc, "clasificar_pendientes", lambda **_: [_C("ok")])
    inicio.btn_actualizar.click()
    hilos_diferidos()
    assert inicio.contadores["francecasse"].text() == "1 pendiente(s)"
    assert sum(1 for n, _ in servicios if n.endswith("opisto.service.clasificar_facturas")) == 2


def test_al_abrir_el_modulo_reutiliza_la_lista_sin_consultar(qapp, servicios,
                                                             hilos_sincronos, monkeypatch):
    from vo_tools.launcher import MainWindow
    avisos = []
    monkeypatch.setattr(lote_ui, "avisar", lambda *a, **k: avisos.append(a))
    win = MainWindow()
    win.consultar_pendientes()
    consultas = len(servicios)

    fc = win.abrir("francecasse")
    assert len(servicios) == consultas  # no ha vuelto a consultar
    assert len(fc.clasifs) == 3
    assert fc.pila.currentWidget() is fc.tabla
    assert fc.stats[0].valor() == "2"
    assert "Lista consultada a las" in fc.info.texto()
    assert fc.btn_marcar.isEnabled()

    ecooparts = win.abrir("ecooparts")
    assert len(ecooparts.envios.clasifs) == 3 and len(ecooparts.facturas.clasifs) == 2
    # La plataforma caída: la pantalla sigue vacía y sin diálogos.
    ricambi = win.abrir("ricambipro")
    assert ricambi.clasifs == [] and ricambi.pila.currentWidget() is ricambi.vacio
    assert avisos == []


def test_pantalla_abierta_antes_de_llegar_la_lista(qapp, servicios, hilos_diferidos):
    pendientes.resumen().actualizar()
    w = FranceCasseWidget()
    assert "segundo plano" in w.vacio.texto()
    hilos_diferidos()
    assert len(w.clasifs) == 3 and w.pila.currentWidget() is w.tabla


def test_consulta_y_proceso_de_la_pantalla_actualizan_el_contador(pantalla_lote, servicios,
                                                                 monkeypatch):
    w = pantalla_lote(FranceCasseWidget)
    r = pendientes.resumen()
    w.consultar()
    assert r.estado("francecasse").pendientes == 2

    def procesar(sel, *, confirmado, dry_run):
        return [lote.Resultado(w.clave(sel[0]), lote.ESTADO_OK, "hecho"),
                lote.Resultado(w.clave(sel[1]), lote.ESTADO_OMITIDO, "")]

    monkeypatch.setattr(s_fc, "marcar_enviados", procesar)
    monkeypatch.setattr(lote_ui, "confirmar", lambda *a: True)
    w.marcar()
    assert r.estado("francecasse").pendientes == 1  # el omitido sigue pendiente

    # Con resultados a la vista, una lista nueva de fondo no pisa la tabla.
    r.guardar("francecasse", [_C("ok") for _ in range(5)])
    assert len(w.clasifs) == 3 and r.estado("francecasse").pendientes == 5


def test_ecooparts_con_otro_limite_no_toca_el_contador(pantalla_lote, servicios):
    w = pantalla_lote(EcoopartsFacturasWidget)
    w.selector_limite.setCurrentIndex(w.selector_limite.findData(100))
    w.consultar()
    assert pendientes.resumen().estado("ecooparts_facturas").pendientes is None
    # Ni adopta después la lista de 20 de fondo.
    pendientes.resumen().guardar("ecooparts_facturas", [_C("a_pujar")])
    assert len(w.clasifs) == 2


def test_comprobar_exige_curl_cffi_para_ecooparts(monkeypatch):
    """Sin curl_cffi el cliente de Ecooparts cae a httpx y falla con
    «unexpected keyword argument 'allow_redirects'» (visto en 1.1.0)."""
    import importlib
    from pathlib import Path

    from vo_tools import app
    assert "curl_cffi.requests" in app.DEPENDENCIAS_OBLIGATORIAS
    assert app.dependencias_que_faltan() == []

    real = importlib.import_module

    def sin_curl(nombre, *a, **k):
        if nombre.startswith("curl_cffi"):
            raise ImportError(nombre)
        return real(nombre, *a, **k)

    monkeypatch.setattr(importlib, "import_module", sin_curl)
    assert app.dependencias_que_faltan() == ["curl_cffi.requests"]

    raiz = Path(__file__).resolve().parent.parent
    assert "curl_cffi" in (raiz / "requirements.txt").read_text(encoding="utf-8")
    assert 'collect_all("curl_cffi")' in (raiz / "VOTools.spec").read_text(encoding="utf-8")
