"""Actualización desde GitHub Releases, sin red (httpx.MockTransport)."""

import json

import httpx
import pytest

from vo_tools import actualizador as act

TOKEN = "github_pat_PRUEBA"
URL_ASSET = "https://api.github.com/repos/cunyatt/VOTools-releases/releases/assets/7"


def _release(tag="v1.2.0", nombre=act.NOMBRE_INSTALADOR):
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
    assert ruta.name == ("VOTools_macOS_1.2.0.zip" if act.ES_MACOS else "VOTools_Setup_1.2.0.exe")
    assert ruta.read_bytes() == contenido
    assert progreso[-1] == "100"
    assert len(vistas) == 2
    assert not list(tmp_path.glob("*.part"))


def test_descarga_fallida_no_deja_instalador_a_medias(tmp_path):
    cli = _cliente(lambda _req: httpx.Response(500))
    with pytest.raises(httpx.HTTPStatusError):
        act.descargar(act.NuevaVersion("1.2.0", URL_ASSET), tmp_path, token=TOKEN, cli=cli)
    assert not list(tmp_path.iterdir())


def test_leer_token(tmp_path):
    assert act.leer_token(tmp_path) == ""
    (tmp_path / act.FICHERO_TOKEN).write_text(json.dumps({"token": f" {TOKEN} "}),
                                              encoding="utf-8")
    assert act.leer_token(tmp_path) == TOKEN


def test_token_viaja_en_el_paquete_de_credenciales():
    from vo_tools import credenciales_bundle as cb
    assert act.FICHERO_TOKEN in cb.FICHEROS_COMPARTIDOS


def test_instalador_silencioso_y_reabre_la_app(monkeypatch, tmp_path):
    monkeypatch.setattr(act, "ES_MACOS", False)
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


# --- macOS ------------------------------------------------------------------------

def test_cada_sistema_busca_su_fichero_en_la_release():
    release = {"tag_name": "v9.0.0", "body": "",
               "assets": [{"name": "VOTools_Setup.exe", "url": URL_ASSET + "/win"},
                          {"name": "VOTools_macOS.zip", "url": URL_ASSET + "/mac"}]}
    cli = _cliente(lambda _req: httpx.Response(200, json=release))
    nueva = act.buscar("1.0.0", token=TOKEN, cli=cli)
    assert nueva.url_descarga.endswith("/mac" if act.ES_MACOS else "/win")


def _app_falsa(raiz):
    exe = raiz / "VOTools.app" / "Contents" / "MacOS" / "VOTools"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    return exe


def test_ruta_app_macos_desde_el_ejecutable(tmp_path):
    exe = _app_falsa(tmp_path)
    assert act.ruta_app_macos(str(exe)) == (tmp_path / "VOTools.app").resolve()


def test_ruta_app_macos_rechaza_lo_que_no_se_puede_actualizar(tmp_path):
    with pytest.raises(act.ActualizacionImposible):
        act.ruta_app_macos(str(tmp_path / "python3"))  # código fuente, sin .app
    exe = _app_falsa(tmp_path / "AppTranslocation" / "X")
    with pytest.raises(act.ActualizacionImposible, match="Aplicaciones"):
        act.ruta_app_macos(str(exe))


def test_script_macos_espera_cambia_y_reabre(tmp_path):
    app = tmp_path / "Mis Apps" / "VOTools.app"
    script = act.script_actualizacion_macos(tmp_path / "v.zip", app, 4321)
    assert "kill -0 4321" in script
    assert f"APP='{app}'" in script            # rutas con espacios, entre comillas
    assert 'ditto -x -k "$ZIP" "$TMP"' in script
    assert 'mv "$VIEJO" "$APP"' in script      # si falla, vuelve el de antes
    assert script.rstrip().endswith('open "$APP"')
    # El cambio solo se hace con la app cerrada y el zip ya descomprimido.
    assert script.index("kill -0") < script.index("ditto") < script.index('mv "$APP"')


def test_lanzar_en_macos_deja_el_script_y_lo_arranca_aparte(monkeypatch, tmp_path):
    exe = _app_falsa(tmp_path)
    monkeypatch.setattr(act, "ES_MACOS", True)
    monkeypatch.setattr(act.sys, "executable", str(exe))
    lanzados = []
    monkeypatch.setattr(act.subprocess, "Popen", lambda args, **kw: lanzados.append((args, kw)))
    act.lanzar_instalador(tmp_path / "VOTools_macOS_1.2.0.zip")
    args, kw = lanzados[0]
    assert args[0] == "/bin/bash" and args[1].endswith(".sh")
    assert kw["start_new_session"] is True
    assert "VOTools.app" in (tmp_path / "VOTools_macOS_1.2.0.sh").read_text(encoding="utf-8")


def test_launcher_avisa_si_no_se_puede_instalar_y_no_se_cierra(qapp, monkeypatch, tmp_path):
    from vo_tools import launcher
    avisos, cerrada = [], []
    monkeypatch.setattr(launcher, "confirmar", lambda *a, **k: True)
    monkeypatch.setattr(launcher, "avisar", lambda *a, **k: avisos.append(a[2]))

    def hilo(fn, *a, on_ok=None, **k):
        on_ok(tmp_path / "VOTools_macOS_1.2.0.zip")

    def imposible(_ruta):
        raise act.ActualizacionImposible("Arrastra VOTools a la carpeta Aplicaciones")

    monkeypatch.setattr(launcher, "run_in_thread", hilo)
    monkeypatch.setattr(launcher.actualizador, "lanzar_instalador", imposible)
    monkeypatch.setattr(launcher.QApplication.instance(), "quit", lambda: cerrada.append(1))
    win = launcher.MainWindow()
    win._ofrecer_actualizacion(act.NuevaVersion("9.0.0", URL_ASSET), manual=True)
    assert "Aplicaciones" in avisos[0] and not cerrada
