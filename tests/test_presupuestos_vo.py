"""Presupuesto de VO en las tablas: búsqueda (sin red) y enlace al pulsar."""

import pytest

from vo_tools import presupuestos_vo as pv

# Forma real de /ventas?search=EP14957173237 (04/11/2026), recortada y con
# datos inventados donde había datos de cliente.
RESPUESTA = {"success": True, "data": {"total_items": 2, "ventas": [
    {"id": 1, "codigo_pedido": "EP-OTRO", "presupuesto_id": 10,
     "presupuesto": {"id": 10, "numero": "PVO-0000010"}},
    {"id": 78038, "codigo_pedido": "EP14957173237", "presupuesto_id": 89939,
     "presupuesto": {"id": 89939, "numero": "PVO-2637517",
                     "checkout_id": "X"}},
]}}


def test_de_venta_y_url_real():
    p = pv.de_venta(RESPUESTA["data"]["ventas"][1])
    assert p == pv.PresupuestoVO(89939, "PVO-2637517")
    assert p.url == "https://ventaonline.recomotor.com/presupuesto/89939"


def test_de_venta_sin_presupuesto():
    assert pv.de_venta({"id": 1}) is None
    assert pv.de_venta({"presupuesto_id": 5}) == pv.PresupuestoVO(5, "#5")


def test_elegir_venta_solo_codigo_exacto():
    ventas = RESPUESTA["data"]["ventas"]
    assert pv.elegir_venta(ventas, "EP14957173237")["id"] == 78038
    assert pv.elegir_venta(ventas, " ep14957173237 ")["id"] == 78038
    assert pv.elegir_venta(ventas, "nada") is None
    assert pv.elegir_venta([], "x") is None


def test_no_coge_una_venta_que_solo_contiene_el_codigo():
    # Caso real 09/11/2026: buscar el Neryus 297275 devolvió solo una venta de
    # Ecooparts de 2024 cuyo código contiene esos dígitos.
    ventas = [{"id": 1, "codigo_pedido": "EP4352972758", "presupuesto_id": 10,
               "presupuesto": {"id": 10, "numero": "PVO-2401899"}}]
    assert pv.elegir_venta(ventas, "297275") is None


@pytest.fixture
def buscar_real(monkeypatch):
    """Deshace el stub de conftest y simula VO."""
    import importlib

    import src.crm.vo_client as vc
    real = importlib.reload(pv)
    vistos = []

    def buscar_ventas(sesion, cli, codigo):
        vistos.append(codigo)
        if codigo == "ROTO":
            raise RuntimeError("red")
        if codigo == "SIN":
            return {"success": True, "data": {"total_items": 0, "ventas": []}}
        return RESPUESTA

    monkeypatch.setattr(vc, "buscar_ventas_por_pedido", buscar_ventas)
    monkeypatch.setattr(vc, "SesionVO", lambda: object())
    real.olvidar()
    yield real, vistos
    real.olvidar()


def test_buscar_cachea_y_no_para_por_un_fallo(buscar_real):
    real, vistos = buscar_real
    progreso = []
    r = real.buscar(["EP14957173237", "SIN", "ROTO", "EP14957173237"],
                    cli=object(), progreso=progreso.append)
    assert r["EP14957173237"].numero == "PVO-2637517"
    assert r["SIN"] is None
    assert progreso == ["EP14957173237", "SIN"]
    assert real.conocido("ROTO") == (False, None)  # el fallo se reintentará
    real.buscar(["EP14957173237"], cli=object())
    assert vistos.count("EP14957173237") == 1  # segunda vez, de la caché


