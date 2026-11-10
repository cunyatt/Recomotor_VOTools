"""Importes y fechas en formato español."""

import pytest

from vo_tools import formato


@pytest.mark.parametrize("valor, esperado", [
    ("243.3700", "243,37 €"),
    ("81.9300", "81,93 €"),
    (123.535, "123,54 €"),
    ("1234.5", "1.234,50 €"),
    ("0", "0,00 €"),
    ("", ""),
    (None, ""),
    ("n/d", "n/d"),
])
def test_importe(valor, esperado):
    assert formato.importe(valor) == esperado


@pytest.mark.parametrize("valor, esperado", [
    ("2026-11-03T15:38:25.033", "03/11/2026 15:38"),
    ("2026-11-03T12:45:18.96", "03/11/2026 12:45"),
    ("2026-11-03T11:45:06.4", "03/11/2026 11:45"),
    ("2026-11-03", "03/11/2026 00:00"),
    ("", ""),
    ("ayer", "ayer"),
])
def test_fecha(valor, esperado):
    assert formato.fecha(valor) == esperado


def test_fila_opisto_facturas_con_formato(qapp):
    import recomotor_conectors.marketplaces.opisto.client as oc
    from vo_tools.opisto.widget import OpistoFacturasWidget
    campos = {f: "" for f in oc.PedidoLigero.__dataclass_fields__}
    p = oc.PedidoLigero(**{**campos, "id": "32666335", "cliente": "ICD",
                           "total": "243.3700", "fecha": "2026-11-03T15:38:25.033"})
    celdas, _estado, _tono = OpistoFacturasWidget().fila(p)
    assert celdas[3:5] == ["03/11/2026 15:38", "243,37 €"]
