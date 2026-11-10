"""Archivos por WhatsApp con enlace temporal de Google Drive. Sin red."""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from recomotor_conectors.chats import drive as dr
from recomotor_conectors.chats import respondio as cr
from recomotor_conectors.chats.errores import ChatConectorError, SinCredencialesChatError
from recomotor_conectors.chats.modelo import SALIENTE, Conversacion
from recomotor_conectors.correo import gmail

T0 = datetime(2026, 11, 7, 10, 0, tzinfo=timezone.utc)
URL = "https://drive.usercontent.google.com/download?id={}&export=download"


class SesionFalsa:
    def token(self, cli):
        return "acc-google"


@pytest.fixture(autouse=True)
def _aislado(monkeypatch, tmp_path):
    from recomotor_conectors.chats import medios, traduccion
    for m in (gmail, dr, medios, traduccion):
        monkeypatch.setattr(m, "appdata_dir", lambda: tmp_path)


def _drive_handler(vistos, permiso=200):
    def handler(req):
        assert req.headers["Authorization"] == "Bearer acc-google"
        vistos.append((req.method, req.url.path, dict(req.url.params), req.content))
        if req.url.path == "/upload/drive/v3/files":
            return httpx.Response(200, json={"id": "FID1"})
        if req.url.path.endswith("/permissions"):
            return httpx.Response(permiso, json={"id": "anyoneWithLink"})
        if req.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_subir_comparte_y_da_el_enlace_directo(tmp_path):
    foto = tmp_path / "pieza.jpg"
    foto.write_bytes(b"\xff\xd8JPG")
    vistos = []
    d = dr.DriveTemporal(SesionFalsa(), registro=tmp_path / "reg.json")
    with _drive_handler(vistos) as cli:
        url = d.subir(cli, foto, "image/jpeg")
    # Imagen: el servidor de imágenes de Google (la web de respond.io la puede pintar).
    assert url == "https://lh3.googleusercontent.com/d/FID1"
    subida, permiso = vistos
    assert subida[2] == {"uploadType": "multipart", "fields": "id"}
    assert b"Content-Type: image/jpeg" in subida[3] and b"\xff\xd8JPG" in subida[3]
    assert b"pieza.jpg" in subida[3]
    assert permiso[1] == "/drive/v3/files/FID1/permissions"
    assert json.loads(permiso[3]) == {"role": "reader", "type": "anyone"}
    assert json.loads((tmp_path / "reg.json").read_text())["pendientes"][0]["id"] == "FID1"


def test_video_y_pdf_usan_la_descarga_directa(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"v")
    d = dr.DriveTemporal(SesionFalsa(), registro=tmp_path / "reg.json")
    with _drive_handler([]) as cli:
        assert d.subir(cli, video, "video/mp4") == URL.format("FID1")


def test_si_workspace_no_deja_compartir_se_explica(tmp_path):
    foto = tmp_path / "a.jpg"
    foto.write_bytes(b"x")
    d = dr.DriveTemporal(SesionFalsa(), registro=tmp_path / "reg.json")
    with _drive_handler([], permiso=403) as cli, pytest.raises(ChatConectorError,
                                                               match="Workspace"):
        d.subir(cli, foto, "image/jpeg")
    # Queda apuntado para borrarlo igualmente.
    assert json.loads((tmp_path / "reg.json").read_text())["pendientes"]


def test_limpiar_borra_lo_de_mas_de_2_horas(tmp_path):
    reg = tmp_path / "reg.json"
    reg.write_text(json.dumps({"pendientes": [
        {"id": "viejo", "subido": (T0 - timedelta(hours=2, minutes=1)).isoformat()},
        {"id": "nuevo", "subido": (T0 - timedelta(hours=1, minutes=59)).isoformat()}]}))
    vistos = []
    with _drive_handler(vistos) as cli:
        assert dr.DriveTemporal(SesionFalsa(), registro=reg).limpiar(cli, ahora=T0) == 1
    assert [(m, p) for m, p, _q, _c in vistos] == [("DELETE", "/drive/v3/files/viejo")]
    assert [x["id"] for x in json.loads(reg.read_text())["pendientes"]] == ["nuevo"]


def test_permiso_de_drive_en_la_autorizacion(tmp_path):
    assert gmail.SCOPE_DRIVE in gmail.SCOPE and gmail.SCOPE_GMAIL in gmail.SCOPE
    assert not gmail.tiene_permiso_drive()
    (tmp_path / gmail.FICHERO_TOKEN).write_text(json.dumps(
        {"refresh_token": "r", "scope": gmail.SCOPE_GMAIL}))     # autorización antigua
    assert not gmail.tiene_permiso_drive()
    with pytest.raises(SinCredencialesChatError, match="Conectar Gmail"):
        dr.DriveTemporal()
    (tmp_path / gmail.FICHERO_TOKEN).write_text(json.dumps(
        {"refresh_token": "r", "scope": gmail.SCOPE}))
    assert gmail.tiene_permiso_drive()


