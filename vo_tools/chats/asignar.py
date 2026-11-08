"""Ventana «Asignar conversación» (respond.io), como el menú de respond.io (usuario
08/11/2026): buscador arriba, el asignado actual, «Desasignar», los agentes sin
equipo y después cada equipo con su cabecera. Un clic elige (luego se confirma)."""

from __future__ import annotations

import unicodedata

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from vo_tools.ui import theme

DESASIGNAR = "Desasignar"
ACTUAL, QUITAR, AGENTE, EQUIPO = "actual", "quitar", "agente", "equipo"
_TIPO = Qt.ItemDataRole.UserRole
_AGENTE = Qt.ItemDataRole.UserRole + 1
_BUSCAR = Qt.ItemDataRole.UserRole + 2

Agente = tuple[str, str, str]          # (id, nombre, equipo)


def filas(agentes: list[Agente], actual: str = "") -> list[tuple[str, str, Agente | None]]:
    """(tipo, texto, agente) en el orden del menú de respond.io. ``agentes`` ya viene
    ordenado (sin equipo primero, luego por equipo). El asignado actual sale arriba
    (y no dentro de su equipo); «Desasignar» solo si hay alguien asignado."""
    actual = (actual or "").strip()
    del_actual = next((a for a in agentes if a[1] == actual), None) if actual else None
    salida: list[tuple[str, str, Agente | None]] = []
    if actual:
        salida += [(ACTUAL, actual, del_actual), (QUITAR, DESASIGNAR, None)]
    resto = [a for a in agentes if a is not del_actual]
    salida += [(AGENTE, a[1], a) for a in resto if not a[2]]
    equipo = None
    for a in (a for a in resto if a[2]):
        if a[2] != equipo:
            equipo = a[2]
            salida.append((EQUIPO, equipo, None))
        salida.append((AGENTE, a[1], a))
    return salida


def normalizar(texto: str) -> str:
    """Sin mayúsculas ni acentos, para buscar «atencion» y encontrar «Atención»."""
    return "".join(c for c in unicodedata.normalize("NFD", texto.casefold())
                   if unicodedata.category(c) != "Mn")


class DialogoAsignar(QDialog):
    def __init__(self, cliente: str, actual: str, agentes: list[Agente],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Asignar conversación")
        self.resize(360, 540)
        self.elegido: Agente | None = None
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"¿A quién se asigna {cliente}?"))
        self.buscar = QLineEdit(placeholderText="Buscar")
        self.buscar.setClearButtonEnabled(True)
        self.buscar.textChanged.connect(self.filtrar)
        self.buscar.returnPressed.connect(self._elegir_primero)
        lay.addWidget(self.buscar)
        self.lista = QListWidget()
        self.lista.itemClicked.connect(self._elegir)
        self.lista.itemActivated.connect(self._elegir)
        lay.addWidget(self.lista, 1)
        self._llenar(filas(agentes, actual))
        self.buscar.setFocus()

    def _llenar(self, contenido: list[tuple[str, str, Agente | None]]) -> None:
        suave = theme.color("texto_suave")
        for tipo, texto, agente in contenido:
            item = QListWidgetItem()
            item.setData(_TIPO, tipo)
            item.setData(_AGENTE, agente)
            item.setData(_BUSCAR, normalizar(" ".join(
                x for x in (texto, agente[2] if agente else "") if x)))
            if tipo == EQUIPO:
                item.setText(texto)
                item.setFlags(Qt.ItemFlag.NoItemFlags)       # cabecera: no se elige
                item.setForeground(suave)
                fuente = QFont(item.font())
                fuente.setBold(True)
                item.setFont(fuente)
            elif tipo == ACTUAL:
                item.setText(f"✓ {texto}  (asignado ahora)")
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)      # ya lo tiene: no se elige
                fuente = QFont(item.font())
                fuente.setBold(True)
                item.setFont(fuente)
            elif tipo == QUITAR:
                item.setText(f"⊘ {texto}")
            else:
                item.setText(f"    {texto}" if agente and agente[2] else texto)
            self.lista.addItem(item)

    def filtrar(self, texto: str = "") -> None:
        """Por nombre o por equipo («recambios» deja todo ese equipo); las cabeceras
        sin nadie visible se esconden."""
        buscado = normalizar(texto.strip())
        cabecera = None
        con_visibles = False
        for i in range(self.lista.count()):
            item = self.lista.item(i)
            tipo = item.data(_TIPO)
            if tipo == EQUIPO:
                if cabecera is not None:
                    cabecera.setHidden(not con_visibles)
                cabecera, con_visibles = item, False
                continue
            agente = item.data(_AGENTE)
            en_equipo = tipo == AGENTE and bool(agente and agente[2])
            visible = not buscado or buscado in item.data(_BUSCAR)
            item.setHidden(not visible)
            if visible and en_equipo:
                con_visibles = True
        if cabecera is not None:
            cabecera.setHidden(not con_visibles)

    def elegibles(self) -> list[QListWidgetItem]:
        return [self.lista.item(i) for i in range(self.lista.count())
                if not self.lista.item(i).isHidden()
                and self.lista.item(i).data(_TIPO) in (AGENTE, QUITAR)]

    def _elegir_primero(self) -> None:
        visibles = self.elegibles()
        if visibles:
            self._elegir(visibles[0])

    def _elegir(self, item: QListWidgetItem) -> None:
        tipo = item.data(_TIPO)
        if tipo not in (AGENTE, QUITAR):
            return
        self.elegido = item.data(_AGENTE) if tipo == AGENTE else None
        self.accept()

    def keyPressEvent(self, evento) -> None:  # noqa: N802 — API de Qt
        if evento.key() == Qt.Key.Key_Down and self.buscar.hasFocus():
            visibles = self.elegibles()
            if visibles:
                self.lista.setFocus()
                self.lista.setCurrentItem(visibles[0])
            return
        super().keyPressEvent(evento)


def elegir_agente(parent: QWidget | None, cliente: str, actual: str,
                  agentes: list[Agente]) -> tuple[bool, Agente | None]:
    """(elegido?, agente). agente None = desasignar."""
    dialogo = DialogoAsignar(cliente, actual, agentes, parent)
    ok = dialogo.exec() == QDialog.DialogCode.Accepted
    return ok, dialogo.elegido
