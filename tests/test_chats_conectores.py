"""Conectores de chat (eBay, respond.io) con MockTransport y la lógica de la
bandeja (actualizar, hilo, enviar) con conectores falsos. Sin red."""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

import recomotor_conectors.marketplaces.ebay.client as eb
from recomotor_conectors.chats import cache as ch
from recomotor_conectors.chats import ebay as ce
from recomotor_conectors.chats import ebay_trading as et
from recomotor_conectors.chats import respondio as cr
from recomotor_conectors.chats.errores import ChatConectorError, SinCredencialesChatError
from recomotor_conectors.chats.modelo import COMENTARIO, ENTRANTE, SALIENTE, Capacidades, Conversacion, Mensaje
from vo_tools.chats import service

T0 = datetime(2026, 11, 7, 10, 0, tzinfo=timezone.utc)
YO = "recomotor-es"


def _cli(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _medios_en_tmp(monkeypatch, tmp_path):
    """Las imágenes de los chats nunca van a la carpeta real en las pruebas."""
    from recomotor_conectors.chats import medios, traduccion
    monkeypatch.setattr(medios, "appdata_dir", lambda: tmp_path)
    monkeypatch.setattr(traduccion, "appdata_dir", lambda: tmp_path)   # sin clave de DeepL
    from recomotor_conectors.correo import gmail
    monkeypatch.setattr(gmail, "appdata_dir", lambda: tmp_path)   # sin Google real


def test_respondio_adjuntos_como_la_api_real():
    """Forma vista 07/11/2026: attachment{type, url, fileName, mimeType, size, ext}."""
    from recomotor_conectors.chats.respondio import _adjuntos, _texto
    msg = {"type": "attachment", "attachment": {"type": "audio", "url": "https://cdn.chatapi.net/a",
                                                "fileName": "nota.ogg", "mimeType": "audio/ogg"}}
    (a,) = _adjuntos(msg)
    assert (a.tipo, a.url, a.nombre) == ("audio", "https://cdn.chatapi.net/a", "nota.ogg")
    assert _texto(msg) == "[audio]"
    video = {"type": "attachment", "attachment": {"type": "file", "url": "https://x/v.mp4",
                                                  "mimeType": "video/mp4"}}
    assert _adjuntos(video)[0].tipo == "video"
    assert _adjuntos({"type": "text", "text": "hola"}) == []


def test_tipo_adjunto():
    from recomotor_conectors.chats.modelo import tipo_adjunto
    assert tipo_adjunto("image") == "imagen"
    assert tipo_adjunto("", "https://i.ebayimg.com/x/foto.JPG?set=1") == "imagen"
    assert tipo_adjunto("", "clip.mov") == "video" and tipo_adjunto("", "", "audio/mpeg") == "audio"
    assert tipo_adjunto("", "factura.pdf") == "archivo"


def test_descargar_imagenes_solo_https_imagen_y_reutiliza(tmp_path):
    from recomotor_conectors.chats import medios
    from recomotor_conectors.chats.modelo import Adjunto
    pedidas = []

    def handler(req):
        pedidas.append(str(req.url))
        if "noimg" in str(req.url):
            return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>")
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"\xff\xd8JPG")

    m = Mensaje("1", ENTRANTE, "", T0, adjuntos=[
        Adjunto("imagen", "https://cdn.chatapi.net/foto"), Adjunto("imagen", "http://inseguro/x"),
        Adjunto("imagen", "https://cdn.chatapi.net/noimg"), Adjunto("video", "https://x/v.mp4")])
    with _cli(handler) as cli:
        medios.descargar_imagenes(cli, [m], base=tmp_path)
        assert m.adjuntos[0].local.endswith(".jpg")
        assert not m.adjuntos[1].local and not m.adjuntos[2].local and not m.adjuntos[3].local
        otro = Mensaje("2", ENTRANTE, "", T0, adjuntos=[Adjunto("imagen", "https://cdn.chatapi.net/foto")])
        medios.descargar_imagenes(cli, [otro], base=tmp_path)
    assert otro.adjuntos[0].local == m.adjuntos[0].local
    assert pedidas.count("https://cdn.chatapi.net/foto") == 1      # ya descargada: no se repite
    assert not any(u.startswith("http://") for u in pedidas)        # nada sin HTTPS


def test_ebay_adjuntos_de_message_media():
    vistos = []
    recibidos = [_cab("1", "cuny-53", 0, externo="E1")]

    def handler(req):
        if req.url.path.endswith("/oauth2/token"):
            return httpx.Response(200, json={"access_token": "acc", "expires_in": 7200})
        cuerpo = req.content.decode()
        if "ReturnMessages" in cuerpo:
            det = _detalle("1", "Mira la foto").replace(
                "</Message>", "<MessageMedia><MediaName>foto.jpg</MediaName><MediaURL>"
                "https://i.ebayimg.com/foto.jpg</MediaURL></MessageMedia></Message>")
            return httpx.Response(200, text=_xml("GetMyMessages", f"<Messages>{det}</Messages>"))
        lista = recibidos if "<FolderID>0</FolderID>" in cuerpo else []
        return httpx.Response(200, text=_xml("GetMyMessages", "<Messages>" + "".join(lista)
                                             + "</Messages>"))
    conv = Conversacion("ebay", "cuny-53|880076379067", "cuny-53", extra={"anuncio": "880076379067"})
    with _cli(handler) as cli:
        (m,) = _con().mensajes(cli, conv)
    assert m.texto == "Mira la foto"
    assert [(a.tipo, a.url) for a in m.adjuntos] == [("imagen", "https://i.ebayimg.com/foto.jpg")]