class DriveFalso:
    def __init__(self, falla=False):
        self.subidos, self.falla = [], falla

    def subir(self, cli, ruta, mime):
        if self.falla:
            raise ChatConectorError("Google Drive: no se ha podido subir")
        self.subidos.append((ruta.name, mime))
        return URL.format(ruta.stem)


def _rio_cli(vistos):
    def handler(req):
        if req.url.path.endswith("/channels"):   # ventana de 24 h abierta
            hace = datetime.now(timezone.utc) - timedelta(hours=1)
            return httpx.Response(200, json={"items": [
                {"id": 1, "lastIncomingMessageTime": int(hace.timestamp())}]})
        vistos.append((req.url.path, json.loads(req.content)))
        return httpx.Response(200, json={"messageId": len(vistos)})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_respondio_envia_texto_y_un_mensaje_por_archivo(tmp_path):
    foto, video = tmp_path / "foto.jpg", tmp_path / "clip.mp4"
    foto.write_bytes(b"x")
    video.write_bytes(b"y")
    drive = DriveFalso()
    vistos = []
    con = cr.ConectorRespondio(("tok", "224963"), alojamiento=drive)
    conv = Conversacion("respondio", "560076424", "Marc")
    with _rio_cli(vistos) as cli:
        m = con.responder(cli, conv, "Te mando fotos", [foto, video])
    assert drive.subidos == [("foto.jpg", "image/jpeg"), ("clip.mp4", "video/mp4")]
    assert [b["message"] for _p, b in vistos] == [
        {"type": "text", "text": "Te mando fotos"},
        {"type": "attachment", "attachment": {"type": "image", "url": URL.format("foto")}},
        {"type": "attachment", "attachment": {"type": "video", "url": URL.format("clip")}}]
    assert all(p == "/v2/contact/id:560076424/message" for p, _b in vistos)
    assert m.direccion == SALIENTE and [a.tipo for a in m.adjuntos] == ["imagen", "video"]
    assert m.adjuntos[0].local == str(foto)


def test_respondio_solo_archivo_y_validaciones(tmp_path):
    pdf = tmp_path / "factura.pdf"
    pdf.write_bytes(b"%PDF")
    exe = tmp_path / "virus.exe"
    exe.write_bytes(b"MZ")
    grande = tmp_path / "grande.mp4"
    grande.write_bytes(b"0" * (cr.MAX_BYTES_ADJUNTO + 1))
    conv = Conversacion("respondio", "1", "Marc")
    vistos = []
    with _rio_cli(vistos) as cli:
        cr.ConectorRespondio(("tok", "e"), alojamiento=DriveFalso()).responder(
            cli, conv, "", [pdf])
        assert [b["message"]["attachment"]["type"] for _p, b in vistos] == ["file"]
        for malo, frase in ((exe, "no admite"), (grande, "16 MB")):
            with pytest.raises(ValueError, match=frase):
                cr.ConectorRespondio(("tok", "e"), alojamiento=DriveFalso()).responder(
                    cli, conv, "hola", [malo])
        # Si la subida falla no sale nada, ni el texto.
        n = len(vistos)
        with pytest.raises(ChatConectorError):
            cr.ConectorRespondio(("tok", "e"), alojamiento=DriveFalso(falla=True)).responder(
                cli, conv, "hola", [pdf])
        assert len(vistos) == n


def test_admite_adjuntos_whatsapp_depende_de_drive(tmp_path):
    from vo_tools.chats import service
    conv = Conversacion("respondio", "1", "Marc", extra={"ultimo_entrante": datetime.now(timezone.utc).isoformat()})
    assert not service.admite_adjuntos(conv)
    (tmp_path / gmail.FICHERO_CLIENTE).write_text(json.dumps(
        {"client_id": "c", "client_secret": "s"}))
    (tmp_path / gmail.FICHERO_TOKEN).write_text(json.dumps(
        {"refresh_token": "r", "scope": gmail.SCOPE}))
    assert service.admite_adjuntos(conv)
    assert service.admite_adjuntos(Conversacion("ebay", "a|1", "a"))
    conv.extra["ultimo_entrante"] = (datetime.now(timezone.utc)
                                     - timedelta(hours=25)).isoformat()
    assert not service.admite_adjuntos(conv)          # ventana de 24 h cerrada
