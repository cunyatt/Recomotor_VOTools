"""eBay: token, pedidos sin enviar, subir seguimiento (MockTransport) y la
pantalla que genera el envío en VO y sube el seguimiento. Sin red."""

import json
from datetime import datetime, timezone

import httpx
import pytest

import recomotor_conectors.marketplaces.ebay.client as eb
from vo_tools import errores
from vo_tools.ebay import service
from vo_tools.lote import ConfirmacionRequeridaError

CRED = ("app-id", "cert-SECRETO", "refresh-SECRETO")


def _pedido(order_id="01-15405-30243", pais="ES", estado="NOT_STARTED", cancel="NONE_REQUESTED"):
    return {"orderId": order_id, "orderFulfillmentStatus": estado,
            "cancelStatus": {"cancelState": cancel},
            "lineItems": [{"lineItemId": "L1", "quantity": 1, "sku": "905437_ES"}],
            "fulfillmentStartInstructions": [{"shippingStep": {"shipTo": {
                "contactAddress": {"countryCode": pais}}}}]}


# --- Cliente --------------------------------------------------------------------

def _cliente(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_token_se_reutiliza_y_pedidos_paginan():
    vistos = []

    def handler(req):
        vistos.append(req.url.path)
        if req.url.path.endswith("/oauth2/token"):
            assert req.headers["Authorization"].startswith("Basic ")
            assert b"grant_type=refresh_token" in req.content
            return httpx.Response(200, json={"access_token": "acc", "expires_in": 7200})
        assert req.headers["Authorization"] == "Bearer acc"
        assert req.url.params["filter"] == eb.FILTRO_SIN_ENVIAR
        offset = int(req.url.params["offset"])
        pedidos = [_pedido(f"P{offset + i}") for i in range(50 if offset == 0 else 3)]
        return httpx.Response(200, json={"total": 53, "orders": pedidos})

    with _cliente(handler) as cli:
        pedidos = eb.SesionEbay(CRED).pedidos_sin_enviar(cli)
    assert len(pedidos) == 53 and vistos.count("/identity/v1/oauth2/token") == 1


def test_subir_seguimiento_envia_lo_capturado():
    cuerpos = []

    def handler(req):
        if req.url.path.endswith("/oauth2/token"):
            return httpx.Response(200, json={"access_token": "acc", "expires_in": 7200})
        cuerpos.append((req.url.path, json.loads(req.content)))
        return httpx.Response(201, headers={"location": ".../shipping_fulfillment/2541768940"})

    fecha = datetime(2026, 11, 4, 21, 13, 55, tzinfo=timezone.utc)
    with _cliente(handler) as cli:
        fid = eb.SesionEbay(CRED).subir_seguimiento(cli, _pedido(), "DHL Express Spain",
                                                    "2541768940", fecha)
    assert fid == "2541768940"
    assert cuerpos == [("/sell/fulfillment/v1/order/01-15405-30243/shipping_fulfillment", {
        "lineItems": [{"lineItemId": "L1", "quantity": 1}],
        "shippedDate": "2026-11-04T21:13:55.000Z",
        "shippingCarrierCode": "DHL Express Spain", "trackingNumber": "2541768940"})]


def test_los_secretos_no_salen_en_los_errores():
    def handler(req):
        return httpx.Response(400, json={"error": "invalid_grant",
                                         "error_description": "refresh-SECRETO caducado"})

    with _cliente(handler) as cli, pytest.raises(eb.EbayError) as e:
        eb.SesionEbay(CRED).token(cli)
    assert "SECRETO" not in str(e.value)


def test_sin_credenciales(tmp_path, monkeypatch):
    monkeypatch.setattr(eb, "appdata_dir", lambda: tmp_path)
    with pytest.raises(eb.SinCredencialesEbayError) as e:
        eb.cargar_credenciales()
    assert "Contraseñas" in errores.describir_error(e.value)


# --- Reglas ---------------------------------------------------------------------

@pytest.mark.parametrize("transportista, pais, nombre", [
    (22, "ES", "DHL Express Spain"), (39, "IT", "DHL Express Italy"),
    (39, "FR", "DHL Express France"), (39, "DE", "DHL Express Germany"),
    (39, "PT", "DHL Express International"), (28, "FR", "DB Schenker"), (1, "ES", "")])
def test_nombre_del_transportista_en_ebay(transportista, pais, nombre):
    assert service.nombre_transportista(transportista, pais) == nombre


def test_stt_de_dsv():
    assert service.normalizar_stt(" esLLE 264719628 ") == "ESLLE264719628"
    with pytest.raises(ValueError):
        service.normalizar_stt("261104-032960")  # la referencia de VO no vale
    assert service.url_dsv("261104-032960").endswith("refNumber=261104-032960")


# --- Clasificación con VO falso ---------------------------------------------------

def _venta(envios=(), filas=({"id": 99596, "transportista_id": 22},), **extra):
    return {"numero": "VO-2631159", "codigo_pedido": "01-15405-30243", "plataforma_id": 4,
            "presupuesto_id": 90137, "es_devolucion": [], "envios": list(envios),
            "presupuesto": {"id": 90137, "servicios_envio": list(filas)}, **extra}


@pytest.fixture
def vo(monkeypatch):
    datos = {"ventas": []}
    monkeypatch.setattr(service.vc, "buscar_ventas_por_pedido",
                        lambda s, c, p: {"data": {"ventas": datos["ventas"]}})
    monkeypatch.setattr(service.vc, "lista_desde_respuesta", lambda d: d["data"]["ventas"])
    return datos


def _modo(vo, venta, pedido=None):
    vo["ventas"] = [venta] if venta else []
    return service.clasificar_uno(None, None, pedido or _pedido())


def test_modos(vo):
    assert _modo(vo, None).mode == service.MODO_SIN_VENTA
    c = _modo(vo, _venta())
    assert (c.mode, c.presupuesto_id, c.fila_servicio_id) == (service.MODO_GENERAR, 90137, 99596)
    assert _modo(vo, _venta(filas=({"id": 7, "transportista_id": 28},))).mode == \
        service.MODO_GENERAR_DSV
    c = _modo(vo, _venta(envios=({"transportista_id": 22, "numero_seguimiento": "2541768940"},)))
    assert (c.mode, c.seguimiento) == (service.MODO_SUBIR, "2541768940")
    c = _modo(vo, _venta(envios=({"transportista_id": 28, "numero_seguimiento": "261104-032960"},)))
    assert c.mode == service.MODO_DSV and not service.es_procesable(c)
    c.stt = "ESLLE264719628"
    assert service.es_procesable(c)


def test_revisar(vo):
    assert _modo(vo, _venta(filas=({"id": 7, "transportista_id": 1},))).mode == service.MODO_REVISAR
    assert _modo(vo, _venta(es_devolucion=[{"id": 1}])).mode == service.MODO_REVISAR
    assert _modo(vo, _venta(), _pedido(cancel="CANCEL_REQUESTED")).mode == service.MODO_REVISAR
    otra = _venta(numero="VO-OTRA", plataforma_id=14)  # mismo número, otra plataforma
    vo["ventas"] = [otra]
    assert service.clasificar_uno(None, None, _pedido()).mode == service.MODO_SIN_VENTA


# --- Proceso --------------------------------------------------------------------

class _EbayFalso:
    def __init__(self, hechos, estados):
        self.hechos, self.estados = hechos, list(estados)

    def pedido(self, cli, order_id):
        return _pedido(order_id, estado=self.estados.pop(0) if self.estados else "FULFILLED")

    def subir_seguimiento(self, cli, pedido, transportista, seguimiento):
        self.hechos.append(("ebay", transportista, seguimiento))


class _Hechos(list):
    falso = None


@pytest.fixture
def escrituras(monkeypatch):
    hechos = _Hechos()
    falso = _EbayFalso(hechos, ["NOT_STARTED", "FULFILLED"])
    monkeypatch.setattr(service.eb, "SesionEbay", lambda: falso)
    monkeypatch.setattr(service.vc, "SesionVO", lambda: None)
    monkeypatch.setattr(service.vp, "generar_envio",
                        lambda s, c, p, f: hechos.append(("vo", p, f)) or "2541768940")
    hechos.falso = falso
    return hechos


def _clasif(modo, transportista=22, **extra):
    datos = dict(mode=modo, venta="VO-2631159", presupuesto_id=90137, fila_servicio_id=99596,
                 transportista_id=transportista)
    datos.update(extra)
    return service.ClasifEbay(_pedido(), **datos)


def _procesar(*c):
    return service.procesar_pendientes(list(c), confirmado=True, dry_run=False)


def test_generar_y_subir(escrituras):
    r = _procesar(_clasif(service.MODO_GENERAR))
    assert r[0].estado == "OK"
    assert escrituras == [("vo", 90137, 99596), ("ebay", "DHL Express Spain", "2541768940")]


def test_generar_dsv_no_sube_hasta_tener_el_stt(escrituras):
    c = _clasif(service.MODO_GENERAR_DSV, transportista=28)
    r = _procesar(c)
    assert r[0].estado == "OK" and "STT" in r[0].detalle and c.mode == service.MODO_DSV
    assert escrituras == [("vo", 90137, 99596)]
    c.stt = "ESLLE264719628"
    _procesar(c)
    assert escrituras[-1] == ("ebay", "DB Schenker", "ESLLE264719628")


def test_no_se_sube_si_piden_cancelar_o_ya_esta_enviado(escrituras):
    escrituras.falso.pedido = lambda cli, oid: _pedido(oid, cancel="CANCEL_REQUESTED")
    r = _procesar(_clasif(service.MODO_SUBIR, seguimiento="2541768940"))
    assert r[0].estado == "ERROR" and "cancelar" in r[0].detalle
    escrituras.falso.pedido = lambda cli, oid: _pedido(oid, estado="FULFILLED")
    r = _procesar(_clasif(service.MODO_SUBIR, seguimiento="2541768940"))
    assert r[0].estado == "OK" and "Ya estaba enviado" in r[0].detalle
    assert not [h for h in escrituras if h[0] == "ebay"]


def test_si_falla_ebay_dice_que_el_envio_ya_se_genero(escrituras):
    def falla(*a):
        raise eb.EbayError("eBay: HTTP 500")
    escrituras.falso.subir_seguimiento = falla
    r = _procesar(_clasif(service.MODO_GENERAR))
    assert r[0].estado == "ERROR" and "envío ya generado en VO: 2541768940" in r[0].detalle


def test_confirmacion_y_simulacion(escrituras):
    with pytest.raises(ConfirmacionRequeridaError):
        service.procesar_pendientes([_clasif(service.MODO_GENERAR)], confirmado=False,
                                    dry_run=False)
    r = service.procesar_pendientes([_clasif(service.MODO_GENERAR)], confirmado=False,
                                    dry_run=True)
    assert r[0].estado == "SIMULADO" and "generar el envío en VO" in r[0].detalle
    assert list(escrituras) == []


# --- Pantalla -------------------------------------------------------------------

def test_pantalla_lotes_y_stt(pantalla_lote, monkeypatch):
    from vo_tools.ebay import widget as w_mod
    w = pantalla_lote(w_mod.EbayWidget)
    dsv = _clasif(service.MODO_DSV, transportista=28, seguimiento="261104-032960")
    gen = _clasif(service.MODO_GENERAR)
    gen.pedido = _pedido("02-1")
    w._al_clasificar([dsv, gen])
    assert w.lote_delicado("GENERAR ENVÍO EN VO")
    assert [(n, len(x)) for n, x in w.lotes(w.pendientes_de_procesar())] == [
        ("GENERAR ENVÍO EN VO", 1), ("SUBIR SEGUIMIENTO A EBAY", 0)]

    class _Dialogo:
        def __init__(self, pendientes, padre):
            self.elegido = pendientes[0]

        def exec(self):
            self.elegido.stt = "ESLLE264719628"
            return True

    monkeypatch.setattr(w_mod, "DialogoStt", _Dialogo)
    w.pegar_stt()
    assert dsv.stt == "ESLLE264719628"
    assert [(n, len(x)) for n, x in w.lotes(w.pendientes_de_procesar())] == [
        ("GENERAR ENVÍO EN VO", 1), ("SUBIR SEGUIMIENTO A EBAY", 1)]


def test_dialogo_stt_valida(qapp):
    from vo_tools.ebay.widget import DialogoStt
    c = _clasif(service.MODO_DSV, transportista=28, seguimiento="261104-032960")
    d = DialogoStt([c])
    d.stt.setText("261104-032960")
    d.guardar()
    assert d.elegido is None and "STT" in d.info.texto()
    d.stt.setText("ESLLE264719628")
    d.guardar()
    assert d.elegido is c and c.stt == "ESLLE264719628"
