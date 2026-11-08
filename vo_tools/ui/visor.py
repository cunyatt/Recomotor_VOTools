"""Visor de imágenes dentro de VOTools (usuario 08/11/2026: las fotos se amplían en la
aplicación, sin abrir el navegador).

Se abre ajustada a la ventana. Rueda del ratón = zoom; «+», «−», «Ajustar» y «100 %»;
flechas ◀ ▶ (o del teclado) para pasar entre las fotos; Esc cierra. Con zoom, clic y
arrastrar mueve la imagen (cursor de mano).
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from vo_tools.ui.components import Button

ZOOM_MIN, ZOOM_MAX, PASO = 0.05, 8.0, 1.25


class _Area(QScrollArea):
    """La rueda hace zoom (no desplaza), como en un visor de fotos; con zoom, clic y
    arrastrar mueve la imagen (usuario 08/11/2026)."""

    def __init__(self, visor: "VisorImagenes") -> None:
        super().__init__()
        self._visor = visor
        self._desde = None          # (posición del ratón, barras) al empezar a arrastrar

    def se_puede_mover(self) -> bool:
        return self.horizontalScrollBar().maximum() > 0 or self.verticalScrollBar().maximum() > 0

    def cursor_segun_zoom(self) -> None:
        forma = Qt.CursorShape.OpenHandCursor if self.se_puede_mover() else Qt.CursorShape.ArrowCursor
        self.viewport().setCursor(forma)

    def mousePressEvent(self, evento) -> None:  # noqa: N802 — API de Qt
        if evento.button() == Qt.MouseButton.LeftButton and self.se_puede_mover():
            self._desde = (evento.position().toPoint(), self.horizontalScrollBar().value(),
                           self.verticalScrollBar().value())
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            evento.accept()
            return
        super().mousePressEvent(evento)

    def mouseMoveEvent(self, evento) -> None:  # noqa: N802 — API de Qt
        if self._desde is None:
            super().mouseMoveEvent(evento)
            return
        inicio, h, v = self._desde
        delta = evento.position().toPoint() - inicio
        self.horizontalScrollBar().setValue(h - delta.x())
        self.verticalScrollBar().setValue(v - delta.y())
        evento.accept()

    def mouseReleaseEvent(self, evento) -> None:  # noqa: N802 — API de Qt
        if self._desde is not None and evento.button() == Qt.MouseButton.LeftButton:
            self._desde = None
            self.cursor_segun_zoom()
            evento.accept()
            return
        super().mouseReleaseEvent(evento)

    def wheelEvent(self, evento) -> None:  # noqa: N802 — API de Qt
        if evento.angleDelta().y() > 0:
            self._visor.acercar()
        elif evento.angleDelta().y() < 0:
            self._visor.alejar()
        evento.accept()


class VisorImagenes(QDialog):
    def __init__(self, rutas: list[str], indice: int = 0, parent: QWidget | None = None,
                 titulo: str = "Imagen") -> None:
        super().__init__(parent)
        self.rutas = [r for r in rutas if r and Path(r).is_file()]
        self.indice = min(max(indice, 0), max(len(self.rutas) - 1, 0))
        self.zoom = 1.0
        self.ajustada = True
        self._titulo = titulo
        self._pixmap = QPixmap()
        self.resize(1000, 750)
        lay = QVBoxLayout(self)
        self.area = _Area(self)
        self.area.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.imagen = QLabel()
        self.imagen.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.area.setWidget(self.imagen)
        self.area.setWidgetResizable(False)
        lay.addWidget(self.area, 1)
        barra = QHBoxLayout()
        self.btn_anterior = Button("◀", "secundario", lambda: self.mover(-1))
        self.btn_siguiente = Button("▶", "secundario", lambda: self.mover(1))
        self.posicion = QLabel()
        barra.addWidget(self.btn_anterior)
        barra.addWidget(self.posicion)
        barra.addWidget(self.btn_siguiente)
        barra.addStretch(1)
        for texto, accion in (("−", self.alejar), ("+", self.acercar),
                              ("Ajustar", self.ajustar), ("100 %", self.tamano_real)):
            barra.addWidget(Button(texto, "secundario", accion))
        barra.addWidget(Button("Cerrar", "primario", self.accept))
        lay.addLayout(barra)
        for tecla, accion in ((Qt.Key.Key_Left, lambda: self.mover(-1)),
                              (Qt.Key.Key_Right, lambda: self.mover(1)),
                              (Qt.Key.Key_Plus, self.acercar), (Qt.Key.Key_Minus, self.alejar),
                              (Qt.Key.Key_0, self.ajustar)):
            QShortcut(QKeySequence(tecla), self, activated=accion)
        self._cargar()

    # --- Imagen actual ------------------------------------------------------------
    def _cargar(self) -> None:
        self._pixmap = QPixmap(self.rutas[self.indice]) if self.rutas else QPixmap()
        varias = len(self.rutas) > 1
        for b in (self.btn_anterior, self.btn_siguiente):
            b.setVisible(varias)
        self.posicion.setText(f"{self.indice + 1} / {len(self.rutas)}" if varias else "")
        nombre = Path(self.rutas[self.indice]).name if self.rutas else ""
        self.setWindowTitle(f"{self._titulo} · {nombre}" if nombre else self._titulo)
        self.ajustar()

    def mover(self, paso: int) -> None:
        if len(self.rutas) > 1:
            self.indice = (self.indice + paso) % len(self.rutas)
            self._cargar()

    # --- Zoom -----------------------------------------------------------------------
    def _pintar(self) -> None:
        if self._pixmap.isNull():
            self.imagen.setText("No se ha podido abrir la imagen.")
            self.imagen.adjustSize()
            return
        tam = self._pixmap.size() * self.zoom
        self.imagen.setPixmap(self._pixmap.scaled(
            tam, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        self.imagen.resize(self.imagen.pixmap().size())
        self.area.cursor_segun_zoom()               # mano = se puede arrastrar

    def _zoom_ajustado(self) -> float:
        if self._pixmap.isNull():
            return 1.0
        hueco = self.area.viewport().size()
        return min(hueco.width() / self._pixmap.width(), hueco.height() / self._pixmap.height(),
                   1.0)

    def ajustar(self) -> None:
        self.ajustada = True
        self.zoom = self._zoom_ajustado()
        self._pintar()

    def tamano_real(self) -> None:
        self.ajustada = False
        self.zoom = 1.0
        self._pintar()

    def acercar(self) -> None:
        self.ajustada = False
        self.zoom = min(self.zoom * PASO, ZOOM_MAX)
        self._pintar()

    def alejar(self) -> None:
        self.ajustada = False
        self.zoom = max(self.zoom / PASO, ZOOM_MIN)
        self._pintar()

    def resizeEvent(self, evento) -> None:  # noqa: N802 — API de Qt
        super().resizeEvent(evento)
        if self.ajustada:
            self.ajustar()


def mostrar_imagenes(parent: QWidget | None, rutas: list[str], indice: int = 0,
                     titulo: str = "Imagen") -> VisorImagenes | None:
    """Abre el visor (no bloquea la pantalla de detrás). None si no hay ninguna imagen."""
    visor = VisorImagenes(rutas, indice, parent, titulo)
    if not visor.rutas:
        visor.deleteLater()
        return None
    visor.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    visor.show()
    return visor
