"""Módulos Ovoko, FranceCasse y RicambiPro: servicio y pantalla, sin red."""

import contextlib
import inspect

import pytest

import src.flujos.marcar_enviado as me
import recomotor_conectors.marketplaces.francecasse.client as fc
import src.marketplaces.ovoko.client as ovoko
import src.marketplaces.ricambipro.client as rp
from vo_tools import lote
from vo_tools.francecasse import service as s_fc
from vo_tools.francecasse.widget import FranceCasseWidget
from vo_tools.ovoko import service as s_ov
from vo_tools.ovoko.widget import OvokoWidget
from vo_tools.ricambipro import service as s_rp
from vo_tools.ricambipro.widget import RicambiProWidget
from vo_tools.ui import lote as lote_ui

_nulo = lambda *a, **k: contextlib.nullcontext(None)  # noqa: E731


# --- Ovoko ------------------------------------------------------------------

def _ov_clasifs():
    C = s_ov.ClasifOvoko
    return [
        C("5001", "R1", numero_presupuesto="PVO-1", invoice_number="DVO-10",
          factura_id="77", mode="a_pujar"),
        C("5001", "R1", numero_presupuesto="PVO-1", invoice_number="CVO-11",
          factura_id="78", mode="a_pujar"),
        C("5002", "R2", mode="avisar", aviso="no trobada venda a VO"),
        C("5003", "R3", mode="fallo", error="VO: timeout"),
    ]


@pytest.fixture
def ovoko_falso(monkeypatch):
    subidas = []
    monkeypatch.setattr(s_ov.vc, "SesionVO", lambda: None)
    monkeypatch.setattr(ovoko, "make_client", _nulo)
    monkeypatch.setattr(s_ov.fo, "_descargar_pdf_devolucion", lambda s, c, fid: b"%PDF-" + fid.encode())
    monkeypatch.setattr(ovoko, "importar_factura",
                        lambda cli, order, num, pdf, dry_run=False: subidas.append((order, num, pdf, dry_run)))
    return subidas


def test_ovoko_clasificar_una_fila_por_factura_y_aisla_fallos(monkeypatch, ovoko_falso):
    devs = [ovoko.DevolucionOvoko(return_id="R1", order_id="5001"),
            ovoko.DevolucionOvoko(return_id="R9", order_id="5009")]
    monkeypatch.setattr(ovoko, "listar_devoluciones_pendientes", lambda cli: devs)

    def decidir(sesion, cli, dev):
        if dev.order_id == "5009":
            raise RuntimeError("caído")
        return _ov_clasifs()[:2]

    monkeypatch.setattr(s_ov.fo, "_decidir_order", decidir)
    res = s_ov.clasificar_pendientes()
    assert [s_ov.clave(c) for c in res] == ["5001/DVO-10", "5001/CVO-11", "5009/R9"]
    assert res[2].mode == "fallo" and "caído" in res[2].error


def test_ovoko_subir_sin_confirmar_no_sube(ovoko_falso):
    with pytest.raises(lote.ConfirmacionRequeridaError):
        s_ov.subir_facturas(_ov_clasifs())
    assert ovoko_falso == []


def test_ovoko_subir_confirmado_solo_a_pujar(ovoko_falso):
    res = s_ov.subir_facturas(_ov_clasifs(), confirmado=True)
    assert [(r.clave, r.estado) for r in res] == [("5001/DVO-10", "OK"), ("5001/CVO-11", "OK")]
    assert ovoko_falso == [("5001", "DVO-10", b"%PDF-77", False),
                           ("5001", "CVO-11", b"%PDF-78", False)]


def test_ovoko_simulacion_no_sube(ovoko_falso):
    res = s_ov.subir_facturas(_ov_clasifs(), dry_run=True)
    assert {r.estado for r in res} == {"SIMULADO"}
    assert all(d is True for *_, d in ovoko_falso)


# --- FranceCasse ------------------------------------------------------------

def _fc_clasifs():
    C = s_fc.ClasifFC
    return [C(49572, "WHBCATGTT", carrier_name="DHL Express", tracking="111", transportista_id=22),
            C(49573, "XKQPLMNOP", aviso="transportista desconegut (VO id=99)"),
            C(49574, "ABCDEFGHI", error="CRM error: timeout")]


@pytest.fixture
def fc_falso(monkeypatch):
    llamadas = {"post": [], "audit": []}
    monkeypatch.setattr(s_fc.vc, "SesionVO", lambda: None)
    monkeypatch.setattr(fc, "SesionFranceCasse", lambda: None)
    monkeypatch.setattr(fc, "make_client", _nulo)
    monkeypatch.setattr(fc, "marcar_enviado",
                        lambda s, c, id_order, carrier, trk, dry_run=False:
                        llamadas["post"].append((id_order, carrier, trk, dry_run)))
    monkeypatch.setattr(s_fc, "_audit_log", llamadas["audit"].append)
    return llamadas