def test_ebay_responder_con_imagenes_sube_a_eps_y_las_adjunta(tmp_path):
    foto = tmp_path / "pieza 1.jpg"
    foto.write_bytes(b"\xff\xd8JPEG")
    vistos = []

    def handler(req):
        if req.url.path.endswith("/oauth2/token"):
            return httpx.Response(200, json={"access_token": "acc", "expires_in": 7200})
        if req.url.host == "apim.ebay.com":
            assert req.headers["Authorization"] == "Bearer acc"
            vistos.append(("media", req.headers.get("content-type", ""), req.content))
            # Respuesta real (vista 07/11/2026).
            return httpx.Response(201, headers={"location": "https://apim.ebay.com/commerce/"
                                                "media/v1_beta/image/6ZwA"}, json={
                "expirationDate": "2026-12-07T17:43:39Z",
                "imageUrl": "https://i.ebayimg.com/00/s/abc/$_1.JPG?set_id=1",
                "maxDimensionImageUrl": "https://i.ebayimg.com/00/s/abc/$_57.JPG"})
        llamada = req.headers["X-EBAY-API-CALL-NAME"]
        vistos.append((llamada, req.headers.get("content-type", ""), req.content))
        return httpx.Response(200, text=_xml(llamada))

    conv = Conversacion("ebay", "cuny-53|880076379067", "cuny-53", extra={
        "comprador": "cuny-53", "anuncio": "880076379067", "responder_a": "6566262590019"})
    with _cli(handler) as cli:
        m = _con().responder(cli, conv, "Aquí la tienes", [foto])
    subida, rtq = vistos
    assert subida[0] == "media" and subida[1].startswith("multipart/form-data")
    assert b'name="image"; filename="pieza 1.jpg"' in subida[2] and b"\xff\xd8JPEG" in subida[2]
    assert b"Content-Type: image/jpeg" in subida[2]
    xml = rtq[2].decode()
    assert ("<MessageMedia><MediaURL>https://i.ebayimg.com/00/s/abc/$_57.JPG</MediaURL>"
            "<MediaName>pieza 1.jpg</MediaName></MessageMedia>") in xml
    assert m.adjuntos[0].url.startswith("https://i.ebayimg.com/") and m.adjuntos[0].local == str(foto)


def test_ebay_solo_imagen_lleva_el_texto_minimo(tmp_path):
    foto = tmp_path / "a.jpg"
    foto.write_bytes(b"x")
    conv = Conversacion("ebay", "a|1", "a", extra={"anuncio": "1", "responder_a": "E"})
    rtq = []

    def handler(req):
        if req.url.path.endswith("/oauth2/token"):
            return httpx.Response(200, json={"access_token": "acc", "expires_in": 7200})
        if req.url.host == "apim.ebay.com":
            return httpx.Response(201, json={"maxDimensionImageUrl": "https://i.ebayimg.com/x"})
        rtq.append(req.content.decode())
        return httpx.Response(200, text=_xml("AddMemberMessageRTQ"))

    with _cli(handler) as cli:
        m = _con().responder(cli, conv, "", [foto])
        with pytest.raises(ValueError, match="vacío"):
            _con().responder(cli, conv, "  ", [])
    # eBay rechaza el cuerpo vacío («El mensaje no tiene texto»): va «📷», una sola llamada.
    assert len(rtq) == 1 and "<Body>📷</Body>" in rtq[0] and "<MessageMedia>" in rtq[0]
    assert m.texto == "📷" and len(m.adjuntos) == 1


def test_ebay_imagenes_se_validan_antes_de_enviar(tmp_path):
    conv = Conversacion("ebay", "a|1", "a", extra={"anuncio": "1", "responder_a": "E"})
    pdf = tmp_path / "f.pdf"
    pdf.write_bytes(b"%PDF")
    fotos = []
    for i in range(6):
        f = tmp_path / f"{i}.png"
        f.write_bytes(b"png")
        fotos.append(f)
    vistos = []
    with _cli(_ebay_handler(vistos)) as cli:
        with pytest.raises(ValueError, match="solo admite imágenes"):
            _con().responder(cli, conv, "hola", [pdf])
        with pytest.raises(ValueError, match="5 imágenes"):
            _con().responder(cli, conv, "hola", fotos)
    assert not any(v[0] in ("UploadSiteHostedPictures", "AddMemberMessageRTQ") for v in vistos)


def test_ebay_si_falla_la_subida_no_se_envia_nada(tmp_path):
    foto = tmp_path / "a.jpg"
    foto.write_bytes(b"x")
    vistos = []

    def handler(req):
        if req.url.path.endswith("/oauth2/token"):
            return httpx.Response(200, json={"access_token": "acc", "expires_in": 7200})
        vistos.append(req.url.host)
        return httpx.Response(400, json={"errors": [{"errorId": 190000,
                                                     "longMessage": "Imagen no válida"}]})

    conv = Conversacion("ebay", "a|1", "a", extra={"anuncio": "1", "responder_a": "E"})
    with _cli(handler) as cli, pytest.raises(ChatConectorError, match="Imagen no válida"):
        _con().responder(cli, conv, "hola", [foto])
    assert vistos == ["apim.ebay.com"]            # la respuesta (RTQ) no llega a salir


def test_servicio_adjuntos_solo_donde_se_puede(tmp_path):
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    cache.poner_conversaciones([_conv("w", "1")])
    f = Falso("w", [_conv("w", "1")], hilo=[Mensaje("1", ENTRANTE, "hola", T0)])
    with pytest.raises(service.ChatsError, match="archivos"):
        service.enviar("w:1", "hola", confirmado=True, visto_hasta="1",
                       adjuntos=[str(tmp_path / "x.jpg")], cache=cache, lista=[f])
    assert f.enviados == []
    assert service.admite_adjuntos(Conversacion("ebay", "a|1", "a"))
    assert not service.admite_adjuntos(Conversacion("respondio", "1", "a"))


