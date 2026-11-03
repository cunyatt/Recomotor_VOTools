"""Módulo Neryus / UWP: lógica (service.py) y pantalla (widget.py), sin red."""

import contextlib
import inspect

import pytest

import src.marketplaces.pro.client as pro
from vo_tools.neryus_uwp import service
from vo_tools.neryus_uwp import widget as wmod
from vo_tools.neryus_uwp.models import ClasifPro


def _clasifs():
    return [
        ClasifPro("1001", "Neryus", mode="neryus"),
        ClasifPro("1002", "UWP", mode="uwp", transportista_nombre="Fedex",
                  tracking="2541704930", trans_value="34 / FEDEX"),
        ClasifPro("1003", "UWP", mode="avisar", aviso="sense tracking a Almacén"),
        ClasifPro("1004", "Neryus", mode="fallo", error="Almacén: timeout"),
    ]


@pytest.fixture
def pro_falso(monkeypatch):
    """PRO simulado: registra cada escritura y lo que se audita."""
    llamadas = {"neryus": [], "uwp": [], "verificar": [], "audit": []}
    verificados = {"1001": True, "1002": False}

    monkeypatch.setattr(pro, "cargar_credenciales_pro", lambda: "TOKEN")
    monkeypatch.setattr(pro, "make_client", lambda *a, **k: contextlib.nullcontext(None))
    monkeypatch.setattr(pro, "marcar_enviado_neryus",
                        lambda t, c, pid, dry_run=False: llamadas["neryus"].append((pid, dry_run)))
    monkeypatch.setattr(pro, "marcar_enviado_uwp",
                        lambda t, c, pid, nom, trk, trans_value=None, dry_run=False:
                        llamadas["uwp"].append((pid, trk, trans_value, dry_run)))

    def verificar(t, c, pid):
        llamadas["verificar"].append(pid)
        return verificados[pid]

    monkeypatch.setattr(pro, "verificar_enviado", verificar)
    monkeypatch.setattr(service.fp, "_audit_log", llamadas["audit"].append)
    return llamadas


# --- service.clasificar_pendientes ------------------------------------------

def test_clasificar_reutiliza_decidir_pid_y_aisla_fallos(monkeypatch):
    filas = [pro.PedidoProPendiente("1001", "Neryus"), pro.PedidoProPendiente("1002", "UWP")]
    monkeypatch.setattr(pro, "cargar_credenciales_pro", lambda: "TOKEN")
    monkeypatch.setattr(pro, "make_client", lambda *a, **k: contextlib.nullcontext(None))
    monkeypatch.setattr(pro, "listar_pendientes_embalado", lambda t, c: filas)
    monkeypatch.setattr(service.vc, "SesionVO", lambda: None)

    def decidir(sesion, cli_vo, token, cli_pro, fila):
        if fila.pid == "1002":
            raise RuntimeError("caído")
        return ClasifPro(fila.pid, fila.plataforma, mode="neryus")

    monkeypatch.setattr(service.fp, "_decidir_pid", decidir)
    progreso = []
    res = service.clasificar_pendientes(progreso.append)
    assert [(c.pid, c.mode) for c in res] == [("1001", "neryus"), ("1002", "fallo")]
    assert "caído" in res[1].error
    assert any("2/2" in p for p in progreso)


def test_clasificar_no_escribe_nunca_en_pro():
    codigo = inspect.getsource(service.clasificar_pendientes)
    assert "marcar_enviado" not in codigo


# --- service.marcar_enviados --------------------------------------------------

def test_marcar_sin_confirmacion_no_toca_pro(pro_falso):
    with pytest.raises(service.ConfirmacionRequeridaError):
        service.marcar_enviados(_clasifs())
    assert not pro_falso["neryus"] and not pro_falso["uwp"]


def test_marcar_confirmado_solo_marcables_verifica_y_audita(pro_falso):
    res = {r.pid: r for r in service.marcar_enviados(_clasifs(), confirmado=True)}
    assert set(res) == {"1001", "1002"}  # "avisar" y "fallo" no se tocan
    assert res["1001"].estado == "OK"
    assert res["1002"].estado == "NO_VERIFICADO"
    assert pro_falso["uwp"] == [("1002", "2541704930", "34 / FEDEX", False)]
    acciones = [(a["accio"], a["pid"], a["resultat"], a["origen"]) for a in pro_falso["audit"]]
    assert acciones == [("marcar_enviado_neryus", "1001", "OK", "app"),
                        ("marcar_enviado_uwp", "1002", "NO_VERIFICAT", "app")]


