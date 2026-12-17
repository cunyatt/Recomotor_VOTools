"""Una sola paleta y una hoja de estilos para toda la app, en claro y oscuro.
Se cambia en caliente con ``aplicar_tema``; por defecto sigue el modo del
sistema (Windows o macOS).

Colores sacados del diseño corporativo de Recomotor ("Disseny Motors amb
colors Recomotor", 03/11/2026): barra lateral verde, botón principal verde,
buscar/enlaces en azul, estados con punto de color y pastillas suaves. El
diseño solo trae modo claro; el oscuro es una adaptación propia.

La letra es Inter, como en el diseño. Va dentro de la app (``assets/fonts``,
licencia OFL) porque en los PCs de la oficina no está instalada y sin ella
Qt cae a Segoe UI, más pequeña y fina (en macOS, a la letra del sistema).

Las medidas se escriben en puntos de Windows (96 ppp). macOS cuenta 72 ppp:
la misma cifra sale un 25 % más pequeña, así que ``pt`` la escala allí.

Los widgets no escriben colores a mano: usan ``objectName``/propiedades que
la hoja de estilos ya conoce, o ``color(token)`` para pintar celdas e iconos.
"""

from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

from vo_tools import APP_NOMBRE

MODOS = ("sistema", "claro", "oscuro")
TEXTO_SISTEMA = "Como macOS" if sys.platform == "darwin" else "Como Windows"

FUENTE = "Inter"
TAM_BASE = 10.5  # pt; el diseño usa una letra más grande que la de Windows
# Qt en macOS usa 72 ppp lógicos y en Windows 96: sin escalar, todo sale pequeño.
ESCALA_PT = 96 / 72 if sys.platform == "darwin" else 1.0
# Letras de reserva si falta Inter: Windows y luego macOS.
_RESERVA = '"Segoe UI Variable Text", "Segoe UI", "Helvetica Neue", "Arial"'


def pt(puntos: float) -> float:
    """Puntos de diseño (medidos en Windows) en puntos de Qt de este sistema."""
    return round(puntos * ESCALA_PT, 2)


def _escalar_hoja(hoja: str) -> str:
    if ESCALA_PT == 1.0:
        return hoja
    return re.sub(r"(\d+(?:\.\d+)?)pt\b", lambda m: f"{pt(float(m.group(1)))}pt", hoja)

_CLARO: dict[str, str] = {
    "fondo": "#ffffff",
    "superficie": "#ffffff",
    "superficie_alt": "#f4f4f4",   # cabecera de tabla, cajas de nota
    "borde": "#e6e6e6",
    "borde_fuerte": "#d4d4d4",
    "texto": "#1b1b1b",
    "texto_suave": "#6b6b70",
    "lateral": "#215733",
    "lateral_activo": "#3c6e4c",
    "lateral_hover": "#2d6340",
    "lateral_texto": "#ffffff",
    "lateral_suave": "#bcd0c2",
    "primario": "#215733",
    "primario_hover": "#2b6b40",
    "primario_texto": "#ffffff",
    "acento": "#1d6ef3",           # botón de buscar
    "acento_hover": "#3b82f6",
    "enlace": "#1a5fd0",
    "destacado": "#1e7a40",        # identificador principal de la fila
    "seleccion": "#eef6f0",
    "avatar": "#2ce8c7",
    "avatar_texto": "#123524",
    "ok": "#1e7a40",
    "ok_fondo": "#e3f3e6",
    "aviso": "#b2530c",
    "aviso_fondo": "#fef3c6",
    "error": "#b42323",
    "error_fondo": "#fee1e1",
    "info": "#1a5fd0",
    "info_fondo": "#e4edfd",
    "neutro": "#525358",
    "neutro_fondo": "#f1f1f1",
}

