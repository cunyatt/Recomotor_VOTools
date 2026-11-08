"""Ventana «Asignar conversación» como el menú de respond.io (08/11/2026)."""

from vo_tools.chats import asignar as a

# Ya en el orden del conector: sin equipo primero, luego por equipo.
AGENTES = [
    ("205", "RECOMOTOR COMERCIAL", ""),
    ("264", "Raul Campos", ""),
    ("123", "Marc Cuñat", "Recambios"),
    ("255", "Venta Online", "Recambios"),
    ("113", "Gerard Palau", "Atención Cliente VO"),
    ("963", "Maru", "Atención Cliente VO"),
]


def test_orden_como_respondio_con_el_actual_arriba():
    salida = [(t, x) for t, x, _ag in a.filas(AGENTES, "Marc Cuñat")]
    assert salida == [
        (a.ACTUAL, "Marc Cuñat"), (a.QUITAR, a.DESASIGNAR),
        (a.AGENTE, "RECOMOTOR COMERCIAL"), (a.AGENTE, "Raul Campos"),
        (a.EQUIPO, "Recambios"), (a.AGENTE, "Venta Online"),          # Marc ya no sale aquí
        (a.EQUIPO, "Atención Cliente VO"), (a.AGENTE, "Gerard Palau"), (a.AGENTE, "Maru")]


def test_sin_asignado_no_hay_desasignar():
    tipos = [t for t, _x, _ag in a.filas(AGENTES, "")]
    assert a.ACTUAL not in tipos and a.QUITAR not in tipos
    assert tipos.count(a.EQUIPO) == 2
