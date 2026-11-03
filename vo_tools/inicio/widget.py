"""Pantalla de Inicio: una tarjeta por módulo, pintada desde modules.py, con
los pendientes de cada plataforma que trae la consulta de fondo
(``vo_tools.pendientes``). Si una plataforma falla, su tarjeta lo dice."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from vo_tools import pendientes
from vo_tools.modules import modulos_visibles
from vo_tools.ui.components import Badge, Button, Card, cabecera_modulo

_COLUMNAS = 3


def _tono(estado: pendientes.Estado) -> str:
    if estado.cargando:
        return "neutro"
    if estado.error:
        return "error"
    if estado.pendientes is None:
        return "neutro"
    return "aviso" if estado.pendientes else "ok"


class InicioWidget(QWidget):
    abrir_modulo = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.btn_actualizar = Button("Actualizar", "secundario", self.actualizar)
        self.btn_actualizar.setToolTip("Vuelve a consultar los pendientes de todas las "
                                       "plataformas (solo lectura).")
        lay.addWidget(cabecera_modulo("Inicio", "Facturas y envíos de los marketplaces",
                                      acciones=(self.btn_actualizar,)))

        rejilla_w = QWidget(objectName="Fondo")
        rejilla = QGridLayout(rejilla_w)
        rejilla.setSpacing(12)
        self.tarjetas: dict[str, Card] = {}
        # Por fuente: insignia con el recuento y texto del error (oculto si no hay).
        self.contadores: dict[str, Badge] = {}
        self.errores: dict[str, QLabel] = {}
        otros = [m for m in modulos_visibles() if m.key != "inicio"]
        for i, m in enumerate(otros):
            card = Card(m.title, m.descripcion,
                        on_click=lambda k=m.key: self.abrir_modulo.emit(k))
            fuentes = pendientes.de_modulo(m.key)
            if not m.migrado:
                badge = Badge("Todavía en consola", "aviso")
                badge.setToolTip(m.en_consola)
                card.cuerpo.addWidget(badge, alignment=Qt.AlignmentFlag.AlignLeft)
            elif not fuentes:
                card.cuerpo.addWidget(Badge("En la app", "ok"),
                                      alignment=Qt.AlignmentFlag.AlignLeft)
            for f in fuentes:
                badge = Badge()
                error = QLabel(objectName="TextoSuave")
                error.setWordWrap(True)
                error.hide()
                card.cuerpo.addWidget(badge, alignment=Qt.AlignmentFlag.AlignLeft)
                card.cuerpo.addWidget(error)
                self.contadores[f.key] = badge
                self.errores[f.key] = error
            self.tarjetas[m.key] = card
            rejilla.addWidget(card, i // _COLUMNAS, i % _COLUMNAS)
        rejilla.setRowStretch(len(otros) // _COLUMNAS + 1, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(rejilla_w)
        lay.addWidget(scroll, 1)

        pendientes.resumen().cambiado.connect(self._pintar_fuente)
        for key in self.contadores:
            self._pintar_fuente(key)

    def actualizar(self) -> None:
        pendientes.resumen().actualizar()

    def _pintar_fuente(self, key: str) -> None:
        if key not in self.contadores:
            return
        r = pendientes.resumen()
        f, estado = pendientes.buscar(key), r.estado(key)
        badge = self.contadores[key]
        badge.setText(f"{f.nombre}: {estado.texto()}" if f.nombre else estado.texto())
        badge.set_tono(_tono(estado))
        badge.setToolTip(f"Consultado a las {estado.hora:%H:%M}" if estado.hora else "")
        error = self.errores[key]
        error.setText(estado.error)
        error.setVisible(bool(estado.error) and not estado.cargando)
        self.btn_actualizar.setEnabled(not r.ocupado())
