"""Iconos de línea (estilo del diseño Recomotor) dibujados desde SVG propio.

``icono(nombre, token)`` devuelve un QIcon pintado con un color de la paleta
activa, así sirve igual en claro y en oscuro.
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from vo_tools.ui import theme

# Trazos en una caja de 24x24, sin relleno.
_TRAZOS: dict[str, str] = {
    "inicio": '<path d="M3 11l9-8 9 8"/><path d="M5 10v10h5v-6h4v6h5V10"/>',
    "factura": '<path d="M14 3H6v18h12V7z"/><path d="M14 3v4h4"/><path d="M9 12h6M9 16h6"/>',
    "envio": '<path d="M2 6h12v10H2z"/><path d="M14 10h4l3 3v3h-7"/>'
             '<circle cx="6" cy="18" r="2"/><circle cx="17" cy="18" r="2"/>',
    "paquete": '<path d="M12 2l9 5v10l-9 5-9-5V7z"/><path d="M3 7l9 5 9-5M12 12v10"/>',
    "reembolso": '<path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/>',
    "correo": '<path d="M3 5h18v14H3z"/><path d="M3 6l9 7 9-7"/>',
    "mensaje": '<path d="M4 5h16v11H9l-5 4z"/><path d="M8 9h8M8 12h5"/>',
    "izquierda": '<path d="M15 6l-6 6 6 6"/>',
    "derecha": '<path d="M9 6l6 6-6 6"/>',
    "buscar": '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>',
}


def nombres() -> tuple[str, ...]:
    return tuple(_TRAZOS)


def _svg(nombre: str, color_hex: str) -> bytes:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
            f'stroke="{color_hex}" stroke-width="1.8" stroke-linecap="round" '
            f'stroke-linejoin="round">{_TRAZOS[nombre]}</svg>').encode()


def icono(nombre: str, token: str = "texto", tam: int = 20) -> QIcon:
    render = QSvgRenderer(QByteArray(_svg(nombre, theme.color(token).name())))
    pix = QPixmap(tam * 2, tam * 2)  # doble resolución para pantallas escaladas
    pix.fill(Qt.GlobalColor.transparent)
    pintor = QPainter(pix)
    render.render(pintor, QRectF(0, 0, tam * 2, tam * 2))
    pintor.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)
