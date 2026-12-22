"""Acciones de «Cancelaciones»: Almacén (cancelar / eliminar), Telegram, VO
(devolución total), respuesta a B-Parts y marcar leído. Cuerpos iguales a
las capturas reales del 04/11/2026 (RF 5054436 / VO-2631145 / Almacén 72424).
Sin red: todo falso."""

import json
from types import SimpleNamespace

import httpx
import pytest

from src.correo import cancelaciones as cx
from src.crm import vo_pedidos as vp
from src.marketplaces.almacen import client as al
from vo_tools.cancelaciones import service
from vo_tools.lote import ConfirmacionRequeridaError


def _venta(**extra):
    return {"id": 78195, "numero": "VO-2631145", "codigo_pedido": "5054436",
            "plataforma_id": 3, "total": "28.59", "total_envio": "0.00",
            "total_casco": "0.00", "es_devolucion": [],
            "piezas": [{"id": 99762, "id_referencia_plataforma": "1021177",
                        "nombre": "conmutador de arranque", "precio_venta": 28.59,
                        "casco": 0, "venta_relationship": {"unidades": 1}}], **extra}


def test_cuerpo_devolucion_total_como_la_captura():
    assert vp.cuerpo_devolucion_total(_venta()) == {
        "concepto": "", "total": 28.59, "total_envio": 0, "total_casco": 0,
        "total_envio_devolucion": 0, "venta_id": 78195, "tipo_devolucion_id": 2,
        "piezas": [{"pieza_id": 99762, "envio": True, "cancelar_envio": True,
                    "importe": 28.59, "importe_envio": 0, "unidades": 1, "casco": False,
                    "importe_casco": 0, "envio_devolucion": False,
                    "importe_envio_devolucion": "0"}]}


def test_cuerpo_devolucion_total_con_envio_como_la_captura():
    """Captura real 11/11/2026: Ovoko 10202090 / VO-2631781."""
    venta = {"id": 78894, "numero": "VO-2631781", "codigo_pedido": "10202090",
             "plataforma_id": 13, "total": "1254.00", "total_envio": "84.36",
             "total_casco": "0.00",
             "piezas": [{"id": 100608, "precio_venta": 1254, "precio_transporte": 84.36,
                         "casco": 0, "venta_relationship": {"unidades": 1}}]}
    assert vp.cuerpo_devolucion_total(venta) == {
        "concepto": "", "total": 1254, "total_envio": 84.36, "total_casco": 0,
        "total_envio_devolucion": 0, "venta_id": 78894, "tipo_devolucion_id": 2,
        "piezas": [{"pieza_id": 100608, "envio": True, "cancelar_envio": True,
                    "importe": 1254, "importe_envio": 84.36, "unidades": 1,
                    "casco": False, "importe_casco": 0, "envio_devolucion": False,
                    "importe_envio_devolucion": "0"}]}


def _pieza(pid, precio, transporte):
    return {"id": pid, "precio_venta": precio, "precio_transporte": transporte, "casco": 0,
            "venta_relationship": {"unidades": 1}}


def test_envio_de_varias_piezas_se_reparte_por_precio_transporte():
    venta = _venta(total="60", total_envio="15.50",
                   piezas=[_pieza(1, 40, 10.5), _pieza(2, 20, 5)])
    cuerpo = vp.cuerpo_devolucion_total(venta)
    assert cuerpo["total_envio"] == 15.5
    assert [p["importe_envio"] for p in cuerpo["piezas"]] == [10.5, 5]


def test_envio_de_varias_piezas_que_no_cuadra_va_a_mano():
    venta = _venta(total="60", total_envio="15.50",
                   piezas=[_pieza(1, 40, 0), _pieza(2, 20, 0)])
    with pytest.raises(vp.VOPedidoError, match="a mano"):
        vp.cuerpo_devolucion_total(venta)


@pytest.mark.parametrize("extra", [
    {"total_casco": "5"},
    {"piezas": [{"id": 1, "precio_venta": 10, "casco": 5,
                 "venta_relationship": {"unidades": 1}}]}])
def test_venta_con_casco_no_se_anula_sola(extra):
    with pytest.raises(vp.VOPedidoError, match="a mano"):
        vp.cuerpo_devolucion_total(_venta(**extra))


