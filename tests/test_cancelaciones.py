"""Cancelaciones por correo: lectura de los .eml reales (anonimizados),
respuesta en el hilo, Gmail API con MockTransport y clasificación con VO y
Almacén falsos. Sin red."""

import base64
import json
from pathlib import Path

import httpx
import pytest

from src.correo import cancelaciones as cx
from recomotor_conectors.correo import gmail
from vo_tools.cancelaciones import service

FIX = Path(__file__).parent / "fixtures"


def _raw(nombre: str) -> bytes:
    return (FIX / nombre).read_bytes()


# --- Lectura de correos -------------------------------------------------------

def test_ovoko_pedido_y_pieza():
    c = cx.analizar(cx.OVOKO, _raw("correo_ovoko_cancelado.eml"), gmail_id="g1")
    assert (c.pedido, c.pieza, c.es_cancelacion) == ("9801938", "Bandeja del maletero", True)
    assert c.remitente == "saas@ovoko.es" and c.fecha.year == 2026


def test_ovoko_fr_orden_fue_cancelado():
    # Formato de ovoko.fr (07/11/2026): sin «#» ni p.category. Antes salía
    # «No se ha encontrado el número de pedido».
    c = cx.analizar(cx.OVOKO, _raw("correo_ovoko_fr_cancelado.eml"))
    assert (c.pedido, c.pieza, c.es_cancelacion) == (
        "10154639", "Plage arrière couvre-bagages", True)
    assert c.remitente == "no-reply@ovoko.fr"


def test_bparts_cancelacion_pedido_del_asunto_y_destinatarios():
    c = cx.analizar(cx.BPARTS, _raw("correo_bparts_cancelacion.eml"))
    assert c.pedido == "3480216" and c.es_cancelacion
    assert c.pieza == "Piloto trasero izquierdo - KIA PRO CEE'D (JD)"
    assert c.responder_a == "logistics@b-parts.com" and c.copia == ["comercial@recomotor.com"]
    assert c.message_id.startswith("<36b9886b")


def test_bparts_sin_cancelacion_en_el_cuerpo_y_respuesta_propia_no_cuentan():
    pregunta = _raw("correo_bparts_cancelacion.eml").replace(
        "cancelaci=C3=B3n".encode(), b"factura")
    assert not cx.analizar(cx.BPARTS, pregunta).es_cancelacion
    propia = cx.analizar(cx.BPARTS, _raw("correo_bparts_respuesta.eml"))
    assert propia.pedido == "3480216" and not propia.es_cancelacion


def test_bparts_asunto_order():
    raw = _raw("correo_bparts_cancelacion.eml").replace(
        b"Subject: #3480216 Piloto trasero izquierdo - KIA PRO CEE'D (JD)",
        b"Subject: B-Parts - Order #3391509")
    c = cx.analizar(cx.BPARTS, raw)
    assert (c.pedido, c.pieza, c.es_cancelacion) == ("3391509", "", True)


def test_rf_pedido_motivo_y_piezas():
    c = cx.analizar(cx.RF, _raw("correo_rf_anulacion.eml"))
    assert c.pedido == "5035416" and c.es_cancelacion
    assert c.motivo == "Ya no quiero el artículo."
    assert c.piezas_rf == [("561686", "BRAZO LIMPIA DELANTERO DERECHO"),
                           ("442758", "BRAZO LIMPIA DELANTERO IZQUIERDO")]
    assert gmail.normalizar_etiqueta("Pedidos Recambio Facil/Anul·lacions Pedidos") ==         gmail.normalizar_etiqueta("label:" + cx.ETIQUETAS[cx.RF])


def test_menciona_cancelacion_sin_acentos():
    assert cx.menciona_cancelacion("Solicitó la CANCELACIÓN")
    assert cx.menciona_cancelacion("cancelacion del pedido")
    assert not cx.menciona_cancelacion("¿Cuándo sale el pedido?")


