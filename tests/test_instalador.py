"""Instalador: paquete cifrado de credenciales, login del primer arranque y
coherencia de la receta (versión, spec, icono). Sin red."""

import json
import re
from pathlib import Path

import httpx
import pytest

import src.crm.vo_client as vc
from vo_tools import __version__, credenciales_bundle as cb, login_crm

RAIZ = Path(__file__).resolve().parent.parent


# --- Paquete de credenciales ----------------------------------------------------

@pytest.fixture
def dirs(tmp_path):
    origen, destino = tmp_path / "origen", tmp_path / "destino"
    origen.mkdir()
    destino.mkdir()
    (origen / "cred_opisto.json").write_text('{"username": "u", "password": "p"}', encoding="utf-8")
    (origen / "cred_pro.json").write_text('{"token": "t"}', encoding="utf-8")
    (origen / "cred.json").write_text('{"username": "personal"}', encoding="utf-8")
    return origen, destino, tmp_path / "credenciales.bin"


def test_empaquetar_solo_compartidas_y_cifrado(dirs):
    origen, _, paquete = dirs
    assert cb.empaquetar(origen, paquete) == ["cred_opisto.json", "cred_pro.json"]
    crudo = paquete.read_bytes()
    assert crudo.startswith(b"VOT1") and b"password" not in crudo
    assert "cred.json" not in cb.leer(paquete)["ficheros"]


def test_restaurar_copia_solo_lo_que_falta(dirs):
    origen, destino, paquete = dirs
    cb.empaquetar(origen, paquete, ficheros=("cred_opisto.json", "cred_pro.json"))
    (destino / "cred_opisto.json").write_text("PROPIO", encoding="utf-8")
    (destino / cb._MARCA).write_text("9999", encoding="utf-8")  # ya restaurado uno más nuevo
    assert cb.restaurar(paquete, destino) == ["cred_pro.json"]
    assert (destino / "cred_opisto.json").read_text(encoding="utf-8") == "PROPIO"


def test_restaurar_paquete_mas_nuevo_sobrescribe_y_apunta_version(dirs):
    origen, destino, paquete = dirs
    cb.empaquetar(origen, paquete, ficheros=("cred_opisto.json", "cred_pro.json"))
    (destino / "cred_opisto.json").write_text("VIEJO", encoding="utf-8")
    assert cb.restaurar(paquete, destino) == ["cred_opisto.json", "cred_pro.json"]
    assert "password" in (destino / "cred_opisto.json").read_text(encoding="utf-8")
    assert (destino / cb._MARCA).read_text(encoding="utf-8") == cb.leer(paquete)["version"]
    # Segunda vez: misma versión, nada que copiar.
    assert cb.restaurar(paquete, destino) == []


def test_restaurar_nunca_escribe_el_login_personal(dirs):
    _, destino, paquete = dirs
    contenido = {"version": "2026-11-03", "ficheros": {"cred.json": "{}", "cred_ovoko.json": "{}"}}
    paquete.write_bytes(cb._cifrar(json.dumps(contenido).encode()))
    assert cb.restaurar(paquete, destino) == ["cred_ovoko.json"]
    assert not (destino / "cred.json").exists()


def test_paquete_danado_o_ajeno_da_error_claro(dirs):
    origen, destino, paquete = dirs
    cb.empaquetar(origen, paquete)
    datos = bytearray(paquete.read_bytes())
    datos[-1] ^= 0xFF
    paquete.write_bytes(bytes(datos))
    with pytest.raises(cb.PaqueteCredencialesError, match="dañado"):
        cb.restaurar(paquete, destino)
    paquete.write_bytes(b"otra cosa")
    with pytest.raises(cb.PaqueteCredencialesError, match="no es de VOTools"):
        cb.leer(paquete)


