"""Tests unitaris per a francecasse/client.py i el flux marcar_enviado_francecasse.

HTML sintètic amb l'estructura REAL capturada a Chrome (02/10/2026), sense
dades de clients. Cap test crida endpoints reals (httpx.MockTransport).
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import recomotor_conectors.marketplaces.francecasse.client as fc
import src.flujos.marcar_enviado_francecasse as flujo


# --- Transport mock ---------------------------------------------------------

class _MockTransport(httpx.BaseTransport):
    def __init__(self, respostes: list[httpx.Response]) -> None:
        self._cua = list(respostes)
        self.peticions: list[httpx.Request] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.peticions.append(request)
        if not self._cua:
            raise RuntimeError(
                f"Cap resposta mock per a {request.method} {request.url}")
        return self._cua.pop(0)


def _html(text: str, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code=status,
        headers=[("content-type", "text/html; charset=utf-8")],
        content=text.encode("utf-8"))


def _redirect(location: str = "https://pro.francecasse.fr/espace-pro") -> httpx.Response:
    return httpx.Response(status_code=302, headers=[("location", location)], content=b"")


def _cli_mock(respostes: list[httpx.Response]) -> tuple[httpx.Client, _MockTransport]:
    transport = _MockTransport(respostes)
    return httpx.Client(transport=transport, follow_redirects=True), transport


def _sesion_validada() -> fc.SesionFranceCasse:
    with patch.object(fc, "cargar_credenciales", return_value=("u@test.fr", "pass")):
        s = fc.SesionFranceCasse()
    s._validated = True
    return s


# --- Fixtures HTML ----------------------------------------------------------

def _fila(id_order: int, ref: str, estado: str) -> str:
    return (
        '<tr><td class="first_item"><i class="fa fa-calendar"></i> - 01/10/2026 - '
        '<i class="fa fa-clock-o"></i> 09:04</td>'
        '<td class="item" style="text-align:center;"> C. TEST </td>'
        f'<td class="item" style="text-align:center;"> {ref} </td>'
        '<td class="item"><span class="badge"> Espace Boutique </span></td>'
        '<td class="item" style="text-align:right;"> 167,43&nbsp;€ </td>'
        f'<td class="last_item"><span style="background-color:#8A2BE2;">{estado}</span></td>'
        '<td class="last_item text-center"><a class="btn btn-primary btn-list" '
        'title="Afficher" href="https://pro.francecasse.fr/module/jmarketplace/'
        f'orders?id_order={id_order}">Afficher</a></td></tr>')


def _listado(filas: list[str], max_pag: int = 1) -> str:
    return (
        '<html><body><main><h1>Gestion de vos commandes</h1>'
        '<table><thead><tr><th>Date de la commande</th><th>Client</th>'
        '<th>Référence de la commande</th><th>Provenance</th><th>Total</th>'
        '<th>État de la commande</th></tr></thead><tbody>'
        + "".join(filas) +
        '</tbody></table>'
        '<ul class="tools-pagination"><li class="page-item"><form method="get">'
        f'<input type="number" min="1" max="{max_pag}" class="input-pagination" '
        'name="page" value="1"></form></li></ul></main></body></html>')


def _detalle(id_order: int = 49572, ref: str = "WHBCATGTT", estado_id: int = 2,
             carrier: str = "", tracking: str = "", id_carrier: int | None = 49561) -> str:
    def opt(v: int, txt: str) -> str:
        sel = ' selected="selected"' if v == estado_id else ""
        return f'<option value="{v}"{sel}> {txt} </option>'

    form_envio = ""
    if id_carrier is not None:
        form_envio = (
            f'<form action="https://pro.francecasse.fr/module/jmarketplace/orders?id_order={id_order}" '
            'method="post" class="std"><table id="shipping_table"><tbody><tr>'
            f'<td><input type="text" class="form-control" name="carrier_name" value="{carrier}"></td>'
            f'<td><input type="hidden" name="id_order_carrier" value="{id_carrier}">'
            f'<input type="text" class="form-control" name="tracking_number" value="{tracking}">'
            '<button type="submit" name="submitShippingNumber" class="btn"></button></td>'
            '</tr></tbody></table></form>')
    return (
        '<html><body><main>'
        f'<h1>Commande "{ref}" N&ordm;{id_order}</h1>'
        '<form method="post" id="form-edit-order" novalidate="novalidate">'
        '<input type="hidden" value="1" name="submitState">'
        '<select name="id_order_state" id="id_order_state">'
        + opt(21, "Annulé") + opt(4, "Expédié") + opt(2, "Paiement accepté") +
        '</select></form>'
        + form_envio +
        '</main></body></html>')


# --- Parsers ----------------------------------------------------------------

def test_parsear_listado_extreu_files_i_pagines():
    html = _listado([_fila(49572, "WHBCATGTT", "Paiement accepté"),
                     _fila(49321, "ASPDKEMHN", "Expédié")], max_pag=4)
    pedidos, max_pag = fc.parsear_listado(html)
    assert max_pag == 4
    assert [(p.id_order, p.referencia, p.estado) for p in pedidos] == [
        (49572, "WHBCATGTT", "Paiement accepté"),
        (49321, "ASPDKEMHN", "Expédié")]
    assert pedidos[0].is_pendent and not pedidos[0].is_shipped
    assert pedidos[1].is_shipped and not pedidos[1].is_pendent


def test_parsear_listado_ignora_files_sense_link():
    html = _listado(["<tr><td>a</td><td>b</td><td>c</td><td>d</td><td>e</td><td>f</td></tr>"])
    pedidos, max_pag = fc.parsear_listado(html)
    assert pedidos == []
    assert max_pag == 1


def test_parsear_detalle_pendent_sense_enviament():
    d = fc.parsear_detalle(_detalle())
    assert d is not None
    assert (d.id_order, d.referencia) == (49572, "WHBCATGTT")
    assert (d.estado_id, d.estado) == (2, "Paiement accepté")
    assert d.id_order_carrier == 49561 and d.tiene_form_envio
    assert d.carrier_name == "" and d.tracking_number == ""


def test_parsear_detalle_enviat():
    d = fc.parsear_detalle(_detalle(estado_id=4, carrier="DHL Express",
                                    tracking="3421560855"))
    assert d.estado_id == fc.ID_ESTADO_ENVIADO
    assert d.carrier_name == "DHL Express" and d.tracking_number == "3421560855"


def test_parsear_detalle_pagina_no_reconeguda_retorna_none():
    assert fc.parsear_detalle("<html><body><h1>Page not found</h1></body></html>") is None


# --- Llistat -----------------------------------------------------------------

def test_listar_pedidos_recorre_totes_les_pagines():
    p1 = _listado([_fila(3, "AAA", "Paiement accepté"), _fila(2, "BBB", "Expédié")], 2)
    p2 = _listado([_fila(1, "CCC", "Paiement accepté")], 2)
    cli, transport = _cli_mock([_html(p1), _html(p2)])
    pedidos = fc.listar_pedidos(_sesion_validada(), cli)
    assert [p.id_order for p in pedidos] == [3, 2, 1]
    assert [r.url.params["page"] for r in transport.peticions] == ["1", "2"]


def test_listar_pedidos_pendents_filtra_per_estat():
    p1 = _listado([_fila(3, "AAA", "Paiement accepté"), _fila(2, "BBB", "Expédié"),
                   _fila(1, "CCC", "Annulé")], 1)
    cli, _ = _cli_mock([_html(p1)])
    assert [p.id_order for p in fc.listar_pedidos_pendents(_sesion_validada(), cli)] == [3]


def test_listar_pedidos_atura_si_pagina_no_aporta_res_nou():
    mateixa = _listado([_fila(3, "AAA", "Paiement accepté")], 5)
    cli, transport = _cli_mock([_html(mateixa), _html(mateixa)])
    assert [p.id_order for p in fc.listar_pedidos(_sesion_validada(), cli)] == [3]
    assert len(transport.peticions) == 2


# --- marcar_enviado ----------------------------------------------------------

def test_marcar_enviado_envia_un_sol_post_amb_els_camps_reals():
    cli, transport = _cli_mock([
        _html(_detalle()),  # GET detall previ (per llegir id_order_carrier)
        _html(_detalle(estado_id=4, carrier="DHL Express", tracking="3421560855")),
    ])
    fc.marcar_enviado(_sesion_validada(), cli, 49572, "DHL Express", "3421560855")

    assert [r.method for r in transport.peticions] == ["GET", "POST"]
    post = transport.peticions[1]
    assert post.url.params["id_order"] == "49572"
    # El botó submitShippingNumber no té value → es envia buit; no hi ha submitState.
    assert parse_qs(post.content.decode(), keep_blank_values=True) == {
        "carrier_name": ["DHL Express"],
        "id_order_carrier": ["49561"],
        "tracking_number": ["3421560855"],
        "submitShippingNumber": [""],
    }


def test_marcar_enviado_dry_run_no_fa_post(capsys):
    cli, transport = _cli_mock([_html(_detalle())])
    fc.marcar_enviado(_sesion_validada(), cli, 49572, "DHL Express", "3421560855",
                      dry_run=True)
    assert [r.method for r in transport.peticions] == ["GET"]
    assert "[--dry-run]" in capsys.readouterr().out


def test_marcar_enviado_error_si_resposta_no_mostra_expedit():
    cli, _ = _cli_mock([_html(_detalle()), _html(_detalle())])  # segueix pendent
    with pytest.raises(fc.FranceCasseError, match="resposta inesperada"):
        fc.marcar_enviado(_sesion_validada(), cli, 49572, "DHL Express", "3421560855")


def test_marcar_enviado_error_si_tracking_no_coincideix():
    cli, _ = _cli_mock([
        _html(_detalle()),
        _html(_detalle(estado_id=4, carrier="DHL Express", tracking="999")),
    ])
    with pytest.raises(fc.FranceCasseError, match="resposta inesperada"):
        fc.marcar_enviado(_sesion_validada(), cli, 49572, "DHL Express", "3421560855")


def test_marcar_enviado_error_sense_formulari_denviament():
    cli, _ = _cli_mock([_html(_detalle(id_carrier=None))])
    with pytest.raises(fc.FranceCasseError, match="formulari d'enviament"):
        fc.marcar_enviado(_sesion_validada(), cli, 49572, "DHL Express", "1")


def test_obtener_detalle_no_trobat():
    cli, _ = _cli_mock([_html("<html><body><h1>Oups</h1></body></html>")])
    with pytest.raises(fc.PedidoFranceCasseNoEncontradoError):
        fc.obtener_detalle(_sesion_validada(), cli, 1)


# --- Sessió / login ----------------------------------------------------------

_LOGIN_HTML = (
    '<html><body><form id="login-form" method="post">'
    '<input type="hidden" name="cache" value="1790930618">'
    '<input type="hidden" name="back" value="my-account">'
    '<input type="email" name="email"><input type="password" name="password">'
    '<input type="hidden" name="submitLogin" value="1"></form></body></html>')


def _sesion_real(tmp_path, monkeypatch) -> fc.SesionFranceCasse:
    monkeypatch.setattr(fc, "_session_path", lambda: tmp_path / "francecasse_session.json")
    with patch.object(fc, "cargar_credenciales", return_value=("u@test.fr", "pass")):
        return fc.SesionFranceCasse()


def test_login_correcte_envia_camps_reals_i_valida_sessio(tmp_path, monkeypatch):
    s = _sesion_real(tmp_path, monkeypatch)
    cli, transport = _cli_mock([
        _html(_LOGIN_HTML),                                    # GET connexion
        _redirect(),                                           # POST connexion → 302
        _html("<html><body>espace-pro</body></html>"),         # GET redirect dest
        _html(_listado([_fila(1, "A", "Expédié")])),           # validació de sessió
    ])
    s.preparar(cli)
    post = transport.peticions[1]
    assert post.method == "POST" and post.url.path == "/connexion"
    assert post.url.params["back"] == "my-account"
    assert parse_qs(post.content.decode()) == {
        "cache": ["1790930618"], "back": ["my-account"],
        "email": ["u@test.fr"], "password": ["pass"], "submitLogin": ["1"]}
    assert s._validated is True


def test_login_credencials_incorrectes(tmp_path, monkeypatch):
    s = _sesion_real(tmp_path, monkeypatch)
    cli, _ = _cli_mock([
        _html(_LOGIN_HTML),
        _html("<html><body><div class='alert'>Échec d'authentification</div></body></html>"),
    ])
    with pytest.raises(fc.FranceCasseLoginError, match="credencials incorrectes"):
        s.preparar(cli)


def test_login_sense_formulari_falla_amb_missatge_clar(tmp_path, monkeypatch):
    s = _sesion_real(tmp_path, monkeypatch)
    cli, _ = _cli_mock([_html("<html><body>Just a moment...</body></html>")])
    with pytest.raises(fc.FranceCasseLoginError, match="#login-form"):
        s.preparar(cli)


def _resp_cloudflare() -> httpx.Response:
    return httpx.Response(
        status_code=403,
        headers=[("content-type", "text/html; charset=UTF-8"),
                 ("server", "cloudflare"), ("cf-mitigated", "challenge")],
        content=b"<html><head><title>Just a moment...</title></head></html>")


def test_login_bloquejat_per_cloudflare_dona_missatge_clar(tmp_path, monkeypatch):
    s = _sesion_real(tmp_path, monkeypatch)
    cli, transport = _cli_mock([_resp_cloudflare()])
    with pytest.raises(fc.FranceCasseBloqueadoCloudflareError, match="Cloudflare"):
        s.preparar(cli)
    assert len(transport.peticions) == 1  # no reintenta ni intenta esquivar-ho


def test_llistat_bloquejat_per_cloudflare_dona_missatge_clar():
    cli, _ = _cli_mock([_resp_cloudflare()])
    with pytest.raises(fc.FranceCasseBloqueadoCloudflareError):
        fc.listar_pedidos(_sesion_validada(), cli)


def test_403_sense_cloudflare_no_es_confon_amb_el_repte(tmp_path, monkeypatch):
    s = _sesion_real(tmp_path, monkeypatch)
    cli, _ = _cli_mock([_html("forbidden", status=403)])
    with pytest.raises(fc.FranceCasseLoginError) as e:
        s.preparar(cli)
    assert not isinstance(e.value, fc.FranceCasseBloqueadoCloudflareError)


def test_cargar_credenciales_sense_fitxer_llanca_error(monkeypatch):
    monkeypatch.setattr(fc, "leer_json", lambda p: {})
    with pytest.raises(fc.SinCredencialesFranceCasseError):
        fc.cargar_credenciales()


# --- Flux: classificació contra VO -------------------------------------------

def _venta(codigo="49572", plataforma_id=25, devolucion=None) -> dict:
    return {"codigo_pedido": codigo, "plataforma_id": plataforma_id,
            "es_devolucion": devolucion or []}


def _clasif(ventas, seguimiento):
    with patch.object(flujo.vc, "buscar_ventas_por_pedido", return_value={}), \
         patch.object(flujo.vc, "lista_desde_respuesta", return_value=ventas), \
         patch.object(flujo.vc, "obtener_seguimiento_venta", return_value=seguimiento), \
         patch.object(flujo, "_almacen_estado_txt", return_value="Almacén: -"):
        return flujo._clasificar_en_vo(object(), object(), 49572, "WHBCATGTT")


_SEG_DHL = {"transportista": "DHL", "transportista_id": 39,
            "num_seguimiento": "3421560855", "fecha_envio": "02/10/2026",
            "id_referencia_plataforma": "889689"}


def test_clasificar_ok_dhl_express():
    c = _clasif([_venta()], _SEG_DHL)
    assert c.mode == "ok"
    assert (c.carrier_name, c.tracking) == ("DHL Express", "3421560855")


def test_clasificar_filtra_per_codigo_pedido_exacte_i_plataforma():
    # Coincidències parcials del search de VO (id intern, altra plataforma): s'ignoren.
    ventas = [_venta(codigo="49572", plataforma_id=7),   # mateix codi, altra plataforma
              _venta(codigo="649572"),                   # coincidència parcial
              _venta()]                                  # la bona
    assert _clasif(ventas, _SEG_DHL).mode == "ok"


def test_clasificar_avisa_si_no_hi_ha_venda_exacta():
    c = _clasif([_venta(codigo="649572")], _SEG_DHL)
    assert c.mode == "avisar" and "no trobada" in c.aviso


def test_clasificar_avisa_si_hi_ha_mes_duna_venda():
    c = _clasif([_venta(), _venta()], _SEG_DHL)
    assert c.mode == "avisar" and "2 ventes" in c.aviso


def test_clasificar_avisa_si_venda_amb_devolucio():
    c = _clasif([_venta(devolucion=[{"id": 1}])], _SEG_DHL)
    assert c.mode == "avisar" and "devolució" in c.aviso


def test_clasificar_avisa_sense_seguiment():
    c = _clasif([_venta()], None)
    assert c.mode == "avisar" and "sense seguiment" in c.aviso


def test_clasificar_avisa_transportista_desconegut():
    c = _clasif([_venta()], {**_SEG_DHL, "transportista_id": 1})
    assert c.mode == "avisar" and "desconegut" in c.aviso


def test_clasificar_error_del_crm_es_fallo():
    with patch.object(flujo.vc, "buscar_ventas_por_pedido", side_effect=RuntimeError("boom")):
        c = flujo._clasificar_en_vo(object(), object(), 49572)
    assert c.mode == "fallo" and "boom" in c.error