def test_respondio_asignar_y_cerrar():
    vistos = []
    conv = Conversacion("respondio", "560076424", "Marc")
    with _cli(_rio_handler(vistos)) as cli:
        con = _rio()
        agentes = con.agentes(cli)
        con.asignar(cli, conv, "7")
        con.asignar(cli, conv, None)
        con.cerrar(cli, conv)
    # Como el menú de respond.io: sin equipo primero; los agentes IA (rol «agent» sin
    # equipo) no salen.
    assert agentes == [("8", "Sin Equipo", ""), ("7", "Gerard Palau", "Atención Cliente VO")]
    escrituras = [(p, b) for (met, p, _q, b) in vistos if met == "POST"]
    assert escrituras == [
        ("/v2/contact/id:560076424/conversation/assignee", {"assignee": 7}),
        ("/v2/contact/id:560076424/conversation/assignee", {"assignee": None}),
        ("/v2/contact/id:560076424/conversation/status", {"status": "close"})]


def test_servicio_asignar_y_cerrar_actualizan_la_cache(tmp_path):
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    conv = Conversacion("respondio", "560076424", "Marc", fecha_ultimo=T0,
                        extra={"asignado": "Ana", "equipo": "Logistica"})
    cache.poner_conversaciones([conv])
    cache.poner_mensajes(conv.clave, [Mensaje("1", ENTRANTE, "hola", T0)])

    class ConGestion:
        clave, nombre = "respondio", "WhatsApp"
        capacidades = Capacidades(True, True, "api")

        def __init__(self):
            self.hecho = []

        def asignar(self, cli, c, agente_id):
            self.hecho.append(("asignar", c.id_externo, agente_id))

        def cerrar(self, cli, c):
            self.hecho.append(("cerrar", c.id_externo))

    g = ConGestion()
    with pytest.raises(service.ChatsError):
        service.asignar(conv.clave, ("7", "Gerard", ""), confirmado=False, cache=cache, lista=[g])
    c = service.asignar(conv.clave, ("7", "Gerard Palau", "Recambios"), confirmado=True,
                        cache=cache, lista=[g])
    assert c.extra == {"asignado": "Gerard Palau", "equipo": "Recambios"}
    service.asignar(conv.clave, None, confirmado=True, cache=cache, lista=[g])
    assert "asignado" not in c.extra and "equipo" not in c.extra
    service.cerrar(conv.clave, confirmado=True, cache=cache, lista=[g])
    assert cache.conversacion(conv.clave) is None and conv.clave not in cache.mensajes
    assert g.hecho == [("asignar", "560076424", "7"), ("asignar", "560076424", None),
                       ("cerrar", "560076424")]
    assert service.gestionable(conv) and not service.gestionable(
        Conversacion("ebay", "a|1", "a"))


# --- eBay (solo Trading API) ----------------------------------------------------

