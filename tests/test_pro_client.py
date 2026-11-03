"""Tests unitaris per a pro/client.py i el flux marcar_enviado_pro.py.

Usa mocks simples (httpx.MockTransport) — cap test crida endpoints reals,
cap token real.
"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import src.marketplaces.almacen.client as al
import src.marketplaces.pro.client as pro
import src.flujos.marcar_enviado_pro as fp


class _MockTransport(httpx.BaseTransport):
    def __init__(self, respostes: list[httpx.Response]) -> None:
        self._cua = list(respostes)
        self.peticions: list[httpx.Request] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.peticions.append(request)
        if not self._cua:
            raise RuntimeError(f"Cap resposta mock per a {request.method} {request.url}")
        return self._cua.pop(0)


def _resp_html(text: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status_code=status,
                          headers=[("content-type", "text/html; charset=utf-8")],
                          content=text.encode("utf-8"))


def _cli_mock(respostes: list[httpx.Response]) -> tuple[httpx.Client, _MockTransport]:
    transport = _MockTransport(respostes)
    return httpx.Client(transport=transport), transport


_TOKEN = "test_token"

_LLISTA_HTML = """
<html><body>
  <div id="pedido1001" class="row pedido">
    <span id="pid1001">1001</span>
    <span title="ID plataforma #501">Neryus</span>
    <span class="cliente">Client A</span>
  </div>
  <div id="pedido1002" class="row pedido">
    <span id="pid1002">1002</span>
    <span title="ID plataforma #502">Uwp</span>
    <span class="cliente">Client B</span>
  </div>
  <div id="pedido1003" class="row pedido">
    <span id="pid1003">1003</span>
    <span title="ID plataforma #503">Desguazon</span>
    <span class="cliente">Client C</span>
  </div>
