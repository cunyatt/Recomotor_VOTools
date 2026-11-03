"""Una sola paleta y una hoja de estilos para toda la app, en claro y oscuro
al estilo Windows 11. Se cambia en caliente con ``aplicar_tema``; por
defecto sigue el modo de Windows.

Los widgets no escriben colores a mano: usan ``objectName``/propiedades que
la hoja de estilos ya conoce, o ``color(token)`` para pintar celdas.
"""

from __future__ import annotations

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

from vo_tools import APP_NOMBRE

MODOS = ("sistema", "claro", "oscuro")

_CLARO: dict[str, str] = {
    "fondo": "#f3f3f3",
    "superficie": "#ffffff",
    "superficie_alt": "#f9f9f9",
    "lateral": "#ebebeb",
    "borde": "#e0e0e0",
    "texto": "#1b1b1b",
    "texto_suave": "#5d5d5d",
    "acento": "#005fb8",
    "acento_hover": "#1975c5",
    "acento_texto": "#ffffff",
    "seleccion": "#dcebfa",
    "ok": "#0f7b0f",
    "aviso": "#9d5d00",
    "error": "#c42b1c",
    "info": "#005fb8",
    "neutro": "#5d5d5d",
}

_OSCURO: dict[str, str] = {
    "fondo": "#202020",
    "superficie": "#2b2b2b",
    "superficie_alt": "#323232",
    "lateral": "#1c1c1c",
    "borde": "#3d3d3d",
    "texto": "#ffffff",
    "texto_suave": "#c5c5c5",
    "acento": "#60cdff",
    "acento_hover": "#7ad6ff",
    "acento_texto": "#000000",
    "seleccion": "#2f4a5f",
    "ok": "#6ccb5f",
    "aviso": "#fce100",
    "error": "#ff99a4",
    "info": "#60cdff",
    "neutro": "#c5c5c5",
}

_activa: dict[str, str] = dict(_CLARO)
_modo_efectivo = "claro"


def _ajustes() -> QSettings:
    return QSettings("RecomotorAHK", APP_NOMBRE)


def cargar_preferencia() -> str:
    modo = str(_ajustes().value("tema", "sistema"))
    return modo if modo in MODOS else "sistema"


def guardar_preferencia(modo: str) -> None:
    _ajustes().setValue("tema", modo)


def _sistema_oscuro() -> bool:
    hints = QGuiApplication.styleHints()
    return hints.colorScheme() == Qt.ColorScheme.Dark


def modo_efectivo() -> str:
    return _modo_efectivo


def color(token: str) -> QColor:
    return QColor(_activa.get(token, _activa["texto"]))


def paleta() -> dict[str, str]:
    return dict(_activa)


