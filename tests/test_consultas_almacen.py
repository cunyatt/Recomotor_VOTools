"""Consultas almacén: cliente de Telegram (sin red, MockTransport), mensaje y
pantalla con el ERP y el envío falsos."""

import json

import httpx
import pytest

import src.mensajeria.telegram as tg
from vo_tools import errores
from vo_tools.consultas_almacen import service
from vo_tools.consultas_almacen import widget as w_mod
from vo_tools.lote import ConfirmacionRequeridaError
from vo_tools.ui import components

TOKEN = "123456:SECRETO-de-prueba"
PIEZA = service.PiezaErp(id=9, id_referencia_plataforma="564056", estado_id=4,
                         referencia="13491092", nombre="caja reles / fusibles",
                         ubicacion="A-12-3")


def _cliente(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_enviar_mensaje_texto_plano_al_grupo():
    vistos = []

    def handler(req):
        vistos.append((req.method, req.url.path, json.loads(req.content)))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 7}})

    with _cliente(handler) as cli:
        assert tg.enviar_mensaje(cli, TOKEN, "-1001", "hola") == {"message_id": 7}
    assert vistos == [("POST", f"/bot{TOKEN}/sendMessage", {"chat_id": "-1001", "text": "hola"})]


def test_error_de_telegram_no_ensena_el_token():
    def handler(req):
        return httpx.Response(400, json={"ok": False,
                                         "description": "Bad Request: chat not found"})

    with _cliente(handler) as cli, pytest.raises(tg.TelegramError) as e:
        tg.enviar_mensaje(cli, TOKEN, "-1", "hola")
    assert "chat not found" in str(e.value) and TOKEN not in str(e.value)

    def caida(req):
        raise httpx.ConnectError(f"fallo en {req.url}")

    with _cliente(caida) as cli, pytest.raises(tg.TelegramError) as e:
        tg.enviar_mensaje(cli, TOKEN, "-1", "hola")
    assert TOKEN not in str(e.value) and "/bot<token>/" in str(e.value)


def test_grupo_migrado_a_supergrupo_reenvia_y_guarda_id(tmp_path, monkeypatch):
    monkeypatch.setattr(tg, "appdata_dir", lambda: tmp_path)
    (tmp_path / tg.FICHERO).write_text(json.dumps({"bot_token": TOKEN, "chat_id": "-1001"}),
                                       encoding="utf-8")
    vistos = []

    def handler(req):
        chat = json.loads(req.content)["chat_id"]
        vistos.append(chat)
        if chat == "-1001":
            return httpx.Response(400, json={
                "ok": False, "error_code": 400,
                "description": "Bad Request: group chat was upgraded to a supergroup chat",
                "parameters": {"migrate_to_chat_id": -1009998887}})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 8}})

    with _cliente(handler) as cli:
        assert tg.enviar_mensaje(cli, TOKEN, "-1001", "hola") == {"message_id": 8}
    assert vistos == ["-1001", "-1009998887"]
    assert tg.cargar_credenciales() == (TOKEN, "-1009998887")


def test_mensaje_vacio_o_largo_no_se_envia():
    with _cliente(lambda r: pytest.fail("no debía llamar")) as cli:
        with pytest.raises(ValueError):
            tg.enviar_mensaje(cli, TOKEN, "-1", "  ")
        with pytest.raises(ValueError):
            tg.enviar_mensaje(cli, TOKEN, "-1", "x" * (tg.LIMITE_TEXTO + 1))


def test_grupos_vistos_en_getupdates():
    def handler(req):
        assert req.method == "GET" and req.url.path.endswith("/getUpdates")
        return httpx.Response(200, json={"ok": True, "result": [
            {"my_chat_member": {"chat": {"id": -100555, "title": "Almacén", "type": "supergroup"}}},
            {"message": {"chat": {"id": 42, "type": "private"}}},
        ]})

    with _cliente(handler) as cli:
        assert tg.grupos_vistos(cli, TOKEN) == {"-100555": "Almacén"}


def test_credenciales_de_telegram(tmp_path, monkeypatch):
    monkeypatch.setattr(tg, "appdata_dir", lambda: tmp_path)
    with pytest.raises(tg.SinCredencialesTelegramError) as e:
        tg.cargar_credenciales()
    assert "Contraseñas" in errores.describir_error(e.value)
    (tmp_path / tg.FICHERO).write_text(json.dumps({"bot_token": TOKEN, "chat_id": "-1001"}),
                                       encoding="utf-8-sig")
    assert tg.cargar_credenciales() == (TOKEN, "-1001")