def test_fc_clasificar_reutiliza_clasificar_en_vo(monkeypatch, fc_falso):
    pendientes = [fc.PedidoFranceCasse(49572, "WHBCATGTT", "Paiement accepté")]
    monkeypatch.setattr(fc, "listar_pedidos_pendents", lambda s, c: pendientes)
    vistos = []

    def clasificar(sv, cv, id_order, ref):
        vistos.append((id_order, ref))
        return _fc_clasifs()[0]

    monkeypatch.setattr(s_fc.ffc, "_clasificar_en_vo", clasificar)
    res = s_fc.clasificar_pendientes()
    assert vistos == [(49572, "WHBCATGTT")] and res[0].mode == "ok"


def test_fc_sin_credenciales_vo_corta_como_en_consola(monkeypatch, fc_falso):
    monkeypatch.setattr(fc, "listar_pedidos_pendents",
                        lambda s, c: [fc.PedidoFranceCasse(1, "R", "Paiement accepté")])

    def sin_cred(*a):
        raise s_fc.vc.SinCredencialesVOError("falta cred.json")

    monkeypatch.setattr(s_fc.ffc, "_clasificar_en_vo", sin_cred)
    with pytest.raises(s_fc.vc.SinCredencialesVOError):
        s_fc.clasificar_pendientes()


def test_fc_marcar_sin_confirmar_no_escribe(fc_falso):
    with pytest.raises(lote.ConfirmacionRequeridaError):
        s_fc.marcar_enviados(_fc_clasifs())
    assert fc_falso["post"] == []


def test_fc_marcar_confirmado_audita_con_origen_app(fc_falso):
    res = s_fc.marcar_enviados(_fc_clasifs(), confirmado=True)
    assert [(r.clave, r.estado) for r in res] == [("49572", "OK")]
    assert fc_falso["post"] == [(49572, "DHL Express", "111", False)]
    a = fc_falso["audit"][0]
    assert (a["accio"], a["pedido"], a["resultat"], a["origen"]) == \
        ("marcar_enviado_francecasse", "49572", "OK", "app")


def test_fc_error_queda_en_resultado_y_se_audita(fc_falso, monkeypatch):
    def peta(*a, **k):
        raise fc.FranceCasseError("500")

    monkeypatch.setattr(fc, "marcar_enviado", peta)
    res = s_fc.marcar_enviados(_fc_clasifs(), confirmado=True)
    assert res[0].estado == "ERROR" and fc_falso["audit"][0]["resultat"] == "ERROR"


def test_fc_simulacion_no_audita(fc_falso):
    res = s_fc.marcar_enviados(_fc_clasifs(), dry_run=True)
    assert res[0].estado == "SIMULADO" and fc_falso["audit"] == []
    assert fc_falso["post"][0][-1] is True


# --- RicambiPro ---------------------------------------------------------------

def _rp_clasifs():
    C = s_rp.ClasifRP
    return [C(526374, 9001, courier_id=597, tracking="222", transportista_id=22),
            C(526375, 9002, aviso="no trobada al CRM"),
            C(526376, 9003, error="CRM error: timeout")]


@pytest.fixture
def rp_falso(monkeypatch):
    llamadas = {"post": [], "audit": []}
    monkeypatch.setattr(s_rp.vc, "SesionVO", lambda: None)
    monkeypatch.setattr(rp, "SesionRicambiPro", lambda: None)
    monkeypatch.setattr(rp, "make_client", _nulo)
    monkeypatch.setattr(rp, "marcar_enviado",
                        lambda s, c, id_doc, courier, trk, dry_run=False:
                        llamadas["post"].append((id_doc, courier, trk, dry_run)))
    monkeypatch.setattr(me, "_audit_log", llamadas["audit"].append)
    return llamadas


def test_rp_marcar_confirmado_usa_id_doc_y_audita(rp_falso):
    res = s_rp.marcar_enviados(_rp_clasifs(), confirmado=True)
    assert [(r.clave, r.estado) for r in res] == [("526374", "OK")]
    assert rp_falso["post"] == [(9001, 597, "222", False)]
    assert rp_falso["audit"][0]["origen"] == "app"


def test_rp_marcar_sin_confirmar_no_escribe(rp_falso):
    with pytest.raises(lote.ConfirmacionRequeridaError):
        s_rp.marcar_enviados(_rp_clasifs())
    assert rp_falso["post"] == []