</body></html>
"""


# --- Llistat embalado ---------------------------------------------------

def test_llistar_pendientes_embalado_pid_i_plataforma_correctes_per_fila():
    cli, _ = _cli_mock([_resp_html(_LLISTA_HTML)])
    pendents = pro.listar_pendientes_embalado(_TOKEN, cli)
    assert len(pendents) == 3
    assert pendents[0].pid == "1001" and pendents[0].plataforma == "Neryus"
    assert pendents[1].pid == "1002" and pendents[1].plataforma == "Uwp"
    assert pendents[2].pid == "1003" and pendents[2].plataforma == "Desguazon"
    # Sense creuar dades entre files.
    assert pendents[0].es_neryus and not pendents[0].es_uwp
    assert pendents[1].es_uwp and not pendents[1].es_neryus
    assert pendents[2].es_uwp and not pendents[2].es_neryus


# --- Neryus: aïllament de l'escriptura -----------------------------------

def test_marcar_enviado_neryus_dry_run_no_fa_get_real():
    cli, transport = _cli_mock([])
    pro.marcar_enviado_neryus(_TOKEN, cli, "1001", dry_run=True)
    assert transport.peticions == []


def test_marcar_enviado_neryus_get_pla_a_ee():
    cli, transport = _cli_mock([_resp_html("")])
    pro.marcar_enviado_neryus(_TOKEN, cli, "1001")
    assert len(transport.peticions) == 1
    req = transport.peticions[0]
    assert req.method == "GET"
    assert req.url.path == f"/id/{_TOKEN}/pedido/1001/e/e"


def test_cap_funcio_de_llistat_o_classificacio_crida_marcar_enviado_neryus(monkeypatch):
    """Comprovació dinàmica: listar_pendientes_embalado no crida
    marcar_enviado_neryus."""
    monkeypatch.setattr(
        pro, "marcar_enviado_neryus",
        lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError("marcar_enviado_neryus no s'hauria de cridar des del llistat")))
    cli, _ = _cli_mock([_resp_html(_LLISTA_HTML)])
    pro.listar_pendientes_embalado(_TOKEN, cli)  # no ha de petar


def test_classificacio_no_referencia_marcar_enviado_neryus_al_codi_font():
    """Comprovació estàtica: les funcions de classificació de
    marcar_enviado_pro.py (_decidir_pid, _clasificar_tots,
    cmd_ver_pendientes_pro) no contenen cap referència textual a
    marcar_enviado_neryus — només cmd_procesar_pendientes_pro (darrere
    del "SI" explícit) hi pot cridar."""
    for fn in (fp._decidir_pid, fp._clasificar_tots, fp.cmd_ver_pendientes_pro):
        codi = inspect.getsource(fn)
        assert "marcar_enviado_neryus" not in codi, fn.__name__

    codi_procesar = inspect.getsource(fp.cmd_procesar_pendientes_pro)
    assert "marcar_enviado_neryus" in codi_procesar
    assert '"SI"' in codi_procesar or "'SI'" in codi_procesar


def test_verificar_enviado_detecta_estatic_vs_link():
    html_estatic = """
    <div id="pedido1001" class="row pedido">
      <span class="bot-2 la-truck" title="enviado">camió</span>
    </div>
    """
    html_link = """
    <div id="pedido1001" class="row pedido">
      <a href="#"><span class="bot-2 la-truck" title="enviado">camió</span></a>
    </div>
    """
    cli, transport = _cli_mock([_resp_html(html_estatic)])
    assert pro.verificar_enviado(_TOKEN, cli, "1001") is True
    assert transport.peticions[0].method == "GET"
    assert transport.peticions[0].url.path == f"/id/{_TOKEN}/pedido/1001/f/1"

    cli2, _ = _cli_mock([_resp_html(html_link)])
    assert pro.verificar_enviado(_TOKEN, cli2, "1001") is False


# --- UWP: resolució de transportista contra el datalist real --------------

_FITXA_HTML_AMB_DATALIST = """
<html><body>
<div id="pedido1002" class="row pedido">
  <datalist id="trans">
    <option value="34 / FEDEX">FEDEX</option>
    <option value="5 / DB SCHENKER">DB SCHENKER</option>
    <option value="26 / DBSCHENKER">DBSCHENKER</option>
    <option value="1485 / DBSCHENKER">DBSCHENKER</option>
    <option value="189 / DHL PARCEL">DHL PARCEL</option>
  </datalist>
</div>
</body></html>
"""


def test_resolver_transportista_match_exacte_unic():
    cli, _ = _cli_mock([_resp_html(_FITXA_HTML_AMB_DATALIST)])
    assert pro.resolver_transportista(_TOKEN, cli, "1002", "Fedex") == "34 / FEDEX"

    cli2, _ = _cli_mock([_resp_html(_FITXA_HTML_AMB_DATALIST)])
    assert pro.resolver_transportista(_TOKEN, cli2, "1002", "DB Schenker") == "5 / DB SCHENKER"


def test_resolver_transportista_ambigu_no_tria_a_latzar():
    """Dues opcions 'DBSCHENKER' al datalist real — mai en tria una sola."""
    cli, _ = _cli_mock([_resp_html(_FITXA_HTML_AMB_DATALIST)])
    with pytest.raises(pro.TransportistaProDesconegutError):
        pro.resolver_transportista(_TOKEN, cli, "1002", "DBSCHENKER")


_FITXA_HTML_DHL = """
<html><body>
<div id="pedido1002" class="row pedido">
  <datalist id="trans">
    <option value="74 / DHL">DHL</option>
    <option value="189 / DHL PARCEL">DHL PARCEL</option>
    <option value="34 / FEDEX">FEDEX</option>
  </datalist>
