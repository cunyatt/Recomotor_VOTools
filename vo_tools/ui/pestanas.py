"""Contenedor con título grande y pestañas (estilo «Informes» del diseño
Recomotor). Cada pestaña es una ``PantallaLote`` con ``EN_PESTANA = True``."""

from __future__ import annotations

from typing import Sequence

from PySide6.QtWidgets import QLabel, QTabWidget, QVBoxLayout, QWidget


class PantallaPestanas(QWidget):
    def __init__(self, titulo: str, pestanas: Sequence[tuple[str, QWidget]]) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(QLabel(titulo, objectName="TituloModulo"))
        self.pestanas = QTabWidget()
        self.pestanas.setDocumentMode(False)
        self.paginas: list[QWidget] = []
        for nombre, w in pestanas:
            self.pestanas.addTab(w, nombre)
            self.paginas.append(w)
        lay.addWidget(self.pestanas, 1)

    def al_cambiar_tema(self) -> None:
        for w in self.paginas:
            if hasattr(w, "al_cambiar_tema"):
                w.al_cambiar_tema()