_OSCURO: dict[str, str] = {
    "fondo": "#161817",
    "superficie": "#1e211f",
    "superficie_alt": "#262a28",
    "borde": "#323735",
    "borde_fuerte": "#444a47",
    "texto": "#eceeed",
    "texto_suave": "#9ea5a1",
    "lateral": "#173d24",
    "lateral_activo": "#2c5a3b",
    "lateral_hover": "#214a2f",
    "lateral_texto": "#ffffff",
    "lateral_suave": "#a9bfb0",
    "primario": "#2e7d4f",
    "primario_hover": "#38915d",
    "primario_texto": "#ffffff",
    "acento": "#3b82f6",
    "acento_hover": "#5b98f8",
    "enlace": "#7aaeff",
    "destacado": "#5fcf8a",
    "seleccion": "#22332a",
    "avatar": "#2ce8c7",
    "avatar_texto": "#123524",
    "ok": "#5fcf8a",
    "ok_fondo": "#1d3627",
    "aviso": "#f0a35a",
    "aviso_fondo": "#3a2f17",
    "error": "#ff8a8a",
    "error_fondo": "#3d2121",
    "info": "#7aaeff",
    "info_fondo": "#1c2a40",
    "neutro": "#b9bfbc",
    "neutro_fondo": "#2a2e2c",
}

_activa: dict[str, str] = dict(_CLARO)
_modo_efectivo = "claro"
_fuentes_cargadas = False


def _carpeta_fuentes() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    return base / "assets" / "fonts"


def cargar_fuentes() -> bool:
    """Registra en Qt las Inter de ``assets/fonts`` (una sola vez). Devuelve
    si la familia queda disponible; si falta, la hoja cae a Segoe UI."""
    global _fuentes_cargadas
    if not _fuentes_cargadas:
        _fuentes_cargadas = True
        for ttf in sorted(_carpeta_fuentes().glob("*.ttf")):
            QFontDatabase.addApplicationFont(str(ttf))
    return FUENTE in QFontDatabase.families()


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


def _icono_selector(color_hex: str) -> str:
    """Flechas arriba/abajo de los desplegables (como el selector del ERP). La hoja
    de estilos solo acepta imágenes por ruta: se escribe un SVG por color."""
    ruta = Path(tempfile.gettempdir()) / APP_NOMBRE / f"selector_{color_hex.lstrip('#')}.svg"
    if not ruta.is_file():
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
            f'stroke="{color_hex}" stroke-width="2" stroke-linecap="round" '
            'stroke-linejoin="round"><path d="M8 9l4-4 4 4"/><path d="M16 15l-4 4-4-4"/></svg>',
            encoding="utf-8")
    return ruta.as_posix()


