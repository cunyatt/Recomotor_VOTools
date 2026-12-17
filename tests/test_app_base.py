"""Piezas comunes de la app: registro de módulos, ventana, tema, hilos, errores."""

import pytest

import src.marketplaces.pro.client as pro
from vo_tools import errores, modules
from vo_tools.workers import run_in_thread


def test_claves_de_modulo_unicas_y_inicio_primero():
    claves = [m.key for m in modules.MODULOS]
    assert len(claves) == len(set(claves))
    assert claves[0] == "inicio"


def test_pendientes_de_migrar_dicen_donde_estan_en_consola():
    for m in modules.MODULOS:
        if not m.migrado:
            assert m.en_consola.startswith("Iniciar.bat"), m.key


def test_modulos_fuera_del_instalador_solo_en_compilado(monkeypatch):
    import sys

    from vo_tools import edicion
    monkeypatch.setattr(edicion, "MODULOS_FUERA_DEL_INSTALADOR", frozenset({"ovoko"}))
    assert edicion.modulo_visible("ovoko")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert not edicion.modulo_visible("ovoko")
    assert edicion.modulo_visible("opisto")


def test_ventana_abre_inicio_y_cada_modulo(qapp):
    from vo_tools.inicio.widget import InicioWidget
    from vo_tools.launcher import MainWindow
    from vo_tools.pendiente.widget import PendienteWidget

    win = MainWindow()
    assert isinstance(win.modulo_actual(), InicioWidget)
    for m in modules.modulos_visibles():
        w = win.abrir(m.key)
        assert win.modulo_actual() is w
        if not m.migrado:
            assert isinstance(w, PendienteWidget)
            assert m.en_consola in w.estado.texto()
    # Abrir dos veces reutiliza el mismo widget.
    assert win.abrir("neryus_uwp") is win.abrir("neryus_uwp")


def test_tarjeta_de_inicio_abre_su_modulo(qapp):
    from vo_tools.launcher import MainWindow
    from vo_tools.neryus_uwp.widget import NeryusUwpWidget

    win = MainWindow()
    win.modulo_actual().tarjetas["neryus_uwp"].pulsada.emit()
    assert isinstance(win.modulo_actual(), NeryusUwpWidget)


def test_cambio_de_tema_en_caliente(qapp, monkeypatch):
    from vo_tools.ui import theme
    monkeypatch.setattr(theme, "guardar_preferencia", lambda modo: None)

    assert theme.aplicar_tema(qapp, "oscuro") == "oscuro"
    fondo_oscuro = theme.color("fondo").name()
    assert theme.aplicar_tema(qapp, "claro") == "claro"
    assert theme.color("fondo").name() != fondo_oscuro


def test_letra_inter_del_diseno_va_dentro_de_la_app(qapp):
    """Sin la Inter incluida, en los PCs de la oficina salía Segoe UI."""
    from PySide6.QtGui import QFontDatabase, QFontInfo

    from vo_tools.ui import theme

    assert theme.cargar_fuentes()
    assert set(QFontDatabase.styles(theme.FUENTE)) >= {"Regular", "Medium", "SemiBold", "Bold"}
    assert QFontInfo(qapp.font()).family() == theme.FUENTE


def test_run_in_thread_devuelve_resultado_y_progreso(qapp, esperar_hilos):
    vistos, resultado = [], []

    def trabajo(x, progreso):
        progreso("mitad")
        return x * 2

    run_in_thread(trabajo, 21, on_ok=resultado.append, on_progreso=vistos.append)
    esperar_hilos()
    assert resultado == [42]
    assert vistos == ["mitad"]


def test_run_in_thread_devuelve_el_error(qapp, esperar_hilos):
    errores_vistos = []

    def trabajo():
        raise ValueError("boom")

    run_in_thread(trabajo, on_ok=lambda r: pytest.fail("no debía ir bien"),
                  on_error=errores_vistos.append)
    esperar_hilos()
    assert isinstance(errores_vistos[0], ValueError)


def test_error_de_credenciales_dice_que_bat_ejecutar():
    texto = errores.describir_error(pro.SinCredencialesProError("faltan"))
    assert "set_Credenciales_Pro.bat" in texto
    assert "inesperado" in errores.describir_error(RuntimeError("x"))


def test_cada_modulo_tiene_icono_existente(qapp):
    from vo_tools.ui import iconos
    for m in modules.MODULOS:
        assert m.icon_name in iconos.nombres(), m.key
        assert not iconos.icono(m.icon_name, "lateral_texto").isNull()


def test_barra_lateral_plegada_solo_iconos(qapp):
    from vo_tools.launcher import MainWindow
    win = MainWindow()
    win.set_plegado(True, guardar=False)
    assert win.lateral.width() < 100
    textos = [win.menu.item(i).text() for i in range(win.menu.count())]
    assert all(t == "" for t in textos)
    win.set_plegado(False, guardar=False)
    assert "Neryus / UWP" in [win.menu.item(i).text() for i in range(win.menu.count())]


def test_tema_se_cambia_desde_el_menu_del_perfil(qapp, monkeypatch):
    from vo_tools.launcher import MainWindow
    from vo_tools.ui import theme
    guardados = []
    monkeypatch.setattr(theme, "guardar_preferencia", guardados.append)

    win = MainWindow()
    assert set(win.acciones_tema) == set(theme.MODOS)
    win.acciones_tema["oscuro"].trigger()
    assert guardados == ["oscuro"]
    assert theme.modo_efectivo() == "oscuro"
    assert win.acciones_tema["oscuro"].isChecked()
    assert not win.acciones_tema["claro"].isChecked()
    # Plegada, el avatar sigue a la vista para abrir el menú.
    win.set_plegado(True, guardar=False)
    assert not win.perfil.datos.isVisibleTo(win) and win.avatar.isVisibleTo(win)
    theme.aplicar_tema(qapp, "claro")


def test_tabla_pinta_estado_con_punto_y_valor_limpio(qapp):
    from vo_tools.ui.components import DataTable
    t = DataTable(["ID", "Estado"], columna_tono=1, columna_destacada=0)
    t.set_filas([["1042", "En curso"]], ["ok"])
    assert t.item(0, 1).text() == "●  En curso"
    assert t.valor(0, 1) == "En curso"


def test_medidas_de_letra_escaladas_en_macos(monkeypatch):
    """macOS cuenta 72 ppp y Windows 96: sin escalar, en el Mac todo salía pequeño."""
    from vo_tools.ui import theme

    monkeypatch.setattr(theme, "ESCALA_PT", 96 / 72)
    assert theme.pt(9) == 12
    hoja = theme._escalar_hoja("QLabel { font-size: 10.5pt; padding: 4px; } a { font-size: 12pt; }")
    assert hoja == "QLabel { font-size: 14.0pt; padding: 4px; } a { font-size: 16.0pt; }"
    monkeypatch.setattr(theme, "ESCALA_PT", 1.0)
    assert theme.pt(10.5) == 10.5
    assert theme._escalar_hoja("x { font-size: 9.5pt; }") == "x { font-size: 9.5pt; }"
