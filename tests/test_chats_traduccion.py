"""Traducciones con DeepL (MockTransport, sin red): cliente, hilo, envío y pantalla."""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from recomotor_conectors.chats import cache as ch
from recomotor_conectors.chats import traduccion as tr
from recomotor_conectors.chats.errores import ChatConectorError
from recomotor_conectors.chats.modelo import ENTRANTE, SALIENTE, Capacidades, Conversacion, Mensaje, \
    fusionar_mensajes
from vo_tools.chats import service

T0 = datetime(2026, 11, 7, 10, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _aislado(monkeypatch, tmp_path):
    from recomotor_conectors.chats import medios
    monkeypatch.setattr(medios, "appdata_dir", lambda: tmp_path)
    monkeypatch.setattr(tr, "appdata_dir", lambda: tmp_path)
    from recomotor_conectors.correo import gmail
    monkeypatch.setattr(gmail, "appdata_dir", lambda: tmp_path)


def _deepl(vistos, detectado="EN", estado=200):
    def handler(req):
        cuerpo = json.loads(req.content)
        vistos.append((str(req.url), req.headers["Authorization"], cuerpo))
        if estado != 200:
            return httpx.Response(estado, text="error clave-SECRETA")
        return httpx.Response(200, json={"translations": [
            {"detected_source_language": detectado, "text": f"[{cuerpo['target_lang']}] {t}"}
            for t in cuerpo["text"]]})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_traductor_url_cabecera_y_destino():
    vistos = []
    with _deepl(vistos) as cli:
        out = tr.Traductor("clave-SECRETA:fx").traducir(cli, ["Hello"], "ES")
        tr.Traductor("clave-pro").traducir(cli, ["Hola"], "en", origen="ES")
    assert out == [("[ES] Hello", "EN")]
    assert vistos[0][0] == tr.URL_GRATIS and vistos[1][0] == tr.URL_PRO
    assert vistos[0][1] == "DeepL-Auth-Key clave-SECRETA:fx"
    assert vistos[1][2] == {"text": ["Hola"], "target_lang": "EN-GB", "source_lang": "ES"}


def test_traductor_errores_sin_clave_en_el_texto():
    for estado, frase in ((403, "clave no válida"), (456, "cupo"), (500, "HTTP 500")):
        with _deepl([], estado=estado) as cli, pytest.raises(ChatConectorError, match=frase) as e:
            tr.Traductor("clave-SECRETA").traducir(cli, ["x"], "ES")
        assert "clave-SECRETA" not in str(e.value)


def test_nombres_y_disponible(tmp_path):
    assert tr.nombre("EN-GB") == "inglés" and tr.nombre("fr") == "francés"
    assert not tr.disponible()
    (tmp_path / tr.FICHERO).write_text('{"api_key": "k"}', encoding="utf-8")
    assert tr.disponible()


def test_traducir_hilo_solo_lo_pendiente_del_cliente():
    """Decisión del usuario 07/11/2026: no todo el hilo (coste); solo lo del cliente
    después de nuestra última respuesta, como mucho 5."""
    conv = Conversacion("ebay", "a|1", "a")
    hilo = [Mensaje("1", ENTRANTE, "Is it available?", T0),
            Mensaje("2", SALIENTE, "Sí", T0 + timedelta(minutes=1)),
            Mensaje("3", ENTRANTE, "Thanks", T0 + timedelta(minutes=2)),
            Mensaje("4", ENTRANTE, "Price?", T0 + timedelta(minutes=3))]
    vistos = []
    with _deepl(vistos, detectado="EN") as cli:
        service.traducir_hilo(cli, conv, hilo, traductor=tr.Traductor("k"))
    assert vistos[0][2]["text"] == ["Thanks", "Price?"]          # lo anterior no
    assert hilo[2].traduccion == "[ES] Thanks" and hilo[2].idioma == "EN"
    assert hilo[0].traduccion == "" and conv.extra["idioma"] == "EN"


def test_a_traducir_respondida_solo_el_ultimo_y_maximo_5():
    respondida = [Mensaje("1", ENTRANTE, "a", T0), Mensaje("2", ENTRANTE, "b", T0),
                  Mensaje("3", SALIENTE, "c", T0)]
    assert [m.id_externo for m in service.a_traducir(respondida)] == ["2"]
    muchos = [Mensaje(str(i), ENTRANTE, f"m{i}", T0) for i in range(9)]
    assert [m.id_externo for m in service.a_traducir(muchos)] == ["4", "5", "6", "7", "8"]
    # Ya traducidos: no se vuelve a pagar a DeepL.
    for m in muchos:
        m.idioma = "EN"
    assert service.a_traducir(muchos) == []


def test_cliente_en_castellano_no_se_traduce():
    conv = Conversacion("respondio", "1", "Ana")
    hilo = [Mensaje("1", ENTRANTE, "¿Tenéis el faro?", T0)]
    with _deepl([], detectado="ES") as cli:
        service.traducir_hilo(cli, conv, hilo, traductor=tr.Traductor("k"))
    assert hilo[0].traduccion == "" and hilo[0].idioma == "ES"
    assert conv.extra["idioma"] == "ES" and not service.hay_que_traducir(conv)


def test_traducir_hilo_sin_clave_o_con_error_no_rompe():
    conv = Conversacion("ebay", "a|1", "a")
    hilo = [Mensaje("1", ENTRANTE, "Hello", T0)]
    with httpx.Client() as cli:
        service.traducir_hilo(cli, conv, hilo)             # sin cred_deepl.json
    assert hilo[0].traduccion == "" and "error_traduccion" not in conv.extra
    with _deepl([], estado=456) as cli:
        service.traducir_hilo(cli, conv, hilo, traductor=tr.Traductor("k"))
    assert "cupo" in conv.extra["error_traduccion"] and not hilo[0].idioma


def test_hay_que_traducir(tmp_path):
    conv = Conversacion("ebay", "a|1", "a", extra={"idioma": "DE"})
    assert not service.hay_que_traducir(conv)             # sin clave
    (tmp_path / tr.FICHERO).write_text('{"api_key": "k"}', encoding="utf-8")
    assert service.hay_que_traducir(conv)
    assert not service.hay_que_traducir(Conversacion("ebay", "b|1", "b"))   # idioma desconocido


def test_la_traduccion_se_conserva_al_refrescar_y_al_llegar_el_real():
    previo = Mensaje("1", ENTRANTE, "Hello", T0, traduccion="Hola", idioma="EN")
    (m,) = fusionar_mensajes([previo], [Mensaje("1", ENTRANTE, "Hello", T0)])
    assert m.traduccion == "Hola" and m.idioma == "EN"
    local = Mensaje("local-1", SALIENTE, "Yes, available", T0, traduccion="Sí, disponible",
                    idioma="EN")
    real = Mensaje("99", SALIENTE, "Yes, available", T0 + timedelta(seconds=20))
    (m,) = fusionar_mensajes([local], [real])
    assert m.id_externo == "99" and m.traduccion == "Sí, disponible"


def test_enviar_guarda_lo_escrito_en_castellano(tmp_path):
    class Falso:
        clave, nombre = "ebay", "eBay"
        capacidades = Capacidades(True, True, "api")

        def mensajes(self, cli, conv):
            return [Mensaje("1", ENTRANTE, "Hello", T0)]

        def responder(self, cli, conv, texto):
            self.texto = texto
            return Mensaje("local-9", SALIENTE, texto, T0 + timedelta(minutes=1))

    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    cache.poner_conversaciones([Conversacion("ebay", "a|1", "a", fecha_ultimo=T0,
                                             extra={"idioma": "EN"})])
    f = Falso()
    m = service.enviar("ebay:a|1", "Yes, available", confirmado=True, visto_hasta="1",
                       original="Sí, disponible", cache=cache, lista=[f])
    assert f.texto == "Yes, available"                      # al cliente, traducido
    assert m.traduccion == "Sí, disponible" and m.idioma == "EN"


def test_pantalla_traduce_antes_de_confirmar(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings

    from vo_tools.chats import widget as w
    (tmp_path / tr.FICHERO).write_text('{"api_key": "k"}', encoding="utf-8")
    cache = ch.CacheChats(tmp_path / ch.FICHERO)
    cache.poner_conversaciones([Conversacion("ebay", "a|1", "hans", fecha_ultimo=T0,
                                             ultima_direccion=ENTRANTE,
                                             extra={"idioma": "DE"})])
    p = w.ChatsWidget(cache=cache, auto=False,
                      ajustes=QSettings(str(tmp_path / "a.ini"), QSettings.Format.IniFormat))
    llamadas = []
    monkeypatch.setattr(w, "run_in_thread",
                        lambda f, *a, **k: llamadas.append((f.__name__, a, k)))
    p.tabla.selectRow(0)
    p._hilo_cargado("ebay:a|1", (None, [Mensaje("m1", ENTRANTE, "Hallo", T0)]))
    assert not p.chk_traducir.isHidden() and p.chk_traducir.text() == "Enviar en alemán"
    p.respuesta.setPlainText("Sí, disponible")
    p.enviar()
    nombre, args, _ = llamadas[-1]
    assert nombre == "traducir_salida" and args == ("Sí, disponible", "DE")
    # Llega la traducción: se envía sin diálogo, guardando lo escrito en castellano.
    p._confirmar_y_enviar("ebay:a|1", "Ja, verfügbar", "Sí, disponible", [], False)
    nombre, args, k = llamadas[-1]
    assert nombre == "enviar" and args[1] == "Ja, verfügbar" and k["original"] == "Sí, disponible"
    # Desmarcado: se envía tal cual, sin traducir.
    p._enviando = False
    p.chk_traducir.setChecked(False)
    p.enviar()
    assert llamadas[-1][0] == "enviar" and llamadas[-1][2]["original"] == ""
    p.close()


def test_deteccion_rara_o_texto_corto_no_decide_el_idioma():
    """Visto de verdad 07/11/2026: «Eiii» → OM (oromo) y salía «Enviar en OM»."""
    conv = Conversacion("respondio", "1", "Marc")
    hilo = [Mensaje("1", ENTRANTE, "Eiii", T0)]
    with _deepl([], detectado="OM") as cli:
        service.traducir_hilo(cli, conv, hilo, traductor=tr.Traductor("k"))
    assert hilo[0].idioma == "?" and hilo[0].traduccion == "" and "idioma" not in conv.extra
    # Cacheado de antes con OM: tampoco cuenta.
    conv2 = Conversacion("respondio", "2", "Marc")
    viejo = [Mensaje("1", ENTRANTE, "Eiii", T0, traduccion="Hola", idioma="OM")]
    with _deepl([]) as cli:
        service.traducir_hilo(cli, conv2, viejo, traductor=tr.Traductor("k"))
    assert "idioma" not in conv2.extra
    assert not service.hay_que_traducir(Conversacion("respondio", "3", "x", extra={"idioma": "OM"}))
    # Un «ok» en inglés no tapa el idioma de un mensaje largo anterior.
    conv3 = Conversacion("ebay", "a|1", "a")
    largos = [Mensaje("1", ENTRANTE, "Bonjour, la pièce est disponible ?", T0, idioma="FR"),
              Mensaje("2", ENTRANTE, "ok", T0, idioma="EN")]
    with _deepl([]) as cli:
        service.traducir_hilo(cli, conv3, largos, traductor=tr.Traductor("k"))
    assert conv3.extra["idioma"] == "FR"