def test_respuesta_en_el_mismo_hilo_con_firma():
    c = cx.analizar(cx.BPARTS, _raw("correo_bparts_cancelacion.eml"))
    r = cx.respuesta(c, cx.TEXTO_YA_RECOGIDO, "<b>Venta Online</b>")
    assert r["To"] == "logistics@b-parts.com" and r["Cc"] == "comercial@recomotor.com"
    assert r["Subject"] == "Re: #3480216 Piloto trasero izquierdo - KIA PRO CEE'D (JD)"
    assert r["In-Reply-To"] == c.message_id and r["References"].endswith(c.message_id)
    assert "recogido de nuestras instalaciones" in r.get_body(("plain",)).get_content()
    assert "<b>Venta Online</b>" in r.get_body(("html",)).get_content()


# --- Gmail API ------------------------------------------------------------------

def test_etiqueta_por_nombre_de_busqueda():
    etiquetas = [{"id": "L1", "name": "Pedidos-Ovoko-Cancelacions"},
                 {"id": "L2", "name": "Pedidos/B-Parts FAQ's"}]
    assert gmail.buscar_etiqueta(etiquetas, "label:pedidos-ovoko-cancelacions")["id"] == "L1"
    assert gmail.buscar_etiqueta(etiquetas, "pedidos-b-parts-faq's")["id"] == "L2"
    assert gmail.buscar_etiqueta(etiquetas, "otra") is None


def test_cliente_del_json_de_google_o_de_contrasenas(tmp_path, monkeypatch):
    monkeypatch.setattr(gmail, "appdata_dir", lambda: tmp_path)
    with pytest.raises(gmail.SinClienteGmailError):
        gmail.cargar_cliente()
    f = tmp_path / gmail.FICHERO_CLIENTE
    f.write_text(json.dumps({"installed": {"client_id": "a", "client_secret": "b"}}))
    assert gmail.cargar_cliente() == gmail.ClienteOAuth("a", "b")
    f.write_text(json.dumps({"installed": {"client_id": "a", "client_secret": "b"},
                             "client_id": "c", "client_secret": "d"}))
    assert gmail.cargar_cliente() == gmail.ClienteOAuth("c", "d")
    with pytest.raises(gmail.GmailSinAutorizarError):
        gmail.SesionGmail()


def _gmail_falso(mensajes: dict[str, bytes], vistos: list):
    def handler(req: httpx.Request):
        vistos.append((req.method, req.url.path, dict(req.url.params.multi_items())))
        if req.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "acc", "expires_in": 3600})
        assert req.headers["Authorization"] == "Bearer acc"
        ruta = req.url.path.removeprefix("/gmail/v1/users/me")
        if ruta == "/labels":
            return httpx.Response(200, json={"labels": [
                {"id": "LO", "name": "pedidos-ovoko-cancelacions"},
                {"id": "LB", "name": "pedidos-b-parts-faq's"},
                {"id": "LR", "name": "Pedidos Recambio Facil/Anul·lacions Pedidos"}]})
        if ruta == "/messages":
            ids = {"LO": ["o1"], "LB": ["b1", "b2"],
                   "LR": ["r1"]}[req.url.params.get_list("labelIds")[0]]
            return httpx.Response(200, json={"messages": [{"id": i, "threadId": "t" + i}
                                                          for i in ids]})
        if ruta.startswith("/messages/") and req.method == "GET":
            mid = ruta.rsplit("/", 1)[1]
            return httpx.Response(200, json={
                "id": mid, "threadId": "t" + mid,
                "raw": base64.urlsafe_b64encode(mensajes[mid]).decode().rstrip("=")})
        if ruta.endswith("/modify"):
            return httpx.Response(200, json={"id": ruta.split("/")[2]})
        if ruta == "/messages/send":
            return httpx.Response(200, json={"id": "enviado"})
        return httpx.Response(404, json={})
    return handler