def test_las_que_faltan_van_vacias_y_no_pisan_las_del_companero(dirs):
    """Usuario 08/11/2026: si al PC que compila le falta alguna, va con los campos
    vacíos (para rellenarla en «Contraseñas…»), sin pisar la que ya tenga otro PC."""
    origen, destino, paquete = dirs
    assert cb.empaquetar(origen, paquete) == ["cred_opisto.json", "cred_pro.json"]
    contenido = cb.leer(paquete)
    assert "cred_recambiofacil.json" in contenido["vacios"]
    assert json.loads(contenido["ficheros"]["cred_recambiofacil.json"]) == {
        "email": "", "password": ""}
    assert "cred_actualizaciones.json" not in contenido["ficheros"]   # sin cuenta: no va
    (destino / "cred_recambiofacil.json").write_text('{"email": "yo@x.com"}', encoding="utf-8")
    copiados = cb.restaurar(paquete, destino)                 # paquete más nuevo
    assert "cred_recambiofacil.json" not in copiados and "cred_ovoko_web.json" in copiados
    assert "yo@x.com" in (destino / "cred_recambiofacil.json").read_text(encoding="utf-8")
    assert json.loads((destino / "cred_ovoko_web.json").read_text(encoding="utf-8")) == {
        k: "" for k in json.loads((destino / "cred_ovoko_web.json").read_text(encoding="utf-8"))}


def test_sin_paquete_no_hace_nada(tmp_path):
    assert cb.restaurar(tmp_path / "no_existe.bin", tmp_path) == []


def test_las_compartidas_son_las_de_los_clientes():
    """Si un cliente cambia el nombre de su fichero de credenciales, el paquete
    tiene que cambiar también."""
    import recomotor_conectors.marketplaces.ecooparts.client as ec
    import recomotor_conectors.marketplaces.francecasse.client as fc
    import recomotor_conectors.marketplaces.opisto.client as oc
    import src.marketplaces.ovoko.client as ov
    import src.marketplaces.pro.client as pro
    import src.marketplaces.ricambipro.client as rp
    import src.mensajeria.telegram as tg
    from recomotor_conectors.correo import gmail
    from vo_tools import actualizador
    nombres = {m._cred_path().name for m in (ec, fc, oc, ov, pro, rp)}
    import recomotor_conectors.marketplaces.ebay.client as ebay
    from recomotor_conectors.chats import ovoko as ovoko_chat
    from recomotor_conectors.chats import recambiofacil as rf_chat
    from recomotor_conectors.chats import traduccion
    assert nombres | {actualizador.FICHERO_TOKEN, tg.FICHERO, gmail.FICHERO_CLIENTE,
                       ebay.FICHERO, traduccion.FICHERO,
                       ovoko_chat.FICHERO_CRED, rf_chat.FICHERO_CRED} == set(
                           cb.FICHEROS_COMPARTIDOS)
    assert vc._cred_path().name not in cb.FICHEROS_COMPARTIDOS


# --- Login del CRM ----------------------------------------------------------------

def _cliente(respuestas):
    """httpx.Client falso: responde por client_id."""
    def manejar(request):
        cid = dict(httpx.QueryParams(request.content.decode()))["client_id"]
        codigo = respuestas[cid]
        return httpx.Response(codigo, json={"access_token": "T"} if codigo == 200 else {})
    return httpx.Client(transport=httpx.MockTransport(manejar))


def test_validar_prueba_vo_y_luego_crm():
    assert login_crm.validar_credenciales("u", "p", _cliente({"vo": 401, "crm": 200})) == "crm"


def test_validar_rechaza_credenciales_incorrectas():
    with pytest.raises(login_crm.CredencialesInvalidasError):
        login_crm.validar_credenciales("u", "mal", _cliente({"vo": 401, "crm": 401}))


def test_guardar_mismo_formato_que_el_script_y_borra_cache(tmp_path, monkeypatch):
    cred, cache = tmp_path / "cred.json", tmp_path / "vo_facturas_token_cache.json"
    cache.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(vc, "_cred_path", lambda: cred)
    monkeypatch.setattr(vc, "_token_cache_path", lambda: cache)
    login_crm.guardar_credenciales("ana@recomotor.com", "secreta")
    assert json.loads(cred.read_bytes()) == {"username": "ana@recomotor.com", "password": "secreta"}
    assert not cred.read_bytes().startswith(b"\xef\xbb\xbf")  # sin BOM, como el .ps1
    assert not cache.exists()
    assert vc.cargar_credenciales().username == "ana@recomotor.com"
    assert login_crm.necesita_login() is False