def _hoja_estilos(p: dict[str, str]) -> str:
    return f"""
QWidget {{ color: {p['texto']}; font-family: "Segoe UI Variable Text", "Segoe UI"; font-size: 10pt; }}
QMainWindow, QWidget#Fondo {{ background: {p['fondo']}; }}
QWidget#Lateral {{ background: {p['lateral']}; border-right: 1px solid {p['borde']}; }}
QLabel#TituloApp {{ font-size: 13pt; font-weight: 600; padding: 4px 8px; }}
QLabel#Version, QLabel#Subtitulo, QLabel#TextoSuave {{ color: {p['texto_suave']}; }}
QLabel#TituloModulo {{ font-size: 18pt; font-weight: 600; }}
QLabel#SeccionLateral {{ color: {p['texto_suave']}; font-size: 9pt; padding: 10px 10px 2px 10px; }}

QListWidget#Menu {{ background: transparent; border: none; outline: none; }}
QListWidget#Menu::item {{ padding: 8px 10px; border-radius: 6px; margin: 1px 4px; }}
QListWidget#Menu::item:hover {{ background: {p['superficie_alt']}; }}
QListWidget#Menu::item:selected {{ background: {p['seleccion']}; color: {p['texto']}; }}

QFrame#Card, QFrame#StatCard {{ background: {p['superficie']}; border: 1px solid {p['borde']}; border-radius: 8px; }}
QFrame#Card:hover {{ border-color: {p['acento']}; }}
QLabel#CardTitulo {{ font-size: 11pt; font-weight: 600; }}
QLabel#StatValor {{ font-size: 20pt; font-weight: 600; }}

QPushButton {{ background: {p['superficie']}; border: 1px solid {p['borde']}; border-radius: 5px; padding: 6px 14px; }}
QPushButton:hover {{ background: {p['superficie_alt']}; }}
QPushButton:disabled {{ color: {p['texto_suave']}; }}
QPushButton[variante="primario"] {{ background: {p['acento']}; color: {p['acento_texto']}; border-color: {p['acento']}; }}
QPushButton[variante="primario"]:hover {{ background: {p['acento_hover']}; }}
QPushButton[variante="primario"]:disabled {{ background: {p['borde']}; color: {p['texto_suave']}; border-color: {p['borde']}; }}
QPushButton[variante="peligro"] {{ color: {p['error']}; }}

QLabel#Badge {{ border-radius: 9px; padding: 1px 8px; font-size: 9pt; font-weight: 600; border: 1px solid {p['borde']}; }}
QLabel#Badge[tono="ok"] {{ color: {p['ok']}; border-color: {p['ok']}; }}
QLabel#Badge[tono="aviso"] {{ color: {p['aviso']}; border-color: {p['aviso']}; }}
QLabel#Badge[tono="error"] {{ color: {p['error']}; border-color: {p['error']}; }}
QLabel#Badge[tono="info"] {{ color: {p['info']}; border-color: {p['info']}; }}

QFrame#InfoBar {{ background: {p['superficie']}; border: 1px solid {p['borde']}; border-left: 4px solid {p['info']}; border-radius: 6px; }}
QFrame#InfoBar[tono="ok"] {{ border-left-color: {p['ok']}; }}
QFrame#InfoBar[tono="aviso"] {{ border-left-color: {p['aviso']}; }}
QFrame#InfoBar[tono="error"] {{ border-left-color: {p['error']}; }}

QLabel#EstadoIcono {{ font-size: 28pt; color: {p['texto_suave']}; }}
QLabel#EstadoIcono[tono="error"] {{ color: {p['error']}; }}

QTableWidget {{ background: {p['superficie']}; alternate-background-color: {p['superficie_alt']};
               border: 1px solid {p['borde']}; border-radius: 6px; gridline-color: {p['borde']};
               selection-background-color: {p['seleccion']}; selection-color: {p['texto']}; }}
QHeaderView::section {{ background: {p['superficie_alt']}; border: none; border-bottom: 1px solid {p['borde']};
                       padding: 6px; font-weight: 600; }}
QCheckBox, QComboBox {{ padding: 2px; }}
QComboBox {{ background: {p['superficie']}; border: 1px solid {p['borde']}; border-radius: 5px; padding: 4px 8px; }}
QProgressBar {{ border: none; background: {p['borde']}; border-radius: 2px; max-height: 4px; }}
QProgressBar::chunk {{ background: {p['acento']}; border-radius: 2px; }}
"""


def _qpalette(p: dict[str, str]) -> QPalette:
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(p["fondo"]))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(p["texto"]))
    pal.setColor(QPalette.ColorRole.Base, QColor(p["superficie"]))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(p["superficie_alt"]))
    pal.setColor(QPalette.ColorRole.Text, QColor(p["texto"]))
    pal.setColor(QPalette.ColorRole.Button, QColor(p["superficie"]))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(p["texto"]))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(p["acento"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(p["acento_texto"]))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(p["superficie"]))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(p["texto"]))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(p["texto_suave"]))
    return pal


def aplicar_tema(app: QApplication, modo: str = "sistema") -> str:
    """Aplica el tema y devuelve el modo efectivo ("claro" | "oscuro")."""
    global _modo_efectivo
    oscuro = modo == "oscuro" or (modo == "sistema" and _sistema_oscuro())
    _modo_efectivo = "oscuro" if oscuro else "claro"
    _activa.clear()
    _activa.update(_OSCURO if oscuro else _CLARO)
    app.setStyle("Fusion")
    app.setPalette(_qpalette(_activa))
    app.setStyleSheet(_hoja_estilos(_activa))
    return _modo_efectivo
