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


def test_buscar_por_nombre_o_equipo_y_elegir(qapp):
    d = a.DialogoAsignar("Cliente", "Marc Cuñat", AGENTES)
    d.buscar.setText("atencion")                       # sin acento ni mayúsculas
    visibles = [d.lista.item(i).text().strip() for i in range(d.lista.count())
                if not d.lista.item(i).isHidden()]
    assert visibles == ["Atención Cliente VO", "Gerard Palau", "Maru"]
    d.buscar.setText("raul")
    assert [i.text() for i in d.elegibles()] == ["Raul Campos"]
    d.buscar.returnPressed.emit()                      # Intro = el primero
    assert d.result() == d.DialogCode.Accepted and d.elegido == ("264", "Raul Campos", "")


def test_desasignar_y_cabeceras_no_se_eligen(qapp):
    d = a.DialogoAsignar("Cliente", "Marc Cuñat", AGENTES)
    items = [d.lista.item(i) for i in range(d.lista.count())]
    cabecera = next(i for i in items if i.text() == "Recambios")
    d._elegir(cabecera)
    actual = items[0]
    d._elegir(actual)
    assert d.result() != d.DialogCode.Accepted          # ni cabecera ni el actual
    d._elegir(items[1])                                 # «Desasignar»
    assert d.result() == d.DialogCode.Accepted and d.elegido is None
