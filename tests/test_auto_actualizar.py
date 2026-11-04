"""Consulta automática de pendientes cada 30 min / 1 h (menú del avatar)."""

import pytest

from vo_tools import launcher, pendientes


@pytest.fixture
def ventana(qapp, monkeypatch):
    llamadas = []
    monkeypatch.setattr(launcher.MainWindow, "consultar_pendientes",
                        lambda self: llamadas.append("consulta"))
    win = launcher.MainWindow()
    anterior = win._ajustes.value(launcher._CLAVE_AUTO)  # el del PC: se deja como estaba
    win._ajustes.remove(launcher._CLAVE_AUTO)
    win.llamadas = llamadas
    yield win
    win._ajustes.remove(launcher._CLAVE_AUTO)
    if anterior is not None:
        win._ajustes.setValue(launcher._CLAVE_AUTO, anterior)


def test_por_defecto_cada_30_minutos(ventana):
    ventana._aplicar_auto_actualizar(ventana.minutos_auto_actualizar())
    assert ventana.minutos_auto_actualizar() == 30
    assert ventana._timer_pendientes.isActive()
    assert ventana._timer_pendientes.interval() == 30 * 60_000
    textos = [a.text() for a in ventana.menu_perfil.actions()]
    assert {"Desactivada", "Cada 30 minutos", "Cada hora"} <= set(textos)


def test_cambiar_intervalo_se_guarda_y_desactivar_para_el_temporizador(ventana):
    ventana.acciones_auto[60].trigger()
    assert ventana.minutos_auto_actualizar() == 60
    assert ventana._timer_pendientes.interval() == 60 * 60_000
    ventana.acciones_auto[0].trigger()
    assert ventana.minutos_auto_actualizar() == 0
    assert not ventana._timer_pendientes.isActive()


def test_valor_raro_guardado_vuelve_al_defecto(ventana):
    ventana._ajustes.setValue(launcher._CLAVE_AUTO, "cada rato")
    assert ventana.minutos_auto_actualizar() == launcher.MINUTOS_AUTO_DEFECTO
    ventana._ajustes.setValue(launcher._CLAVE_AUTO, 7)
    assert ventana.minutos_auto_actualizar() == launcher.MINUTOS_AUTO_DEFECTO


def test_la_vuelta_solo_consulta_y_se_salta_si_hay_trabajo(ventana, monkeypatch):
    ventana._auto_actualizar()
    assert ventana.llamadas == ["consulta"]
    monkeypatch.setattr(pendientes.Resumen, "ocupado", lambda self: True)
    ventana._auto_actualizar()
    assert ventana.llamadas == ["consulta"]
    monkeypatch.setattr(pendientes.Resumen, "ocupado", lambda self: False)
    ventana._procesador = object()  # «Procesar todo» en marcha
    ventana._auto_actualizar()
    assert ventana.llamadas == ["consulta"]
