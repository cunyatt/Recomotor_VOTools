"""Chats de Ecooparts (Support Board del backoffice), sin red: formas reales
capturadas el 07/11/2026 con datos inventados."""

import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

import httpx
import pytest

from recomotor_conectors.chats import ecooparts as eco
from recomotor_conectors.chats.modelo import ENTRANTE, IMAGEN, SALIENTE

AHORA = datetime.now(timezone.utc)


def _fecha(delta_horas: float) -> dict:
    f = AHORA - timedelta(hours=delta_horas)
    return {"date": f.strftime("%Y-%m-%d %H:%M:%S.000000"), "timezone_type": 3, "timezone": "UTC"}


LISTA = [
    # Pendiente: el cliente escribió y el bot contestó solo.
    {"id": 3, "conversation_id": 100, "user_id": 50, "first_name": "Ana", "last_name": "Pérez",
     "title": "725735 - Motor completo SKODA YETI", "message": "Gracias por contactar",
     "message_user_type": "bot", "creation_time": _fecha(1), "attachments": "",
     "conversation_status_code": 2},
    # Respondida por nosotros.
    {"id": 2, "conversation_id": 101, "user_id": 51, "first_name": "Luis", "last_name": "",
     "title": "EP11965062659", "message": "Le enviamos la factura", "message_user_type": "agent",
     "creation_time": _fecha(5), "attachments": '[["i-1.pdf", "/chat/uploads/06-11-26/i-1.pdf"]]',
     "conversation_status_code": 1},
    # Vieja y respondida: fuera de la ventana.
    {"id": 1, "conversation_id": 102, "user_id": 52, "first_name": "Eva", "last_name": "",
     "title": "x", "message": "ok", "message_user_type": "agent",
     "creation_time": _fecha(24 * 40), "attachments": "", "conversation_status_code": 1},
]
HILO = {"details": {"user_id": "50", "id": "100"}, "messages": [
    {"id": 10, "user_type": "lead", "first_name": "Ana", "last_name": "Pérez",
     "message": "¿Tiene garantía?\nGracias &lt;3", "creation_time": _fecha(1.1),
     "attachments": '[["foto.jpg", "/chat/uploads/07-11-26/foto.jpg"]]'},
    {"id": 11, "user_type": "bot", "first_name": "Bot", "last_name": "",
     "message": "Gracias por contactar", "creation_time": _fecha(1), "attachments": ""},
]}


class Sesion:
    def cookie(self, cli):
        return "PHP"


def _conector(llamadas, *, sesion_caducada=False):
    estado = {"caducada": sesion_caducada}

    def manejar(req: httpx.Request):
        if req.method == "GET" and "pag=msg" in str(req.url):
            return httpx.Response(200, text="<script>document.cookie = 'sb-login=' + 'TOKEN';</script>")
        if req.method == "GET" and req.url.path == "/chat/admin.php":
            return httpx.Response(200, text='var SB_ACTIVE_AGENT = { id: "314276", email: "x"}')
        if req.url.path == "/chat/include/upload.php":
            llamadas.append({"subida": req.content})
            if b"virus.exe" in req.content:
                return httpx.Response(200, text='["success","extension_error"]')
            return httpx.Response(200, text='["success","https://ecooparts.com/chat/uploads/'
                                             '07-11-26/4242_foto.jpg"]')
        datos = parse_qs(req.content.decode())
        llamadas.append(datos)
        if estado["caducada"]:
            estado["caducada"] = False
            return httpx.Response(200, text="invalid-session")
        respuesta = {"get-conversations": LISTA, "get-conversation": HILO,
                     "send-message": {"message-id": 99},
                     "update-conversation-status": True}[datos["function"][0]]
        return httpx.Response(200, text=json.dumps(["success", respuesta]))

    return eco.ConectorEcooparts(
        Sesion(), lambda: httpx.Client(transport=httpx.MockTransport(manejar)))


def test_lista_pendientes_y_ventana():
    llamadas = []
    convs = _conector(llamadas).conversaciones(None, None)
    assert [c.id_externo for c in convs] == ["100", "101"]          # la vieja fuera
    pend, resp = convs
    assert pend.pendiente and pend.cliente == "Ana Pérez" and pend.ultimo_texto == eco.SOLO_BOT
    assert pend.referencia.startswith("725735") and pend.extra["user_id"] == "50"
    assert not resp.pendiente and resp.ultima_direccion == SALIENTE
    pedido = llamadas[0]
    assert pedido["function"] == ["get-conversations"] and pedido["status_code"] == ["0"]
    assert pedido["login-cookie"] == ["TOKEN"] and pedido["user_id"] == ["314276"]
    assert "source" not in pedido and "department" not in pedido   # rompen el SQL
    assert pedido["language[]"] == ["es", "admin"]