def test_texto_del_mensaje():
    assert service.texto_mensaje(PIEZA, "  ¿Tiene el conector roto?  ") == (
        "ID pieza: 564056\nPieza: caja reles / fusibles\nUbicación: A-12-3\n"
        "Consulta: ¿Tiene el conector roto?")
    sin = service.PiezaErp(id=1, id_referencia_plataforma="1", estado_id=6, referencia="")
    assert "Ubicación: sin ubicación en el ERP" in service.texto_mensaje(sin, "x")
    assert service.normalizar_id(" 564 056 ") == "564056"


def test_enviar_consulta_exige_confirmacion(monkeypatch):
    enviados = []
    monkeypatch.setattr(service.tg, "cargar_credenciales", lambda: (TOKEN, "-1001"))
    monkeypatch.setattr(service.tg, "enviar_mensaje",
                        lambda cli, token, chat, texto: enviados.append((chat, texto)))
    with pytest.raises(ConfirmacionRequeridaError):
        service.enviar_consulta(PIEZA, "hola")
    with pytest.raises(ValueError):
        service.enviar_consulta(PIEZA, "   ", confirmado=True)
    assert enviados == []
    assert service.enviar_consulta(PIEZA, "hola", confirmado=True).endswith("Consulta: hola")
    assert enviados == [("-1001", service.texto_mensaje(PIEZA, "hola"))]


@pytest.fixture
def pantalla(qapp, monkeypatch):
    def run_sync(fn, *args, on_ok=None, on_error=None, on_progreso=None, **kwargs):
        try:
            r = fn(*args, **kwargs)
        except Exception as e:  # noqa: BLE001 — como el hilo real
            if on_error:
                on_error(e)
            return
        if on_ok:
            on_ok(r)

    monkeypatch.setattr(w_mod, "run_in_thread", run_sync)
    return w_mod.ConsultasAlmacenWidget()


def test_pantalla_busca_y_envia(pantalla, monkeypatch):
    enviados, preguntas = [], []
    monkeypatch.setattr(service, "buscar_pieza", lambda i: PIEZA if i == "564056" else None)
    monkeypatch.setattr(service, "enviar_consulta",
                        lambda p, c, confirmado: enviados.append((p.id_referencia_plataforma,
                                                                  c, confirmado)) or "ok")
    monkeypatch.setattr(components, "confirmar",
                        lambda padre, titulo, texto: preguntas.append(texto) or True)

    assert not pantalla.btn_enviar.isEnabled()
    pantalla.id_pieza.setText(" 564056 ")
    pantalla.buscar()
    assert pantalla.pieza is PIEZA
    assert pantalla.tarjeta.titulo.text() == "caja reles / fusibles"
    assert "A-12-3" in pantalla.tarjeta.descripcion.text()
    assert pantalla.estado.text() == "Almacenada"
    assert not pantalla.btn_enviar.isEnabled()  # falta la consulta

    pantalla.consulta.setPlainText("¿Está completa?")
    assert pantalla.btn_enviar.isEnabled()
    pantalla.enviar()
    assert enviados == [("564056", "¿Está completa?", True)]
    assert "Ubicación: A-12-3" in preguntas[0]
    assert pantalla.consulta.toPlainText() == ""
    assert "enviada" in pantalla.info.texto()


def test_pantalla_sin_confirmar_no_envia_y_cambiar_id_borra_la_ficha(pantalla, monkeypatch):
    monkeypatch.setattr(service, "buscar_pieza", lambda i: PIEZA)
    monkeypatch.setattr(service, "enviar_consulta", lambda *a, **k: pytest.fail("enviado"))
    monkeypatch.setattr(components, "confirmar", lambda *a: False)
    pantalla.id_pieza.setText("564056")
    pantalla.buscar()
    pantalla.consulta.setPlainText("x")
    pantalla.enviar()
    pantalla.id_pieza.textEdited.emit("5640")
    assert pantalla.pieza is None and not pantalla.btn_enviar.isEnabled()


def test_pantalla_pieza_no_encontrada(pantalla, monkeypatch):
    def no_hay(i):
        raise service.PiezaNoEncontradaError(f"No hay ninguna pieza con ID {i} en el ERP.")

    monkeypatch.setattr(service, "buscar_pieza", no_hay)
    pantalla.id_pieza.setText("999")
    pantalla.buscar()
    assert pantalla.pieza is None and pantalla.tarjeta.isHidden()
    assert pantalla.info.texto() == "No hay ninguna pieza con ID 999 en el ERP."
