"""Tests del seguiment d'una venta de VO (vo_client.obtener_seguimiento_venta).

Bug real (28/10/2026): el transportista_id 22 (DHL Parcel) no era al mapa de
transportistes coneguts, així que sempre es feia servir el fallback `/envios` per
TELÈFON del client, que podia agafar l'envio d'ALTRE pedido del mateix client i
es va marcar el tracking equivocat a 7 pedidos d'Ecooparts. Sense xarxa."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))
import src.crm.vo_client as vc


def _venta(tid=22, trk="2541741560", fecha="2026-10-22 10:00:00.000", **extra) -> dict:
    return {
        "envios": [{"numero_seguimiento": trk, "fecha": fecha, "cancelado": 0,
                    "transportista_id": tid,
                    "destinatario": {"telefono": "600000000"}}],  # on el busca _telefono_de_venta
        "presupuesto": {"servicios_envio": [{"transportista_id": tid}]},
        "piezas": [{"id_referencia_plataforma": "264570"}],
        **extra,
    }


def _no_fallback():
    """Si es crida el fallback per telèfon, el test ha de fallar."""
    boom = AssertionError("no s'hauria de buscar l'envio per telèfon d'un transportista conegut")
    return (patch.object(vc, "buscar_envios_por_telefono", side_effect=boom),
            patch.object(vc, "extraer_mejor_envio", side_effect=boom))


def test_el_22_es_un_transportista_conegut_dhl():
    assert vc._TRANSPORTISTA_NOMBRE[22] == "DHL"
    assert vc._TRANSPORTISTA_NOMBRE[39] == "DHL"
    assert vc._TRANSPORTISTA_NOMBRE[28] == "DB Schenker"


def test_extraer_datos_amb_transportista_22_dona_dhl_i_el_tracking_propi():
    d = vc.extraer_datos_seguimiento_de_venta(_venta())
    assert d["transportista"] == "DHL" and d["transportista_id"] == 22
    assert d["num_seguimiento"] == "2541741560"


def test_obtener_seguimiento_amb_22_torna_el_propi_sense_fallback_per_telefon():
    """Cas real: el fallback triava l'envio d'un altre pedido del mateix client."""
    p1, p2 = _no_fallback()
    with p1, p2:
        d = vc.obtener_seguimiento_venta(object(), object(), _venta(tid=22))
    assert d["transportista_id"] == 22
    assert d["num_seguimiento"] == "2541741560"


def test_obtener_seguimiento_amb_39_i_28_segueix_sense_fallback():
    for tid in (39, 28):
        p1, p2 = _no_fallback()
        with p1, p2:
            d = vc.obtener_seguimiento_venta(object(), object(), _venta(tid=tid, trk="ABC123"))
        assert d["num_seguimiento"] == "ABC123"


def test_transportista_desconegut_segueix_usant_el_fallback_per_telefon():
    """Proveedor (id 1) i altres ids desconeguts: el fallback `/envios` es manté."""
    envio_altre = {"numero_seguimiento": "XYZ999", "fecha": "2026-10-23 09:00:00.000",
                   "transportista": {"id": 17, "nombre": "MRW"}, "piezas": []}
    with patch.object(vc, "buscar_envios_por_telefono", return_value=[envio_altre]) as b, \
         patch.object(vc, "extraer_mejor_envio", return_value=envio_altre):
        d = vc.obtener_seguimiento_venta(object(), object(), _venta(tid=1, trk="-"))
    b.assert_called_once()
    assert d["num_seguimiento"] == "XYZ999"
    assert d["transportista"] == "MRW"


def test_venta_amb_22_sense_tracking_propi_no_inventa_res_sense_telefon():
    """Cap envio amb tracking: extraer_datos retorna None i, sense telèfon, no hi ha res."""
    venta = _venta(tid=22, trk="-")
    venta["envios"][0]["destinatario"] = {}
    assert vc.extraer_datos_seguimiento_de_venta(venta) is None
    assert vc.obtener_seguimiento_venta(object(), object(), venta) is None
