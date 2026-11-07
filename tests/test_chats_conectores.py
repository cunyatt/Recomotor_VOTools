"""Conectores de chat (eBay, respond.io) con MockTransport y la lógica de la
bandeja (actualizar, hilo, enviar) con conectores falsos. Sin red."""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

import src.marketplaces.ebay.client as eb
from src.chats import cache as ch
from src.chats import ebay as ce
from src.chats import respondio as cr
from src.chats.errores import ChatConectorError, SinCredencialesChatError
from src.chats.modelo import ENTRANTE, SALIENTE, Capacidades, Conversacion, Mensaje
from vo_tools.chats import service

T0 = datetime(2026, 11, 7, 10, 0, tzinfo=timezone.utc)
YO = "recomotor-es"


def _cli(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


# --- eBay -----------------------------------------------------------------------

def _intercambio(mid="6566262590019", item="880076379067", remitente="cuny-53",
                 cuerpo="Hola, ¿tenéis disponible la pieza?", estado="Unanswered",
                 respuestas=(), creada="2026-11-07T16:32:44.000Z",
                 modificada="2026-11-07T16:32:45.000Z"):
    """Forma real de GetMemberMessages (capturada 07/11/2026)."""
    resp = "".join(f"<Response>{r}</Response>" for r in respuestas)
    return (f"<MemberMessageExchange><Item><ItemID>{item}</ItemID><ListingDetails>"
            f"<ViewItemURL>https://www.ebay.es/itm/x/{item}</ViewItemURL></ListingDetails>"
            f"<Title>9855144580 CAPOT OPEL CORSA F</Title></Item><Question>"
            f"<MessageType>AskSellerQuestion</MessageType><SenderID>{remitente}</SenderID>"
            f"<RecipientID>{YO}</RecipientID><Body>{cuerpo}</Body><MessageID>{mid}</MessageID>"
            f"</Question>{resp}<MessageStatus>{estado}</MessageStatus>"
            f"<CreationDate>{creada}</CreationDate><LastModifiedDate>{modificada}"
            f"</LastModifiedDate></MemberMessageExchange>")


def _trading(intercambios=(), ack="Success"):
    return ('<?xml version="1.0" encoding="UTF-8"?><GetMemberMessagesResponse '
            'xmlns="urn:ebay:apis:eBLBaseComponents"><Ack>' + ack + "</Ack><MemberMessage>"
            + "".join(intercambios) + "</MemberMessage><HasMoreItems>false</HasMoreItems>"
            "</GetMemberMessagesResponse>")


def _ebay_handler(vistos, convs=None, mensajes=None, enviado=None, intercambios=(),
                  por_anuncio=None):
    def handler(req):
        if req.url.path.endswith("/oauth2/token"):
            return httpx.Response(200, json={"access_token": "acc", "expires_in": 7200})
        if req.url.path == "/ws/api.dll":
            assert req.headers["X-EBAY-API-IAF-TOKEN"] == "acc"
            llamada = req.headers["X-EBAY-API-CALL-NAME"]
            vistos.append(("XML", llamada, req.content.decode()))
            if llamada == "AddMemberMessageRTQ":
                return httpx.Response(200, text='<AddMemberMessageRTQResponse xmlns="urn:ebay:'
                                                'apis:eBLBaseComponents"><Ack>Success</Ack>'
                                                '</AddMemberMessageRTQResponse>')
            return httpx.Response(200, text=_trading(intercambios))
        assert req.headers["Authorization"] == "Bearer acc"
        if "reference_id" in req.url.params:
            vistos.append(("GET-ref", req.url.path, dict(req.url.params), None))
            return httpx.Response(200, json={"total": len(por_anuncio or []),
                                             "conversations": por_anuncio or []})
        vistos.append((req.method, req.url.path, dict(req.url.params),
                       json.loads(req.content) if req.content else None))
        if req.url.path.endswith("/commerce/message/v1/conversation"):
            offset = int(req.url.params["offset"])
            pagina = (convs or [])[offset:offset + 50]
            return httpx.Response(200, json={"total": len(convs or []), "conversations": pagina})
        if "/commerce/message/v1/conversation/" in req.url.path:
            return httpx.Response(200, json={"total": len(mensajes or []),
                                             "messages": mensajes or []})
        if req.url.path.endswith("/send_message"):
            return httpx.Response(201, json=enviado or {})
        if req.url.path.endswith("/update_conversation"):
            return httpx.Response(204)
        return httpx.Response(404)
    return handler


def _conv_ebay(id_, emisor, receptor, minutos=0, unread=0, ref="123456"):
    return {"conversationId": id_, "conversationStatus": "ACTIVE", "unreadCount": unread,
            "referenceId": ref, "referenceType": "LISTING",
            "createdDate": "2026-11-01T08:00:00.000Z",
            "latestMessage": {"messageId": f"m-{id_}", "messageBody": "¿Tiene garantía?",
                              "senderUsername": emisor, "recipientUsername": receptor,
                              "createdDate": (T0 + timedelta(minutes=minutos)).strftime(
                                  "%Y-%m-%dT%H:%M:%S.000Z"), "readStatus": unread == 0}}


@pytest.fixture
def sin_cred_ebay(monkeypatch, tmp_path):
    monkeypatch.setattr(ce, "appdata_dir", lambda: tmp_path)
    monkeypatch.setattr(ce.ConectorEbay, "_deducido", "")


def test_ebay_usuario_deducido_vale_para_el_siguiente_conector(sin_cred_ebay):
    convs = [_conv_ebay("c1", "comprador1", YO, unread=1), _conv_ebay("c2", YO, "comprador2")]
    with _cli(_ebay_handler([], convs=convs)) as cli:
        ce.ConectorEbay(eb.SesionEbay(("app", "cert", "ref"))).conversaciones(cli, None)
    # Cada hilo abre un conector nuevo: debe saber quién somos (fallo visto 07/11/2026).
    otro = ce.ConectorEbay(eb.SesionEbay(("app", "cert", "ref")))
    assert otro.usuario == YO


def test_ebay_una_sola_conversacion_deduce_por_el_sin_leer_del_hilo(sin_cred_ebay):
    with _cli(_ebay_handler([], convs=[_conv_ebay("c1", "comprador1", YO)])) as cli:
        con = ce.ConectorEbay(eb.SesionEbay(("app", "cert", "ref")))
        con.conversaciones(cli, None)
    assert con.usuario == ""   # empate: no se adivina
    mensajes = [{"messageId": "1", "senderUsername": "comprador1", "recipientUsername": YO,
                 "readStatus": False, "messageBody": "hola",
                 "createdDate": "2026-11-07T10:00:00.000Z"},
                {"messageId": "0", "senderUsername": YO, "recipientUsername": "comprador1",
                 "readStatus": True, "messageBody": "buenas",
                 "createdDate": "2026-11-07T09:00:00.000Z"}]
    with _cli(_ebay_handler([], mensajes=mensajes)) as cli:
        hilo = con.mensajes(cli, Conversacion("ebay", "c1", "comprador1"))
    assert con.usuario == YO and [m.direccion for m in hilo] == [SALIENTE, ENTRANTE]


def test_ebay_lista_deduce_usuario_y_direccion(sin_cred_ebay):
    vistos = []
    convs = [_conv_ebay("c1", "comprador1", YO, unread=1),
             _conv_ebay("c2", YO, "comprador2", minutos=5),
             _conv_ebay("c3", "comprador3", YO, minutos=9)]
    con = ce.ConectorEbay(eb.SesionEbay(("app", "cert-SECRETO", "ref-SECRETO")))
    with _cli(_ebay_handler(vistos, convs=convs)) as cli:
        salida = con.conversaciones(cli, T0)
    assert con.usuario == YO
    assert vistos[0][2]["conversation_type"] == "FROM_MEMBERS"
    assert vistos[0][2]["start_time"] == "2026-11-07T10:00:00.000Z"
    por_id = {c.id_externo: c for c in salida}
    assert por_id["c1"].pendiente and por_id["c1"].cliente == "comprador1"
    assert por_id["c2"].ultima_direccion == SALIENTE and por_id["c2"].cliente == "comprador2"
    assert por_id["c1"].url_portal == "https://www.ebay.es/itm/123456"
    assert por_id["c1"].referencia == "Anuncio 123456" and por_id["c1"].no_leidos == 1


def test_ebay_hilo_ordenado_y_adjuntos(sin_cred_ebay):
    vistos = []
    # La API los da del más nuevo al más viejo (visto de verdad 07/11/2026).
    mensajes = [
        {"messageId": "3", "senderUsername": YO, "recipientUsername": "c",
         "messageBody": "Sí, 1 año", "createdDate": "2026-11-07T10:05:00.000Z"},
        {"messageId": "2", "senderUsername": "c", "recipientUsername": YO,
         "messageMedia": [{"mediaName": "foto.jpg", "mediaType": "IMAGE", "mediaUrl": "x"}],
         "createdDate": "2026-11-07T10:01:00.000Z"},
        {"messageId": "1", "senderUsername": "c", "recipientUsername": YO,
         "messageBody": "¿Garantía?", "createdDate": "2026-11-07T10:00:00.000Z"}]
    con = ce.ConectorEbay(eb.SesionEbay(("app", "cert", "ref")), usuario=YO)
    conv = Conversacion("ebay", "c1", "c")
    with _cli(_ebay_handler(vistos, mensajes=mensajes)) as cli:
        hilo = con.mensajes(cli, conv)
    assert [m.id_externo for m in hilo] == ["1", "2", "3"]
    assert [m.direccion for m in hilo] == [ENTRANTE, ENTRANTE, SALIENTE]
    assert hilo[1].texto == "[foto.jpg]"
    assert vistos[0][1].endswith("/conversation/c1")


def test_ebay_responder_envia_y_marca_leido(sin_cred_ebay):
    vistos = []
    con = ce.ConectorEbay(eb.SesionEbay(("app", "cert", "ref")), usuario=YO)
    conv = Conversacion("ebay", "c1", "c")
    enviado = {"messageId": "99", "messageBody": "Hola", "senderUserName": YO,
               "createdDate": "2026-11-07T10:10:00.000Z"}
    with _cli(_ebay_handler(vistos, enviado=enviado)) as cli:
        m = con.responder(cli, conv, "  Hola ")
    assert vistos[0][1].endswith("/send_message")
    assert vistos[0][3] == {"conversationId": "c1", "messageText": "Hola"}
    assert vistos[1][3] == {"conversationId": "c1", "conversationType": "FROM_MEMBERS",
                            "read": True}
    assert m.id_externo == "99" and m.direccion == SALIENTE and m.autor == YO
    with pytest.raises(ValueError):
        con.responder(_cli(_ebay_handler([])), conv, "x" * (ce.MAX_TEXTO + 1))


def test_ebay_sin_permiso_y_secretos_ocultos(sin_cred_ebay):
    def handler(req):
        if req.url.path.endswith("/oauth2/token"):
            return httpx.Response(200, json={"access_token": "acc-SECRETO", "expires_in": 7200})
        return httpx.Response(500, text="fallo con acc-SECRETO dentro")

    con = ce.ConectorEbay(eb.SesionEbay(("app", "cert", "ref")), usuario=YO)
    with _cli(handler) as cli, pytest.raises(ChatConectorError) as e:
        con.conversaciones(cli, None)
    assert "acc-SECRETO" not in str(e.value)

    def h403(req):
        if req.url.path.endswith("/oauth2/token"):
            return httpx.Response(200, json={"access_token": "acc", "expires_in": 7200})
        return httpx.Response(403, json={})

    con2 = ce.ConectorEbay(eb.SesionEbay(("app", "cert", "ref")), usuario=YO)
    with _cli(h403) as cli, pytest.raises(ChatConectorError, match="commerce.message"):
        con2.conversaciones(cli, None)


def test_ebay_pregunta_nueva_solo_en_trading_sale_en_la_bandeja(sin_cred_ebay):
    """Caso real 07/11/2026: la Message API no tenía la pregunta; Trading sí."""
    vistos = []
    con = ce.ConectorEbay(eb.SesionEbay(("app", "cert", "ref")), usuario=YO)
    with _cli(_ebay_handler(vistos, convs=[], intercambios=[_intercambio()])) as cli:
        salida = con.conversaciones(cli, T0)
    (p,) = salida
    assert p.id_externo == "pregunta-6566262590019" and p.pendiente
    assert p.cliente == "cuny-53" and p.referencia.startswith("Anuncio 880076379067 · ")
    assert p.extra["tipo"] == "pregunta" and p.url_portal.endswith("/880076379067")


def _inicio_trading(vistos):
    import re
    xml = next(v[2] for v in vistos if v[0] == "XML" and v[1] == "GetMemberMessages")
    return datetime.fromisoformat(re.search(r"<StartCreationTime>(.*?)<", xml).group(1)
                                  .replace("Z", "+00:00"))


def test_ebay_ventana_de_preguntas_va_aparte(sin_cred_ebay):
    """Fallo real 07/11/2026: con la última consulta posterior a la pregunta, esta
    no salía nunca. Sin preguntas en caché se buscan las de 14 días."""
    con = ce.ConectorEbay(eb.SesionEbay(("app", "cert", "ref")), usuario=YO)
    vistos = []
    with _cli(_ebay_handler(vistos, convs=[])) as cli:
        con.conversaciones(cli, T0)
    hace = datetime.now(timezone.utc) - _inicio_trading(vistos)
    assert timedelta(days=13, hours=23) < hace < timedelta(days=14, minutes=5)
    # Con alguna pregunta ya en caché: la ventana normal.
    con.conocidas = [Conversacion("ebay", "pregunta-1", "x")]
    vistos = []
    with _cli(_ebay_handler(vistos, convs=[])) as cli:
        con.conversaciones(cli, T0)
    assert _inicio_trading(vistos) == T0


def test_ebay_pregunta_que_ya_esta_en_message_api_no_se_duplica(sin_cred_ebay):
    conv_api = _conv_ebay("c9", "cuny-53", YO, minutos=400, ref="880076379067")  # 16:40
    con = ce.ConectorEbay(eb.SesionEbay(("app", "cert", "ref")), usuario=YO)
    with _cli(_ebay_handler([], convs=[conv_api], intercambios=[_intercambio()])) as cli:
        salida = con.conversaciones(cli, T0)
    assert [c.id_externo for c in salida] == ["c9"]
    # También si la de la Message API ya estaba en la caché (sin llamadas extra).
    con.conocidas = [con._conv(conv_api)]
    vistos = []
    with _cli(_ebay_handler(vistos, convs=[], intercambios=[_intercambio()])) as cli:
        assert con.conversaciones(cli, T0) == []
    assert not any(v[0] == "GET-ref" for v in vistos)
    # Una conversación ANTIGUA del mismo anuncio no tapa la pregunta nueva.
    con.conocidas = [con._conv(_conv_ebay("c1", "cuny-53", YO, minutos=-600,
                                          ref="880076379067"))]
    with _cli(_ebay_handler([], convs=[], intercambios=[_intercambio()])) as cli:
        salida = con.conversaciones(cli, T0)
    assert [c.id_externo for c in salida] == ["pregunta-6566262590019"]


def test_servicio_pasa_las_conocidas_al_conector(tmp_path):
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    cache.poner_conversaciones([_conv("ebay", "pregunta-1"), _conv("respondio", "2")])
    f = Falso("ebay")
    f.conocidas = []
    service.actualizar(cache, ahora=T0, lista=[f])
    assert [c.clave for c in f.conocidas] == ["ebay:pregunta-1"]


def test_ebay_hilo_y_respuesta_de_una_pregunta(sin_cred_ebay):
    vistos = []
    con = ce.ConectorEbay(eb.SesionEbay(("app", "cert", "ref")), usuario=YO)
    conv = Conversacion("ebay", "pregunta-6566262590019", "cuny-53", extra={
        "tipo": "pregunta", "anuncio": "880076379067", "message_id": "6566262590019",
        "creada": "2026-11-07T16:32:44+00:00"})
    respondida = _intercambio(estado="Answered", respuestas=["Sí, disponible"],
                              modificada="2026-11-07T16:50:00.000Z")
    with _cli(_ebay_handler(vistos, intercambios=[respondida])) as cli:
        hilo = con.mensajes(cli, conv)
        m = con.responder(cli, conv, "Te la enviamos hoy & bien embalada")
    assert [(x.id_externo, x.direccion) for x in hilo] == [
        ("6566262590019", ENTRANTE), ("6566262590019-r0", SALIENTE)]
    rtq = [v[2] for v in vistos if v[0] == "XML" and v[1] == "AddMemberMessageRTQ"][0]
    assert "<ItemID>880076379067</ItemID>" in rtq
    assert "<ParentMessageID>6566262590019</ParentMessageID>" in rtq
    assert "<RecipientID>cuny-53</RecipientID>" in rtq
    assert "&amp; bien embalada" in rtq            # texto escapado en el XML
    assert m.id_externo == "6566262590019-r1" and m.direccion == SALIENTE


def test_ebay_trading_error_se_explica(sin_cred_ebay):
    def handler(req):
        if req.url.path.endswith("/oauth2/token"):
            return httpx.Response(200, json={"access_token": "acc", "expires_in": 7200})
        if req.url.path == "/ws/api.dll":
            return httpx.Response(200, text='<R xmlns="urn:ebay:apis:eBLBaseComponents"><Ack>'
                                            'Failure</Ack><Errors><LongMessage>Token caducado'
                                            '</LongMessage></Errors></R>')
        return httpx.Response(200, json={"total": 0, "conversations": []})
    con = ce.ConectorEbay(eb.SesionEbay(("app", "cert", "ref")), usuario=YO)
    with _cli(handler) as cli, pytest.raises(ChatConectorError, match="Token caducado"):
        con.conversaciones(cli, T0)


def test_ebay_sin_credenciales(monkeypatch):
    def falla():
        raise eb.SinCredencialesEbayError("faltan")
    monkeypatch.setattr(eb, "SesionEbay", falla)
    with pytest.raises(SinCredencialesChatError):
        ce.ConectorEbay()


# --- respond.io -----------------------------------------------------------------

def _rio_handler(vistos, contactos=(), canales=None, mensajes=(), estados=None):
    estados = list(estados or [])

    def handler(req):
        assert req.headers["Authorization"] == "Bearer tok-SECRETO"
        vistos.append((req.method, req.url.path, dict(req.url.params),
                       json.loads(req.content) if req.content else None))
        if estados:
            codigo = estados.pop(0)
            if codigo != 200:
                return httpx.Response(codigo, headers={"Retry-After": "2"},
                                      text=f"error {codigo} tok-SECRETO")
        p = req.url.path
        if p == "/v2/contact/list":
            return httpx.Response(200, json={"items": list(contactos),
                                             "pagination": {"next": None}})
        if p.endswith("/channels"):
            cid = p.split("id:")[1].split("/")[0]
            return httpx.Response(200, json={"items": (canales or {}).get(cid, [])})
        if p.endswith("/message/list"):
            return httpx.Response(200, json={"items": list(mensajes), "pagination": {}})
        if p == "/v2/space/user":
            return httpx.Response(200, json={"items": [
                {"id": 7, "firstName": "Gerard", "lastName": "Palau",
                 "team": {"id": 1, "name": "Atención Cliente VO"}},
                {"id": 8, "firstName": "Sin", "lastName": "Equipo", "team": None}]})
        if p.endswith("/message"):
            return httpx.Response(200, json={"messageId": 555})
        return httpx.Response(404)
    return handler


def _rio(dormidas=None):
    return cr.ConectorRespondio(("tok-SECRETO", "224963"),
                                dormir=(dormidas.append if dormidas is not None else
                                        lambda s: None))


def test_respondio_abiertas_y_pendiente_por_canales():
    vistos = []
    contactos = [{"id": 1, "firstName": "Ana", "lastName": "Puig", "phone": "+34600000001",
                  "status": "open",
                  "assignee": {"id": 7, "firstName": "Gerard", "lastName": "Palau"}},
                 {"id": 2, "phone": "+34600000002", "status": "open"}]
    ts = int(T0.timestamp())
    canales = {"1": [{"id": 10, "lastMessageTime": ts + 60, "lastIncomingMessageTime": ts + 60}],
               "2": [{"id": 10, "lastMessageTime": ts + 120, "lastIncomingMessageTime": ts}]}
    with _cli(_rio_handler(vistos, contactos, canales)) as cli:
        salida = _rio().conversaciones(cli, None)
    assert vistos[0][0] == "POST" and vistos[0][3]["filter"] == cr.FILTRO_ABIERTAS
    a, b = salida
    assert a.cliente == "Ana Puig" and a.pendiente
    assert a.extra == {"asignado": "Gerard Palau", "equipo": "Atención Cliente VO",
                       "ultimo_entrante": (T0 + timedelta(seconds=60)).isoformat()}
    assert "equipo" not in b.extra
    assert a.url_portal == "https://app.respond.io/space/224963/inbox/1"
    assert b.cliente == "+34600000002" and b.ultima_direccion == SALIENTE
    assert b.fecha_ultimo == T0 + timedelta(seconds=120)


def test_respondio_hilo_orden_autor_y_fecha_sin_status():
    vistos = []
    ts = int(T0.timestamp())
    mensajes = [
        {"messageId": 30, "traffic": "outgoing", "message": {"type": "text", "text": "Buenos días"},
         "status": [{"value": "sent", "timestamp": ts + 300}],
         "sender": {"source": "user", "userId": 7}},
        {"messageId": 10, "traffic": "incoming", "message": {"type": "text", "text": "Hola"},
         "status": [{"value": "delivered", "timestamp": (ts + 60) * 1000}], "sender": {}},
        {"messageId": 20, "traffic": "incoming",
         "message": {"type": "attachment", "attachment": {"type": "image", "url": "u"}},
         "sender": {}},
        {"messageId": 40, "traffic": "outgoing", "message": {"type": "text", "text": "IA"},
         "status": [{"value": "sent", "timestamp": ts + 400}], "sender": {"source": "ai_agent"}}]
    with _cli(_rio_handler(vistos, mensajes=mensajes)) as cli:
        hilo = _rio().mensajes(cli, Conversacion("respondio", "1", "Ana"))
    assert [m.id_externo for m in hilo] == ["10", "20", "30", "40"]
    assert hilo[0].fecha == T0 + timedelta(seconds=60)    # ms → s
    assert hilo[1].fecha == hilo[0].fecha                  # sin status: la del anterior
    assert hilo[1].texto.startswith("[image]")
    assert hilo[2].autor == "Gerard Palau" and hilo[3].autor == "Agente IA"
    assert [m.direccion for m in hilo] == [ENTRANTE, ENTRANTE, SALIENTE, SALIENTE]


def test_respondio_fechas_de_entrantes_como_la_api_real():
    """Visto de verdad 07/11/2026: del más nuevo al más viejo, entrantes sin
    status, nuestros con timestamp en ms."""
    ts_ms = int(T0.timestamp()) * 1000
    mensajes = [  # orden de la API: más nuevo primero
        {"messageId": 5, "traffic": "incoming", "message": {"type": "text", "text": "¿Y?"},
         "status": [], "sender": {"source": "contact"}},
        {"messageId": 4, "traffic": "incoming", "message": {"type": "unsupported"},
         "status": [], "sender": {"source": "contact"}},
        {"messageId": 3, "traffic": "outgoing", "message": {"type": "text", "text": "Hola"},
         "status": [{"value": "sent", "timestamp": ts_ms + 120_000},
                    {"value": "pending", "timestamp": ts_ms + 60_000}],
         "sender": {"source": "user", "userId": 7}},
        {"messageId": 1, "traffic": "incoming", "message": {"type": "text", "text": "Buenas"},
         "status": [], "sender": {"source": "contact"}}]
    conv = Conversacion("respondio", "1", "Ana", fecha_ultimo=T0 + timedelta(hours=1),
                        extra={"ultimo_entrante": (T0 + timedelta(minutes=30)).isoformat()})
    with _cli(_rio_handler([], mensajes=mensajes)) as cli:
        hilo = _rio().mensajes(cli, conv)
    assert [m.id_externo for m in hilo] == ["1", "3", "4", "5"]
    assert hilo[0].fecha == T0 + timedelta(minutes=1)     # sin fecha: la del siguiente
    assert hilo[1].fecha == T0 + timedelta(minutes=1)     # el primer status (pending)
    assert hilo[2].fecha == hilo[3].fecha == T0 + timedelta(minutes=30)  # lastIncoming
    assert hilo[2].texto.startswith("[mensaje que respond.io")
    assert hilo[0].autor == "" and hilo[0].direccion == ENTRANTE


def test_respondio_lista_usa_el_ultimo_mensaje():
    vistos = []
    contactos = [{"id": 1, "firstName": "Marc", "status": "open"}]
    ts = int(T0.timestamp())
    # Por las horas del canal parecería del cliente, pero el último mensaje es nuestro.
    canales = {"1": [{"id": 10, "lastMessageTime": ts, "lastIncomingMessageTime": ts}]}
    ultimo = [{"messageId": 9, "traffic": "outgoing", "sender": {"source": "workflow"},
               "message": {"type": "quick_reply", "title": "Elige el motivo",
                           "buttonText": "OPCIONES", "replies": ["Recambios", "Otros"]}}]
    with _cli(_rio_handler(vistos, contactos, canales, mensajes=ultimo)) as cli:
        (conv,) = _rio().conversaciones(cli, None)
    assert conv.ultima_direccion == SALIENTE and not conv.pendiente
    assert conv.ultimo_texto == "Elige el motivo\n[Recambios · Otros]"
    assert ("GET", "/v2/contact/id:1/message/list", {"limit": "1"}, None) in vistos


def test_respondio_filtro_por_estado_abierto():
    assert cr.FILTRO_ABIERTAS == {"$or": [
        {"category": "contactField", "field": "status", "operator": "isEqualTo",
         "value": "open"},
        {"category": "contactField", "field": "status", "operator": "isEqualTo",
         "value": "pending"}]}


def test_respondio_responder_y_429_reintenta():
    vistos, dormidas = [], []
    with _cli(_rio_handler(vistos, estados=[429, 200])) as cli:
        m = _rio(dormidas).responder(cli, Conversacion("respondio", "1", "Ana"), " Hola ")
    assert dormidas == [2.0]
    assert vistos[-1][1] == "/v2/contact/id:1/message"
    assert vistos[-1][3] == {"message": {"type": "text", "text": "Hola"}}
    assert m.id_externo == "555" and m.direccion == SALIENTE


def test_respondio_errores_sin_token():
    vistos = []
    with _cli(_rio_handler(vistos, estados=[500])) as cli, pytest.raises(ChatConectorError) as e:
        _rio().conversaciones(cli, None)
    assert "tok-SECRETO" not in str(e.value)


def test_respondio_sin_credenciales(monkeypatch, tmp_path):
    monkeypatch.setattr(cr, "appdata_dir", lambda: tmp_path)
    with pytest.raises(SinCredencialesChatError):
        cr.ConectorRespondio()
    (tmp_path / cr.FICHERO).write_text('{"token": "t"}', encoding="utf-8")
    assert cr.ConectorRespondio().espacio == cr.ESPACIO_VO


# --- Lógica de la bandeja con conectores falsos -------------------------------------

class Falso:
    def __init__(self, clave, convs=(), hilo=(), instantanea=False, falla=False):
        self.clave, self.nombre = clave, clave.upper()
        self.capacidades = Capacidades(True, True, "api")
        self.instantanea = instantanea
        self._convs, self._hilo, self._falla = list(convs), list(hilo), falla
        self.enviados, self.desde = [], []

    def conversaciones(self, cli, desde):
        self.desde.append(desde)
        if self._falla:
            raise ChatConectorError("caído")
        return list(self._convs)

    def mensajes(self, cli, conv):
        return list(self._hilo)

    def responder(self, cli, conv, texto):
        self.enviados.append(texto)
        return Mensaje("nuevo", SALIENTE, texto, T0 + timedelta(minutes=30))


def _conv(plat, id_, minutos=0, direccion=ENTRANTE):
    return Conversacion(plat, id_, "Cliente", fecha_ultimo=T0 + timedelta(minutes=minutos),
                        ultima_direccion=direccion)


def test_actualizar_une_sin_duplicar_y_aisla_errores(tmp_path):
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    a = Falso("a", [_conv("a", "1"), _conv("a", "2", 5, SALIENTE)])
    roto = Falso("roto", falla=True)
    r = service.actualizar(cache, ahora=T0, lista=[a, roto], faltan=["eBay"])
    assert [c.clave for c in r.conversaciones] == ["a:1", "a:2"]
    assert r.errores == {"ROTO": "caído"} and r.sin_configurar == ["eBay"]
    assert r.pendientes == 1
    assert a.desde[0] == T0 - timedelta(days=14)
    # Segunda vuelta: lo mismo otra vez no duplica; desde = última consulta - solape.
    r2 = service.actualizar(cache, ahora=T0 + timedelta(minutes=5), lista=[a])
    assert len(r2.conversaciones) == 2
    assert a.desde[1] == T0 - timedelta(minutes=10)


def test_actualizar_instantanea_quita_las_cerradas(tmp_path):
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    w = Falso("w", [_conv("w", "1"), _conv("w", "2")], instantanea=True)
    service.actualizar(cache, ahora=T0, lista=[w])
    w._convs = [_conv("w", "2")]
    r = service.actualizar(cache, ahora=T0, lista=[w])
    assert [c.clave for c in r.conversaciones] == ["w:2"]


def test_enviar_exige_confirmacion_y_detecta_otra_respuesta(tmp_path):
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    hilo = [Mensaje("1", ENTRANTE, "Hola", T0)]
    f = Falso("a", [_conv("a", "1")], hilo=hilo)
    service.actualizar(cache, ahora=T0, lista=[f])
    with pytest.raises(service.ChatsError):
        service.enviar("a:1", "Hola", confirmado=False, visto_hasta="1", cache=cache, lista=[f])
    # Un compañero ha contestado entretanto.
    f._hilo = hilo + [Mensaje("2", SALIENTE, "Ya te lo miro", T0 + timedelta(minutes=1),
                              autor="Gerard")]
    with pytest.raises(service.YaRespondidaError, match="Gerard"):
        service.enviar("a:1", "Hola", confirmado=True, visto_hasta="1", cache=cache, lista=[f])
    assert f.enviados == []
    m = service.enviar("a:1", "Hola", confirmado=True, visto_hasta="1", forzar=True,
                       cache=cache, lista=[f])
    assert f.enviados == ["Hola"] and m.id_externo == "nuevo"
    conv = cache.conversacion("a:1")
    assert conv.ultima_direccion == SALIENTE and not conv.pendiente
    assert [x.id_externo for x in cache.mensajes["a:1"]] == ["1", "2", "nuevo"]


def test_enviar_sin_cambios_va_directo(tmp_path):
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    f = Falso("a", [_conv("a", "1")], hilo=[Mensaje("1", ENTRANTE, "Hola", T0)])
    service.actualizar(cache, ahora=T0, lista=[f])
    service.enviar("a:1", " ok ", confirmado=True, visto_hasta="1", cache=cache, lista=[f])
    assert f.enviados == ["ok"]


def test_conectores_salta_los_sin_credenciales(monkeypatch):
    def sin():
        raise SinCredencialesChatError("x")
    monkeypatch.setattr(service, "_fabricas", lambda: [("Uno", sin), ("Dos", lambda: "ok")])
    assert service.conectores() == (["ok"], ["Uno"])
