"""«Procesar todo» del Inicio: procesa de una vez los pendientes de todas las
plataformas con lo que ya trajo la consulta de fondo.

Confirmación (decisión del usuario, 04/11/2026): un único resumen con todo
lo que se va a hacer y, aparte, uno a uno los lotes delicados
(``PantallaLote.lote_delicado``: roturas totales de Ecooparts, «No
disponible» de Neryus). Después cada pantalla procesa sus lotes en orden,
una detrás de otra, y al final sale un resumen por plataforma.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget

from vo_tools.ui import components
from vo_tools.ui.lote import PantallaLote

_MAX_LINEAS = 6


@dataclass
class Paso:
    pantalla: PantallaLote
    lotes: list[tuple[str, list]] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(len(lote) for _, lote in self.lotes)


def recoger_plan(pantallas: Sequence[PantallaLote]) -> list[Paso]:
    plan = []
    for p in pantallas:
        lotes = p.lotes_pendientes()
        if lotes:
            plan.append(Paso(p, list(lotes)))
    return plan


def texto_resumen(plan: Sequence[Paso]) -> str:
    lineas = []
    for paso in plan:
        lineas.append(f"{paso.pantalla.etiqueta_fuente()}:")
        for nombre, lote in paso.lotes:
            marca = "  (se confirmará aparte)" if paso.pantalla.lote_delicado(nombre) else ""
            lineas.append(f"   · {nombre}: {len(lote)}{marca}")
    total = sum(p.total for p in plan)
    return (f"¿Procesar {total} pendiente(s) en {len(plan)} pantalla(s)?\n\n"
            + "\n".join(lineas)
            + "\n\nSe escribe de verdad en cada plataforma.")


def _texto_lote(pantalla: PantallaLote, nombre: str, lote: list) -> str:
    lista = "\n".join(f"  · {pantalla.linea_confirmacion(c)}" for c in lote[:_MAX_LINEAS])
    if len(lote) > _MAX_LINEAS:
        lista += f"\n  … y {len(lote) - _MAX_LINEAS} más"
    aviso = pantalla.aviso_confirmacion(nombre)
    return (f"¿{pantalla.TEXTO_PROCESAR}: {len(lote)} en {nombre} "
            f"({pantalla.etiqueta_fuente()})?\n\n{lista}" + (f"\n\n{aviso}" if aviso else ""))


class ProcesarTodo(QObject):
    """Confirma y procesa el plan pantalla a pantalla. ``acabado`` lleva el
    resumen final [(etiqueta, texto)]."""

    acabado = Signal(list)

    def __init__(self, padre: QWidget, pantallas: Sequence[PantallaLote]) -> None:
        super().__init__(padre)
        self._padre = padre
        self._pantallas = list(pantallas)
        self._cola: list[Paso] = []
        self._actual: Paso | None = None
        self.resumen: list[tuple[str, str]] = []

    def confirmar_plan(self) -> list[Paso]:
        """Resumen + lotes delicados. Devuelve lo que se va a procesar ([] = nada)."""
        plan = recoger_plan(self._pantallas)
        if not plan:
            components.avisar(self._padre, "Procesar todo",
                              "No hay nada pendiente de procesar. Pulsa «Actualizar» para "
                              "volver a consultar.")
            return []
        if not components.confirmar(self._padre, "Procesar todo", texto_resumen(plan)):
            return []
        final = []
        for paso in plan:
            lotes = [(n, lote) for n, lote in paso.lotes
                     if not paso.pantalla.lote_delicado(n)
                     or components.confirmar(self._padre, f"Lote {n}",
                                             _texto_lote(paso.pantalla, n, lote))]
            if lotes and paso.pantalla.preparar_proceso():
                final.append(Paso(paso.pantalla, lotes))
        return final

    def empezar(self) -> bool:
        self._cola = self.confirmar_plan()
        if not self._cola:
            return False
        self._siguiente()
        return True

    def _siguiente(self) -> None:
        if self._actual is not None:
            self._actual.pantalla.terminado.disconnect(self._siguiente)
            self.resumen.append((self._actual.pantalla.etiqueta_fuente(),
                                 self._actual.pantalla.ultimo_resumen or "Sin resultado."))
        while self._cola:
            self._actual = self._cola.pop(0)
            self._actual.pantalla.terminado.connect(self._siguiente)
            if self._actual.pantalla.procesar_lotes(self._actual.lotes, silencioso=True):
                return
            self._actual.pantalla.terminado.disconnect(self._siguiente)
            self.resumen.append((self._actual.pantalla.etiqueta_fuente(),
                                 "No se ha podido empezar (pantalla ocupada)."))
        self._actual = None
        self.acabado.emit(self.resumen)