def _ped_rp(numero=526374):
    return rp.PedidoRicambiPro(id_doc=9001, number=numero, is_paid=True,
                               is_accepted=True, is_shipped=False, is_cancelled=False)


@pytest.mark.parametrize("ventas, datos, esperado", [
    ([], None, ("avisar", None)),
    ([{"id": 1}], None, ("avisar", None)),
    ([{"id": 1}], {"transportista_id": 22, "num_seguimiento": "T1"}, ("ok", 597)),
    ([{"id": 1}], {"transportista_id": 28, "num_seguimiento": "T2"}, ("ok", 598)),
    ([{"id": 1}], {"transportista_id": 99, "num_seguimiento": "T3"}, ("avisar", None)),
])
def test_clasificar_rp_extraido_decide_igual(monkeypatch, ventas, datos, esperado):
    monkeypatch.setattr(me.vc, "buscar_ventas_por_pedido", lambda s, c, n: {"items": ventas})
    monkeypatch.setattr(me.vc, "lista_desde_respuesta", lambda d: d["items"])
    monkeypatch.setattr(me.vc, "obtener_seguimiento_venta", lambda s, c, v: datos)
    monkeypatch.setattr(me, "_almacen_estado_txt", lambda s, c, n: "Almacén: EMBALADO")
    c = me._clasificar_rp(None, None, _ped_rp())
    assert (c.mode, c.courier_id) == esperado
    if not ventas:
        assert c.aviso == "no trobada al CRM"
    elif datos is None:
        assert "Almacén: EMBALADO" in c.aviso


def test_clasificar_rp_error_de_crm_es_fallo(monkeypatch):
    def peta(*a):
        raise RuntimeError("timeout")

    monkeypatch.setattr(me.vc, "buscar_ventas_por_pedido", peta)
    c = me._clasificar_rp(None, None, _ped_rp())
    assert c.mode == "fallo" and "timeout" in c.error


# --- Comunes a los tres -------------------------------------------------------

@pytest.mark.parametrize("modulo, escrituras", [
    (s_ov, ("importar_factura",)),
    (s_fc, ("marcar_enviado(",)),
    (s_rp, ("marcar_enviado(",)),
])
def test_clasificar_no_escribe_nunca(modulo, escrituras):
    codigo = inspect.getsource(modulo.clasificar_pendientes)
    for palabra in escrituras:
        assert palabra not in codigo


@pytest.mark.parametrize("clase, servicio, fn_proc, clasifs, procesables", [
    (OvokoWidget, s_ov, "subir_facturas", _ov_clasifs, 2),
    (FranceCasseWidget, s_fc, "marcar_enviados", _fc_clasifs, 1),
    (RicambiProWidget, s_rp, "marcar_enviados", _rp_clasifs, 1),
])
def test_pantalla_consulta_confirma_y_procesa(pantalla_lote, monkeypatch, clase, servicio,
                                              fn_proc, clasifs, procesables):
    monkeypatch.setattr(servicio, "clasificar_pendientes", lambda: clasifs())
    procesados = []

    def procesar(sel, *, confirmado, dry_run):
        procesados.append((len(sel), confirmado, dry_run))
        return [lote.Resultado(w.clave(c), "OK", "hecho") for c in sel]

    monkeypatch.setattr(servicio, fn_proc, procesar)
    w = pantalla_lote(clase)
    w.consultar()
    assert w.tabla.rowCount() == len(clasifs())
    assert w.stats[0].valor() == str(procesables)
    assert w.btn_marcar.isEnabled()

    # Sin confirmar: no se lanza nada.
    monkeypatch.setattr(lote_ui, "confirmar", lambda *a: False)
    w.marcar()
    assert procesados == []

    # Confirmando: se procesan solo los listos, con confirmado=True.
    monkeypatch.setattr(lote_ui, "confirmar", lambda *a: True)
    w.marcar()
    assert procesados == [(procesables, True, False)]
    assert w.tabla.valor(0, w.COL_ESTADO) == w.TEXTO_HECHO
    assert not w.btn_marcar.isEnabled()  # ya no queda nada por procesar


def test_pantalla_error_de_credenciales(pantalla_lote, monkeypatch):
    def sin_cred():
        raise rp.SinCredencialesRicambiProError("falta cred_ricambipro.json")

    monkeypatch.setattr(s_rp, "clasificar_pendientes", sin_cred)
    w = pantalla_lote(RicambiProWidget)
    w.consultar()
    assert w.pila.currentWidget() is w.error
    assert "set_Credenciales_Ricambipro.bat" in w.error.texto()
