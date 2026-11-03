"""Pantalla de un módulo aún no pasado a la app: dice dónde está en consola."""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget

from vo_tools.modules import ModuleDef
from vo_tools.ui.components import EmptyState, cabecera_modulo


class PendienteWidget(QWidget):
    def __init__(self, modulo: ModuleDef) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(cabecera_modulo(modulo.title, modulo.subtitle))
        self.estado = EmptyState(
            f"{modulo.descripcion}\n\nEste módulo todavía no está en la app.\n"
            f"Mientras tanto se usa desde el menú de consola: {modulo.en_consola}")
        lay.addWidget(self.estado, 1)
