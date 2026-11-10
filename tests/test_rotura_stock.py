"""Tests unitaris per a la funcionalitat de rotura de stock.

Cap test crida aj_add_producto_devolucion.php ni cap endpoint real.
Tots els tests d'escriptura usen dry_run=True o mocks.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import recomotor_conectors.marketplaces.ecooparts.client as ec
import src.crm.vo_client as vc
from src.flujos.marcar_enviado import (
    AlternativaExistenteError,
    RoturaInconsistentError,
    _decidir_mode_ecooparts,
)

# --- Helpers ----------------------------------------------------------------

FIXTURES = Path(__file__).parent / "fixtures"


def _load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _resp_text(text: str, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code=status,
        headers=[("content-type", "text/plain; charset=utf-8")],
        content=text.encode("utf-8"))


def _resp_html(html: str, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code=status,
        headers=[("content-type", "text/html; charset=utf-8")],
        content=html.encode("utf-8"))


def _resp_json(data, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code=status,
        headers=[("content-type", "application/json")],
        content=json.dumps(data).encode())


class _MockTransport(httpx.BaseTransport):
    def __init__(self, respostes: list[httpx.Response]) -> None:
        self._cua = list(respostes)
        self.peticions: list[httpx.Request] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.peticions.append(request)
        if not self._cua:
            raise RuntimeError(f"Cap resposta mock per a {request.method} {request.url}")
        return self._cua.pop(0)


def _cli_mock(respostes: list[httpx.Response]):
    t = _MockTransport(respostes)
    return httpx.Client(transport=t), t


def _sesion_autenticada() -> ec.SesionEcooparts:
    sesion = object.__new__(ec.SesionEcooparts)
    sesion._username = "test"
    sesion._password = "test"
    sesion._phpsessid = "sess_test"
    sesion._validated = True
    sesion._grid_initialized = True
    sesion._idvend_cache = {}
    return sesion


# --- Tests: _extract_input_value --------------------------------------------

def test_extract_input_value_name_first():
    html = '<input name="idvend" value="88001" />'
    assert ec._extract_input_value(html, "idvend") == "88001"


def test_extract_input_value_value_first():
    html = '<input value="88001" name="idvend" />'
    assert ec._extract_input_value(html, "idvend") == "88001"


def test_extract_input_value_absent():
    html = '<input name="other" value="123" />'
    assert ec._extract_input_value(html, "idvend") == ""


def test_extract_idvend_js_from_fixture():
    import re
    html = (FIXTURES / "cpd_idvend.html").read_text(encoding="utf-8")
    m = re.search(r"var\s+idvend\s*=\s*'([^']+)'", html, re.IGNORECASE)
    assert m is not None
    assert m.group(1) == "88001"


# --- Tests: obtener_piezas_vpe ----------------------------------------------

def test_obtener_piezas_vpe_retorna_dict():
    html = (FIXTURES / "vpe_2peces.html").read_text(encoding="utf-8")
    sesion = _sesion_autenticada()
    cli, _ = _cli_mock([_resp_html(html)])
    vpe = ec.obtener_piezas_vpe(sesion, cli, "67890")
    # Parelles exactes: codi (id_referencia_plataforma) → refprod (id intern)
    assert vpe.piezas == {"725262": "55750092", "831761": "66660001"}
    # No hi ha creuament entre files
    assert vpe.piezas["725262"] == "55750092"
    assert vpe.piezas["831761"] == "66660001"
    assert vpe.idestado == "2"


def test_obtener_piezas_vpe_html_buit():
    sesion = _sesion_autenticada()
    cli, _ = _cli_mock([_resp_html("<html><body></body></html>")])
    vpe = ec.obtener_piezas_vpe(sesion, cli, "67890")
    assert vpe.piezas == {}


def test_obtener_piezas_vpe_error_xarxa():
    sesion = _sesion_autenticada()
    cli, _ = _cli_mock([_resp_html("error", status=500)])
    with pytest.raises(ec.EcoopartsError):
        ec.obtener_piezas_vpe(sesion, cli, "67890")


# --- Tests: obtener_idvend --------------------------------------------------

def test_obtener_idvend_des_de_fixture():
    html = (FIXTURES / "cpd_idvend.html").read_text(encoding="utf-8")
    sesion = _sesion_autenticada()
    cli, _ = _cli_mock([_resp_html(html)])
    idvend = ec.obtener_idvend(sesion, cli, "67890", "10001")
    assert idvend == "88001"


def test_obtener_idvend_cache():
    sesion = _sesion_autenticada()
    sesion._idvend_cache["67890:10001"] = "CACHED"
    cli, t = _cli_mock([])
    idvend = ec.obtener_idvend(sesion, cli, "67890", "10001")
    assert idvend == "CACHED"
    assert len(t.peticions) == 0


def test_obtener_idvend_absent_lanca_error():
    sesion = _sesion_autenticada()
    cli, _ = _cli_mock([_resp_html("<html><body>res</body></html>")])
    with pytest.raises(ec.EcoopartsError, match="idvend"):
        ec.obtener_idvend(sesion, cli, "67890", "10001")


# --- Tests: marcar_rotura_stock ---------------------------------------------

def test_marcar_rotura_stock_dry_run(capsys):
    sesion = _sesion_autenticada()
    cli, t = _cli_mock([])
    ec.marcar_rotura_stock(sesion, cli, "67890", "10001", "88001", dry_run=True)
    assert len(t.peticions) == 0
    out = capsys.readouterr().out
    assert "--dry-run" in out
    assert "88001" in out


def test_marcar_rotura_stock_exit_ok():
    sesion = _sesion_autenticada()
    cli, t = _cli_mock([_resp_text("")])
    ec.marcar_rotura_stock(sesion, cli, "67890", "10001", "88001")
    assert len(t.peticions) == 1
    req = t.peticions[0]
    assert "aj_add_producto_devolucion" in str(req.url)


def test_marcar_rotura_stock_error_body():
    sesion = _sesion_autenticada()
    cli, _ = _cli_mock([_resp_text("ERROR")])
    with pytest.raises(ec.RoturaStockError, match="error"):
        ec.marcar_rotura_stock(sesion, cli, "67890", "10001", "88001")


# --- Tests: marcar_sin_transporte -------------------------------------------

def test_marcar_sin_transporte_dry_run(capsys):
    sesion = _sesion_autenticada()
    cli, t = _cli_mock([])
    ec.marcar_sin_transporte(sesion, cli, "67890", 2, dry_run=True)
    assert len(t.peticions) == 0
    out = capsys.readouterr().out
    assert "--dry-run" in out
    assert "-" in out


def test_marcar_sin_transporte_skip_idempotent():
    """Ja té '-'/'-' → no fa cap crida."""
    sesion = _sesion_autenticada()
    cli, t = _cli_mock([])
    ec.marcar_sin_transporte(sesion, cli, "67890", 2,
                              transportista_actual="-", tracking_actual="-")
    assert len(t.peticions) == 0


def test_marcar_sin_transporte_escriu_guions():
    """Buit o qualsevol valor != '-'/'-' → crida aj_pedidos amb '-'/'-'."""
    sesion = _sesion_autenticada()
    cli, t = _cli_mock([_resp_text("ok")])
    ec.marcar_sin_transporte(sesion, cli, "67890", 2,
                              transportista_actual="", tracking_actual="")
    assert len(t.peticions) == 1
    assert "aj_pedidos" in str(t.peticions[0].url)


# --- Tests: vo_client — obtener_devoluciones --------------------------------

def test_obtener_devoluciones_dvo():
    data = _load_fixture("devoluciones_dvo.json")
    sesion = MagicMock()
    sesion.token.return_value = "tok"
    cli = MagicMock()
    cli.get.return_value = MagicMock(status_code=200, json=lambda: data)
    devs = vc.obtener_devoluciones(sesion, cli, "EP99000000001")
    assert len(devs) == 1
    assert devs[0].numero == "DVO-99002"
    assert len(devs[0].piezas) == 2


def test_obtener_devoluciones_cvo():
    data = _load_fixture("devoluciones_cvo.json")
    sesion = MagicMock()
    sesion.token.return_value = "tok"
    cli = MagicMock()
    cli.get.return_value = MagicMock(status_code=200, json=lambda: data)
    devs = vc.obtener_devoluciones(sesion, cli, "EP99000000001")
    assert devs[0].numero == "CVO-99003"
    assert len(devs[0].piezas) == 1
    assert devs[0].piezas[0].id_referencia_plataforma == "725001"


# --- Tests: vo_client — obtener_incidencias ---------------------------------

def test_obtener_incidencias_fallo_stock():
    data = _load_fixture("incidencias_fallo_stock.json")
    sesion = MagicMock()
    sesion.token.return_value = "tok"
    cli = MagicMock()
    cli.get.return_value = MagicMock(status_code=200, json=lambda: data)
    incs = vc.obtener_incidencias(sesion, cli, "PVO-9990004", 99004)
    assert len(incs) == 1
    assert incs[0].tipo_incidencia_id == 5
    assert len(incs[0].steps) == 2
    # step 42 present però comentario != "Se envia alternativa" → no AlternativaExistenteError
    step_42 = next((s for s in incs[0].steps if s.step_id == 42), None)
    assert step_42 is not None
    assert step_42.comentario.lower() != "se envia alternativa"


def test_obtener_incidencias_filtra_per_venta_id():
    data = _load_fixture("incidencias_fallo_stock.json")
    sesion = MagicMock()
    sesion.token.return_value = "tok"
    cli = MagicMock()
    cli.get.return_value = MagicMock(status_code=200, json=lambda: data)
    # venta_id 0 no coincideix amb 99004
    incs = vc.obtener_incidencias(sesion, cli, "PVO-9990004", 0)
    assert len(incs) == 0


def test_obtener_incidencias_desde_activas():
    """Incidència oberta a data.activas (items buit) — camí real de VO."""
    data = _load_fixture("incidencias_fallo_stock_activas.json")
    sesion = MagicMock()
    sesion.token.return_value = "tok"
    cli = MagicMock()
    cli.get.return_value = MagicMock(status_code=200, json=lambda: data)
    incs = vc.obtener_incidencias(sesion, cli, "PVO-9990006", 99006)
    assert len(incs) == 1
    assert incs[0].id == 7857
    assert incs[0].tipo_incidencia_id == 5
    assert incs[0].piezas[0].id_referencia_plataforma == "642499"


def test_obtener_incidencias_alternativa():
    data = _load_fixture("incidencias_fallo_stock_alternativa.json")
    sesion = MagicMock()
    sesion.token.return_value = "tok"
    cli = MagicMock()
    cli.get.return_value = MagicMock(status_code=200, json=lambda: data)
    incs = vc.obtener_incidencias(sesion, cli, "PVO-9990005", 99005)
    step_42 = next((s for s in incs[0].steps if s.step_id == 42), None)
    assert step_42 is not None
    assert step_42.comentario.lower() == "se envia alternativa"


# --- Tests: _decidir_mode_ecooparts -----------------------------------------

def _make_sesion_vo():
    s = MagicMock()
    s.token.return_value = "tok"
    return s


def _make_cli_vo():
    return MagicMock()


def test_mode_enviado_normal_sense_es_devolucion():
    venta = _load_fixture("venta_normal.json")["data"]["ventas"][0]
    sesion_vo = _make_sesion_vo()
    cli_vo = _make_cli_vo()
    with patch("src.crm.vo_client.obtener_incidencias", return_value=[]):
        mode, codis = _decidir_mode_ecooparts(sesion_vo, cli_vo, venta, "EP99000000001")
    assert mode == "enviado_normal"
    assert codis == []


def test_mode_rotura_total_dvo():
    venta = _load_fixture("venta_dvo_total.json")["data"]["ventas"][0]
    data_devs = _load_fixture("devoluciones_dvo.json")
    sesion_vo = _make_sesion_vo()
    cli_vo = _make_cli_vo()
    cli_vo.get.return_value = MagicMock(status_code=200, json=lambda: data_devs)
    mode, codis = _decidir_mode_ecooparts(sesion_vo, cli_vo, venta, "EP99000000001")
    assert mode == "rotura_total"
    assert "725001" in codis
    assert "725002" in codis


def test_mode_rotura_parcial_cvo():
    venta = _load_fixture("venta_cvo_parcial.json")["data"]["ventas"][0]
    data_devs = _load_fixture("devoluciones_cvo.json")
    sesion_vo = _make_sesion_vo()
    cli_vo = _make_cli_vo()
    cli_vo.get.return_value = MagicMock(status_code=200, json=lambda: data_devs)
    mode, codis = _decidir_mode_ecooparts(sesion_vo, cli_vo, venta, "EP99000000001")
    assert mode == "rotura_parcial"
    assert codis == ["725001"]


def test_mode_rotura_parcial_incidencia():
    """Incidència cancella 1 de 2 peces → rotura_parcial."""
    venta = _load_fixture("venta_incidencia_fallo_stock.json")["data"]["ventas"][0]
    data_incs = _load_fixture("incidencias_fallo_stock.json")
    sesion_vo = _make_sesion_vo()
    cli_vo = _make_cli_vo()
    cli_vo.get.return_value = MagicMock(status_code=200, json=lambda: data_incs)
    mode, codis = _decidir_mode_ecooparts(sesion_vo, cli_vo, venta, "EP99000000001")
    # incidencia cancella "725001" d'un pedido amb "725001"+"725002" → parcial
    assert mode == "rotura_parcial"
    assert "725001" in codis


def test_mode_alternativa_lanca_error():
    venta = _load_fixture("venta_incidencia_alternativa.json")["data"]["ventas"][0]
    data_incs = _load_fixture("incidencias_fallo_stock_alternativa.json")
    sesion_vo = _make_sesion_vo()
    cli_vo = _make_cli_vo()
    cli_vo.get.return_value = MagicMock(status_code=200, json=lambda: data_incs)
    with pytest.raises(AlternativaExistenteError):
        _decidir_mode_ecooparts(sesion_vo, cli_vo, venta, "EP99000000001")


def test_mode_enviado_normal_error_crm():
    """Error al CRM → mode enviado_normal (degradació graciosa)."""
    venta = _load_fixture("venta_normal.json")["data"]["ventas"][0]
    sesion_vo = _make_sesion_vo()
    cli_vo = _make_cli_vo()
    with patch("src.crm.vo_client.obtener_incidencias", side_effect=RuntimeError("xarxa")):
        mode, codis = _decidir_mode_ecooparts(sesion_vo, cli_vo, venta, "EP99000000001")
    assert mode == "enviado_normal"
    assert codis == []
