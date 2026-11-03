"""Pantalla de Inicio: una tarjeta por módulo, pintada desde modules.py."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QScrollArea, QVBoxLayout, QWidget

from vo_tools.modules import modulos_visibles
from vo_tools.ui.components import Badge, Card, cabecera_modulo

_COLUMNAS = 3


class InicioWidget(QWidget):
    abrir_modulo = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(cabecera_modulo("Inicio", "Facturas y envíos de los marketplaces"))

        rejilla_w = QWidget(objectName="Fondo")
        rejilla = QGridLayout(rejilla_w)
        rejilla.setSpacing(12)
        self.tarjetas: dict[str, Card] = {}
        otros = [m for m in modulos_visibles() if m.key != "inicio"]
        for i, m in enumerate(otros):
            card = Card(m.title, m.descripcion,
                        on_click=lambda k=m.key: self.abrir_modulo.emit(k))
            if m.migrado:
                badge = Badge("En la app", "ok")
            else:
                badge = Badge("Todavía en consola", "aviso")
                badge.setToolTip(m.en_consola)
            card.cuerpo.addWidget(badge, alignment=Qt.AlignmentFlag.AlignLeft)
            self.tarjetas[m.key] = card
            rejilla.addWidget(card, i // _COLUMNAS, i % _COLUMNAS)
        rejilla.setRowStretch(len(otros) // _COLUMNAS + 1, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(rejilla_w)
        lay.addWidget(scroll, 1)