</div>
</body></html>
"""


def test_resolver_transportista_dhl_express_d_almacen_es_74_dhl():
    """Almacén envia 'DHL-EXPRESS' (cas real pid 291919) i a PRO és '74 / DHL'."""
    cli, _ = _cli_mock([_resp_html(_FITXA_HTML_DHL)])
    assert pro.resolver_transportista(_TOKEN, cli, "291919", "DHL-EXPRESS") == "74 / DHL"


def test_resolver_transportista_dhl_directe_tambe_resol_74():
    cli, _ = _cli_mock([_resp_html(_FITXA_HTML_DHL)])
    assert pro.resolver_transportista(_TOKEN, cli, "291919", "dhl") == "74 / DHL"


def test_resolver_transportista_dhl_prefereix_id_74_si_hi_ha_duplicats():
    html = _FITXA_HTML_DHL.replace(
        '<option value="34 / FEDEX">FEDEX</option>',
        '<option value="12 / DHL">DHL</option>')
    cli, _ = _cli_mock([_resp_html(html)])
    assert pro.resolver_transportista(_TOKEN, cli, "291919", "DHL-EXPRESS") == "74 / DHL"


def test_resolver_transportista_dhl_sense_id_74_no_tria_a_latzar():
    html = _FITXA_HTML_DHL.replace("74 / DHL", "12 / DHL")
    cli, _ = _cli_mock([_resp_html(html)])
    with pytest.raises(pro.TransportistaProDesconegutError):
        pro.resolver_transportista(_TOKEN, cli, "291919", "DHL-EXPRESS")


def test_resolver_transportista_dhl_parcel_no_es_confon_amb_dhl():
    cli, _ = _cli_mock([_resp_html(_FITXA_HTML_DHL)])
    assert pro.resolver_transportista(_TOKEN, cli, "291919", "DHL Parcel") == "189 / DHL PARCEL"


def test_resolver_transportista_sense_coincidencia():
    cli, _ = _cli_mock([_resp_html(_FITXA_HTML_AMB_DATALIST)])
    with pytest.raises(pro.TransportistaProDesconegutError):
        pro.resolver_transportista(_TOKEN, cli, "1002", "Correos Marroc")


def test_marcar_enviado_uwp_dry_run_amb_trans_value_no_fa_cap_crida():
    """Amb trans_value ja resolt, dry_run no consulta res ni escriu res."""
    cli, transport = _cli_mock([])
    pro.marcar_enviado_uwp(_TOKEN, cli, "1002", "Fedex", "1Z999",
                           trans_value="34 / FEDEX", dry_run=True)
    assert transport.peticions == []


def test_marcar_enviado_uwp_post_amb_trans_value_ja_resolt():
    cli, transport = _cli_mock([_resp_html("")])
    pro.marcar_enviado_uwp(_TOKEN, cli, "1002", "Fedex", "2541704930",
                           trans_value="189 / DHL PARCEL")
    assert len(transport.peticions) == 1
    req = transport.peticions[0]
    assert req.method == "POST"
    assert req.url.path == f"/id/{_TOKEN}/pedido/1002/a/rastreo"
    body = req.content.decode()
    assert "trans=189+%2F+DHL+PARCEL" in body
    assert "transid=2541704930" in body


def test_marcar_enviado_uwp_resol_automaticament_si_no_es_passa_trans_value():
    """Sense trans_value: primer GET (resol datalist), després POST amb el
    valor resolt."""
    cli, transport = _cli_mock([_resp_html(_FITXA_HTML_AMB_DATALIST), _resp_html("")])
    pro.marcar_enviado_uwp(_TOKEN, cli, "1002", "Fedex", "2541704930")
    assert len(transport.peticions) == 2
    assert transport.peticions[0].method == "GET"
    assert transport.peticions[1].method == "POST"
    body = transport.peticions[1].content.decode()
    assert "trans=34+%2F+FEDEX" in body


def test_cap_funcio_de_llistat_o_classificacio_crida_marcar_enviado_uwp(monkeypatch):
    monkeypatch.setattr(
        pro, "marcar_enviado_uwp",
        lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError("marcar_enviado_uwp no s'hauria de cridar des del llistat")))
    cli, _ = _cli_mock([_resp_html(_LLISTA_HTML)])
    pro.listar_pendientes_embalado(_TOKEN, cli)  # no ha de petar


def test_classificacio_no_referencia_marcar_enviado_uwp_al_codi_font():
    """resolver_transportista (lectura) SÍ pot aparèixer a la classificació;
    marcar_enviado_uwp (escriptura, POST real) NOMÉS des de
    cmd_procesar_pendientes_pro, darrere del "SI"."""
    for fn in (fp._decidir_pid, fp._clasificar_tots, fp.cmd_ver_pendientes_pro):
        codi = inspect.getsource(fn)
        assert "pro.marcar_enviado_uwp" not in codi, fn.__name__

    codi_procesar = inspect.getsource(fp.cmd_procesar_pendientes_pro)
    assert "pro.marcar_enviado_uwp" in codi_procesar


# --- Estats d'Almacén admesos: UWP/Desguazon també COMPLETADO ---------------

def _almacen_fals(monkeypatch, estado_nombre: str, tracking: str = "2541704930"):
    """Simula obtener_seguimiento_almacen amb la mateixa guarda d'estats que el
    real: llença PedidoNoRecogidoError si l'estat no és a `estados_admitidos`."""
    def fals(sesion, cli, codigo, estados_admitidos=(al.ESTAT_RECOGIDO,)):
        if estado_nombre.upper() not in estados_admitidos:
            raise al.PedidoNoRecogidoError(codigo, estado_nombre, estados_admitidos)
        return al.AlmacenSeguimiento(
            codigo_pedido=codigo, estado_id=0, estado_nombre=estado_nombre,
            numero_presupuesto="PVO-1",
            piezas=[al.AlmacenPieza("REF1", tracking, 31, "Fedex")])
    monkeypatch.setattr(fp.al, "obtener_seguimiento_almacen", fals)
    monkeypatch.setattr(fp.pro, "resolver_transportista",
                        lambda token, cli, pid, nom: "34 / FEDEX")


