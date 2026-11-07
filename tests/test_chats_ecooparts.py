"""Chats de Ecooparts (Support Board del backoffice), sin red: formas reales
capturadas el 07/11/2026 con datos inventados."""

import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

import httpx
import pytest

from src.chats import ecooparts as eco
from src.chats.modelo import ENTRANTE, IMAGEN, SALIENTE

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
        datos = parse_qs(req.content.decode())
        llamadas.append(datos)
        if estado["caducada"]:
            estado["caducada"] = False
            return httpx.Response(200, text="invalid-session")
        respuesta = {"get-conversations": LISTA, "get-conversation": HILO,
                     "send-message": {"message-id": 99}}[datos["function"][0]]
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


def test_responder_valida():
    con = _conector([])
    conv = con._conv(LISTA[0])
    with pytest.raises(ValueError):
        con.responder(None, conv, "   ")
    with pytest.raises(ValueError):
        con.responder(None, conv, "hola", ["a.jpg"])


def test_sin_credenciales(monkeypatch, tmp_path):
    from src.chats.errores import SinCredencialesChatError
    from src.marketplaces.ecooparts import client as ec
    monkeypatch.setattr(ec, "_appdata_dir", lambda: tmp_path)
    with pytest.raises(SinCredencialesChatError):
        eco.ConectorEcooparts()