def _cab(mid, comprador, minutos, carpeta="0", item="880076379067", externo="",
         replied="false", tipo="AskSellerQuestion", remitente=None, leido="false"):
    """Cabecera de GetMyMessages con la forma real (vista 07/11/2026)."""
    fecha = (T0 + timedelta(minutes=minutos)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    emisor = remitente or (comprador if carpeta == "0" else YO)
    return (f"<Message><Sender>{emisor}</Sender><RecipientUserID>"
            f"{YO if carpeta == '0' else comprador}</RecipientUserID>"
            f"<SendToName>{YO if carpeta == '0' else comprador}</SendToName>"
            f"<MessageID>{mid}</MessageID><ExternalMessageID>{externo or 'x' + mid}"
            f"</ExternalMessageID><ItemID>{item}</ItemID><ItemTitle>CAPOT OPEL CORSA F"
            f"</ItemTitle><ReceiveDate>{fecha}</ReceiveDate><MessageType>{tipo}</MessageType>"
            f"<Replied>{replied}</Replied><Read>{leido}</Read><ResponseDetails><ResponseEnabled>true"
            f"</ResponseEnabled></ResponseDetails><Folder><FolderID>{carpeta}</FolderID>"
            f"</Folder></Message>")


def _detalle(mid, texto):
    html = (f'<html><body><table><tr><td><div id="UserInputtedText"><p>{texto}</p></div>'
            f'</td></tr></table><p>Plantilla de eBay</p></body></html>')
    from xml.sax.saxutils import escape as esc
    return f"<Message><MessageID>{mid}</MessageID><Text>{esc(html)}</Text></Message>"


def _xml(nombre, cuerpo="", ack="Success"):
    return (f'<?xml version="1.0" encoding="UTF-8"?><{nombre}Response '
            f'xmlns="urn:ebay:apis:eBLBaseComponents"><Ack>{ack}</Ack>{cuerpo}'
            f"</{nombre}Response>")


def _ebay_handler(vistos, recibidos=(), enviados=(), textos=None, falla_rtq=False):
    textos = textos or {}

    def handler(req):
        if req.url.path.endswith("/oauth2/token"):
            return httpx.Response(200, json={"access_token": "acc", "expires_in": 7200})
        assert req.url.path == "/ws/api.dll" and req.headers["X-EBAY-API-IAF-TOKEN"] == "acc"
        llamada, cuerpo = req.headers["X-EBAY-API-CALL-NAME"], req.content.decode()
        vistos.append((llamada, cuerpo))
        if llamada == "AddMemberMessageRTQ":
            if falla_rtq:
                return httpx.Response(200, text=_xml(llamada, "<Errors><LongMessage>No se "
                                                     "puede responder</LongMessage></Errors>",
                                                     "Failure"))
            return httpx.Response(200, text=_xml(llamada))
        if "<DetailLevel>ReturnMessages" in cuerpo:
            import re
            ids = re.findall(r"<MessageID>(.*?)</MessageID>", cuerpo)
            return httpx.Response(200, text=_xml("GetMyMessages", "<Messages>" + "".join(
                _detalle(i, textos.get(i, "")) for i in ids) + "</Messages>"))
        lista = recibidos if "<FolderID>0</FolderID>" in cuerpo else enviados
        return httpx.Response(200, text=_xml("GetMyMessages",
                                             "<Messages>" + "".join(lista) + "</Messages>"))
    return handler


def _con():
    return ce.ConectorEbay(eb.SesionEbay(("app", "cert-SECRETO", "ref-SECRETO")))


def test_texto_de_html_saca_solo_lo_escrito():
    html = ('<html><p>cabecera</p><div id="UserInputtedText">Hola,<br>¿tenéis'
            ' &amp; la <b>pieza</b>?<div>Gracias</div></div><p>pie</p></html>')
    assert et.texto_de_html(html) == "Hola,\n¿tenéis & la pieza?\nGracias"
    assert et.texto_de_html("<html>sin marca</html>") == ""


def test_ebay_agrupa_por_comprador_y_anuncio_y_marca_pendientes():
    """Caso real 07/11/2026: la pregunta de cuny-53 (16:32) sale como pendiente."""
    vistos = []
    recibidos = [_cab("1", "cuny-53", 400, externo="6566262590019"),            # pendiente
                 _cab("2", "hans", 10, item="111", replied="true"),           # ya respondida
                 _cab("3", "eBay", 20, remitente="eBay"),                     # aviso: fuera
                 _cab("4", "marie", 30, item="222")]
    enviados = [_cab("5", "marie", 40, carpeta="1", item="222")]              # le contestamos
    textos = {"1": "Hola, tenéis disponible la pieza?", "2": "¿Envío?", "5": "Sí, hoy"}
    with _cli(_ebay_handler(vistos, recibidos, enviados, textos)) as cli:
        salida = {c.id_externo: c for c in _con().conversaciones(cli, T0)}
    assert set(salida) == {"cuny-53|880076379067", "hans|111", "marie|222"}
    marc = salida["cuny-53|880076379067"]
    assert marc.pendiente and marc.ultimo_texto == "Hola, tenéis disponible la pieza?"
    assert marc.extra["responder_a"] == "6566262590019"
    assert marc.referencia == "Anuncio 880076379067 · CAPOT OPEL CORSA F"
    assert marc.url_portal == "https://www.ebay.es/itm/880076379067"
    assert not salida["hans|111"].pendiente              # Replied = true
    assert not salida["marie|222"].pendiente and salida["marie|222"].ultimo_texto == "Sí, hoy"
    cabeceras = [c for n, c in vistos if "ReturnHeaders" in c]
    assert len(cabeceras) == 2          # recibidos + enviados, siempre la ventana entera
    assert marc.extra["ultimo_id"] == "1"


def test_ebay_leido_no_cuenta_como_pendiente():
    """Decisión del usuario 07/11/2026: si el último del comprador ya está leído
    (suele ser «ok», «gracias»), no sale."""
    recibidos = [_cab("1", "ana", 0, item="1", leido="true"),       # leído: fuera
                 _cab("2", "pau", 5, item="2")]                    # sin leer: pendiente
    with _cli(_ebay_handler([], recibidos, [], {"1": "Gracias!", "2": "¿Precio?"})) as cli:
        salida = {c.id_externo: c for c in _con().conversaciones(cli, T0)}
    assert not salida["ana|1"].pendiente and salida["pau|2"].pendiente


def test_ebay_siempre_reevalua_14_dias_y_reutiliza_textos():
    """Fallo real 07/11/2026: «Read»/«Replied» cambian sin mensajes nuevos; con la
    ventana incremental los leídos seguían como pendientes."""
    assert ce.ConectorEbay.instantanea
    vistos = []
    con = _con()
    con.conocidas = [Conversacion("ebay", "ana|1", "ana", ultimo_texto="Gracias!",
                                  extra={"ultimo_id": "1"})]
    recibidos = [_cab("1", "ana", 0, item="1", leido="true"), _cab("2", "pau", 5, item="2")]
    with _cli(_ebay_handler(vistos, recibidos, [], {"2": "¿Precio?"})) as cli:
        salida = {c.id_externo: c for c in con.conversaciones(cli, T0)}
    assert salida["ana|1"].ultimo_texto == "Gracias!" and not salida["ana|1"].pendiente
    detalles = [c for n, c in vistos if "ReturnMessages" in c]
    assert len(detalles) == 1 and "<MessageID>2</MessageID>" in detalles[0]
    assert "<MessageID>1</MessageID>" not in detalles[0]     # ya lo teníamos
    vistos = []
    with _cli(_ebay_handler(vistos)) as cli:
        assert _con().conversaciones(cli, T0) == []
    import re
    inicio = datetime.fromisoformat(re.search(r"<StartTime>(.*?)<", vistos[0][1]).group(1)
                                    .replace("Z", "+00:00"))
    hace = datetime.now(timezone.utc) - inicio
    assert timedelta(days=13, hours=23) < hace < timedelta(days=14, minutes=5)


def test_ebay_hilo_en_orden_con_los_dos_lados():
    recibidos = [_cab("1", "cuny-53", 0, externo="E1"), _cab("3", "cuny-53", 20, externo="E3"),
                 _cab("9", "otro", 5)]
    enviados = [_cab("2", "cuny-53", 10, carpeta="1")]
    textos = {"1": "¿Disponible?", "2": "Sí", "3": "¿Precio final?"}
    conv = Conversacion("ebay", "cuny-53|880076379067", "cuny-53",
                        extra={"comprador": "cuny-53", "anuncio": "880076379067"})
    with _cli(_ebay_handler([], recibidos, enviados, textos)) as cli:
        hilo = _con().mensajes(cli, conv)
    assert [(m.id_externo, m.direccion, m.texto) for m in hilo] == [
        ("1", ENTRANTE, "¿Disponible?"), ("2", SALIENTE, "Sí"), ("3", ENTRANTE, "¿Precio final?")]
    assert conv.extra["responder_a"] == "E3"            # al último del comprador


def test_ebay_responder_con_rtq():
    vistos = []
    conv = Conversacion("ebay", "cuny-53|880076379067", "cuny-53", extra={
        "comprador": "cuny-53", "anuncio": "880076379067", "responder_a": "6566262590019"})
    with _cli(_ebay_handler(vistos)) as cli:
        m = _con().responder(cli, conv, " Sí, disponible & bien embalada ")
    llamada, xml = vistos[-1]
    assert llamada == "AddMemberMessageRTQ"
    assert "<ItemID>880076379067</ItemID>" in xml
    assert "<ParentMessageID>6566262590019</ParentMessageID>" in xml
    assert "<RecipientID>cuny-53</RecipientID>" in xml
    assert "<Body>Sí, disponible &amp; bien embalada</Body>" in xml
    assert m.id_externo.startswith("local-") and m.direccion == SALIENTE


def test_ebay_responder_sin_padre_o_sin_anuncio_o_largo():
    sin_padre = Conversacion("ebay", "a|1", "a", extra={"anuncio": "1"})
    sin_anuncio = Conversacion("ebay", "a|", "a", extra={"responder_a": "E"})
    with _cli(_ebay_handler([])) as cli:
        with pytest.raises(ChatConectorError, match="Ábrelo en eBay"):
            _con().responder(cli, sin_padre, "hola")
        with pytest.raises(ChatConectorError, match="anuncio"):
            _con().responder(cli, sin_anuncio, "hola")
        with pytest.raises(ValueError):
            _con().responder(cli, sin_padre, "x" * (ce.MAX_TEXTO + 1))


def test_ebay_error_de_trading_se_explica():
    conv = Conversacion("ebay", "a|1", "a", extra={"anuncio": "1", "responder_a": "E"})
    with _cli(_ebay_handler([], falla_rtq=True)) as cli, pytest.raises(
            ChatConectorError, match="No se puede responder"):
        _con().responder(cli, conv, "hola")


def test_ebay_sin_credenciales(monkeypatch):
    def falla():
        raise eb.SinCredencialesEbayError("faltan")
    monkeypatch.setattr(eb, "SesionEbay", falla)
    with pytest.raises(SinCredencialesChatError):
        ce.ConectorEbay()


def test_enviado_provisional_se_quita_al_llegar_el_real():
    from recomotor_conectors.chats.modelo import fusionar_mensajes
    local = Mensaje("local-1", SALIENTE, "Sí, disponible", T0)
    real = Mensaje("777", SALIENTE, "Sí, disponible", T0 + timedelta(seconds=30))
    assert [m.id_externo for m in fusionar_mensajes([local], [real])] == ["777"]
    otro = Mensaje("778", SALIENTE, "Otro texto", T0 + timedelta(seconds=30))
    assert [m.id_externo for m in fusionar_mensajes([local], [otro])] == ["local-1", "778"]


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
                {"id": 8, "firstName": "Sin", "lastName": "Equipo", "team": None},
                {"id": 9, "firstName": "Clasificador", "lastName": "IA", "role": "agent",
                 "team": None}]})
        if p == "/v2/space/channel":
            return httpx.Response(200, json={"items": [
                {"id": 299345, "name": "Whatsapp Business", "source": "whatsapp_business"}],
                "pagination": {"next": None}})
        if p == "/v2/space/channel/299345/template":
            return httpx.Response(200, json={"items": [
                {"id": 1, "name": "leads_centralita_llamadas", "languageCode": "es",
                 "components": [{"type": "body", "text": "Buenas {{1}}"}]},
                {"id": 2, "name": "mensajerecomotor", "languageCode": "es",
                 "components": [{"type": "body", "text": "Hola, {{1}}\n\nEquipo Recomotor."}]}],
                "pagination": {"next": None}})
        if p.endswith("/message"):
            return httpx.Response(200, json={"messageId": 555})
        if p.endswith("/conversation/assignee") or p.endswith("/conversation/status"):
            return httpx.Response(200, json={"contactId": int(p.split("id:")[1].split("/")[0])})
        return httpx.Response(404)
    return handler