def test_leer_correos_solo_no_leidos_y_solo_cancelaciones():
    vistos = []
    mensajes = {"o1": _raw("correo_ovoko_cancelado.eml"),
                "b1": _raw("correo_bparts_cancelacion.eml"),
                "b2": _raw("correo_bparts_respuesta.eml"),
                "r1": _raw("correo_rf_anulacion.eml")}
    sg = gmail.SesionGmail(gmail.ClienteOAuth("id", "secreto"), "refresh")
    with httpx.Client(transport=httpx.MockTransport(_gmail_falso(mensajes, vistos))) as cli:
        correos = service.leer_correos(sg, cli)
        sg.marcar_leido(cli, "b1")
        sg.enviar(cli, cx.respuesta(correos[1], cx.TEXTO_CANCELADO), thread_id="tb1")
    assert [(c.plataforma, c.pedido, c.gmail_id, c.thread_id) for c in correos] == [
        ("ovoko", "9801938", "o1", "to1"), ("bparts", "3480216", "b1", "tb1"),
        ("rf", "5035416", "r1", "tr1")]
    listados = [p for m, r, p in vistos if r.endswith("/messages") and m == "GET"]
    assert all("UNREAD" in json.dumps(p) for p in listados)
    assert ("POST", "/gmail/v1/users/me/messages/b1/modify", {}) in vistos
    assert sum(1 for _, r, _ in vistos if r == "/token") == 1  # el token se reutiliza


def test_solo_vale_la_cuenta_de_trabajo():
    gmail.comprobar_cuenta("VentaOnline@recomotor.com")
    with pytest.raises(gmail.GmailSinAutorizarError, match="tiene que ser"):
        gmail.comprobar_cuenta("cunyattt@gmail.com")


def test_url_de_autorizacion_pide_solo_gmail_modify_y_pkce():
    url = gmail.url_autorizacion(gmail.ClienteOAuth("cid", "s"), "http://127.0.0.1:5000",
                                 "reto", "estado")
    q = httpx.URL(url).params
    assert q["scope"] == gmail.SCOPE and q["code_challenge_method"] == "S256"
    assert q["access_type"] == "offline" and q["login_hint"] == gmail.CUENTA


# --- Clasificación con VO y Almacén ----------------------------------------------

def _correo(pedido="3480216", plataforma=cx.BPARTS):
    return cx.CorreoCancelacion(plataforma, pedido, f"#{pedido} x", None, "x@y")


@pytest.fixture
def vo_almacen(monkeypatch):
    datos = {"ventas": [], "estados": []}
    monkeypatch.setattr(service.vc, "buscar_ventas_por_pedido",
                        lambda s, c, p: {"data": {"ventas": datos["ventas"]}})
    monkeypatch.setattr(service.vc, "lista_desde_respuesta", lambda d: d["data"]["ventas"])
    monkeypatch.setattr(service.al, "buscar_estados_almacen", lambda s, c, p: datos["estados"])
    monkeypatch.setattr(service.erp, "buscar_por_id",
                        lambda s, c, i: service.erp.PiezaErp(1, i, 4, "", "piloto", "", "A-1"))
    return datos


def _estado(estado_id, nombre, fecha="2026-11-03"):
    return service.al.AlmacenEstadoResumen(7, "3480216", estado_id, nombre, "PVO-1", fecha)


def _venta(**extra):
    # Como la venta real VO-2631145 (RF 5054436) de la captura del 04/11/2026.
    return {"id": 78195, "numero": "VO-1", "codigo_pedido": "3480216", "plataforma_id": 20,
            "total": "28.59", "total_envio": "0.00", "total_casco": "0.00",
            "es_devolucion": [],
            "piezas": [{"id": 99762, "id_referencia_plataforma": "564056", "nombre": "piloto",
                        "precio_venta": 28.59, "casco": 0,
                        "venta_relationship": {"unidades": 1}}], **extra}