def _decidir(plataforma: str):
    fila = pro.PedidoProPendiente(pid="1002", plataforma=plataforma)
    return fp._decidir_pid(None, None, _TOKEN, None, fila)


@pytest.mark.parametrize("plataforma", ["Uwp", "Desguazon"])
def test_uwp_i_desguazon_amb_completado_ja_posen_el_seguiment(monkeypatch, plataforma):
    _almacen_fals(monkeypatch, "COMPLETADO")
    c = _decidir(plataforma)
    assert c.mode == "uwp"
    assert c.tracking == "2541704930"
    assert c.trans_value == "34 / FEDEX"


@pytest.mark.parametrize("plataforma", ["Uwp", "Desguazon"])
def test_uwp_i_desguazon_amb_recogido_segueixen_funcionant(monkeypatch, plataforma):
    _almacen_fals(monkeypatch, "RECOGIDO")
    assert _decidir(plataforma).mode == "uwp"


def test_neryus_amb_completado_no_es_marca_nomes_recogido(monkeypatch):
    _almacen_fals(monkeypatch, "COMPLETADO")
    c = _decidir("Neryus")
    assert c.mode == "avisar"
    assert "COMPLETADO" in c.aviso
    assert "completado" not in c.aviso.split("(")[0]  # el que s'espera és només 'recogido'


def test_neryus_amb_recogido_segueix_funcionant(monkeypatch):
    _almacen_fals(monkeypatch, "RECOGIDO")
    assert _decidir("Neryus").mode == "neryus"


def test_uwp_en_altre_estat_avisa_amb_els_dos_estats_esperats(monkeypatch):
    _almacen_fals(monkeypatch, "ASIGNADO")
    c = _decidir("Uwp")
    assert c.mode == "avisar"
    assert "recogido/completado" in c.aviso
    assert "ASIGNADO" in c.aviso


def test_uwp_completado_sense_tracking_avisa_i_no_marca(monkeypatch):
    _almacen_fals(monkeypatch, "COMPLETADO", tracking="-")
    c = _decidir("Uwp")
    assert c.mode == "avisar"
    assert "sense tracking" in c.aviso