def _canal_reciente(horas=1, cid="1"):
    """Canal con el último mensaje del cliente hace ``horas`` (ventana de 24 h)."""
    hace = datetime.now(timezone.utc) - timedelta(hours=horas)
    return {cid: [{"id": 299345, "lastIncomingMessageTime": int(hace.timestamp())}]}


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
    # Orden de la API: del más nuevo al más viejo (con un comentario interno en medio).
    mensajes = [
        {"messageId": 40, "traffic": "outgoing", "message": {"type": "text", "text": "IA"},
         "status": [{"value": "sent", "timestamp": ts + 400}], "sender": {"source": "ai_agent"}},
        {"type": "comment", "commentId": 900, "contactId": 1, "mentionedUserIds": [7],
         "text": "Mira esto {{@user.7}}", "attachments": [],
         "sender": {"source": "user", "userId": 7}},
        {"messageId": 30, "traffic": "outgoing", "message": {"type": "text", "text": "Buenos días"},
         "status": [{"value": "sent", "timestamp": ts + 300}],
         "sender": {"source": "user", "userId": 7}},
        {"messageId": 20, "traffic": "incoming",
         "message": {"type": "attachment", "attachment": {"type": "image", "url": "u"}},
         "sender": {}},
        {"messageId": 10, "traffic": "incoming", "message": {"type": "text", "text": "Hola"},
         "status": [{"value": "delivered", "timestamp": (ts + 60) * 1000}], "sender": {}}]
    with _cli(_rio_handler(vistos, mensajes=mensajes)) as cli:
        hilo = _rio().mensajes(cli, Conversacion("respondio", "1", "Ana"))
    assert [m.id_externo for m in hilo] == ["10", "20", "30", "c-900", "40"]
    assert hilo[0].fecha == T0 + timedelta(seconds=60)    # ms → s
    # Sin status: la del anterior (+1 ms para que el orden no cambie al unir).
    assert hilo[1].fecha == hilo[0].fecha + timedelta(milliseconds=1)
    assert hilo[1].texto == "" and hilo[1].adjuntos[0].tipo == "imagen"
    assert hilo[1].adjuntos[0].url == "u"
    assert hilo[2].autor == "Gerard Palau" and hilo[4].autor == "Agente IA"
    assert [m.direccion for m in hilo] == [ENTRANTE, ENTRANTE, SALIENTE, COMENTARIO, SALIENTE]
    assert hilo[3].texto == "Mira esto {{@user.7}}" and hilo[3].autor == "Gerard Palau"
    assert all(a.fecha < b.fecha for a, b in zip(hilo, hilo[1:]))
    lista = [v for v in vistos if v[1].endswith("/message/list")]
    assert lista[0][2]["includeComments"] == "true"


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
    conv = Conversacion("respondio", "1", "Ana", fecha_ultimo=T0 + timedelta(hours=1))
    canales = {"1": [{"id": 299345, "lastIncomingMessageTime":
                      int((T0 + timedelta(minutes=30)).timestamp())}]}
    with _cli(_rio_handler([], canales=canales, mensajes=mensajes)) as cli:
        hilo = _rio().mensajes(cli, conv)
    assert [m.id_externo for m in hilo] == ["1", "3", "4", "5"]
    assert hilo[0].fecha == T0 + timedelta(minutes=1)     # sin fecha: la del siguiente
    ms = timedelta(milliseconds=1)                        # empates: +1 ms, orden de la API
    assert hilo[1].fecha == T0 + timedelta(minutes=1) + ms   # el primer status (pending)
    assert hilo[2].fecha == T0 + timedelta(minutes=30)    # lastIncoming
    assert hilo[3].fecha == hilo[2].fecha + ms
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
    with _cli(_rio_handler(vistos, canales=_canal_reciente(), estados=[429, 200])) as cli:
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


