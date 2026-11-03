"""Tests unitaris per a ovoko/client.py.

Usa mocks simples (httpx.MockTransport) — cap test crida endpoints reals,
cap credencial real.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import src.marketplaces.ovoko.client as ovoko


class _MockTransport(httpx.BaseTransport):
    def __init__(self, respostes: list[httpx.Response]) -> None:
        self._cua = list(respostes)
        self.peticions: list[httpx.Request] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        request.read()  # materialitza el cos (multipart va en stream)
        self.peticions.append(request)
        if not self._cua:
            raise RuntimeError(f"Cap resposta mock per a {request.method} {request.url}")
        return self._cua.pop(0)


def _resp_json(data: dict, status: int = 200) -> httpx.Response:
    return httpx.Response(status_code=status,
                          headers=[("content-type", "application/json")],
                          content=json.dumps(data).encode())


def _resp_pagina(order_returns: list) -> httpx.Response:
    return _resp_json({"list": order_returns, "msg": "OK", "status_code": "R200"})


def _resp_buida() -> httpx.Response:
    """Pàgina buida (sense dades crues) — no atura per si sola la
    paginació (cal DUES seguides, veure test_tolera_una_pagina_buida...)."""
    return _resp_pagina([])


def _cli_mock(respostes: list[httpx.Response]) -> tuple[httpx.Client, _MockTransport]:
    transport = _MockTransport(respostes)
    return httpx.Client(transport=transport), transport


def _amb_credencials_falses():
    return patch.object(ovoko, "cargar_credenciales",
                        return_value=("user", "pass", "tok"))


def _order_return(status: str, return_id: str, order_ids: list[str],
                   refunds: list[dict] | None = None) -> list[dict]:
    """Cada entrada de "list" és ella mateixa una llista (confirmat real
    29/09/2026: {"list": [[{...}]]}, no {"list": [{...}]}) — es retorna
    ja embolcallada perquè els tests la posin directe a "list". Per
    defecte porta un refund pendent (invoice=None) — la majoria de tests
    volen representar un cas "encara sense factura"."""
    if refunds is None:
        refunds = [{"id": "r", "status": "PAID_OUT", "invoice": None}]
    return [{
        "id": return_id,
        "status": status,
        "order_return_items": [{"order_id": oid, "part_id": "1"} for oid in order_ids],
        "refunds": refunds,
    }]


# --- listar_devoluciones_pendientes -----------------------------------

def test_page_va_a_query_string_no_a_form_data():
    """Bug real (29/09/2026, captura directa): 'page' com a form-data era
    IGNORAT pel servidor — page=1,2,3... tornaven sempre els mateixos 30
    registres (paginacio trencada, nomes 5 devolucions trobades quan al
    backoffice n'hi havia 397). Cal com a query string de la URL."""
    p1 = [_order_return("Returned", "r1", ["1001"])]
    cli, transport = _cli_mock([_resp_pagina(p1), _resp_buida(), _resp_buida()])
    with _amb_credencials_falses():
        ovoko.listar_devoluciones_pendientes(cli)
    req = transport.peticions[0]
    assert req.url.params.get("page") == "1"
    body = req.content.decode()
    assert "page=" not in body
    assert "username=" in body  # auth es queda al form-data

def test_no_filtra_per_status_inclou_qualsevol_status_amb_refund_pendent():
    """Confirmat real (captura HTML backoffice, 29/09/2026): la pestanya
    "Necesita factura" inclou returns amb qualsevol status (NEW,
    RESOLVED_PARTIALLY_REFUNDED, RESOLVED_REFUNDED, etc.), no només
    "Returned" — l'únic criteri és tenir un refund sense factura."""
    pagina = [
        _order_return("Returned", "r1", ["1001"]),
        _order_return("Refunded", "r2", ["1002"]),
        _order_return("NEW", "r3", ["1003"]),
        _order_return("RESOLVED_PARTIALLY_REFUNDED", "r4", ["1004"]),
    ]
    cli, transport = _cli_mock([_resp_pagina(pagina), _resp_buida(), _resp_buida()])
    with _amb_credencials_falses():
        resultat = ovoko.listar_devoluciones_pendientes(cli)
    assert sorted((d.return_id, d.order_id) for d in resultat) == [
        ("r1", "1001"), ("r2", "1002"), ("r3", "1003"), ("r4", "1004"),
    ]
    assert transport.peticions[0].method == "POST"
    assert transport.peticions[0].url.path == "/get/order_returns"


def test_order_id_ambigu_es_descarta():
    """Si els items d'un mateix return no comparteixen order_id, mai es
    tria un a l'atzar — es descarta la fila sencera."""
    pagina = [_order_return("Returned", "r1", ["1001", "1002"])]
    cli, _ = _cli_mock([_resp_pagina(pagina), _resp_buida(), _resp_buida()])
    with _amb_credencials_falses():
        resultat = ovoko.listar_devoluciones_pendientes(cli)
    assert resultat == []


def test_forma_real_amb_refund_invoice_null_s_inclou():
    """Payload real (29/09/2026, return 895106/order 9317882) — "list" és
    llista de llistes, refunds[].invoice és null abans de pujar la
    factura. S'inclou (té un refund sense factura)."""
    pagina = [[{
        "id": 895106,
        "order_return_items": [{"id": 2088396, "order_id": 9317882, "part_id": 2723527}],
        "status": "Returned",
        "refunds": [{"id": 818174, "status": "PAID_OUT", "invoice": None}],
    }]]
    cli, _ = _cli_mock([_resp_pagina(pagina), _resp_buida(), _resp_buida()])
    with _amb_credencials_falses():
        resultat = ovoko.listar_devoluciones_pendientes(cli)
    assert [(d.return_id, d.order_id) for d in resultat] == [("895106", "9317882")]


def test_return_amb_tots_els_refunds_ja_facturats_es_descarta():
    """Mateix payload real, després de pujar la factura de crèdit
    (29/09/2026) — refunds[].invoice ja no és null → es descarta del tot,
    mai es mostra ni cal consultar VO per ell."""
    pagina = [[{
        "id": 895106,
        "order_return_items": [{"id": 2088396, "order_id": 9317882, "part_id": 2723527}],
        "status": "Returned",
        "refunds": [{
            "id": 818174, "status": "PAID_OUT",
            "invoice": {
                "number": "DVO-2603309 DVO-2603309",
                "download_url": "https://api.rrr.lt/v2/get/invoice-download/invoice/x.pdf",
            },
        }],
    }]]
    cli, _ = _cli_mock([_resp_pagina(pagina), _resp_buida(), _resp_buida()])
    with _amb_credencials_falses():
        resultat = ovoko.listar_devoluciones_pendientes(cli)
    assert resultat == []


def test_return_amb_refund_parcialment_facturat_sinclou():
    """Un return amb DOS refunds, un ja facturat i un altre no — s'inclou
    (n'hi ha com a mínim un pendent)."""
    pagina = [[{
        "id": "r1", "status": "Returned",
        "order_return_items": [{"order_id": "1001"}],
        "refunds": [
            {"id": "a", "status": "PAID_OUT", "invoice": {"number": "DVO-1"}},
            {"id": "b", "status": "PAID_OUT", "invoice": None},
        ],
    }]]
    cli, _ = _cli_mock([_resp_pagina(pagina), _resp_buida(), _resp_buida()])
    with _amb_credencials_falses():
        resultat = ovoko.listar_devoluciones_pendientes(cli)
    assert [(d.return_id, d.order_id) for d in resultat] == [("r1", "1001")]


def test_return_sense_refunds_es_descarta():
    """Un return sense cap refund (encara no processat per Ovoko) es
    descarta — no hi ha res a inspeccionar encara."""
    pagina = [[{"id": "r1", "status": "Returned",
                "order_return_items": [{"order_id": "1001"}], "refunds": []}]]
    cli, _ = _cli_mock([_resp_pagina(pagina), _resp_buida(), _resp_buida()])
    with _amb_credencials_falses():
        resultat = ovoko.listar_devoluciones_pendientes(cli)
    assert resultat == []


def test_tolera_forma_plana_sense_nested_list():
    """Si mai canvia a la forma plana ("list": [{...}]) també funciona."""
    pagina = [{"id": "r1", "status": "Returned",
               "order_return_items": [{"order_id": "1001"}],
               "refunds": [{"id": "a", "status": "PAID_OUT", "invoice": None}]}]
    cli, _ = _cli_mock([_resp_pagina(pagina), _resp_buida(), _resp_buida()])
    with _amb_credencials_falses():
        resultat = ovoko.listar_devoluciones_pendientes(cli)
    assert [(d.return_id, d.order_id) for d in resultat] == [("r1", "1001")]


def test_status_code_no_r200_llenca_error():
    cli, _ = _cli_mock([_resp_json({"msg": "Auth failed", "status_code": "R401"})])
    with _amb_credencials_falses():
        with pytest.raises(ovoko.OvokoError):
            ovoko.listar_devoluciones_pendientes(cli)


def test_credencials_falten_propaga():
    cli, transport = _cli_mock([])
    with patch.object(ovoko, "cargar_credenciales",
                      side_effect=ovoko.SinCredencialesOvokoError("falten")):
        with pytest.raises(ovoko.SinCredencialesOvokoError):
            ovoko.listar_devoluciones_pendientes(cli)
    assert transport.peticions == []


def test_pagina_fins_a_dues_pagines_buides_seguides():
    """Confirmat real (30/09/2026): sense paginar només es veien 28
    devolucions d'un total de ~406 — cal recórrer totes les pàgines. Calen
    DUES pàgines buides seguides per aturar-se (veure test següent)."""
    p1 = [_order_return("Returned", "r1", ["1001"])]
    p2 = [_order_return("Returned", "r2", ["1002"])]
    p3 = [_order_return("Returned", "r3", ["1003"])]
    cli, transport = _cli_mock([
        _resp_pagina(p1), _resp_pagina(p2), _resp_pagina(p3), _resp_buida(), _resp_buida(),
    ])
    with _amb_credencials_falses():
        resultat = ovoko.listar_devoluciones_pendientes(cli)
    assert [d.return_id for d in resultat] == ["r1", "r2", "r3"]
    assert len(transport.peticions) == 5  # 3 amb dades + 2 buides que aturen el bucle

    # 'page' va a la query string (confirmat real: com a form-data el
    # servidor l'ignorava i sempre tornava la mateixa pagina).
    for i, peticio in enumerate(transport.peticions, start=1):
        assert peticio.url.params.get("page") == str(i)


def test_tolera_una_pagina_buida_solitaria_i_continua():
    """Confirmat real (30/09/2026): una petició amb page=2 va tornar
    dades reals just després que el bucle s'hagués aturat per una sola
    pàgina buida — una pàgina buida sola NO és senyal fiable de fi, cal
    tolerar-ne una i continuar."""
    p1 = [_order_return("Returned", "r1", ["1001"])]
    p3 = [_order_return("Returned", "r3", ["1003"])]
    cli, transport = _cli_mock([
        _resp_pagina(p1),   # page 1: dades
        _resp_buida(),      # page 2: buida (flaky) — NO ha d'aturar el bucle
        _resp_pagina(p3),   # page 3: dades reals de nou
        _resp_buida(),      # page 4: buida
        _resp_buida(),      # page 5: buida — ara sí, dues seguides
    ])
    with _amb_credencials_falses():
        resultat = ovoko.listar_devoluciones_pendientes(cli)
    assert [d.return_id for d in resultat] == ["r1", "r3"]
    assert len(transport.peticions) == 5


def test_pagina_repetida_indefinidament_no_provoca_2500_duplicats():
    """Bug real (30/09/2026): l'API mai torna una pàgina buida al final —
    repeteix indefinidament l'última pàgina real (5 returns idèntics).
    Fiar-se només de "buida" per aturar-se va fer un bucle sencer de
    _MAX_PAGINES (500) acumulant 2500 duplicats dels mateixos 5 returns.
    Ara s'atura per "sense return_id NOU", deduplica, i no repeteix cap
    petició de més del compte."""
    p1 = [_order_return("Returned", "r1", ["1001"])]
    pagina_final = [
        _order_return("Returned", "r10", ["1010"])[0],
        _order_return("Returned", "r11", ["1011"])[0],
    ]
    cli, transport = _cli_mock([
        _resp_pagina(p1),                # page 1: novetat (r1)
        _resp_pagina(pagina_final),       # page 2: novetat (r10, r11)
        _resp_pagina(pagina_final),       # page 3: repeteix — sense novetat #1
        _resp_pagina(pagina_final),       # page 4: repeteix — sense novetat #2 → atura
    ])
    with _amb_credencials_falses():
        resultat = ovoko.listar_devoluciones_pendientes(cli)
    assert sorted(d.return_id for d in resultat) == ["r1", "r10", "r11"]
    assert len(resultat) == 3  # deduplicat, no 1 + 2 + 2 + 2 = 7
    assert len(transport.peticions) == 4  # mai arriba a _MAX_PAGINES


def test_pagina_amb_nous_returns_ja_facturats_no_atura_prematurament():
    """Bug real (01/10/2026): amb pocs pendents (54 de 579), un bloc de
    DUES pàgines seguides de returns ja facturats (nous, però sense cap
    refund pendent) disparava l'aturada prematura abans d'arribar a la
    resta de pendents — run real amb 0 trobades quan la web en mostrava
    54. La "novetat" ha de comptar qualsevol return_id nou vist, no
    només els pendents."""
    ja_facturat = {"id": "f", "status": "PAID_OUT",
                    "invoice": {"number": "DVO-1"}}
    p1 = [_order_return("Returned", "r1", ["1001"])]  # pendent
    # dues pàgines seguides amb returns NOUS però tots ja facturats
    p2 = [_order_return("Returned", "r2", ["1002"], refunds=[ja_facturat])]
    p3 = [_order_return("Returned", "r3", ["1003"], refunds=[ja_facturat])]
    p4 = [_order_return("Returned", "r4", ["1004"])]  # pendent, més endavant
    cli, transport = _cli_mock([
        _resp_pagina(p1), _resp_pagina(p2), _resp_pagina(p3), _resp_pagina(p4),
        _resp_buida(), _resp_buida(),
    ])
    with _amb_credencials_falses():
        resultat = ovoko.listar_devoluciones_pendientes(cli)
    assert sorted(d.return_id for d in resultat) == ["r1", "r4"]
    assert len(transport.peticions) == 6


# --- importar_factura ---------------------------------------------------

def test_importar_factura_dry_run_no_fa_cap_crida():
    cli, transport = _cli_mock([])
    with _amb_credencials_falses():
        ovoko.importar_factura(cli, "1001", "DVO-2603302", b"%PDF-1.4...", dry_run=True)
    assert transport.peticions == []


def test_importar_factura_post_multipart_camps_correctes():
    cli, transport = _cli_mock([_resp_json({"msg": "OK", "status_code": "R200"})])
    with _amb_credencials_falses():
        ovoko.importar_factura(cli, "1001", "DVO-2603302", b"%PDF-1.4...")
    assert len(transport.peticions) == 1
    req = transport.peticions[0]
    assert req.method == "POST"
    assert req.url.path == "/crm/importInvoice"
    body = req.content.decode("utf-8", errors="ignore")
    assert 'name="order_id"' in body and "1001" in body
    assert 'name="invoice_number"' in body and "DVO-2603302" in body
    assert 'name="is_credit_invoice"' in body
    assert "\r\n1\r\n" in body  # valor del camp is_credit_invoice
    assert 'name="file"' in body and "%PDF-1.4" in body


def test_importar_factura_status_code_no_r200_llenca_error():
    cli, _ = _cli_mock([_resp_json({"msg": "Order not found", "status_code": "R404"})])
    with _amb_credencials_falses():
        with pytest.raises(ovoko.OvokoError):
            ovoko.importar_factura(cli, "1001", "DVO-2603302", b"%PDF-1.4...")