def test_hilo_sin_bot_texto_limpio_y_adjuntos():
    con = _conector([])
    msgs = con.mensajes(None, con._conv(LISTA[0]))
    assert len(msgs) == 1                                           # el bot no se enseña
    m = msgs[0]
    assert m.direccion == ENTRANTE and m.texto == "¿Tiene garantía?\nGracias <3"
    assert m.adjuntos[0].tipo == IMAGEN
    assert m.adjuntos[0].url == "https://ecooparts.com/chat/uploads/07-11-26/foto.jpg"


def test_responder_como_la_web_y_reentra_si_caduca():
    llamadas = []
    con = _conector(llamadas, sesion_caducada=True)
    enviado = con.responder(None, con._conv(LISTA[0]), "Sí, <b>2 años</b>")
    envio = llamadas[-1]
    assert envio["function"] == ["send-message"] and envio["conversation_id"] == ["100"]
    assert envio["message"] == ["Sí, &lt;b>2 años&lt;/b>"]
    assert envio["recipient_id"] == ["50"] and envio["conversation_status_code"] == ["false"]
    assert envio["user_id"] == ["314276"]
    assert enviado.direccion == SALIENTE and enviado.texto == "Sí, <b>2 años</b>"
    assert len(llamadas) == 2                                       # 1.ª caducada, reintento


def test_responder_valida(tmp_path):
    con = _conector([])
    conv = con._conv(LISTA[0])
    with pytest.raises(ValueError):
        con.responder(None, conv, "   ")
    with pytest.raises(ValueError, match="No se encuentra"):
        con.responder(None, conv, "hola", [str(tmp_path / "no.jpg")])
    exe = tmp_path / "virus.exe"
    exe.write_bytes(b"x")
    with pytest.raises(ValueError, match="solo imágenes y PDF"):
        con.responder(None, conv, "hola", [str(exe)])


def test_responder_con_adjuntos_como_la_web(tmp_path):
    llamadas = []
    con = _conector(llamadas)
    foto = tmp_path / "foto.jpg"
    foto.write_bytes(b"\xff\xd8jpeg")
    enviado = con.responder(None, con._conv(LISTA[0]), "", [str(foto)])
    assert b'name="file"; filename="foto.jpg"' in llamadas[0]["subida"]
    envio = llamadas[-1]
    assert envio["function"] == ["send-message"]
    assert envio["attachments[0][]"] == [
        "4242_foto.jpg", "https://ecooparts.com/chat/uploads/07-11-26/4242_foto.jpg"]
    assert "message" not in envio or envio["message"] == [""]
    assert enviado.adjuntos[0].tipo == IMAGEN and enviado.adjuntos[0].local == str(foto)


def test_id_de_pieza_del_titulo():
    con = _conector([])
    assert eco.id_pieza(con._conv(LISTA[0])) == "725735"
    assert eco.id_pieza(con._conv(LISTA[1])) == ""        # «EP…» = pedido, sin pieza


def test_fotos_erp_se_bajan_para_adjuntar(tmp_path, monkeypatch):
    from src.marketplaces.erp import client as erp
    from vo_tools.chats import service
    monkeypatch.setattr("src.crm.vo_client.SesionVO", lambda: object())
    monkeypatch.setattr(erp, "ficha_por_id", lambda s, c, ref: {
        "imagenes": ["https://s3/imgs/a.jpeg", "https://s3/imgs/b.jpg"], "km": None,
        "tipo_pieza_id": 1})
    real = httpx.Client
    monkeypatch.setattr(service.httpx, "Client", lambda **k: real(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=b"IMG"))))
    rutas = service.fotos_erp("1044107", tmp_path)
    assert [p.split("\\")[-1].split("/")[-1] for p in rutas] == ["1044107_1.jpeg", "1044107_2.jpg"]
    assert all(open(p, "rb").read() == b"IMG" for p in rutas)
    monkeypatch.setattr(erp, "ficha_por_id", lambda s, c, ref: {"imagenes": [], "km": None,
                                                                 "tipo_pieza_id": None})
    with pytest.raises(service.ChatsError, match="no tiene fotos"):
        service.fotos_erp("1", tmp_path / "otra")


def test_sin_credenciales(monkeypatch, tmp_path):
    from recomotor_conectors.chats.errores import SinCredencialesChatError
    from recomotor_conectors.marketplaces.ecooparts import client as ec
    monkeypatch.setattr(ec, "_appdata_dir", lambda: tmp_path)
    with pytest.raises(SinCredencialesChatError):
        eco.ConectorEcooparts()


