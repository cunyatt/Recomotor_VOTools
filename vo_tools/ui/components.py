"""Componentes comunes para montar cualquier pantalla de módulo.

Ningún componente lleva colores propios: todo sale de ``ui/theme.py`` vía
``objectName`` y propiedades dinámicas (``variante``, ``tono``).
"""

from __future__ import annotations

from typing import Callable, Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from vo_tools.ui import theme

TONOS = ("ok", "aviso", "error", "info", "neutro")


def _repulir(w: QWidget) -> None:
    """Tras cambiar una propiedad dinámica, Qt necesita repintar el estilo."""
    w.style().unpolish(w)
    w.style().polish(w)


class Button(QPushButton):
    def __init__(self, texto: str, variante: str = "secundario",
                 on_click: Callable[[], None] | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(texto, parent)
        self.setProperty("variante", variante)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if on_click:
            self.clicked.connect(on_click)


class Badge(QLabel):
    def __init__(self, texto: str = "", tono: str = "neutro",
                 parent: QWidget | None = None) -> None:
        super().__init__(texto, parent)
        self.setObjectName("Badge")
        self.set_tono(tono)

    def set_tono(self, tono: str) -> None:
        self.setProperty("tono", tono)
        _repulir(self)


class Card(QFrame):
    """Tarjeta con título y descripción; si tiene ``on_click`` es pulsable."""

    pulsada = Signal()

    def __init__(self, titulo: str, descripcion: str = "",
                 on_click: Callable[[], None] | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        self.titulo = QLabel(titulo, objectName="CardTitulo")
        self.descripcion = QLabel(descripcion, objectName="TextoSuave")
        self.descripcion.setWordWrap(True)
        lay.addWidget(self.titulo)
        lay.addWidget(self.descripcion)
        self.cuerpo = QVBoxLayout()
        lay.addLayout(self.cuerpo)
        if on_click:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.pulsada.connect(on_click)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 — API de Qt
        if event.button() == Qt.MouseButton.LeftButton:
            self.pulsada.emit()
        super().mouseReleaseEvent(event)


class StatCard(QFrame):
    def __init__(self, titulo: str, valor: str = "—",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StatCard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        self._titulo = QLabel(titulo, objectName="TextoSuave")
        self._valor = QLabel(valor, objectName="StatValor")
        lay.addWidget(self._titulo)
        lay.addWidget(self._valor)

    def set_valor(self, valor: int | str) -> None:
        self._valor.setText(str(valor))

    def valor(self) -> str:
        return self._valor.text()


class InfoBar(QFrame):
    def __init__(self, texto: str = "", tono: str = "info",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("InfoBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        self._texto = QLabel(texto)
        self._texto.setWordWrap(True)
        self._texto.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self._texto, 1)
        if texto:
            self.mostrar(texto, tono)
        else:
            self.hide()

    def mostrar(self, texto: str, tono: str = "info") -> None:
        self._texto.setText(texto)
        self.setProperty("tono", tono)
        _repulir(self)
        self.show()

    def texto(self) -> str:
        return self._texto.text()


class _Estado(QWidget):
    def __init__(self, icono: str, texto: str, tono: str = "neutro",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.addStretch(1)
        self._icono = QLabel(icono, objectName="EstadoIcono")
        self._icono.setProperty("tono", tono)
        self._icono.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._texto = QLabel(texto, objectName="TextoSuave")
        self._texto.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._texto.setWordWrap(True)
        self._texto.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self._icono)
        lay.addWidget(self._texto)
        self._extra = QVBoxLayout()
        lay.addLayout(self._extra)
        lay.addStretch(2)

    def set_texto(self, texto: str) -> None:
        self._texto.setText(texto)

    def texto(self) -> str:
        return self._texto.text()


class EmptyState(_Estado):
    def __init__(self, texto: str = "Nada que mostrar.", parent: QWidget | None = None) -> None:
        super().__init__("○", texto, parent=parent)


class LoadingState(_Estado):
    def __init__(self, texto: str = "Cargando…", parent: QWidget | None = None) -> None:
        super().__init__("⟳", texto, parent=parent)
        barra = QProgressBar()
        barra.setRange(0, 0)  # indeterminada
        barra.setTextVisible(False)
        barra.setFixedWidth(220)
        self._extra.addWidget(barra, alignment=Qt.AlignmentFlag.AlignCenter)


class ErrorState(_Estado):
    def __init__(self, texto: str = "Algo ha fallado.", parent: QWidget | None = None) -> None:
        super().__init__("⚠", texto, tono="error", parent=parent)


class DataTable(QTableWidget):
    """Tabla de solo lectura. ``set_filas`` acepta, por fila, un tono opcional
    que colorea la columna ``columna_tono`` con la paleta activa."""

    def __init__(self, columnas: Sequence[str], columna_tono: int | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(0, len(columnas), parent)
        self.setHorizontalHeaderLabels(list(columnas))
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setAlternatingRowColors(True)
        self.verticalHeader().setVisible(False)
        self.setShowGrid(False)
        cab = self.horizontalHeader()
        cab.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        cab.setStretchLastSection(True)
        # Sin orden inicial: las filas salen como llegan hasta que se pulsa una cabecera.
        cab.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self._columna_tono = columna_tono

    def set_filas(self, filas: Sequence[Sequence[str]],
                  tonos: Sequence[str | None] | None = None) -> None:
        self.setSortingEnabled(False)
        self.setRowCount(len(filas))
        for r, fila in enumerate(filas):
            for c, valor in enumerate(fila):
                item = QTableWidgetItem(str(valor))
                if tonos and tonos[r] and c == self._columna_tono:
                    item.setForeground(theme.color(tonos[r]))
                self.setItem(r, c, item)
        self.setSortingEnabled(True)

    def valor(self, fila: int, columna: int) -> str:
        item = self.item(fila, columna)
        return item.text() if item else ""


# --- Diálogos nativos (QMessageBox) -----------------------------------------

def confirmar(parent: QWidget | None, titulo: str, texto: str) -> bool:
    """Sustituye al "escribe SI" de la consola. Por defecto, No."""
    caja = QMessageBox(QMessageBox.Icon.Question, titulo, texto,
                       QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                       parent)
    caja.button(QMessageBox.StandardButton.Yes).setText("Sí, continuar")
    caja.button(QMessageBox.StandardButton.No).setText("No")
    caja.setDefaultButton(QMessageBox.StandardButton.No)
    return caja.exec() == QMessageBox.StandardButton.Yes


def avisar(parent: QWidget | None, titulo: str, texto: str, tono: str = "info") -> None:
    icono = {"error": QMessageBox.Icon.Critical,
             "aviso": QMessageBox.Icon.Warning}.get(tono, QMessageBox.Icon.Information)
    QMessageBox(icono, titulo, texto, QMessageBox.StandardButton.Ok, parent).exec()


def cabecera_modulo(titulo: str, subtitulo: str) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 8)
    lay.addWidget(QLabel(titulo, objectName="TituloModulo"))
    lay.addWidget(QLabel(subtitulo, objectName="Subtitulo"))
    return w
