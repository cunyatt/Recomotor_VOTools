"""«Procesar todo» del Inicio: un resumen, lotes delicados aparte y las
pantallas procesadas una detrás de otra. Sin red: pantallas falsas."""

from dataclasses import dataclass

import pytest

from vo_tools import procesar_todo as pt
from vo_tools.lote import ESTADO_OK, Resultado
from vo_tools.ui import components
from vo_tools.ui import lote as lote_ui


@dataclass
class C:
    id: str
    modo: str


def _pantalla(nombre, delicado="", preparar=True):
    procesados = []

    class P(lote_ui.PantallaLote):
        TITULO = nombre
        COLUMNAS = ("ID", "x", "Estado", "Detalle")

        def fn_clasificar(self):
            return lambda: []

        def fn_procesar(self):
            def procesar(elegidos, *, confirmado, dry_run, progreso=None):
                assert confirmado and not dry_run
                procesados.extend(c.id for c in elegidos)
                return [Resultado(c.id, ESTADO_OK) for c in elegidos]
            return procesar

        def clave(self, c):
            return c.id

        def es_procesable(self, c):
            return c.modo != "no"

        def fila(self, c):
            return [c.id, "", "", ""], "ok", "ok"

        def lotes(self, pendientes):
            return [("NORMAL", [c for c in pendientes if c.modo == "n"]),
                    ("DELICADO", [c for c in pendientes if c.modo == "d"])]

        def lote_delicado(self, nombre_lote):
            return nombre_lote == delicado

        def preparar_proceso(self):
            return preparar

    P.procesados = procesados
    return P


class _Entorno:
    pass


@pytest.fixture
def entorno(pantalla_lote, monkeypatch):
    e = _Entorno()
    e.respuestas, e.preguntas, e.avisos = {}, [], []

    def confirmar(padre, titulo, texto):
        e.preguntas.append(titulo)
        return e.respuestas.get(titulo, True)

    monkeypatch.setattr(components, "confirmar", confirmar)
    monkeypatch.setattr(components, "avisar", lambda *a, **k: e.avisos.append(a[1]))
    monkeypatch.setattr(lote_ui, "avisar", lambda *a, **k: pytest.fail("aviso por pantalla"))
    return e


def _crear(pantalla_lote, clase, filas):
    w = pantalla_lote(clase)
    w._al_clasificar(filas)
    return w


def test_resumen_marca_los_delicados(entorno, pantalla_lote):
    a = _crear(pantalla_lote, _pantalla("Ecooparts", delicado="DELICADO"),
               [C("1", "n"), C("2", "d"), C("3", "no")])
    plan = pt.recoger_plan([a])
    assert [(n, [c.id for c in lote]) for n, lote in plan[0].lotes] == [
        ("NORMAL", ["1"]), ("DELICADO", ["2"])]
    texto = pt.texto_resumen(plan)
    assert "¿Procesar 2 pendiente(s) en 1 pantalla(s)?" in texto
    assert "DELICADO: 1  (se confirmará aparte)" in texto and "NORMAL: 1\n" in texto


def test_sin_aceptar_el_resumen_no_se_procesa_nada(entorno, pantalla_lote):
    clase = _pantalla("A")
    a = _crear(pantalla_lote, clase, [C("1", "n")])
    entorno.respuestas["Procesar todo"] = False
    assert not pt.ProcesarTodo(None, [a]).empezar()
    assert clase.procesados == []


def test_lote_delicado_rechazado_se_salta(entorno, pantalla_lote):
    clase = _pantalla("Neryus", delicado="DELICADO")
    a = _crear(pantalla_lote, clase, [C("1", "n"), C("2", "d")])
    entorno.respuestas["Lote DELICADO"] = False
    resumenes = []
    p = pt.ProcesarTodo(None, [a])
    p.acabado.connect(resumenes.append)
    assert p.empezar()
    assert entorno.preguntas == ["Procesar todo", "Lote DELICADO"]
    assert clase.procesados == ["1"]
    assert resumenes == [[("Neryus", "1 correcto(s), 0 con fallo o sin verificar.")]]


def test_procesa_todas_las_pantallas_seguidas_con_un_solo_resumen(entorno, pantalla_lote):
    ca, cb = _pantalla("A"), _pantalla("B", delicado="DELICADO")
    cc = _pantalla("C", preparar=False)
    a = _crear(pantalla_lote, ca, [C("1", "n"), C("2", "n")])
    b = _crear(pantalla_lote, cb, [C("3", "d")])
    c = _crear(pantalla_lote, cc, [C("4", "n")])
    vacia = _crear(pantalla_lote, _pantalla("D"), [C("5", "no")])
    resumenes = []
    p = pt.ProcesarTodo(None, [a, b, c, vacia])
    p.acabado.connect(resumenes.append)
    assert p.empezar()
    assert (ca.procesados, cb.procesados, cc.procesados) == (["1", "2"], ["3"], [])
    assert [e for e, _ in resumenes[0]] == ["A", "B"]  # C no se preparó, D sin pendientes
    assert entorno.preguntas == ["Procesar todo", "Lote DELICADO"]
    assert pt.recoger_plan([a, b]) == []  # ya procesados: nada en una segunda vuelta


def test_sin_pendientes_avisa(entorno, pantalla_lote):
    a = _crear(pantalla_lote, _pantalla("A"), [])
    assert not pt.ProcesarTodo(None, [a]).empezar()
    assert entorno.avisos == ["Procesar todo"] and entorno.preguntas == []


def test_ventana_recoge_las_pantallas_de_todas_las_fuentes(qapp):
    from vo_tools import pendientes
    from vo_tools.launcher import MainWindow
    win = MainWindow()
    inicio = win.modulo_actual()
    fuentes = sorted(p.FUENTE for p in win.pantallas_lote())
    assert fuentes == sorted(f.key for f in pendientes.FUENTES)
    assert win.modulo_actual() is inicio  # no cambia la vista
    assert inicio.btn_procesar.text() == "Procesar todo"


def test_lotes_delicados_de_las_plataformas(qapp):
    from vo_tools.ecooparts.widget import EcoopartsEnviosWidget
    from vo_tools.neryus_uwp.pedidos_widget import CrearPedidosNeryusWidget
    assert EcoopartsEnviosWidget().lote_delicado("ROTURAS TOTALES")
    assert not EcoopartsEnviosWidget().lote_delicado("ENVÍOS")
    assert CrearPedidosNeryusWidget().lote_delicado("NO DISPONIBLE EN PRO")
    assert not CrearPedidosNeryusWidget().lote_delicado("CREAR VENTAS")