def test_servicio_pasa_las_conocidas_al_conector(tmp_path):
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    cache.poner_conversaciones([_conv("ebay", "pregunta-1"), _conv("respondio", "2")])
    f = Falso("ebay")
    f.conocidas = []
    service.actualizar(cache, ahora=T0, lista=[f])
    assert [c.clave for c in f.conocidas] == ["ebay:pregunta-1"]


def test_respondio_comentario_interno():
    vistos = []

    def handler(req):
        vistos.append((req.url.path, json.loads(req.content)))
        return httpx.Response(200, json={"contactId": 1, "text": json.loads(req.content)["text"],
                                         "created_at": int(T0.timestamp())})
    con = _rio()
    with httpx.Client(transport=httpx.MockTransport(handler)) as cli:
        m = con.comentar(cli, Conversacion("respondio", "1", "Ana"), " Revisa {{@user.7}} ")
        with pytest.raises(ValueError, match="1000"):
            con.comentar(cli, Conversacion("respondio", "1", "Ana"), "x" * 1001)
    assert vistos == [("/v2/contact/id:1/comment", {"text": "Revisa {{@user.7}}"})]
    assert m.direccion == COMENTARIO and m.fecha == T0 and m.id_externo.startswith("local-")


def test_comentario_no_cambia_pendiente(tmp_path):
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    conv = _conv("respondio", "1", 0, ENTRANTE)
    cache.poner_conversaciones([conv])

    class ConComentarios:
        clave, nombre = "respondio", "WhatsApp"
        capacidades = Capacidades(True, True, "api")

        def comentar(self, cli, c, texto):
            return Mensaje("local-c1", COMENTARIO, texto, T0 + timedelta(minutes=5))

    m = service.comentar("respondio:1", "nota", cache=cache, lista=[ConComentarios()])
    assert m.direccion == COMENTARIO and cache.conversacion("respondio:1").pendiente
    assert [x.id_externo for x in cache.mensajes["respondio:1"]] == ["local-c1"]
    service._resumir(conv, [Mensaje("1", ENTRANTE, "hola", T0), m])
    assert conv.pendiente and conv.ultimo_texto == "hola"     # el comentario no cuenta


# --- eBay: ofertas (Best Offer) y pedido del comprador ----------------------------