def _hoja_estilos(p: dict[str, str]) -> str:
    tonos = "".join(
        f"""
QLabel#Badge[tono="{t}"] {{ background: {p[t + '_fondo']}; color: {p[t]}; }}
QFrame#InfoBar[tono="{t}"] {{ background: {p[t + '_fondo']}; border-left-color: {p[t]}; }}
"""
        for t in ("ok", "aviso", "error", "info", "neutro"))
    return f"""
QWidget {{ color: {p['texto']}; font-family: "{FUENTE}", {_RESERVA}; font-size: {TAM_BASE}pt; }}
QMainWindow, QWidget#Fondo {{ background: {p['fondo']}; }}
QToolTip {{ background: {p['superficie']}; color: {p['texto']}; border: 1px solid {p['borde']}; padding: 4px; }}

/* --- Barra lateral verde ------------------------------------------------ */
QWidget#Lateral {{ background: {p['lateral']}; }}
QWidget#Lateral QLabel {{ color: {p['lateral_texto']}; background: transparent; }}
QLabel#TituloApp {{ font-size: 16pt; font-weight: 700; }}
QFrame#Perfil {{ background: transparent; border-radius: 10px; }}
QFrame#Perfil:hover {{ background: {p['lateral_hover']}; }}
QWidget#Lateral QLabel#Avatar {{ background: {p['avatar']}; color: {p['avatar_texto']}; border-radius: 20px;
                                 font-size: 14pt; font-weight: 700; }}
QLabel#UsuarioNombre {{ font-size: 11pt; font-weight: 600; }}
QWidget#Lateral QLabel#UsuarioRol, QWidget#Lateral QLabel#Version,
QWidget#Lateral QLabel#TextoLateral {{ color: {p['lateral_suave']}; font-size: 9.5pt; }}
QPushButton#Plegar {{ background: {p['superficie']}; border: 1px solid {p['borde_fuerte']};
                     border-radius: 13px; padding: 0; min-width: 26px; max-width: 26px;
                     min-height: 26px; max-height: 26px; }}
QPushButton#Plegar:hover {{ background: {p['superficie_alt']}; }}

QListWidget#Menu {{ background: transparent; border: none; outline: none; color: {p['lateral_texto']}; }}
QListWidget#Menu {{ font-size: 11pt; font-weight: 500; }}
QListWidget#Menu::item {{ padding: 11px 12px; border-radius: 8px; margin: 2px 0; color: {p['lateral_texto']}; }}
QListWidget#Menu::item:disabled {{ color: {p['lateral_suave']}; padding: 14px 12px 4px 12px; }}
QListWidget#Menu::item:hover {{ background: {p['lateral_hover']}; }}
QListWidget#Menu::item:selected {{ background: {p['lateral_activo']}; color: {p['lateral_texto']}; }}

QMenu {{ background: {p['superficie']}; color: {p['texto']}; border: 1px solid {p['borde']};
         border-radius: 8px; padding: 6px; }}
QMenu::item {{ padding: 7px 28px 7px 28px; border-radius: 6px; }}
QMenu::item:selected {{ background: {p['seleccion']}; color: {p['texto']}; }}
QMenu::item:disabled {{ color: {p['texto_suave']}; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 8px; }}
QMenu::separator {{ height: 1px; background: {p['borde']}; margin: 6px 4px; }}

/* --- Cabecera de módulo -------------------------------------------------- */
QLabel#TituloModulo {{ font-size: 24pt; font-weight: 700; }}
QLabel#Subtitulo, QLabel#TextoSuave {{ color: {p['texto_suave']}; }}
QLabel#Etiqueta {{ color: {p['texto_suave']}; font-size: 9.5pt; font-weight: 500; }}
QLabel#Pie {{ color: {p['texto_suave']}; }}
QFrame#Divisor {{ background: {p['borde']}; border: none; max-height: 1px; min-height: 1px; }}

/* --- Tarjetas ------------------------------------------------------------ */
QFrame#Card, QFrame#StatCard {{ background: {p['superficie']}; border: 1px solid {p['borde']}; border-radius: 10px; }}
QFrame#Card:hover {{ border-color: {p['primario']}; }}
QLabel#CardTitulo {{ font-size: 12pt; font-weight: 600; color: {p['destacado']}; }}
QLabel#StatValor {{ font-size: 22pt; font-weight: 700; }}

/* --- Botones ------------------------------------------------------------- */
QPushButton {{ background: {p['superficie']}; color: {p['primario']}; border: 1px solid {p['primario']};
              border-radius: 8px; padding: 10px 16px; font-weight: 600; }}
QPushButton:hover {{ background: {p['seleccion']}; }}
QPushButton:disabled {{ color: {p['texto_suave']}; border-color: {p['borde_fuerte']}; background: {p['superficie']}; }}
QPushButton[variante="primario"] {{ background: {p['primario']}; color: {p['primario_texto']}; border-color: {p['primario']}; }}
QPushButton[variante="primario"]:hover {{ background: {p['primario_hover']}; border-color: {p['primario_hover']}; }}
QPushButton[variante="primario"]:disabled {{ background: {p['borde']}; color: {p['texto_suave']}; border-color: {p['borde']}; }}
QPushButton[variante="acento"] {{ background: {p['acento']}; color: #ffffff; border-color: {p['acento']}; }}
QPushButton[variante="acento"]:hover {{ background: {p['acento_hover']}; border-color: {p['acento_hover']}; }}
QPushButton[variante="peligro"] {{ color: {p['error']}; border-color: {p['error']}; }}

/* --- Pastillas y avisos -------------------------------------------------- */
QLabel#Badge {{ border-radius: 11px; padding: 3px 10px; font-size: 9.5pt; font-weight: 500;
               background: {p['neutro_fondo']}; color: {p['neutro']}; }}
QFrame#InfoBar {{ border: none; border-left: 4px solid {p['info']}; border-radius: 6px; background: {p['info_fondo']}; }}
{tonos}
QLabel#EstadoIcono {{ font-size: 30pt; color: {p['texto_suave']}; }}
QLabel#EstadoIcono[tono="error"] {{ color: {p['error']}; }}

/* --- Tablas -------------------------------------------------------------- */
QTableWidget {{ background: {p['superficie']}; border: 1px solid {p['borde']}; border-radius: 10px;
               gridline-color: transparent; selection-background-color: {p['seleccion']};
               selection-color: {p['texto']}; outline: none; }}
QTableWidget::item {{ border-bottom: 1px solid {p['borde']}; padding: 0 12px; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: {p['superficie_alt']}; color: {p['texto']}; border: none;
                       border-bottom: 1px solid {p['borde']}; padding: 12px; font-size: 9.5pt; font-weight: 500; }}
QHeaderView::section:first {{ border-top-left-radius: 10px; }}
QHeaderView::section:last {{ border-top-right-radius: 10px; }}

/* --- Pestañas (subrayado verde, como «Informes» del diseño) --------------- */
QTabWidget::pane {{ border: none; border-top: 1px solid {p['borde']}; padding-top: 14px; }}
QTabWidget::tab-bar {{ left: 0; }}
QTabBar {{ background: transparent; qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {p['texto_suave']}; padding: 10px 2px; margin-right: 30px;
               border: none; border-bottom: 2px solid transparent; font-size: 11pt; font-weight: 500; }}
QTabBar::tab:hover {{ color: {p['texto']}; }}
QTabBar::tab:selected {{ color: {p['destacado']}; border-bottom-color: {p['destacado']}; }}

/* --- Formularios --------------------------------------------------------- */
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {p['borde_fuerte']}; border-radius: 4px;
                       background: {p['superficie']}; }}
QCheckBox::indicator:checked {{ background: {p['primario']}; border-color: {p['primario']}; }}
QComboBox, QLineEdit, QPlainTextEdit {{ background: {p['superficie']}; border: 1px solid {p['borde_fuerte']}; border-radius: 8px;
                       padding: 9px 12px; }}
QComboBox:focus, QLineEdit:focus, QPlainTextEdit:focus {{ border-color: {p['primario']}; }}
/* Desplegables como el selector del ERP: flechas ⌃⌄ sin caja y lista redondeada
   debajo, con la opción elegida en verde. */
QComboBox {{ combobox-popup: 0; padding-right: 34px; }}
QComboBox:hover {{ border-color: {p['texto_suave']}; }}
QComboBox:disabled {{ color: {p['texto_suave']}; background: {p['superficie_alt']}; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 30px;
                       border: none; background: transparent; }}
QComboBox::down-arrow {{ image: url("{_icono_selector(p['texto_suave'])}"); width: 16px; height: 16px; }}
QComboBox QAbstractItemView {{ background: {p['superficie']}; border: 1px solid {p['borde']}; border-radius: 8px;
                              padding: 6px; outline: 0; }}
QComboBox QAbstractItemView::item {{ min-height: 36px; padding: 0 12px; border-radius: 6px; color: {p['texto']}; }}
QComboBox QAbstractItemView::item:selected {{ background: {p['primario']}; color: {p['primario_texto']}; }}
QProgressBar {{ border: none; background: {p['borde']}; border-radius: 2px; max-height: 4px; }}
QProgressBar::chunk {{ background: {p['primario']}; border-radius: 2px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p['borde_fuerte']}; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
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
    pal.setColor(QPalette.ColorRole.Highlight, QColor(p["primario"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(p["primario_texto"]))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(p["superficie"]))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(p["texto"]))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(p["texto_suave"]))
    # Enlaces de las etiquetas (nombre, teléfono…): sin esto salían en rosa.
    pal.setColor(QPalette.ColorRole.Link, QColor(p["enlace"]))
    pal.setColor(QPalette.ColorRole.LinkVisited, QColor(p["enlace"]))
    return pal


def aplicar_tema(app: QApplication, modo: str = "sistema") -> str:
    """Aplica el tema y devuelve el modo efectivo ("claro" | "oscuro")."""
    global _modo_efectivo
    oscuro = modo == "oscuro" or (modo == "sistema" and _sistema_oscuro())
    _modo_efectivo = "oscuro" if oscuro else "claro"
    _activa.clear()
    _activa.update(_OSCURO if oscuro else _CLARO)
    app.setStyle("Fusion")
    if cargar_fuentes():
        # Para lo que no pasa por la hoja de estilos (delegados, QPainter).
        app.setFont(QFont(FUENTE, pt(TAM_BASE)))
    app.setPalette(_qpalette(_activa))
    app.setStyleSheet(_escalar_hoja(_hoja_estilos(_activa)))
    return _modo_efectivo
