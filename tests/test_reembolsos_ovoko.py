"""Tests unitaris per a flujos/reembolsos_ovoko.py — classificació.
No crida cap endpoint real: monkeypatch de vo_client."""
from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import src.crm.vo_client as vc
import src.marketplaces.ovoko.client as ovoko
import src.flujos.reembolsos_ovoko as fo


def _venta(numero_presupuesto: str | None) -> dict:
    presupuesto = {"numero": numero_presupuesto} if numero_presupuesto else {}
    return {"id": 1, "presupuesto": presupuesto}


def _sesion_dummy():
    return object()


def _cli_dummy():
    return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))


# --- _decidir_order -------------------------------------------------------
# (el filtre de "ja té factura" ara viu al client d'Ovoko — es descarta a
# l'origen, mai arriba a _decidir_order — veure test_ovoko_client.py)

def test_no_trobada_venda_a_vo(monkeypatch):
    monkeypatch.setattr(vc, "buscar_ventas_por_pedido", lambda *a, **kw: {})
    monkeypatch.setattr(vc, "lista_desde_respuesta", lambda data: [])
    dev = ovoko.DevolucionOvoko(return_id="r1", order_id="1001")
    resultat = fo._decidir_order(_sesion_dummy(), _cli_dummy(), dev)
    assert len(resultat) == 1
    assert resultat[0].mode == "avisar"
    assert "no trobada venda" in resultat[0].aviso


def test_venda_sense_numero_presupuesto(monkeypatch):
    monkeypatch.setattr(vc, "buscar_ventas_por_pedido", lambda *a, **kw: {})
    monkeypatch.setattr(vc, "lista_desde_respuesta", lambda data: [_venta(None)])
    dev = ovoko.DevolucionOvoko(return_id="r1", order_id="1001")
    resultat = fo._decidir_order(_sesion_dummy(), _cli_dummy(), dev)
    assert len(resultat) == 1
    assert resultat[0].mode == "avisar"
    assert "numero_presupuesto" in resultat[0].aviso


def test_sense_devolucions_a_vo(monkeypatch):
    monkeypatch.setattr(vc, "buscar_ventas_por_pedido", lambda *a, **kw: {})
    monkeypatch.setattr(vc, "lista_desde_respuesta", lambda data: [_venta("PVO-2628771")])
    monkeypatch.setattr(vc, "obtener_devoluciones", lambda *a, **kw: [])
    dev = ovoko.DevolucionOvoko(return_id="r1", order_id="1001")
    resultat = fo._decidir_order(_sesion_dummy(), _cli_dummy(), dev)
    assert len(resultat) == 1
    assert resultat[0].mode == "avisar"
    assert resultat[0].numero_presupuesto == "PVO-2628771"


def test_devolucio_sense_factura_id(monkeypatch):
    monkeypatch.setattr(vc, "buscar_ventas_por_pedido", lambda *a, **kw: {})
    monkeypatch.setattr(vc, "lista_desde_respuesta", lambda data: [_venta("PVO-2628771")])
    monkeypatch.setattr(vc, "obtener_devoluciones",
                        lambda *a, **kw: [vc.Devolucion(numero="DVO-1", piezas=[], factura_id="")])
    dev = ovoko.DevolucionOvoko(return_id="r1", order_id="1001")
    resultat = fo._decidir_order(_sesion_dummy(), _cli_dummy(), dev)
    assert len(resultat) == 1
    assert resultat[0].mode == "avisar"
    assert "factura_id" in resultat[0].aviso


def test_a_pujar_normal(monkeypatch):
    monkeypatch.setattr(vc, "buscar_ventas_por_pedido", lambda *a, **kw: {})
    monkeypatch.setattr(vc, "lista_desde_respuesta", lambda data: [_venta("PVO-2628771")])
    monkeypatch.setattr(vc, "obtener_devoluciones",
                        lambda *a, **kw: [vc.Devolucion(numero="DVO-2603302", piezas=[],
                                                        factura_id="282051")])
    dev = ovoko.DevolucionOvoko(return_id="r1", order_id="1001")
    resultat = fo._decidir_order(_sesion_dummy(), _cli_dummy(), dev)
    assert len(resultat) == 1
    c = resultat[0]
    assert c.mode == "a_pujar"
    assert c.order_id == "1001"
    assert c.invoice_number == "DVO-2603302"
    assert c.factura_id == "282051"


def test_multiples_devolucions_mateix_order_donen_multiples_candidats(monkeypatch):
    monkeypatch.setattr(vc, "buscar_ventas_por_pedido", lambda *a, **kw: {})
    monkeypatch.setattr(vc, "lista_desde_respuesta", lambda data: [_venta("PVO-2628771")])
    monkeypatch.setattr(vc, "obtener_devoluciones", lambda *a, **kw: [
        vc.Devolucion(numero="DVO-1", piezas=[], factura_id="111"),
        vc.Devolucion(numero="CVO-2", piezas=[], factura_id="222"),
    ])
    dev = ovoko.DevolucionOvoko(return_id="r1", order_id="1001")
    resultat = fo._decidir_order(_sesion_dummy(), _cli_dummy(), dev)
    assert len(resultat) == 2
    assert {c.invoice_number for c in resultat} == {"DVO-1", "CVO-2"}
    assert all(c.mode == "a_pujar" for c in resultat)