def test_marcar_error_de_pro_queda_en_resultado(pro_falso, monkeypatch):
    def peta(*a, **k):
        raise pro.ProError("PRO caído")

    monkeypatch.setattr(pro, "marcar_enviado_neryus", peta)
    res = {r.pid: r for r in service.marcar_enviados(_clasifs(), confirmado=True)}
    assert res["1001"].estado == "ERROR" and "PRO caído" in res["1001"].detalle
    assert res["1002"].estado == "NO_VERIFICADO"  # el resto sigue


def test_simulacion_no_verifica_ni_audita(pro_falso):
    res = service.marcar_enviados(_clasifs(), dry_run=True)
    assert {r.estado for r in res} == {"SIMULADO"}
    assert pro_falso["neryus"] == [("1001", True)]
    assert not pro_falso["verificar"] and not pro_falso["audit"]


# --- widget -----------------------------------------------------------------

@pytest.fixture
def pantalla(qapp, monkeypatch):
    """Widget con run_in_thread síncrono y diálogos simulados."""
    lanzadas = []

    def run_sync(fn, *args, on_ok=None, on_error=None, on_progreso=None, **kwargs):
        lanzadas.append((fn, args, kwargs))
        try:
            r = fn(*args, **kwargs)
        except Exception as e:  # noqa: BLE001
            on_error(e)
        else:
            on_ok(r)

    monkeypatch.setattr(wmod, "run_in_thread", run_sync)
    monkeypatch.setattr(wmod, "avisar", lambda *a, **k: None)
    w = wmod.NeryusUwpWidget()
    w.lanzadas = lanzadas
    return w


def test_consultar_pinta_tabla_y_contadores(pantalla, monkeypatch):
    monkeypatch.setattr(service, "clasificar_pendientes", lambda: _clasifs())
    pantalla.consultar()
    assert pantalla.tabla.rowCount() == 4
    assert pantalla.stat_neryus.valor() == "1"
    assert pantalla.stat_uwp.valor() == "1"
    assert pantalla.stat_revisar.valor() == "1"
    assert pantalla.stat_fallos.valor() == "1"
    assert pantalla.btn_marcar.isEnabled()


def test_marcar_sin_confirmar_no_lanza_nada(pantalla, monkeypatch, pro_falso):
    monkeypatch.setattr(service, "clasificar_pendientes", lambda: _clasifs())
    pantalla.consultar()
    monkeypatch.setattr(wmod, "confirmar", lambda *a: False)
    pantalla.marcar()
    assert all(fn is not service.marcar_enviados for fn, _, _ in pantalla.lanzadas)
    assert not pro_falso["neryus"] and not pro_falso["uwp"]


def test_marcar_confirma_cada_lote_por_separado(pantalla, monkeypatch, pro_falso):
    monkeypatch.setattr(service, "clasificar_pendientes", lambda: _clasifs())
    pantalla.consultar()
    titulos = []

    def confirmar(parent, titulo, texto):
        titulos.append(titulo)
        return "NERYUS" in titulo  # sí a Neryus, no a UWP

    monkeypatch.setattr(wmod, "confirmar", confirmar)
    pantalla.marcar()
    assert titulos == ["Lote NERYUS", "Lote UWP/DESGUAZON"]
    fn, args, kwargs = pantalla.lanzadas[-1]
    assert fn is service.marcar_enviados and kwargs["confirmado"] is True
    assert [c.pid for c in args[0]] == ["1001"]
    assert pro_falso["neryus"] == [("1001", False)] and not pro_falso["uwp"]
    assert pantalla.tabla.valor(0, wmod._COL_ESTADO) == "Enviado"
    # Aún queda el lote UWP sin marcar.
    assert pantalla.btn_marcar.isEnabled()


def test_error_de_credenciales_se_muestra_en_pantalla(pantalla, monkeypatch):
    def sin_cred():
        raise pro.SinCredencialesProError("Falta cred_pro.json")

    monkeypatch.setattr(service, "clasificar_pendientes", sin_cred)
    pantalla.consultar()
    assert pantalla.pila.currentWidget() is pantalla.error
    assert "set_Credenciales_Pro.bat" in pantalla.error.texto()