class _SesionFalsa:
    def token(self, cli):
        return "tok"

    def invalidar_token(self):
        pass


def test_almacen_cancelar_y_eliminar_envian_lo_capturado(monkeypatch):
    vistos = []
    monkeypatch.setattr(al, "user_id_de_token", lambda t: "uid")

    def handler(req):
        cuerpo = json.loads(req.content)
        vistos.append((req.method, req.url.path, cuerpo))
        return httpx.Response(200, json={"success": True,
                                         "pedido": {"estado_id": cuerpo["estado_id"]}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as cli:
        al.cancelar_pedido(_SesionFalsa(), cli, 72424)
        al.eliminar_pendiente_cancelacion(_SesionFalsa(), cli, 72424)
    assert vistos == [
        ("PUT", "/pedidos/72424", {"user_id": "uid", "estado_id": 7, "isForDelete": None,
                                   "forceToAssign": None}),
        ("PUT", "/pedidos/72424", {"user_id": "uid", "estado_id": 6, "isForDelete": True,
                                   "forceToAssign": None})]


def test_vo_anular_venta_postea_la_devolucion(monkeypatch):
    vistos = []
    monkeypatch.setattr(vp.vc, "_headers", lambda s, c: {})

    def handler(req):
        vistos.append((req.method, req.url.path, json.loads(req.content)))
        return httpx.Response(200, json={"success": True, "data": {"id": 9649, "total": -28.59}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as cli:
        assert vp.anular_venta(_SesionFalsa(), cli, _venta())["id"] == 9649
    assert vistos[0][:2] == ("POST", "/api/devoluciones")
    assert vistos[0][2]["venta_id"] == 78195


# --- Proceso completo con escrituras falsas --------------------------------------

class _GmailFalso:
    def __init__(self, hechos, hilo=()):
        self.hechos, self.hilo = hechos, list(hilo)

    def firma(self, cli):
        return ""

    def remitentes_hilo(self, cli, thread_id):
        return self.hilo

    def hay_mensajes(self, cli, consulta):
        self.hechos.append(("buscar", consulta))
        return self.ya_enviado

    ya_enviado = False

    def enviar(self, cli, mensaje, thread_id=""):
        texto = mensaje.get_body(("plain",)).get_content()
        if thread_id:
            self.hechos.append(("responder", texto.splitlines()[2]))
        else:
            self.hechos.append(("nuevo", mensaje["To"], mensaje["Subject"],
                                texto.splitlines()[2]))

    def marcar_leido(self, cli, mid):
        self.hechos.append(("leido", mid))


@pytest.fixture
def hechos(monkeypatch):
    lista = []
    monkeypatch.setattr(service.vc, "SesionVO", lambda: None)
    monkeypatch.setattr(service.gmail, "SesionGmail", lambda: _GmailFalso(lista))
    monkeypatch.setattr(service.tg, "cargar_credenciales", lambda: ("tok", "-1"))
    monkeypatch.setattr(service.tg, "enviar_mensaje",
                        lambda cli, tok, chat, texto: lista.append(("telegram", texto)))
    monkeypatch.setattr(service.al, "cancelar_pedido",
                        lambda s, c, i: lista.append(("almacen_cancelar", i)))
    monkeypatch.setattr(service.al, "eliminar_pendiente_cancelacion",
                        lambda s, c, i: lista.append(("almacen_eliminar", i)))
    monkeypatch.setattr(service.vp, "anular_venta",
                        lambda s, c, v: lista.append(("vo_anular", v["id"])) or {"id": 9649})
    return lista


def _clasif(modo, plataforma=cx.BPARTS, **extra):
    correo = cx.CorreoCancelacion(plataforma, "5054436", "asunto", None, "x@y",
                                  gmail_id="g1", thread_id="t1")
    datos = dict(venta="VO-2631145", venta_raw=_venta(), almacen_id=72424,
                 piezas_erp=[service.erp.PiezaErp(1, "1021177", 2, "", "conmutador", "",
                                                  "EST1 M02")])
    datos.update(extra)
    return service.ClasifCancelacion(correo, mode=modo, **datos)


def _procesar(*clasifs):
    return service.procesar_cancelaciones(list(clasifs), confirmado=True, dry_run=False)


def test_pendiente_de_descarga_cancela_elimina_anula_contesta_y_lee(hechos):
    r = _procesar(_clasif(service.MODO_PENDIENTE_DESCARGA))
    assert r[0].estado == "OK"
    assert [h[0] for h in hechos] == ["almacen_cancelar", "almacen_eliminar", "vo_anular",
                                      "responder", "leido"]
    assert hechos[3][1].startswith("Pedido cancelado")


def test_descargado_rf_cancela_avisa_y_anula_sin_contestar(hechos):
    r = _procesar(_clasif(service.MODO_CANCELAR, plataforma=cx.RF))
    assert r[0].estado == "OK"
    assert [h[0] for h in hechos] == ["almacen_cancelar", "telegram", "vo_anular", "leido"]
    texto = hechos[1][1]
    assert texto.startswith("PEDIDO CANCELADO (RecambioFácil 5054436, VO-2631145)")
    assert "Ubicación: EST1 M02" in texto


def test_ya_cancelado_y_anulado_solo_marca_leido(hechos):
    assert _procesar(_clasif(service.MODO_YA_CANCELADO, plataforma=cx.RF,
                             venta_cancelada=True))[0].estado == "OK"
    assert hechos == [("leido", "g1")]


def test_en_cancelacion_solo_anula_y_lee(hechos):
    _procesar(_clasif(service.MODO_EN_CANCELACION, plataforma=cx.OVOKO))
    assert [h[0] for h in hechos] == ["vo_anular", "leido"]


def test_recogido_b_parts_contesta_que_no_se_puede(hechos):
    _procesar(_clasif(service.MODO_YA_RECOGIDO))
    assert hechos[0][0] == "responder" and hechos[0][1].startswith("No es posible anular")
    assert hechos[1] == ("leido", "g1")


def test_si_falla_vo_no_se_contesta_ni_se_marca_leido(hechos, monkeypatch):
    def falla(s, c, v):
        raise vp.VOPedidoError("VO /devoluciones: HTTP 500")

    monkeypatch.setattr(service.vp, "anular_venta", falla)
    r = _procesar(_clasif(service.MODO_PENDIENTE_DESCARGA))
    assert r[0].estado == "ERROR"
    assert "ya hecho: Almacén cancelado, Almacén eliminado" in r[0].detalle
    assert [h[0] for h in hechos] == ["almacen_cancelar", "almacen_eliminar"]


def test_exige_confirmacion_y_la_simulacion_no_escribe(hechos):
    with pytest.raises(ConfirmacionRequeridaError):
        service.procesar_cancelaciones([_clasif(service.MODO_CANCELAR)],
                                       confirmado=False, dry_run=False)
    r = service.procesar_cancelaciones([_clasif(service.MODO_CANCELAR)],
                                       confirmado=False, dry_run=True)
    assert r[0].estado == "SIMULADO" and "Almacén: cancelar" in r[0].detalle
    assert hechos == []


def test_pasos_previstos():
    assert service.pasos(_clasif(service.MODO_PENDIENTE_DESCARGA)) == [
        "Almacén: cancelar", "Almacén: eliminar", "VO: anular VO-2631145",
        "contestar a B-Parts", "marcar el correo como leído"]
    assert service.pasos(_clasif(service.MODO_YA_CANCELADO, plataforma=cx.RF,
                                 venta_cancelada=True)) == ["marcar el correo como leído"]


def test_b_parts_ya_contestado_no_se_vuelve_a_contestar(hechos, monkeypatch):
    sg = _GmailFalso(hechos, hilo=[("ventaonline@recomotor.com", 99)])
    monkeypatch.setattr(service.gmail, "SesionGmail", lambda: sg)
    c = _clasif(service.MODO_YA_CANCELADO)
    c.correo.fecha_interna = 10
    r = _procesar(c)
    assert r[0].estado == "OK" and "ya estaba contestado" in r[0].detalle
    assert [h[0] for h in hechos] == ["vo_anular", "leido"]


def test_pasos_avisan_si_ya_se_contesto():
    c = _clasif(service.MODO_YA_CANCELADO, ya_contestado=True)
    assert "ya contestado antes: no se repite" in service.pasos(c)


@pytest.mark.parametrize("plataforma, destino", [(cx.OVOKO, "help@rrr.lt"),
                                                 (cx.RF, "transporte@recambiofacil.com")])
def test_recogido_ovoko_rf_informa_a_su_contacto(hechos, plataforma, destino):
    r = _procesar(_clasif(service.MODO_YA_RECOGIDO, plataforma=plataforma))
    assert r[0].estado == "OK"
    assert hechos[0] == ("buscar", 'in:sent subject:"Información sobre el pedido 5054436"')
    assert hechos[1] == ("nuevo", destino, "Información sobre el pedido 5054436",
                         "No es posible cancelar el pedido 5054436 porque la agencia de "
                         "transporte ya lo ha recogido de nuestras instalaciones.")
    assert hechos[2] == ("leido", "g1")


def test_recogido_ya_informado_no_se_repite(hechos, monkeypatch):
    sg = _GmailFalso(hechos)
    sg.ya_enviado = True
    monkeypatch.setattr(service.gmail, "SesionGmail", lambda: sg)
    r = _procesar(_clasif(service.MODO_YA_RECOGIDO, plataforma=cx.RF))
    assert "ya estaba informado" in r[0].detalle.lower()
    assert [h[0] for h in hechos] == ["buscar", "leido"]


def test_si_falla_telegram_se_avisa_al_reintentar(hechos, monkeypatch):
    """Tras cancelar, Almacén ya da «pendiente de cancelación»: el aviso que
    falló no se puede perder, y una vez enviado no se repite."""
    enviar = service.tg.enviar_mensaje

    def falla(*a):
        raise service.tg.TelegramError("Telegram: error de red")

    monkeypatch.setattr(service.tg, "enviar_mensaje", falla)
    r = _procesar(_clasif(service.MODO_CANCELAR, plataforma=cx.RF))
    assert r[0].estado == "ERROR" and "ya hecho: Almacén cancelado" in r[0].detalle
    assert service.avisos_pendientes() == {72424}

    estado = SimpleNamespace(almacen_id=72424, estado_id=al.ESTADO_PENDIENTE_CANCELACION,
                             estado_nombre="Pendiente de cancelación", updated_at="")
    monkeypatch.setattr(service.tg, "enviar_mensaje", enviar)
    monkeypatch.setattr(service, "_ventas", lambda *a: [_venta()])
    monkeypatch.setattr(service.al, "buscar_estados_almacen", lambda *a: [estado])
    monkeypatch.setattr(service, "piezas_erp", lambda *a: [
        service.erp.PiezaErp(1, "1021177", 2, "", "conmutador", "", "EST1 M02")])
    correo = cx.CorreoCancelacion(cx.RF, "5054436", "asunto", None, "x@y", gmail_id="g1")
    c = service._clasificar_uno(None, None, correo)
    assert c.falta_telegram and "Telegram: apartar la pieza" in service.pasos(c)
    hechos.clear()
    assert _procesar(c)[0].estado == "OK"
    assert [h[0] for h in hechos] == ["telegram", "vo_anular", "leido"]
    assert "Ubicación: EST1 M02" in hechos[0][1]
    assert service.avisos_pendientes() == set()
    assert not service._clasificar_uno(None, None, correo).falta_telegram


def test_el_detalle_se_puede_ver_entero(pantalla_lote, monkeypatch):
    from vo_tools.cancelaciones.widget import CancelacionesWidget
    from vo_tools.lote import Resultado
    from vo_tools.ui import lote as lote_ui

    w = pantalla_lote(CancelacionesWidget)
    c = _clasif(service.MODO_CANCELAR, plataforma=cx.RF)
    error = "Telegram: Bad Request: chat not found (ya hecho: Almacén cancelado)"
    w.clasifs = [c]
    w.resultados = {c.clave: Resultado(c.clave, "ERROR", error)}
    w._pintar()
    col = w.tabla.columnCount() - 1
    assert w.tabla.item(0, col).toolTip() == error
    vistos = []
    monkeypatch.setattr(lote_ui, "avisar", lambda padre, titulo, texto: vistos.append((titulo, texto)))
    w.tabla.cellClicked.emit(0, col)
    assert vistos == [("Detalle · 5054436", error)]