@pytest.mark.parametrize("estado_id, modo", [
    (1, service.MODO_PENDIENTE_DESCARGA), (2, service.MODO_CANCELAR),
    (4, service.MODO_CANCELAR), (5, service.MODO_YA_RECOGIDO), (6, service.MODO_YA_CANCELADO),
    (7, service.MODO_EN_CANCELACION)])
def test_modo_segun_estado_de_almacen(vo_almacen, estado_id, modo):
    vo_almacen["ventas"] = [_venta()]
    vo_almacen["estados"] = [_estado(estado_id, "x")]
    r = service._clasificar_uno(None, None, _correo())
    assert r.mode == modo and r.venta == "VO-1" and r.piezas == [("564056", "piloto")]
    assert r.almacen_id == 7


def test_sin_venta_o_con_varias_se_revisa(vo_almacen):
    vo_almacen["estados"] = [_estado(2, "Descargado")]
    r = service._clasificar_uno(None, None, _correo())
    assert r.mode == service.MODO_REVISAR and "ninguna venta" in r.aviso
    vo_almacen["ventas"] = [_venta(), _venta(numero="VO-2")]
    r = service._clasificar_uno(None, None, _correo())
    assert r.mode == service.MODO_REVISAR and "2 ventas" in r.aviso
    assert service._clasificar_uno(None, None, _correo(pedido="")).mode == service.MODO_REVISAR


def test_otra_plataforma_con_el_mismo_numero_se_descarta(vo_almacen):
    vo_almacen["ventas"] = [_venta(), _venta(numero="VO-OPISTO", plataforma_id=14)]
    vo_almacen["estados"] = [_estado(2, "Descargado")]
    r = service._clasificar_uno(None, None, _correo())
    assert r.mode == service.MODO_CANCELAR and r.venta == "VO-1"


def test_procesable_segun_modo_y_plataforma():
    assert service.es_procesable(service.ClasifCancelacion(
        _correo(), mode=service.MODO_CANCELAR, venta_raw=_venta()))
    assert not service.es_procesable(service.ClasifCancelacion(_correo(),
                                                               mode=service.MODO_CANCELAR))
    recogido_bp = service.ClasifCancelacion(_correo(), mode=service.MODO_YA_RECOGIDO)
    recogido_rf = service.ClasifCancelacion(_correo(plataforma=cx.RF),
                                            mode=service.MODO_YA_RECOGIDO)
    assert service.es_procesable(recogido_bp) and service.es_procesable(recogido_rf)
    assert not service.es_procesable(service.ClasifCancelacion(_correo(),
                                                               mode=service.MODO_REVISAR))


def test_pantalla_pinta_las_cancelaciones(pantalla_lote, monkeypatch):
    from vo_tools.cancelaciones.widget import CancelacionesWidget
    monkeypatch.setattr(gmail, "autorizado", lambda: False)
    w = pantalla_lote(CancelacionesWidget)
    assert w.btn_gmail.text() == "Conectar Gmail"
    w._al_clasificar([service.ClasifCancelacion(_correo(), mode=service.MODO_YA_RECOGIDO,
                                                almacen_estado="Recogido")])
    assert w.tabla.item(0, 0).text() == "3480216"
    assert w.tabla.item(0, 2).text().endswith("Ya recogido")
    assert w.btn_marcar.isEnabled()  # B-Parts recogido: se contesta que no se puede
    detalle = w.tabla.columnCount() - 1
    assert "contestar a B-Parts" in w.tabla.item(0, detalle).text()
    w._al_clasificar([service.ClasifCancelacion(_correo(plataforma=cx.RF),
                                                mode=service.MODO_YA_RECOGIDO)])
    assert w.btn_marcar.isEnabled()
    assert "transporte@recambiofacil.com" in w.tabla.item(0, detalle).text()
    w._al_clasificar([service.ClasifCancelacion(_correo(), mode=service.MODO_REVISAR,
                                                aviso="No está en Almacén.")])
    assert not w.btn_marcar.isEnabled()


