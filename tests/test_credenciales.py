"""Contraseñas desde el avatar. Siempre sobre una carpeta temporal: nunca se
tocan las credenciales reales del PC."""

import json

import pytest

from vo_tools import credenciales as cr
from vo_tools import credenciales_bundle as cb


@pytest.fixture
def carpeta(tmp_path, monkeypatch):
    monkeypatch.setattr(cr, "appdata_dir", lambda: tmp_path)
    return tmp_path


def _escribir(carpeta, nombre, datos):
    (carpeta / nombre).write_text(json.dumps(datos), encoding="utf-8-sig")  # con BOM, como PS


def test_cuentas_son_las_del_paquete_y_el_login_personal():
    ficheros = {c.fichero for c in cr.CUENTAS}
    # respond.io: en «Contraseñas…» pero NUNCA en el paquete (cada PC a mano, 07/11/2026).
    solo_este_pc = {"cred_respondio.json"}
    assert ficheros == ((set(cb.FICHEROS_COMPARTIDOS) - {"cred_actualizaciones.json"})
                        | {"cred.json"} | solo_este_pc)
    assert not solo_este_pc & set(cb.FICHEROS_COMPARTIDOS)
    assert [c.key for c in cr.CUENTAS if c.personal] == ["crm"]


def test_contrasena_en_blanco_conserva_la_anterior(carpeta):
    cuenta = cr.buscar("ovoko")
    _escribir(carpeta, "cred_ovoko.json", {"username": "a", "password": "vieja",
                                           "user_token": "T1", "extra": 1})
    datos = cr.guardar(cuenta, {"username": " nuevo ", "password": "", "user_token": "T2"})
    assert datos == {"username": "nuevo", "password": "vieja", "user_token": "T2", "extra": 1}
    crudo = (carpeta / "cred_ovoko.json").read_bytes()
    assert not crudo.startswith(b"\xef\xbb\xbf")  # sin BOM, como los .bat
    assert json.loads(crudo) == datos


def test_guardar_borra_la_sesion_de_la_plataforma(carpeta):
    (carpeta / "ecooparts_session.json").write_text("{}", encoding="utf-8")
    cr.guardar(cr.buscar("ecooparts"), {"username": "u", "password": "p"})
    assert not (carpeta / "ecooparts_session.json").exists()


def test_crm_exige_usuario_y_contrasena(carpeta):
    with pytest.raises(ValueError, match="Contraseña"):
        cr.guardar(cr.buscar("crm"), {"username": "marc", "password": ""})
    assert not (carpeta / "cred.json").exists()


def test_dialogo_guarda_una_plataforma(qapp, carpeta):
    from vo_tools.credenciales_dialogo import DialogoCredenciales
    _escribir(carpeta, "cred_francecasse.json", {"email": "a@b.c", "password": "vieja"})
    d = DialogoCredenciales(inicial="francecasse")
    assert d.campos["email"].text() == "a@b.c"
    assert d.campos["password"].text() == ""  # nunca se enseña la guardada
    d.campos["password"].setText("nueva")
    d.guardar()
    assert cr.leer(cr.buscar("francecasse")) == {"email": "a@b.c", "password": "nueva"}
    assert "guardado" in d.aviso.texto()


def test_dialogo_crm_valida_antes_de_guardar(qapp, carpeta, monkeypatch):
    from vo_tools import credenciales_dialogo as cd
    validados, cambiados = [], []

    def run_sync(fn, *a, on_ok=None, on_error=None, **k):
        try:
            r = fn(*a)
        except Exception as e:  # noqa: BLE001
            on_error(e)
        else:
            on_ok(r)

    monkeypatch.setattr(cd, "run_in_thread", run_sync)

    def validar(usuario, contrasena):
        validados.append((usuario, contrasena))
        if contrasena != "buena":
            raise RuntimeError("Usuario o contraseña incorrectos.")
        return "vo"

    monkeypatch.setattr(cd, "validar_credenciales", validar)
    d = cd.DialogoCredenciales(inicial="crm")
    d.crm_cambiado.connect(cambiados.append)
    d.campos["username"].setText("marc")
    d.campos["password"].setText("mala")
    d.guardar()
    assert not (carpeta / "cred.json").exists()  # no se guarda si Keycloak dice que no
    assert "incorrectos" in d.aviso.texto()
    d.campos["password"].setText("buena")
    d.guardar()
    assert cr.leer(cr.buscar("crm")) == {"username": "marc", "password": "buena"}
    assert cambiados == ["marc"]
    assert validados == [("marc", "mala"), ("marc", "buena")]


def test_menu_del_avatar_tiene_contrasenas(qapp):
    from vo_tools.launcher import MainWindow
    win = MainWindow()
    assert "Contraseñas…" in [a.text() for a in win.menu_perfil.actions()]
    win._al_cambiar_usuario_crm("adonis")
    assert win.perfil.nombre.text() == "adonis" and win.perfil.avatar.text() == "A"
