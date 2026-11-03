"""Ventana principal: barra lateral con los módulos y la zona donde se abre
cada uno. Cada módulo se crea la primera vez que se abre y se reutiliza."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from vo_tools import APP_NOMBRE, __version__
from vo_tools.modules import ModuleDef, modulos_visibles
from vo_tools.ui import theme

_ROL_KEY = Qt.ItemDataRole.UserRole


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NOMBRE} {__version__}")
        self.resize(1200, 760)
        self._modulos = modulos_visibles()
        self._abiertos: dict[str, QWidget] = {}

        central = QWidget(objectName="Fondo")
        lay = QHBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._crear_lateral())
        self._zona = QStackedWidget()
        contenedor = QWidget(objectName="Fondo")
        lay_zona = QVBoxLayout(contenedor)
        lay_zona.setContentsMargins(28, 22, 28, 22)
        lay_zona.addWidget(self._zona)
        lay.addWidget(contenedor, 1)
        self.setCentralWidget(central)

        self.abrir(self._modulos[0].key)

    # --- Barra lateral ------------------------------------------------------

    def _crear_lateral(self) -> QWidget:
        lateral = QWidget(objectName="Lateral")
        lateral.setFixedWidth(230)
        lay = QVBoxLayout(lateral)
        lay.setContentsMargins(6, 12, 6, 10)
        lay.addWidget(QLabel(APP_NOMBRE, objectName="TituloApp"))

        self.menu = QListWidget(objectName="Menu")
        self.menu.setCursor(Qt.CursorShape.PointingHandCursor)
        self.menu.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.menu.setTextElideMode(Qt.TextElideMode.ElideRight)
        seccion_actual = None
        for m in self._modulos:
            if m.section != seccion_actual:
                seccion_actual = m.section
                cab = QListWidgetItem(m.section.upper())
                cab.setFlags(Qt.ItemFlag.NoItemFlags)
                fuente = cab.font()
                fuente.setPointSizeF(8)
                fuente.setBold(True)
                cab.setFont(fuente)
                self.menu.addItem(cab)
            item = QListWidgetItem(m.title if m.migrado else f"{m.title} (consola)")
            item.setData(_ROL_KEY, m.key)
            item.setToolTip(m.descripcion if m.migrado
                            else f"{m.descripcion}\nTodavía en {m.en_consola}")
            self.menu.addItem(item)
        self.menu.currentItemChanged.connect(self._al_cambiar_item)
        lay.addWidget(self.menu, 1)

        lay.addWidget(QLabel("Tema", objectName="TextoSuave"))
        self.selector_tema = QComboBox()
        self.selector_tema.addItems(["Como Windows", "Claro", "Oscuro"])
        self.selector_tema.setCurrentIndex(theme.MODOS.index(theme.cargar_preferencia()))
        self.selector_tema.currentIndexChanged.connect(self._cambiar_tema)
        lay.addWidget(self.selector_tema)
        lay.addWidget(QLabel(f"Versión {__version__}", objectName="Version"))
        return lateral

    def _al_cambiar_item(self, actual: QListWidgetItem | None, _previo) -> None:
        if actual is not None and actual.data(_ROL_KEY):
            self.abrir(actual.data(_ROL_KEY))

    def _cambiar_tema(self, indice: int) -> None:
        modo = theme.MODOS[indice]
        theme.guardar_preferencia(modo)
        theme.aplicar_tema(QApplication.instance(), modo)

    # --- Módulos ------------------------------------------------------------

    def _crear_widget(self, m: ModuleDef) -> QWidget:
        if m.crear is not None:
            return m.crear()
        from vo_tools.pendiente.widget import PendienteWidget
        return PendienteWidget(m)

    def abrir(self, key: str) -> QWidget:
        m = next(x for x in self._modulos if x.key == key)
        if key not in self._abiertos:
            w = self._crear_widget(m)
            if hasattr(w, "abrir_modulo"):
                w.abrir_modulo.connect(self.abrir)
            self._abiertos[key] = w
            self._zona.addWidget(w)
        w = self._abiertos[key]
        self._zona.setCurrentWidget(w)
        self._seleccionar_en_menu(key)
        return w

    def _seleccionar_en_menu(self, key: str) -> None:
        for i in range(self.menu.count()):
            item = self.menu.item(i)
            if item.data(_ROL_KEY) == key and self.menu.currentItem() is not item:
                self.menu.blockSignals(True)
                self.menu.setCurrentItem(item)
                self.menu.blockSignals(False)
                return

    def modulo_actual(self) -> QWidget:
        return self._zona.currentWidget()