# --- Consultas de recogida de B-Parts -------------------------------------------

from vo_tools.cancelaciones import recogidas  # noqa: E402
from vo_tools.lote import ConfirmacionRequeridaError  # noqa: E402

_PREGUNTA = ("¿Podría confirmar si el pedido mencionado en el asunto está listo para ser "
             "recogido?")


def _raw_pregunta() -> bytes:
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"] = "Logistics <logistics@b-parts.com>"
    m["To"] = "comercial@recomotor.com, ventaonline@recomotor.com"
    m["Subject"] = "B-Parts - Order #3391509"
    m["Message-ID"] = "<abc@intercom>"
    m["Date"] = "Tue, 04 Nov 2026 15:00:00 +0000"
    m.set_content("Buenas tardes, " + _PREGUNTA)
    return m.as_bytes()


def test_pregunta_de_recogida_no_es_cancelacion():
    c = cx.analizar(cx.BPARTS, _raw_pregunta())
    assert c.pedido == "3391509" and c.es_consulta_recogida and not c.es_cancelacion
    cancel = cx.analizar(cx.BPARTS, _raw("correo_bparts_cancelacion.eml"))
    assert cancel.es_cancelacion and not cancel.es_consulta_recogida


@pytest.mark.parametrize("estado_id, modo", [
    (1, recogidas.MODO_PREPARAR), (2, recogidas.MODO_PREPARAR), (3, recogidas.MODO_PENDIENTE),
    (4, recogidas.MODO_PENDIENTE), (5, recogidas.MODO_RECOGIDO),
    (6, recogidas.MODO_NO_CONTESTAR)])
def test_respuesta_segun_estado_de_almacen(estado_id, modo):
    assert recogidas.modo_por_estado(estado_id) == modo
    assert recogidas.es_procesable(recogidas.ClasifRecogida(_correo(), mode=modo)) == (
        modo != recogidas.MODO_NO_CONTESTAR)


def _recogida(modo, piezas=()):
    c = cx.analizar(cx.BPARTS, _raw_pregunta(), gmail_id="g9", thread_id="t9")
    return recogidas.ClasifRecogida(c, mode=modo, piezas=list(piezas))


def test_textos_de_respuesta_y_de_telegram():
    assert "ya ha sido recogido" in recogidas.texto_respuesta(_recogida(recogidas.MODO_RECOGIDO))
    assert "pendiente de recogida" in recogidas.texto_respuesta(
        _recogida(recogidas.MODO_PENDIENTE))
    preparando = recogidas.texto_respuesta(_recogida(recogidas.MODO_PREPARAR))
    assert "Estamos preparando el pedido" in preparando and "preparado y" not in preparando
    p = recogidas.erp.PiezaErp(1, "564056", 2, "", "piloto", "", "B-3")
    t = recogidas.texto_telegram(_recogida(recogidas.MODO_PREPARAR, [p]))
    assert t.startswith("PREPARAR LO ANTES POSIBLE: B-Parts pregunta por el pedido 3391509.")
    assert "ID pieza: 564056" in t and "Ubicación: B-3" in t


def test_procesar_exige_confirmacion_y_simula():
    with pytest.raises(ConfirmacionRequeridaError):
        recogidas.procesar_recogidas([_recogida(recogidas.MODO_PENDIENTE)],
                                     confirmado=False, dry_run=False)
    r = recogidas.procesar_recogidas([_recogida(recogidas.MODO_PREPARAR),
                                      _recogida(recogidas.MODO_NO_CONTESTAR)],
                                     confirmado=False, dry_run=True)
    assert len(r) == 1 and r[0].estado == "SIMULADO" and "Telegram" in r[0].detalle


