"""Actualización desde GitHub Releases, sin red (httpx.MockTransport)."""

import json

import httpx
import pytest

from vo_tools import actualizador as act

TOKEN = "github_pat_PRUEBA"
URL_ASSET = "https://api.github.com/repos/cunyatt/VOTools-releases/releases/assets/7"


def _release(tag="v1.2.0", nombre="VOTools_Setup.exe"):
    return {"tag_name": tag, "body": "Arreglos varios",
            "assets": [{"name": nombre, "url": URL_ASSET}]}


def _cliente(manejador):
    return httpx.Client(transport=httpx.MockTransport(manejador))


def test_version_tupla_compara_como_numeros():
    assert act.version_tupla("v1.10.0") > act.version_tupla("1.9.3")
    assert act.version_tupla("1.0") == (1, 0)
    assert act.version_tupla("v2.0.0-beta") == (2, 0, 0)


def test_sin_token_no_consulta_nada():
    def manejador(_req):
        pytest.fail("no debía llamar a GitHub")
    assert act.buscar("1.0.0", token="", cli=_cliente(manejador)) is None


def test_encuentra_version_nueva_con_token_y_cabeceras():
    vistas = []

    def manejador(req):
        vistas.append(req)
        return httpx.Response(200, json=_release())

    nueva = act.buscar("1.0.0", token=TOKEN, cli=_cliente(manejador))
    assert nueva == act.NuevaVersion("1.2.0", URL_ASSET, "Arreglos varios")
    assert vistas[0].url.path == "/repos/cunyatt/VOTools-releases/releases/latest"
    assert vistas[0].headers["Authorization"] == f"Bearer {TOKEN}"


@pytest.mark.parametrize("release", [_release("v1.0.0"), _release("v0.9.0"),
                                     _release("v2.0.0", nombre="otro.zip")])
def test_misma_version_antigua_o_sin_instalador_no_ofrece_nada(release):
    cli = _cliente(lambda _req: httpx.Response(200, json=release))
    assert act.buscar("1.0.0", token=TOKEN, cli=cli) is None


def test_sin_releases_todavia_no_es_error():
    cli = _cliente(lambda _req: httpx.Response(404, json={"message": "Not Found"}))
    assert act.buscar("1.0.0", token=TOKEN, cli=cli) is None


def test_token_caducado_es_error():
    cli = _cliente(lambda _req: httpx.Response(401, json={"message": "Bad credentials"}))
    with pytest.raises(httpx.HTTPStatusError):
        act.buscar("1.0.0", token=TOKEN, cli=cli)


def test_descarga_sigue_la_redireccion_sin_enviar_el_token_fuera(tmp_path):
    contenido = b"MZ" + b"x" * 5000
    vistas = []

    def manejador(req):
        vistas.append(req)
        if req.url.host == "api.github.com":
            assert req.headers["Accept"] == "application/octet-stream"
            return httpx.Response(302, headers={"Location": "https://objects.githubusercontent.com/f"})
        assert "Authorization" not in req.headers
        return httpx.Response(200, content=contenido,
                              headers={"Content-Length": str(len(contenido))})

    progreso = []
    ruta = act.descargar(act.NuevaVersion("1.2.0", URL_ASSET), tmp_path, token=TOKEN,
                         cli=_cliente(manejador), progreso=progreso.append)
    assert ruta.name == "VOTools_Setup_1.2.0.exe"
    assert ruta.read_bytes() == contenido
    assert progreso[-1] == "100"
    assert len(vistas) == 2
    assert not list(tmp_path.glob("*.part"))


def test_descarga_fallida_no_deja_instalador_a_medias(tmp_path):
    cli = _cliente(lambda _req: httpx.Response(500))
    with pytest.raises(httpx.HTTPStatusError):
        act.descargar(act.NuevaVersion("1.2.0", URL_ASSET), tmp_path, token=TOKEN, cli=cli)
    assert not (tmp_path / "VOTools_Setup_1.2.0.exe").exists()


def test_leer_token(tmp_path):
    assert act.leer_token(tmp_path) == ""
    (tmp_path / act.FICHERO_TOKEN).write_text(json.dumps({"token": f" {TOKEN} "}),
                                              encoding="utf-8")
    assert act.leer_token(tmp_path) == TOKEN


def test_token_viaja_en_el_paquete_de_credenciales():
    from vo_tools import credenciales_bundle as cb
    assert act.FICHERO_TOKEN in cb.FICHEROS_COMPARTIDOS


def test_instalador_silencioso_y_reabre_la_app(monkeypatch, tmp_path):
    lanzados = []
    monkeypatch.setattr(act.subprocess, "Popen", lambda args, **kw: lanzados.append(args))
    act.lanzar_instalador(tmp_path / "VOTools_Setup_1.2.0.exe")
    assert "/SILENT" in lanzados[0] and "/CLOSEAPPLICATIONS" in lanzados[0]

    from pathlib import Path
    iss = (Path(__file__).resolve().parent.parent / "VOTools.iss").read_text(encoding="utf-8")
    assert "Check: WizardSilent" in iss


def test_menu_perfil_ofrece_buscar_actualizaciones(qapp, monkeypatch):
    from vo_tools import launcher
    avisos = []
    monkeypatch.setattr(launcher, "avisar", lambda *a, **k: avisos.append(a[2]))
    monkeypatch.setattr(launcher, "run_in_thread",
                        lambda fn, *a, on_ok=None, **k: on_ok(None))
    monkeypatch.setattr(launcher.actualizador, "leer_token", lambda: TOKEN)

    win = launcher.MainWindow()
    accion = next(a for a in win.menu_perfil.actions() if a.text() == "Buscar actualizaciones")
    accion.trigger()
    assert "última versión" in avisos[0]