def test_necesita_login_si_no_hay_cred(tmp_path, monkeypatch):
    monkeypatch.setattr(vc, "_cred_path", lambda: tmp_path / "cred.json")
    assert login_crm.necesita_login() is True


def test_dialogo_login_valida_y_guarda(qapp, monkeypatch):
    guardados = []

    def run_sync(fn, *args, on_ok=None, on_error=None, **kw):
        try:
            r = fn(*args)
        except Exception as e:  # noqa: BLE001
            on_error(e)
        else:
            on_ok(r)

    monkeypatch.setattr(login_crm, "run_in_thread", run_sync)
    monkeypatch.setattr(login_crm, "guardar_credenciales", lambda u, p: guardados.append(u))
    d = login_crm.DialogoLogin()

    d.entrar()  # vacío: no valida
    assert "Escribe" in d.aviso.texto() and not guardados

    def rechaza(u, p):
        raise login_crm.CredencialesInvalidasError("Usuario o contraseña incorrectos")

    monkeypatch.setattr(login_crm, "validar_credenciales", rechaza)
    d.usuario.setText("ana@recomotor.com")
    d.contrasena.setText("mal")
    d.entrar()
    assert "incorrectos" in d.aviso.texto() and d.contrasena.text() == "" and not guardados

    monkeypatch.setattr(login_crm, "validar_credenciales", lambda u, p: "vo")
    d.contrasena.setText("buena")
    d.entrar()
    assert guardados == ["ana@recomotor.com"]
    assert d.result() == login_crm.DialogoLogin.DialogCode.Accepted


# --- Receta del instalador ------------------------------------------------------------

def test_version_igual_en_app_e_instalador():
    iss = (RAIZ / "VOTools.iss").read_text(encoding="utf-8")
    assert re.search(r'#define AppVersion "([^"]+)"', iss).group(1) == __version__


def test_receta_apunta_a_ficheros_que_existen():
    spec = (RAIZ / "VOTools.spec").read_text(encoding="utf-8")
    assert "lanzar_votools.py" in spec and (RAIZ / "lanzar_votools.py").is_file()
    assert (RAIZ / "assets" / "votools.ico").is_file()
    assert (RAIZ / "assets" / "votools.icns").is_file()   # icono del .app de macOS
    assert "BUNDLE(" in spec and "VOTools.app" in spec


def test_scripts_de_macos_son_ejecutables_y_con_lf():
    import subprocess
    for nombre in ("Instalar_macOS.command", "Iniciar_App.command", "COMPILAR_APP_macOS.command"):
        ruta = RAIZ / nombre
        assert ruta.read_bytes().startswith(b"#!/bin/bash\n") and b"\r\n" not in ruta.read_bytes()
        modo = subprocess.run(["git", "ls-files", "-s", nombre], cwd=RAIZ, capture_output=True,
                              text=True).stdout.split(" ")[0]
        assert modo in ("", "100755"), f"{nombre} sin permiso de ejecución en git"
    assert "dist\\VOTools\\*" in (RAIZ / "VOTools.iss").read_text(encoding="utf-8")


def test_instalador_espera_a_que_votools_se_cierre():
    """La actualización silenciosa abortaba sin avisar si VOTools aún tenía ficheros de
    _internal abiertos (1.7.0 -> 2.1.1, 08/11/2026): esperar/cerrar y dejar registro."""
    iss = (RAIZ / "VOTools.iss").read_text(encoding="utf-8")
    assert "SetupLogging=yes" in iss
    assert "function PrepareToInstall(" in iss and "EsperarVOToolsCerrado(" in iss
    assert "Stop-Process" in iss


def test_el_paquete_no_se_sube_al_repo():
    ignorados = (RAIZ / ".gitignore").read_text(encoding="utf-8")
    for patron in ("assets/credenciales.bin", "dist/", "build/", "Output/"):
        assert patron in ignorados