class _GmailFalso:
    def __init__(self, falla_envio=False, hilo=()):
        self.hechos, self.falla_envio, self.hilo = [], falla_envio, list(hilo)

    def firma(self, cli):
        return "<i>firma</i>"

    def remitentes_hilo(self, cli, thread_id):
        return self.hilo

    def enviar(self, cli, mensaje, thread_id=""):
        if self.falla_envio:
            raise gmail.GmailError("Gmail: HTTP 500")
        self.hechos.append(("enviar", mensaje["Subject"], thread_id,
                            mensaje.get_body(("plain",)).get_content()))

    def marcar_leido(self, cli, mid):
        self.hechos.append(("leido", mid))


def test_procesar_avisa_contesta_y_marca(monkeypatch):
    sg, telegramas = _GmailFalso(), []
    monkeypatch.setattr(recogidas.gmail, "SesionGmail", lambda: sg)
    monkeypatch.setattr(recogidas.tg, "cargar_credenciales", lambda: ("tok", "-1"))
    monkeypatch.setattr(recogidas.tg, "enviar_mensaje",
                        lambda cli, tok, chat, texto: telegramas.append(texto))
    r = recogidas.procesar_recogidas([_recogida(recogidas.MODO_PREPARAR)],
                                     confirmado=True, dry_run=False)
    assert r[0].estado == "OK"
    assert len(telegramas) == 1 and "3391509" in telegramas[0]
    assert sg.hechos[0][:3] == ("enviar", "Re: B-Parts - Order #3391509", "t9")
    assert "Estamos preparando el pedido" in sg.hechos[0][3]
    assert sg.hechos[1] == ("leido", "g9")


def test_si_falla_la_respuesta_no_se_marca_como_leido(monkeypatch):
    sg = _GmailFalso(falla_envio=True)
    monkeypatch.setattr(recogidas.gmail, "SesionGmail", lambda: sg)
    r = recogidas.procesar_recogidas([_recogida(recogidas.MODO_RECOGIDO)],
                                     confirmado=True, dry_run=False)
    assert r[0].estado == "ERROR" and sg.hechos == []


def test_modulo_correos_tiene_las_dos_pestanas(qapp, monkeypatch):
    monkeypatch.setattr(gmail, "autorizado", lambda: True)
    from vo_tools.cancelaciones.widget import CorreosWidget
    w = CorreosWidget()
    assert [w.pestanas.tabText(i) for i in range(w.pestanas.count())] == [
        "Cancelaciones", "Consultas de recogida"]
    assert w.cancelaciones.btn_gmail.text() == "Gmail conectado"


def test_pregunta_ya_contestada_solo_se_marca_leida(monkeypatch):
    sg = _GmailFalso(hilo=[("logistics@b-parts.com", 1), ("ventaonline@recomotor.com", 99)])
    telegramas = []
    monkeypatch.setattr(recogidas.gmail, "SesionGmail", lambda: sg)
    monkeypatch.setattr(recogidas.tg, "cargar_credenciales", lambda: ("tok", "-1"))
    monkeypatch.setattr(recogidas.tg, "enviar_mensaje", lambda *a: telegramas.append(a))
    c = _recogida(recogidas.MODO_PREPARAR)
    c.correo.fecha_interna = 10
    r = recogidas.procesar_recogidas([c], confirmado=True, dry_run=False)
    assert r[0].estado == "OK" and "Ya estaba contestado" in r[0].detalle
    assert sg.hechos == [("leido", "g9")] and telegramas == []


def test_ya_contestado_solo_cuenta_respuestas_nuestras_posteriores():
    c = cx.CorreoCancelacion(cx.BPARTS, "1", "x", None, "l@b", thread_id="t", fecha_interna=10)
    assert not service.ya_contestado(_GmailFalso(hilo=[("ventaonline@recomotor.com", 5)]), None, c)
    assert not service.ya_contestado(_GmailFalso(hilo=[("logistics@b-parts.com", 50)]), None, c)
    assert service.ya_contestado(_GmailFalso(hilo=[("ventaonline@recomotor.com", 50)]), None, c)