def test_archivar_como_la_web():
    llamadas = []
    con = _conector(llamadas)
    con.cerrar(None, con._conv(LISTA[0]))
    assert llamadas[-1]["function"] == ["update-conversation-status"]
    assert llamadas[-1]["conversation_id"] == ["100"] and llamadas[-1]["status_code"] == ["3"]


def test_pedido_ep_busca_la_venta_y_su_presupuesto(monkeypatch):
    from src.crm import vo_presupuestos as vp
    ventas = {"data": {"ventas": [
        {"codigo_pedido": "EP11965062659", "presupuesto_id": 84338, "factura_id": 5,
         "numero": "VO-2626127"},
        {"codigo_pedido": "EP119650626599", "presupuesto_id": 1}]}}          # otro código
    pedidos = []
    monkeypatch.setattr(vp.vc, "buscar_ventas_por_pedido", lambda s, c, q: ventas)

    class R:
        def __init__(self, d):
            self._d = d

        def json(self):
            return self._d

    def pedir(s, c, ruta, **k):
        pedidos.append(ruta)
        return R({"data": {"id": 84338, "numero": "PVO-2631969", "es_venta": True}})

    monkeypatch.setattr(vp, "_pedir", pedir)
    ps = vp.buscar(None, None, " EP11965062659 ")
    assert pedidos == ["/presupuestos/84338"] and ps[0]["numero"] == "PVO-2631969"
    assert vp.venta_de(None, None, ps[0])["numero"] == "VO-2626127"   # sin volver a buscar
    monkeypatch.setattr(vp, "buscar_por_telefono", lambda s, c, t: ["tel"])
    assert vp.buscar(None, None, "648584135") == ["tel"]


def test_factura_a_ecooparts_se_sube(monkeypatch):
    from vo_tools.chats import presupuestos as pw
    from vo_tools.chats import service
    enviados = []
    monkeypatch.setattr(pw, "_con_vo", lambda f, *a: ("VO-1.pdf", b"%PDF-1"))
    monkeypatch.setattr(service, "enviar_pdf", lambda clave, nombre, contenido, texto="":
                        enviados.append((clave, nombre, contenido)) or "ok")
    monkeypatch.setattr(service, "enviar_archivo_url", lambda *a: pytest.fail("no es WhatsApp"))
    pw.enviar_pdf_factura("ecooparts:100", {"numero": "PVO-1"})
    assert enviados == [("ecooparts:100", "VO-1.pdf", b"%PDF-1")]


def test_formulario_como_jquery():
    cuerpo = eco.formulario({"function": "send-message", "language[]": ["es", "admin"],
                             "attachments[0][]": ["a b.jpg", "/chat/uploads/a b.jpg"]})
    assert parse_qs(cuerpo) == {"function": ["send-message"], "language[]": ["es", "admin"],
                                "attachments[0][]": ["a b.jpg", "/chat/uploads/a b.jpg"]}


def test_con_curl_cffi_el_cuerpo_va_ya_armado(tmp_path, monkeypatch):
    """Bug real 07/11/2026: curl-cffi convertía la lista del adjunto en su texto
    («['a', 'b']») y en Ecooparts se veía eso en lugar de la imagen."""
    recibidos = []

    class Resp:
        def __init__(self, texto, status=200):
            self.text, self.status_code = texto, status
            self.content = texto.encode()

    class ClienteCurl:                         # se identifica como curl-cffi
        cookies = httpx.Cookies()

        def get(self, url, **k):
            if "pag=msg" in url:
                return Resp("document.cookie = 'sb-login=' + 'TOKEN';")
            return Resp('SB_ACTIVE_AGENT = { id: "314276", x: 1}')

        def post(self, url, data=None, multipart=None, **k):
            if url.endswith("upload.php"):
                return Resp('["success","/chat/uploads/07-11-26/11839_foto.jpg"]')
            recibidos.append(data)
            return Resp(json.dumps(["success", True]))

    ClienteCurl.__module__ = "curl_cffi.requests"
    con = eco.ConectorEcooparts(Sesion(), ClienteCurl)
    monkeypatch.setattr(con._ec, "_post_multipart", lambda cli, url, *a, **k: cli.post(url))
    foto = tmp_path / "foto.jpg"
    foto.write_bytes(b"jpeg")
    conv = con._conv(LISTA[0])
    enviado = con.responder(None, conv, "", [str(foto)])
    cuerpo = recibidos[-1]
    assert isinstance(cuerpo, str)
    assert parse_qs(cuerpo)["attachments[0][]"] == [
        "11839_foto.jpg", "/chat/uploads/07-11-26/11839_foto.jpg"]
    assert parse_qs(cuerpo)["language[]"] == ["es", "admin"]
    assert enviado.adjuntos[0].url == "https://ecooparts.com/chat/uploads/07-11-26/11839_foto.jpg"
