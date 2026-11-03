"""Tests unitaris per a almacen/client.py.

Usa mocks simples (httpx.MockTransport) — cap test crida endpoints reals,
cap credencial real.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import src.marketplaces.almacen.client as al
import src.crm.vo_client as vc


class _MockTransport(httpx.BaseTransport):
    def __init__(self, respostes: list[httpx.Response]) -> None:
        self._cua = list(respostes)
        self.peticions: list[httpx.Request] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.peticions.append(request)
        if not self._cua:
            raise RuntimeError(f"Cap resposta mock per a {request.method} {request.url}")
        return self._cua.pop(0)


def _resp_json(data: dict, status: int = 200) -> httpx.Response:
    return httpx.Response(status_code=status,
                          headers=[("content-type", "application/json")],
                          content=json.dumps(data).encode())


def _cli_mock(respostes: list[httpx.Response]) -> tuple[httpx.Client, _MockTransport]:
    transport = _MockTransport(respostes)
    return httpx.Client(transport=transport), transport


def _sesion_vo_falsa() -> vc.SesionVO:
    s = vc.SesionVO()
    s._token = "fake-token-abc"
    return s


def _row(estado_nombre: str = "RECOGIDO", estado_id: int = 5,
        codigo: str = "PROTEST1", piezas: list[dict] | None = None) -> dict:
    return {
        "codigo_pedido": codigo,
        "estado": {"id": estado_id, "nombre": estado_nombre},
        "numero_presupuesto": "PVO-000001",
        "piezas": piezas if piezas is not None else [
            {"id_referencia_plataforma": "REF1", "numero_seguimiento": "1Z999",
             "transportista": {"id": 31, "nombre": "Fedex"}},
        ],
    }


def _resposta(rows: list[dict], count: int | None = None) -> dict:
    return {"data": {"pedidos": {"count": count if count is not None else len(rows),
                                 "rows": rows}}}


# --- Guarda RECOGIDO ---------------------------------------------------

def test_recogido_ok_retorna_seguiment():
    cli, _ = _cli_mock([_resp_json(_resposta([_row()]))])
    sesion = _sesion_vo_falsa()
    seg = al.obtener_seguimiento_almacen(sesion, cli, "PROTEST1")
    assert seg.estado_nombre == "RECOGIDO"
    assert seg.piezas[0].numero_seguimiento == "1Z999"
    assert seg.piezas[0].transportista_id == 31
    assert seg.piezas[0].transportista_nombre == "Fedex"


def test_estat_diferent_de_recogido_bloqueja():
    """PENDIENTE (estado_id 1) viu a la partició status=0 — no es troba a
    status=-1 (provat primer), cal caure a status=0."""
    cli, _ = _cli_mock([
        _resp_json(_resposta([], count=0)),
        _resp_json(_resposta([_row(estado_nombre="PENDIENTE", estado_id=1)])),
    ])
    sesion = _sesion_vo_falsa()
    with pytest.raises(al.PedidoNoRecogidoError) as exc:
        al.obtener_seguimiento_almacen(sesion, cli, "PROTEST1")
    assert exc.value.estado_nombre == "PENDIENTE"


def test_completado_bloquejat_per_defecte():
    """Per defecte (Neryus) només es admet RECOGIDO: COMPLETADO (estado_id 4,
    també a status=-1) continua sent 'no recogido'."""
    cli, _ = _cli_mock([_resp_json(_resposta([_row(estado_nombre="COMPLETADO", estado_id=4)]))])
    with pytest.raises(al.PedidoNoRecogidoError) as exc:
        al.obtener_seguimiento_almacen(_sesion_vo_falsa(), cli, "PROTEST1")
    assert exc.value.estado_nombre == "COMPLETADO"


def test_completado_admes_si_es_demana_explicitament_uwp():
    """UWP/Desguazon passa estados_admitidos=(RECOGIDO, COMPLETADO)."""
    cli, transport = _cli_mock([_resp_json(_resposta([_row(estado_nombre="COMPLETADO", estado_id=4)]))])
    seg = al.obtener_seguimiento_almacen(
        _sesion_vo_falsa(), cli, "PROTEST1",
        estados_admitidos=(al.ESTAT_RECOGIDO, al.ESTAT_COMPLETADO))
    assert seg.estado_nombre == "COMPLETADO"
    assert seg.piezas[0].numero_seguimiento == "1Z999"
    assert len(transport.peticions) == 1
    assert "status=-1" in str(transport.peticions[0].url)


def test_recogido_segueix_admes_amb_estados_ampliats():
    cli, _ = _cli_mock([_resp_json(_resposta([_row()]))])
    seg = al.obtener_seguimiento_almacen(
        _sesion_vo_falsa(), cli, "PROTEST1",
        estados_admitidos=(al.ESTAT_RECOGIDO, al.ESTAT_COMPLETADO))
    assert seg.estado_nombre == "RECOGIDO"


def test_estat_no_admes_amb_estados_ampliats_llista_els_esperats():
    cli, _ = _cli_mock([
        _resp_json(_resposta([], count=0)),
        _resp_json(_resposta([_row(estado_nombre="ASIGNADO", estado_id=3)])),
    ])
    with pytest.raises(al.PedidoNoRecogidoError) as exc:
        al.obtener_seguimiento_almacen(
            _sesion_vo_falsa(), cli, "PROTEST1",
            estados_admitidos=(al.ESTAT_RECOGIDO, al.ESTAT_COMPLETADO))
    assert exc.value.estados_admitidos == ("RECOGIDO", "COMPLETADO")
    assert "RECOGIDO/COMPLETADO" in str(exc.value)


def test_query_prova_status_menys1_primer():
    """RECOGIDO viu a status=-1 — es troba en una sola crida, sense
    necessitat de caure a status=0."""
    cli, transport = _cli_mock([_resp_json(_resposta([_row()]))])
    sesion = _sesion_vo_falsa()
    al.obtener_seguimiento_almacen(sesion, cli, "PROTEST1")
    assert len(transport.peticions) == 1
    assert "status=-1" in str(transport.peticions[0].url)


def test_query_cau_a_status_0_si_no_trobat_a_menys1():
    cli, transport = _cli_mock([
        _resp_json(_resposta([], count=0)),
        _resp_json(_resposta([_row(estado_nombre="ASIGNADO", estado_id=3)])),
    ])
    sesion = _sesion_vo_falsa()
    with pytest.raises(al.PedidoNoRecogidoError):
        al.obtener_seguimiento_almacen(sesion, cli, "PROTEST1")
    assert len(transport.peticions) == 2
    assert "status=-1" in str(transport.peticions[0].url)
    assert "status=0" in str(transport.peticions[1].url)


def test_pedido_asignado_real_288173_es_troba_i_bloqueja():
    """Payload real (23/09/2026, pedido 288173, estado ASIGNADO/estado_id 3):
    absent a status=-1 (count=0, tal com va reportar l'usuari), present a
    status=0 (count=1) — la guarda RECOGIDO el classifica com a no vàlid
    encara, no com a 'no trobat'."""
    payload_trobat = _resposta([{
        "codigo_pedido": "288173",
        "numero_presupuesto": "PVO-2631653",
        "estado": {"id": 3, "nombre": "ASIGNADO"},
        "piezas": [{
            "id_referencia_plataforma": "922965",
            "numero_seguimiento": "-",
            "transportista": {"id": 1, "nombre": "Recoge cliente"},
        }],
    }])
    cli, transport = _cli_mock([
        _resp_json(_resposta([], count=0)),
        _resp_json(payload_trobat),
    ])
    sesion = _sesion_vo_falsa()
    with pytest.raises(al.PedidoNoRecogidoError) as exc:
        al.obtener_seguimiento_almacen(sesion, cli, "288173")
    assert exc.value.estado_nombre == "ASIGNADO"
    assert len(transport.peticions) == 2


def test_count_diferent_de_1_avorta():
    """No trobat a cap de les dues particions."""
    cli, _ = _cli_mock([
        _resp_json(_resposta([], count=0)),
        _resp_json(_resposta([], count=0)),
    ])
    sesion = _sesion_vo_falsa()
    with pytest.raises(al.PedidoAlmacenNoEncontradoError):
        al.obtener_seguimiento_almacen(sesion, cli, "PROTEST1")


def test_codigo_no_coincident_avorta():
    cli, _ = _cli_mock([_resp_json(_resposta([_row(codigo="ALTRE")]))])
    sesion = _sesion_vo_falsa()
    with pytest.raises(al.PedidoAlmacenNoEncontradoError):
        al.obtener_seguimiento_almacen(sesion, cli, "PROTEST1")


# --- Match per peça / tracking buit -----------------------------------

def test_pieza_por_referencia_match_correcte_sense_creuar_dades():
    seg = al.AlmacenSeguimiento(
        codigo_pedido="PROTEST1", estado_id=5, estado_nombre="RECOGIDO",
        numero_presupuesto="PVO-1",
        piezas=[
            al.AlmacenPieza("REF1", "1Z111", 31, "Fedex"),
            al.AlmacenPieza("REF2", "1Z222", 28, "DB Schenker"),
        ])
    p = al.pieza_por_referencia(seg, "REF2")
    assert p is not None
    assert p.numero_seguimiento == "1Z222"
    assert p.transportista_nombre == "DB Schenker"


def test_pieza_por_referencia_sense_referencia_retorna_primera():
    seg = al.AlmacenSeguimiento(
        codigo_pedido="PROTEST1", estado_id=5, estado_nombre="RECOGIDO",
        numero_presupuesto="PVO-1",
        piezas=[al.AlmacenPieza("REF1", "1Z111", 31, "Fedex")])
    p = al.pieza_por_referencia(seg, None)
    assert p is not None
    assert p.id_referencia_plataforma == "REF1"


# --- buscar_estados_almacen / formatear_estados (informatiu) ----------

def _row_resumen(codigo: str, estado_nombre: str, estado_id: int,
                  almacen_id: int, updated_at: str) -> dict:
    return {
        "id": almacen_id,
        "codigo_pedido": codigo,
        "numero_presupuesto": "PVO-000001",
        "estado": {"id": estado_id, "nombre": estado_nombre},
        "updatedAt": updated_at,
        "piezas": [],
    }


def test_buscar_estados_almacen_no_trobat_en_cap_particio():
    cli, _ = _cli_mock([
        _resp_json(_resposta([], count=0)),
        _resp_json(_resposta([], count=0)),
    ])
    sesion = _sesion_vo_falsa()
    resultats = al.buscar_estados_almacen(sesion, cli, "EPNOEXISTEIX")
    assert resultats == []
    assert al.formatear_estados(resultats) == "Almacén: no trobat"


def test_buscar_estados_almacen_un_sol_resultat():
    fila = _row_resumen("EP14403061018", "PENDIENTE DE DESCARGA", 1, 66483,
                        "2026-09-23T13:30:13.000Z")
    cli, _ = _cli_mock([
        _resp_json(_resposta([fila])),
        _resp_json(_resposta([], count=0)),
    ])
    sesion = _sesion_vo_falsa()
    resultats = al.buscar_estados_almacen(sesion, cli, "EP14403061018")
    assert len(resultats) == 1
    assert resultats[0].estado_nombre == "PENDIENTE DE DESCARGA"
    assert al.formatear_estados(resultats) == "Almacén: PENDIENTE DE DESCARGA"


def test_buscar_estados_almacen_duplicat_real_ricambipro_526374():
    """Cas real (23/09/2026): el mateix codigo_pedido '526374' apareix dues
    vegades a Almacén (dos id diferents) — mai llença, mostra el més
    recent i ho indica."""
    fila_cancelada = _row_resumen("526374", "CANCELADO", 6, 65361,
                                  "2026-09-17T13:25:38.000Z")
    fila_recogida = _row_resumen("526374", "RECOGIDO", 5, 65872,
                                 "2026-09-21T09:29:07.000Z")
    # Ambdues cauen a la partició status=-1 (estado_id 5 i 6 hi viuen).
    cli, transport = _cli_mock([
        _resp_json(_resposta([fila_cancelada, fila_recogida], count=2)),
        _resp_json(_resposta([], count=0)),
    ])
    sesion = _sesion_vo_falsa()
    resultats = al.buscar_estados_almacen(sesion, cli, "526374")
    assert len(resultats) == 2
    assert {r.estado_nombre for r in resultats} == {"CANCELADO", "RECOGIDO"}
    text = al.formatear_estados(resultats)
    assert text.startswith("Almacén: RECOGIDO")
    assert "2 resultats" in text
    # Consulta les dues particions encara que la primera ja doni resultats.
    assert len(transport.peticions) == 2


def test_tracking_guio_es_llegeix_tal_qual_no_bloqueja_a_nivell_global():
    """El '-' com a tracking no llença excepció aquí — és el flux qui ho
    interpreta com 'sense tracking' (guarda per peça, no global)."""
    cli, _ = _cli_mock([_resp_json(_resposta([_row(piezas=[
        {"id_referencia_plataforma": "REF1", "numero_seguimiento": "-",
         "transportista": {"id": 31, "nombre": "Fedex"}},
    ])]))])
    sesion = _sesion_vo_falsa()
    seg = al.obtener_seguimiento_almacen(sesion, cli, "PROTEST1")
    pieza = al.pieza_por_referencia(seg, None)
    assert pieza is not None
    assert pieza.numero_seguimiento == "-"
