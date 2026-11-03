"""Tests unitaris per a ricambipro/client.py.

Usa mocks simples (httpx.MockTransport) — cap test crida endpoints reals.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import src.marketplaces.ricambipro.client as rp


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


def _resp_json(data: dict, status: int = 200) -> httpx.Response:
    body = json.dumps(data).encode()
    return httpx.Response(
        status_code=status,
        headers=[("content-type", "application/json")],
        content=body)


def _resp_html(text: str, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code=status,
        headers=[("content-type", "text/html; charset=utf-8")],
        content=text.encode("utf-8"))


def _resp_redirect_302(location: str = "/pannello/",
                       phpsessid: str = "abc123") -> httpx.Response:
    return httpx.Response(
        status_code=302,
        headers=[
            ("location", location),
            ("set-cookie", f"PHPSESSID={phpsessid}; path=/"),
        ],
        content=b"")


def _cli_mock(respostes: list[httpx.Response]) -> tuple[httpx.Client, _MockTransport]:
    transport = _MockTransport(respostes)
    return httpx.Client(transport=transport), transport


def _sesion_validada() -> rp.SesionRicambiPro:
    """Sessió pre-autenticada (evita credencials reals)."""
    with patch.object(rp, "cargar_credenciales", return_value=("u@test.it", "pass", "")):
        s = rp.SesionRicambiPro()
    s._phpsessid = "sess_test"
    s._validated = True
    return s


# --- Fixtures DataTables ----------------------------------------------------

_FILA_PENDENT = {
    "id": 547950, "number": 526374,
    "status": {"isPaid": True, "isAccepted": True,
               "isShipped": False, "isCancelled": False},
}
_FILA_ENVIADA = {
    "id": 547950, "number": 526374,
    "status": {"isPaid": True, "isAccepted": True,
               "isShipped": True, "isCancelled": False},
}
_FILA_CANCELADA = {
    "id": 111111, "number": 999999,
    "status": {"isPaid": False, "isAccepted": False,
               "isShipped": False, "isCancelled": True},
}

_DT_UN_PENDENT = {"draw": 1, "recordsTotal": 1, "recordsFiltered": 1,
                   "data": [_FILA_PENDENT]}
_DT_BUIT = {"draw": 1, "recordsTotal": 0, "recordsFiltered": 0, "data": []}
_SUCCESS_HTML = f'<script>toastr.success("{rp._SUCCESS_TEXT}.");</script>'


# --- Tests login ------------------------------------------------------------

def test_login_ok_302_cookie():
    """POST login retorna 302 + PHPSESSID → sessió extreta correctament."""
    cli, transport = _cli_mock([_resp_redirect_302(phpsessid="newsess999")])
    with patch.object(rp, "cargar_credenciales", return_value=("u", "p", "")):
        s = rp.SesionRicambiPro()
    sessid = s._login(cli)
    assert sessid == "newsess999"
    req = transport.peticions[0]
    assert req.method == "POST"
    body = req.content.decode()
    assert "username=u" in body
    assert "action=login" in body
    assert "m=index" in body


def test_login_ko_no_302():
    """POST login retorna 200 (sense redirect) → RicambiProLoginError."""
    cli, _ = _cli_mock([_resp_html("<html>Login page</html>", status=200)])
    with patch.object(rp, "cargar_credenciales", return_value=("u", "p", "")):
        s = rp.SesionRicambiPro()
    with pytest.raises(rp.RicambiProLoginError, match="302"):
        s._login(cli)


# --- Tests parse / fetch ----------------------------------------------------

def test_parse_fila_pendent():
    """_parse_row extreu correctament tots els camps d'una fila pendent."""
    p = rp._parse_row(_FILA_PENDENT)
    assert p.id_doc == 547950
    assert p.number == 526374
    assert p.is_paid is True
    assert p.is_accepted is True
    assert p.is_shipped is False
    assert p.is_cancelled is False
    assert p.is_pendent is True


def test_parse_fila_enviada_no_pendent():
    """isShipped=True → is_pendent=False."""
    p = rp._parse_row(_FILA_ENVIADA)
    assert p.is_shipped is True
    assert p.is_pendent is False


# --- Tests buscar_pedido ----------------------------------------------------

def test_buscar_pedido_exacte_entre_multiples():
    """Retorna la fila amb number==526374; ignora la fila amb number==526375."""
    fila_altra = {**_FILA_PENDENT, "number": 526375, "id": 999}
    dt = {"draw": 1, "recordsTotal": 2, "recordsFiltered": 2,
          "data": [fila_altra, _FILA_PENDENT]}
    cli, _ = _cli_mock([_resp_json(dt)])
    s = _sesion_validada()
    p = rp.buscar_pedido(s, cli, "526374")
    assert p.number == 526374
    assert p.id_doc == 547950


def test_buscar_pedido_no_trobat():
    """Sense coincidència exacta → PedidoRicambiProNoEncontradoError."""
    cli, _ = _cli_mock([_resp_json(_DT_BUIT)])
    s = _sesion_validada()
    with pytest.raises(rp.PedidoRicambiProNoEncontradoError):
        rp.buscar_pedido(s, cli, "999999")


# --- Tests marcar_enviado ---------------------------------------------------

def test_marcar_enviado_courier_dhl():
    """POST inclou courierId=597 (DHL) i trackingNumber correctes."""
    cli, transport = _cli_mock([_resp_html(_SUCCESS_HTML)])
    s = _sesion_validada()
    rp.marcar_enviado(s, cli, id_doc=547950, courier_id=597,
                      tracking_number="1234567890")
    req = transport.peticions[0]
    assert req.method == "POST"
    body = req.content.decode()
    assert "courierId=597" in body
    assert "trackingNumber=1234567890" in body
    assert "action=tracking" in body
    assert "d=547950" in body
    assert "isAjax=0" in body


def test_courier_map_ids():
    """COURIER_MAP mapeja VO transportista_id → courierId esperat."""
    assert rp.COURIER_MAP[22] == 597   # DHL Parcel → DHL Express RicambiPro
    assert rp.COURIER_MAP[39] == 597   # DHL Express
    assert rp.COURIER_MAP[28] == 598   # DB Schenker
    assert rp.COURIER_MAP.get(1) is None   # transportista desconegut → None


def test_marcar_enviado_resposta_inesperada():
    """Resposta sense text d'èxit → RicambiProError."""
    cli, _ = _cli_mock([_resp_html("<html>Error genérico</html>")])
    s = _sesion_validada()
    with pytest.raises(rp.RicambiProError, match="inesperada"):
        rp.marcar_enviado(s, cli, id_doc=547950, courier_id=597,
                          tracking_number="1234567890")


# --- Tests idempotència / estat ---------------------------------------------

def test_idempotencia_shipped_is_pendent_false():
    """Pedido amb isShipped=True → is_pendent=False; el flux no l'ha de processar."""
    cli, _ = _cli_mock([_resp_json({"draw": 1, "recordsTotal": 1,
                                     "recordsFiltered": 1, "data": [_FILA_ENVIADA]})])
    s = _sesion_validada()
    p = rp.buscar_pedido(s, cli, "526374")
    assert p.is_shipped is True
    assert p.is_pendent is False