def _oferta(oid, comprador, item, precio, moneda="EUR", horas=24, anuncio="320.1"):
    """BestOffer + Item con la forma real de GetBestOffers (vista 08/11/2026)."""
    caduca = (datetime.now(timezone.utc) + timedelta(hours=horas)).strftime(
        "%Y-%m-%dT%H:%M:%S.000Z")
    return (f"<ItemBestOffers><Role>Seller</Role><BestOfferArray><BestOffer>"
            f"<BestOfferID>{oid}</BestOfferID><ExpirationTime>{caduca}</ExpirationTime>"
            f"<Buyer><UserID>{comprador}</UserID></Buyer>"
            f'<Price currencyID="{moneda}">{precio}</Price><Status>Pending</Status>'
            f"<Quantity>1</Quantity><BestOfferCodeType>BuyerBestOffer</BestOfferCodeType>"
            f'</BestOffer></BestOfferArray><Item><BuyItNowPrice currencyID="{moneda}">{anuncio}'
            f"</BuyItNowPrice><ItemID>{item}</ItemID><Title>AIR CONDITIONING PIPES</Title>"
            f"</Item></ItemBestOffers>")


def _handler_ofertas(vistos, recibidos=(), ofertas=(), transacciones=""):
    base = _ebay_handler(vistos, recibidos)

    def handler(req):
        llamada = req.headers.get("X-EBAY-API-CALL-NAME", "")
        if llamada == "GetBestOffers":
            cuerpo = req.content.decode()
            vistos.append((llamada, cuerpo))
            if "<ItemID>" in cuerpo:      # con ItemID la respuesta es plana (real)
                import re
                item = re.search(r"<ItemID>(.*?)</ItemID>", cuerpo).group(1)
                planas = [o.replace("<ItemBestOffers><Role>Seller</Role>", "")
                           .replace("</ItemBestOffers>", "") for o in ofertas if item in o]
                return httpx.Response(200, text=_xml(llamada, "".join(planas)))
            return httpx.Response(200, text=_xml(llamada, "<ItemBestOffersArray>"
                                                 + "".join(ofertas) + "</ItemBestOffersArray>"))
        if llamada in ("RespondToBestOffer", "GetItemTransactions"):
            vistos.append((llamada, req.content.decode()))
            return httpx.Response(200, text=_xml(llamada, transacciones))
        return base(req)
    return handler


def test_ebay_oferta_crea_o_marca_pendiente_la_conversacion():
    recibidos = [_cab("1", "moha", -60, item="880081936084", replied="true")]
    enviados = [_cab("2", "moha", -30, carpeta="1", item="880081936084")]
    ofertas = [_oferta("282132760", "moha", "880081936084", "220.0", "GBP", horas=1),
               _oferta("173723597", "genna", "800876926759", "1000.0", anuncio="3214.17")]
    vistos = []
    base = _handler_ofertas(vistos, recibidos, ofertas)

    def handler(req):        # enviados aparte (el helper solo tiene recibidos)
        if "<FolderID>1</FolderID>" in req.content.decode():
            return httpx.Response(200, text=_xml("GetMyMessages", "<Messages>"
                                                 + "".join(enviados) + "</Messages>"))
        return base(req)

    with _cli(handler) as cli:
        convs = {c.id_externo: c for c in _con().conversaciones(cli, None)}
        moha, genna = convs["moha|880081936084"], convs["genna|800876926759"]
        assert moha.pendiente and moha.estado_plataforma == "Oferta pendiente"
        assert moha.ultimo_texto.startswith("💶 El comprador envió una oferta: 220,00 £ "
                                            "(anuncio: 320,10 £).")
        assert genna.pendiente and genna.extra["anuncio"] == "800876926759"   # solo oferta
        msgs = _con().mensajes(cli, moha)
    oferta = next(m for m in msgs if m.original.get("negotiation_id"))
    assert oferta.idioma == "ES" and oferta.original["oferta_moneda"] == "GBP"
    assert service.oferta_activa(moha, msgs) == "282132760"
    assert service.moneda_oferta(msgs, "282132760") == "GBP"
    service._resumir(moha, msgs)            # nuestra respuesta es posterior a la oferta…
    assert moha.pendiente                   # …pero sigue pendiente mientras esté activa


def test_ebay_si_getbestoffers_falla_los_chats_siguen():
    def handler(req):
        if req.headers.get("X-EBAY-API-CALL-NAME") == "GetBestOffers":
            return httpx.Response(200, text=_xml("GetBestOffers", "<Errors><LongMessage>x"
                                                 "</LongMessage></Errors>", "Failure"))
        return _ebay_handler([], [_cab("1", "ana", -5)], [], {"1": "Hola"})(req)
    with _cli(handler) as cli:
        assert [c.id_externo for c in _con().conversaciones(cli, None)] == [
            "ana|880076379067"]


def test_ebay_responder_oferta_xml():
    vistos = []
    conv = Conversacion("ebay", "moha|880081936084", "moha", extra={"anuncio": "880081936084"})
    with _cli(_handler_ofertas(vistos)) as cli:
        _con().responder_oferta(cli, conv, "282132760", "counter", precio=260, moneda="GBP")
        _con().responder_oferta(cli, conv, "282132760", "reject")
    cuerpos = [c for n, c in vistos if n == "RespondToBestOffer"]
    assert ("<ItemID>880081936084</ItemID><BestOfferID>282132760</BestOfferID>"
            "<Action>Counter</Action><CounterOfferPrice currencyID=\"GBP\">260.00"
            "</CounterOfferPrice><CounterOfferQuantity>1</CounterOfferQuantity>") in cuerpos[0]
    assert "<Action>Decline</Action>" in cuerpos[1]
    with pytest.raises(ValueError):
        et.responder_oferta(None, "t", "1", "2", "counter")