def test_tabla_rellena_columna_y_abre_el_presupuesto(pantalla_lote, monkeypatch):
    from dataclasses import dataclass

    from vo_tools.ui import lote as lote_ui

    @dataclass
    class C:
        id: str

    class Pantalla(lote_ui.PantallaLote):
        COLUMNAS = ("Pedido", "Algo", "Estado", "Detalle")

        def fn_clasificar(self):
            return lambda: [C("EP14957173237"), C("SIN")]

        def clave(self, c):
            return c.id

        def es_procesable(self, c):
            return False

        def codigo_vo(self, c):
            return c.id

        def fila(self, c):
            return [c.id, "x", "", ""], "Listo", "ok"

    encontrados = {"EP14957173237": pv.PresupuestoVO(89939, "PVO-2637517"), "SIN": None}

    def buscar(codigos, progreso=None, **kw):
        for cod in codigos:
            pv._cache[cod] = encontrados[cod]
            progreso(cod)
        return {c: encontrados[c] for c in codigos}

    monkeypatch.setattr(pv, "buscar", buscar)

    def en_fondo_sync(fn, *args, on_ok=None, on_error=None, on_progreso=None, **kw):
        on_ok(fn(*args, progreso=on_progreso, **kw))

    monkeypatch.setattr(lote_ui, "_en_fondo", en_fondo_sync)
    abiertas = []
    monkeypatch.setattr(lote_ui.QDesktopServices, "openUrl",
                        lambda url: abiertas.append(url.toString()))

    w = pantalla_lote(Pantalla)
    w.consultar()
    t = w.tabla
    assert t.horizontalHeaderItem(w.col_presupuesto).text() == "Presupuesto VO"
    assert t.horizontalHeaderItem(t.columnCount() - 1).text() == "Detalle"
    assert t.valor(0, w.col_presupuesto) == "PVO-2637517"
    assert t.valor(1, w.col_presupuesto) == ""

    # Ordenar al revés no mezcla los presupuestos entre filas.
    t.sortItems(0, lote_ui.Qt.SortOrder.DescendingOrder)
    w._pintar_presupuestos()
    fila_ep = next(f for f in range(t.rowCount()) if t.valor(f, 0) == "EP14957173237")
    assert t.valor(fila_ep, w.col_presupuesto) == "PVO-2637517"

    w._al_pulsar_celda(fila_ep, w.col_presupuesto)
    w._al_pulsar_celda(fila_ep, 0)  # otra columna: no abre nada
    assert abiertas == ["https://ventaonline.recomotor.com/presupuesto/89939"]


def test_plataformas_con_columna_presupuesto(qapp):
    from vo_tools.ecooparts.widget import EcoopartsEnviosWidget, EcoopartsFacturasWidget
    from vo_tools.francecasse.widget import FranceCasseWidget
    from vo_tools.neryus_uwp.widget import NeryusUwpWidget
    from vo_tools.opisto.widget import OpistoEnviosWidget, OpistoFacturasWidget
    from vo_tools.ovoko.widget import OvokoWidget
    from vo_tools.ricambipro.widget import RicambiProWidget
    for clase in (OpistoFacturasWidget, OpistoEnviosWidget, EcoopartsEnviosWidget,
                  EcoopartsFacturasWidget, FranceCasseWidget, RicambiProWidget,
                  NeryusUwpWidget, OvokoWidget):
        w = clase()
        cabeceras = [w.tabla.horizontalHeaderItem(i).text() for i in range(w.tabla.columnCount())]
        ultima = "Estado almacén" if clase is NeryusUwpWidget else "Detalle"
        assert cabeceras[-2:] == ["Presupuesto VO", ultima], clase.__name__
        assert cabeceras.count("Presupuesto VO") == 1, clase.__name__


def test_neryus_ensena_solo_el_estado_de_almacen(qapp):
    from vo_tools.neryus_uwp.models import ClasifPro
    from vo_tools.neryus_uwp.widget import NeryusUwpWidget, estado_almacen
    w = NeryusUwpWidget()
    c = ClasifPro("295796", "Neryus", mode="avisar",
                  aviso="encara no RECOGIDO (estat: ASIGNADO)", estado_almacen="ASIGNADO")
    assert w.fila(c)[0][-1] == "Asignado"
    assert estado_almacen(ClasifPro("1", "Neryus", mode="fallo", error="Almacén: 500")) == "Error"
    assert estado_almacen(ClasifPro("1", "UWP", mode="avisar", aviso="transportista X")) == "transportista X"


def test_cabeceras_alineadas_a_la_izquierda(qapp):
    from vo_tools.ui.components import DataTable
    from vo_tools.ui.lote import Qt
    t = DataTable(["A", "B"])
    assert t.horizontalHeader().defaultAlignment() & Qt.AlignmentFlag.AlignLeft


def test_opisto_copia_el_pedido_al_pulsarlo(pantalla_lote, monkeypatch):
    import recomotor_conectors.marketplaces.opisto.client as oc
    from vo_tools.opisto import widget as ow
    from vo_tools.ui import lote as lote_ui
    campos = {f: "" for f in oc.PedidoLigero.__dataclass_fields__}
    p = oc.PedidoLigero(**{**campos, "id": "32666335", "cliente": "ICD", "total": "1"})
    monkeypatch.setattr(ow.service, "clasificar_facturas", lambda **kw: [p])
    copiado = []

    class Portapapeles:
        def setText(self, texto):
            copiado.append(texto)

    monkeypatch.setattr(lote_ui.QGuiApplication, "clipboard", staticmethod(lambda: Portapapeles()))
    w = pantalla_lote(ow.OpistoFacturasWidget)
    w.consultar()
    w._al_pulsar_celda(0, w.COL_DESTACADA)
    assert copiado == ["32666335"]
    assert "copiado" in w.info.texto()
