"""Cancelaciones por correo: lectura de los .eml reales (anonimizados),
respuesta en el hilo, Gmail API con MockTransport y clasificación con VO y
Almacén falsos. Sin red."""

import base64
import json
from pathlib import Path

import httpx
import pytest

from src.correo import cancelaciones as cx
from src.correo import gmail
from vo_tools.cancelaciones import service

FIX = Path(__file__).parent / "fixtures"


def _raw(nombre: str) -> bytes:
    return (FIX / nombre).read_bytes()


# --- Lectura de correos -------------------------------------------------------

def test_ovoko_pedido_y_pieza():
    c = cx.analizar(cx.OVOKO, _raw("correo_ovoko_cancelado.eml"), gmail_id="g1")
    assert (c.pedido, c.pieza, c.es_cancelacion) == ("9801938", "Bandeja del maletero", True)
    assert c.remitente == "saas@ovoko.es" and c.fecha.year == 2026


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
    return datos


def _estado(estado_id, nombre, fecha="2026-11-03"):
    return service.al.AlmacenEstadoResumen(7, "3480216", estado_id, nombre, "PVO-1", fecha)


def _venta(**extra):
    return {"numero": "VO-1", "codigo_pedido": "3480216", "plataforma_id": 20,
            "es_devolucion": [], "piezas": [{"id_referencia_plataforma": "564056",
                                             "nombre": "piloto"}], **extra}


@pytest.mark.parametrize("estado_id, modo", [
    (1, service.MODO_PENDIENTE_DESCARGA), (2, service.MODO_CANCELAR),
    (4, service.MODO_CANCELAR), (5, service.MODO_YA_RECOGIDO), (6, service.MODO_YA_CANCELADO)])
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


def test_no_procesable_en_fase_1():
    assert not service.es_procesable(service.ClasifCancelacion(_correo(),
                                                               mode=service.MODO_CANCELAR))


def test_pantalla_pinta_las_cancelaciones(pantalla_lote, monkeypatch):
    from vo_tools.cancelaciones.widget import CancelacionesWidget
    monkeypatch.setattr(gmail, "autorizado", lambda: False)
    w = pantalla_lote(CancelacionesWidget)
    assert w.btn_gmail.text() == "Conectar Gmail"
    w._al_clasificar([service.ClasifCancelacion(_correo(), mode=service.MODO_YA_RECOGIDO,
                                                almacen_estado="Recogido")])
    assert w.tabla.item(0, 0).text() == "3480216"
    assert w.tabla.item(0, 2).text().endswith("Ya recogido")
    assert not w.btn_marcar.isEnabled()