def test_ebay_pedido_del_comprador_por_transacciones():
    trans = ("<TransactionArray><Transaction><Buyer><UserID>otro</UserID></Buyer>"
             "<ExtendedOrderID>99-1-1</ExtendedOrderID><CreatedDate>2026-10-21T08:00:00.000Z"
             "</CreatedDate></Transaction><Transaction><Buyer><UserID>RedHornBull</UserID>"
             "</Buyer><ExtendedOrderID>11-15317-90214</ExtendedOrderID><CreatedDate>"
             "2026-10-20T08:34:16.000Z</CreatedDate></Transaction></TransactionArray>")
    vistos = []
    conv = Conversacion("ebay", "redhornbull|198242281547", "redhornbull",
                        extra={"anuncio": "198242281547", "comprador": "redhornbull"})
    with _cli(_handler_ofertas(vistos, transacciones=trans)) as cli:
        assert _con().pedido(cli, conv) == "11-15317-90214"
        assert _con().pedido(cli, conv) == "11-15317-90214"     # ya guardado: sin llamar
    assert len([n for n, _ in vistos if n == "GetItemTransactions"]) == 1
    sin = Conversacion("ebay", "x|1", "x", extra={"anuncio": "1"})
    with _cli(_handler_ofertas([])) as cli, pytest.raises(ChatConectorError, match="120 días"):
        _con().pedido(cli, sin)


def test_correo_del_cliente_aunque_lo_escriba_con_espacios():
    msgs = [Mensaje("1", ENTRANTE, "Die Rechnung bitte an : rechnung@trave-kontor .de / Danke",
                    T0),
            Mensaje("2", SALIENTE, "Escríbanos a ventaonline@recomotor.com", T0)]
    assert service.correo_en_mensajes(msgs) == "rechnung@trave-kontor.de"
    assert service.correo_en_mensajes([Mensaje("1", ENTRANTE, "Mail: a.b@x.de. Gracias", T0)]
                                      ) == "a.b@x.de"
    assert service.correo_en_mensajes([]) == ""
    assert service.RE_CORREO_VALIDO.match("rechnung@trave-kontor.de")
    assert not service.RE_CORREO_VALIDO.match("rechnung@trave-kontor .de")


# --- Ventana de 24 h de WhatsApp (pedido 09/11/2026) --------------------------------

def test_ventana_de_24h():
    ahora = T0 + timedelta(days=3)
    assert cr.ventana_cerrada(None, ahora)                          # nunca ha escrito
    assert not cr.ventana_cerrada(ahora - timedelta(hours=23, minutes=59), ahora)
    assert cr.ventana_cerrada(ahora - timedelta(hours=24, minutes=1), ahora)
    assert cr.parametro_plantilla(" Tu pedido\n\nsale    hoy\t ") == "Tu pedido sale hoy"
    with pytest.raises(ValueError):
        cr.parametro_plantilla("  \n ")
    with pytest.raises(ValueError):
        cr.parametro_plantilla("x" * (cr.MAX_PARAMETRO + 1))


def test_respondio_ventana_cerrada_envia_la_plantilla():
    vistos = []
    conv = Conversacion("respondio", "1", "Ana")
    with _cli(_rio_handler(vistos, canales=_canal_reciente(horas=30))) as cli:
        m = _rio().responder(cli, conv, "Ya tenemos la pieza.\nTe la enviamos hoy")
    envio = [v for v in vistos if v[1] == "/v2/contact/id:1/message"]
    assert len(envio) == 1
    assert envio[0][3] == {"message": {"type": "whatsapp_template", "template": {
        "name": "mensajerecomotor", "languageCode": "es",
        "components": [{"type": "body", "text": "Hola, {{1}}\n\nEquipo Recomotor.",
                        "parameters": [{"type": "text",
                                        "text": "Ya tenemos la pieza. Te la enviamos hoy"}]}]}}}
    assert m.texto == "Hola, Ya tenemos la pieza. Te la enviamos hoy\n\nEquipo Recomotor."
    assert m.direccion == SALIENTE and m.id_externo == "555"
    assert conv.extra["ultimo_entrante"]                            # releída al enviar


def test_respondio_ventana_abierta_texto_normal_y_cerrada_sin_archivos(tmp_path):
    vistos = []
    with _cli(_rio_handler(vistos, canales=_canal_reciente(horas=23))) as cli:
        _rio().responder(cli, Conversacion("respondio", "1", "Ana"), "Hola")
    assert vistos[-1][3] == {"message": {"type": "text", "text": "Hola"}}
    foto = tmp_path / "f.jpg"
    foto.write_bytes(b"x")
    vistos = []
    with _cli(_rio_handler(vistos, canales=_canal_reciente(horas=30))) as cli:
        with pytest.raises(ChatConectorError, match="24 h"):
            _rio().responder(cli, Conversacion("respondio", "1", "Ana"), "", [foto])
        with pytest.raises(ChatConectorError, match="24 h"):
            _rio().enviar_imagenes_url(cli, Conversacion("respondio", "1", "Ana"), ["u"])
    assert not [v for v in vistos if v[1].endswith("/message")]     # no sale nada


def test_respondio_hilo_relee_la_ventana():
    conv = Conversacion("respondio", "1", "Ana", extra={"ultimo_entrante": T0.isoformat()})
    assert service.ventana_cerrada(conv)
    with _cli(_rio_handler([], canales=_canal_reciente(horas=2))) as cli:
        _rio().mensajes(cli, conv)
    assert not service.ventana_cerrada(conv)                        # el cliente ha escrito
    assert not service.ventana_cerrada(Conversacion("ebay", "1", "Hans"))
