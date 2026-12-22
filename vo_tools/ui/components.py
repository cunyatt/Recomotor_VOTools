"""Componentes comunes para montar cualquier pantalla de módulo.

Ningún componente lleva colores propios: todo sale de ``ui/theme.py`` vía
``objectName`` y propiedades dinámicas (``variante``, ``tono``).
"""

from __future__ import annotations

from typing import Callable, Sequence

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from vo_tools import uso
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
        # Registro de uso (usuario 08/11/2026): qué botón se pulsa, nunca datos.
        self.clicked.connect(lambda *_a: uso.registrar("boton", self.text()))
        if on_click:
            self.clicked.connect(on_click)


class Badge(QLabel):
    def __init__(self, texto: str = "", tono: str = "neutro",
                 parent: QWidget | None = None) -> None:
        super().__init__(texto, parent)
        self.setObjectName("Badge")
        # Pastilla del tamaño de su texto: en una tarjeta alta no debe estirarse.
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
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
        self.cuerpo.setSpacing(6)
        lay.addLayout(self.cuerpo)
        # Si la fila de la rejilla es más alta, el hueco queda abajo y el
        # contenido se queda arriba en todas las tarjetas.
        lay.addStretch(1)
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
    """Tabla de solo lectura al estilo del diseño Recomotor: cabecera gris,
    filas altas separadas por una línea.

    ``set_filas`` acepta, por fila, un tono opcional: la columna
    ``columna_tono`` se pinta como estado («● En curs») en ese color. La
    columna ``columna_destacada`` (el identificador) va en verde y negrita.
    """

    ALTO_FILA = 60

    def __init__(self, columnas: Sequence[str], columna_tono: int | None = None,
                 columna_destacada: int | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(0, len(columnas), parent)
        self.setHorizontalHeaderLabels(list(columnas))
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setAlternatingRowColors(False)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(self.ALTO_FILA)
        self.setShowGrid(False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._columna_destacada = columna_destacada
        cab = self.horizontalHeader()
        cab.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        cab.setStretchLastSection(True)
        # Títulos a la izquierda, como el texto de las celdas: centrados parecían
        # desplazados respecto a su columna.
        cab.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        # Sin orden inicial: las filas salen como llegan hasta que se pulsa una cabecera.
        cab.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self._columna_tono = columna_tono

    # Clave de la fila guardada en su primera celda: al ordenar por una
    # cabecera las filas cambian de sitio y el índice ya no sirve.
    ROL_CLAVE = Qt.ItemDataRole.UserRole + 1

    def set_filas(self, filas: Sequence[Sequence[str]],
                  tonos: Sequence[str | None] | None = None,
                  claves: Sequence[str] | None = None) -> None:
        self.setSortingEnabled(False)
        self.setRowCount(len(filas))
        for r, fila in enumerate(filas):
            for c, valor in enumerate(fila):
                texto = str(valor)
                tono = tonos[r] if tonos else None
                es_estado = tono and c == self._columna_tono
                item = QTableWidgetItem(f"●  {texto}" if es_estado else texto)
                item.setData(Qt.ItemDataRole.UserRole, texto)
                if es_estado or c == self._columna_destacada:
                    item.setForeground(theme.color(tono if es_estado else "destacado"))
                    fuente = item.font()
                    fuente.setWeight(QFont.Weight.DemiBold)
                    item.setFont(fuente)
                if c == 0 and claves is not None:
                    item.setData(self.ROL_CLAVE, claves[r])
                self.setItem(r, c, item)
        self.setSortingEnabled(True)

    def clave_de_fila(self, fila: int) -> str | None:
        item = self.item(fila, 0)
        return item.data(self.ROL_CLAVE) if item else None

    def valor(self, fila: int, columna: int) -> str:
        """Texto de la celda sin el punto de estado."""
        item = self.item(fila, columna)
        return item.data(Qt.ItemDataRole.UserRole) if item else ""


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
    caja = QMessageBox(icono, titulo, texto, QMessageBox.StandardButton.Ok, parent)
    caja.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    caja.exec()


class Divisor(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Divisor")
        self.setFrameShape(QFrame.Shape.NoFrame)


class Avatar(QLabel):
    """Círculo con la inicial del usuario."""

    TAM = 40

    def __init__(self, nombre: str, parent: QWidget | None = None) -> None:
        super().__init__((nombre.strip()[:1] or "?").upper(), parent)
        self.setObjectName("Avatar")
        self.setFixedSize(self.TAM, self.TAM)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)


class Logo(QWidget):
    """Logo del diseño: cuadrado redondeado blanco con la «r» negrita cursiva.
    Se dibuja a mano: con un QLabel la letra salía fina y descentrada."""

    TAM = 40

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Logo")
        self.setFixedSize(self.TAM, self.TAM)

    def paintEvent(self, _evento) -> None:  # noqa: N802 — nombre de Qt
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        color = theme.color("lateral_texto")
        p.setPen(QPen(color, 2.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(1.5, 1.5, self.width() - 3, self.height() - 3), 9, 9)
        fuente = QFont()
        fuente.setFamilies(["Segoe UI", "Helvetica Neue", "Arial"])  # Windows / macOS
        fuente.setPixelSize(int(self.height() * 0.55))
        fuente.setWeight(QFont.Weight.Black)
        fuente.setItalic(True)
        p.setFont(fuente)
        p.setPen(color)
        # La cursiva inclina la letra a la derecha: 1 px a la izquierda la centra.
        p.drawText(QRectF(-1, -1, self.width(), self.height()),
                   Qt.AlignmentFlag.AlignCenter, "r")
        p.end()


class Perfil(QFrame):
    """Avatar + nombre + rol de la barra lateral; al pulsarlo abre el menú de
    ajustes del usuario (tema)."""

    pulsado = Signal()

    def __init__(self, nombre: str, rol: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Perfil")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Ajustes")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 6, 4, 6)
        lay.setSpacing(12)
        self.avatar = Avatar(nombre or "?")
        self.nombre = QLabel(nombre or "Sin usuario de VO", objectName="UsuarioNombre")
        self.rol = QLabel(rol, objectName="UsuarioRol")
        self.datos = QWidget()
        datos = QVBoxLayout(self.datos)
        datos.setContentsMargins(0, 0, 0, 0)
        datos.setSpacing(0)
        datos.addWidget(self.nombre)
        datos.addWidget(self.rol)
        lay.addWidget(self.avatar)
        lay.addWidget(self.datos, 1)

    def mouseReleaseEvent(self, evento) -> None:  # noqa: N802 — nombre de Qt
        if evento.button() == Qt.MouseButton.LeftButton and self.rect().contains(
                evento.position().toPoint()):
            self.pulsado.emit()
        super().mouseReleaseEvent(evento)


def cabecera_modulo(titulo: str, subtitulo: str,
                    acciones: Sequence[QWidget] = ()) -> QWidget:
    """Título grande, subtítulo, botones a la derecha y línea debajo."""
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 14)
    lay.setSpacing(4)
    fila = QHBoxLayout()
    textos = QVBoxLayout()
    textos.setSpacing(2)
    if titulo:  # dentro de una pestaña el título lo pone el contenedor
        textos.addWidget(QLabel(titulo, objectName="TituloModulo"))
    sub = QLabel(subtitulo, objectName="Subtitulo")
    # Que baje de línea en vez de forzar una ventana más ancha que la pantalla.
    sub.setWordWrap(True)
    textos.addWidget(sub)
    fila.addLayout(textos, 1)
    for accion in acciones:
        fila.addWidget(accion, alignment=Qt.AlignmentFlag.AlignTop)
    lay.addLayout(fila)
    lay.addSpacing(12)
    lay.addWidget(Divisor())
    return w
