"""Ventana principal: barra lateral verde con los módulos (plegable a solo
iconos, como el diseño Recomotor) y la zona donde se abre cada uno. Cada
módulo se crea la primera vez que se abre y se reutiliza."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QProgressDialog,
    QPushButton,
    QStackedWidget,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

import src.crm.vo_client as vc
from vo_tools import APP_NOMBRE, __version__, actualizador, pendientes, uso
from vo_tools.modules import ModuleDef, modulos_visibles
from vo_tools.ui import theme
from vo_tools.ui.components import Logo, Perfil, avisar, confirmar
from vo_tools.workers import run_in_thread
from vo_tools.ui.iconos import icono

_ROL_KEY = Qt.ItemDataRole.UserRole
_ROL_TEXTO = Qt.ItemDataRole.UserRole + 1
_ROL_CONTADOR = Qt.ItemDataRole.UserRole + 2  # (texto, tono) de la pastilla, o None

# Consulta automática de pendientes (petición del usuario 04/11/2026).
INTERVALOS_AUTO: tuple[tuple[int, str], ...] = (
    (0, "Desactivada"), (30, "Cada 30 minutos"), (60, "Cada hora"))
MINUTOS_AUTO_DEFECTO = 30
MINUTOS_SUBIR_DATOS = 10
_CLAVE_AUTO = "pendientes/auto_minutos"
_ANCHO_ABIERTO = 268
_ANCHO_PLEGADO = 76


def usuario_actual() -> str:
    """Usuario de VO/CRM guardado en cred.json (solo lectura local, sin red)."""
    try:
        return vc.cargar_credenciales().username
    except Exception:  # noqa: BLE001 — sin credenciales la app abre igual
        return ""


# Colores (fondo, texto) de la pastilla del menú por tono.
_COLORES_CONTADOR = {"cuenta": ("avatar", "avatar_texto"), "error": ("error_fondo", "error")}


class _DelegadoMenu(QStyledItemDelegate):
    """Pinta el contador de pendientes del módulo como una pastilla a la
    derecha del texto (plegado, en la esquina del icono)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.plegado = False

    def paint(self, painter: QPainter, option, index) -> None:
        super().paint(painter, option, index)
        contador = index.data(_ROL_CONTADOR)
        if not contador:
            return
        texto, tono = contador
        fondo, color = _COLORES_CONTADOR[tono]
        fuente = option.font
        fuente.setPointSizeF(theme.pt(8))
        fuente.setBold(True)
        metricas = QFontMetrics(fuente)
        alto = metricas.height() + 2
        ancho = max(alto, metricas.horizontalAdvance(texto) + 10)
        r = option.rect
        if self.plegado:
            caja = QRectF(r.right() - ancho - 2, r.top() + 2, ancho, alto)
        else:
            caja = QRectF(r.right() - ancho - 10, r.center().y() - alto / 2 + 1, ancho, alto)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.color(fondo))
        painter.drawRoundedRect(caja, alto / 2, alto / 2)
        painter.setPen(theme.color(color))
        painter.setFont(fuente)
        painter.drawText(caja, Qt.AlignmentFlag.AlignCenter, texto)
        painter.restore()


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NOMBRE} {__version__}")
        self.resize(1280, 800)
        self._modulos = modulos_visibles()
        self._abiertos: dict[str, QWidget] = {}
        self._ajustes = QSettings("RecomotorAHK", APP_NOMBRE)

        central = QWidget(objectName="Fondo")
        lay = QHBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._crear_lateral())
        self._zona = QStackedWidget()
        contenedor = QWidget(objectName="Fondo")
        lay_zona = QVBoxLayout(contenedor)
        lay_zona.setContentsMargins(48, 32, 48, 24)
        lay_zona.addWidget(self._zona)
        lay.addWidget(contenedor, 1)
        self.setCentralWidget(central)

        self.set_plegado(self._ajustes.value("lateral_plegado", False, type=bool),
                         guardar=False)
        self.abrir(self._modulos[0].key)

    # --- Barra lateral ------------------------------------------------------

    def _crear_lateral(self) -> QWidget:
        self.lateral = QWidget(objectName="Lateral")
        self.lateral.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QVBoxLayout(self.lateral)
        lay.setContentsMargins(14, 18, 14, 14)
        lay.setSpacing(6)

        # Logo + nombre + botón de plegar.
        self._cab = cab = QHBoxLayout()
        cab.setContentsMargins(4, 0, 0, 0)
        cab.setSpacing(12)
        self.logo = logo = Logo()
        self.titulo_app = QLabel(APP_NOMBRE, objectName="TituloApp")
        self.btn_plegar = QPushButton(objectName="Plegar")
        self.btn_plegar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_plegar.setToolTip("Plegar / desplegar el menú")
        self.btn_plegar.clicked.connect(lambda: self.set_plegado(not self.plegado))
        cab.addWidget(logo)
        cab.addWidget(self.titulo_app, 1)
        cab.addWidget(self.btn_plegar)
        lay.addLayout(cab)
        lay.addSpacing(12)

        # Usuario: al pulsarlo abre los ajustes (tema).
        self.perfil = Perfil(usuario_actual(), "VentaOnline")
        self.perfil.pulsado.connect(self.abrir_menu_perfil)
        self.avatar = self.perfil.avatar
        self._procesador = None
        # Consulta de pendientes automática (solo lectura) cada N minutos.
        self._timer_pendientes = QTimer(self)
        self._timer_pendientes.timeout.connect(self._auto_actualizar)
        self.menu_perfil = self._crear_menu_perfil()
        self._aplicar_auto_actualizar(self.minutos_auto_actualizar())
        # Datos para la IA (ejemplos y registro de uso) a Google Drive: al minuto de
        # abrir y después cada 10 minutos, en segundo plano y sin avisos.
        self._timer_datos = QTimer(self)
        self._timer_datos.timeout.connect(self.subir_datos)
        self._timer_datos.start(MINUTOS_SUBIR_DATOS * 60_000)
        QTimer.singleShot(60_000, self.subir_datos)
        lay.addWidget(self.perfil)
        lay.addSpacing(10)

        # Menú.
        self.menu = QListWidget(objectName="Menu")
        self.menu.setCursor(Qt.CursorShape.PointingHandCursor)
        self.menu.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.menu.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.menu.setIconSize(QSize(22, 22))
        self._delegado = _DelegadoMenu(self.menu)
        self.menu.setItemDelegate(self._delegado)
        seccion_actual = None
        for m in self._modulos:
            if m.section != seccion_actual:
                seccion_actual = m.section
                cab_sec = QListWidgetItem(m.section.upper())
                cab_sec.setFlags(Qt.ItemFlag.NoItemFlags)
                cab_sec.setData(_ROL_TEXTO, m.section.upper())
                fuente = cab_sec.font()
                fuente.setPointSizeF(theme.pt(8))
                fuente.setBold(True)
                cab_sec.setFont(fuente)
                self.menu.addItem(cab_sec)
            texto = m.title if m.migrado else f"{m.title} (consola)"
            item = QListWidgetItem(texto)
            item.setData(_ROL_KEY, m.key)
            item.setData(_ROL_TEXTO, texto)
            item.setToolTip(m.descripcion if m.migrado
                            else f"{m.descripcion}\nTodavía en {m.en_consola}")
            self.menu.addItem(item)
        self.menu.currentItemChanged.connect(self._al_cambiar_item)
        lay.addWidget(self.menu, 1)
        pendientes.resumen().cambiado.connect(self._refrescar_contador)
        for m in self._modulos:
            self._pintar_contador(m)

        # Pie: versión.
        self._pie = QLabel(f"Versión {__version__}", objectName="Version")
        self._pie.setContentsMargins(6, 0, 0, 0)
        lay.addWidget(self._pie)

        self._refrescar_iconos()
        return self.lateral

    def _crear_menu_perfil(self) -> QMenu:
        menu = QMenu(self)
        cab = menu.addAction("Tema")
        cab.setEnabled(False)
        grupo = QActionGroup(menu)
        grupo.setExclusive(True)
        actual = theme.cargar_preferencia()
        self.acciones_tema: dict[str, QAction] = {}
        for modo, texto in zip(theme.MODOS, (theme.TEXTO_SISTEMA, "Claro", "Oscuro")):
            accion = menu.addAction(texto)
            accion.setCheckable(True)
            accion.setChecked(modo == actual)
            accion.triggered.connect(lambda _=False, m=modo: self._cambiar_tema(m))
            grupo.addAction(accion)
            self.acciones_tema[modo] = accion
        menu.addSeparator()
        cab = menu.addAction("Actualizar pendientes")
        cab.setEnabled(False)
        grupo_auto = QActionGroup(menu)
        grupo_auto.setExclusive(True)
        actual_auto = self.minutos_auto_actualizar()
        self.acciones_auto: dict[int, QAction] = {}
        for minutos, texto in INTERVALOS_AUTO:
            accion = menu.addAction(texto)
            accion.setCheckable(True)
            accion.setChecked(minutos == actual_auto)
            accion.triggered.connect(lambda _=False, m=minutos: self.cambiar_auto_actualizar(m))
            grupo_auto.addAction(accion)
            self.acciones_auto[minutos] = accion
        menu.addSeparator()
        menu.addAction("Contraseñas…").triggered.connect(self.abrir_credenciales)
        # Solo el admin (usuario 08/11/2026): clave, modelo e instrucciones del asistente.
        from src.ia import agente_config
        if agente_config.es_admin(usuario_actual()):
            menu.addAction("Asistente de respuestas…").triggered.connect(self.abrir_asistente)
        menu.addAction("Buscar actualizaciones").triggered.connect(
            lambda: self.buscar_actualizaciones(manual=True))
        version = menu.addAction(f"{APP_NOMBRE} {__version__}")
        version.setEnabled(False)
        return menu

    # --- Contraseñas ---------------------------------------------------------

    def abrir_asistente(self) -> None:
        from vo_tools.agente_dialogo import DialogoAsistente
        DialogoAsistente(usuario_actual(), self).exec()

    def abrir_credenciales(self) -> None:
        from vo_tools.credenciales_dialogo import DialogoCredenciales
        dialogo = DialogoCredenciales(self)
        dialogo.crm_cambiado.connect(self._al_cambiar_usuario_crm)
        dialogo.exec()

    def subir_datos(self) -> None:
        from src.ia import drive_datos
        run_in_thread(drive_datos.sincronizar_ahora, on_error=lambda _e: None)

    def _al_cambiar_usuario_crm(self, usuario: str) -> None:
        uso.olvidar_usuario()
        self.perfil.nombre.setText(usuario or "Sin usuario de VO")
        self.perfil.avatar.setText((usuario.strip()[:1] or "?").upper())

    # --- Actualizaciones ----------------------------------------------------

    def buscar_actualizaciones(self, *, manual: bool = False) -> None:
        """Al arrancar (manual=False) solo molesta si hay versión nueva; los
        fallos de red se callan para no frenar a nadie sin internet."""
        def error(e: BaseException) -> None:
            if manual:
                avisar(self, "Actualizaciones",
                       f"No se ha podido comprobar si hay versión nueva.\n\n{e}", "aviso")

        run_in_thread(actualizador.buscar,
                      on_ok=lambda nueva: self._ofrecer_actualizacion(nueva, manual),
                      on_error=error)

    def _ofrecer_actualizacion(self, nueva, manual: bool) -> None:
        if nueva is None:
            if manual:
                texto = ("Ya tienes la última versión." if actualizador.leer_token()
                         else "Este PC no tiene acceso a las actualizaciones "
                              "(falta cred_actualizaciones.json).")
                avisar(self, "Actualizaciones", f"{texto}\n\n{APP_NOMBRE} {__version__}")
            return
        notas = f"\n\nNovedades:\n{nueva.notas.strip()}" if nueva.notas.strip() else ""
        if not confirmar(self, "Nueva versión de VOTools",
                         f"Hay una versión nueva: {nueva.version} (tienes {__version__}).{notas}"
                         "\n\n¿Descargarla e instalarla ahora? VOTools se cerrará y "
                         "volverá a abrirse sola al acabar."):
            return
        espera = QProgressDialog("Descargando la versión nueva…", "", 0, 100, self)
        espera.setWindowTitle("Actualizando VOTools")
        espera.setCancelButton(None)
        espera.setWindowModality(Qt.WindowModality.WindowModal)
        espera.setMinimumDuration(0)
        espera.show()

        def ok(ruta) -> None:
            espera.close()
            try:
                actualizador.lanzar_instalador(ruta)
            except actualizador.ActualizacionImposible as e:
                avisar(self, "Actualizaciones", str(e), "aviso")
                return
            QApplication.instance().quit()

        def error(e: BaseException) -> None:
            espera.close()
            avisar(self, "Actualizaciones", f"No se ha podido descargar la versión nueva.\n\n{e}",
                   "error")

        run_in_thread(actualizador.descargar, nueva, on_ok=ok, on_error=error,
                      on_progreso=lambda pct: espera.setValue(int(pct)))

    def abrir_menu_perfil(self) -> None:
        self.menu_perfil.popup(self.perfil.mapToGlobal(QPoint(0, self.perfil.height() + 4)))

    def _refrescar_iconos(self) -> None:
        self.btn_plegar.setIcon(icono("derecha" if getattr(self, "plegado", False)
                                      else "izquierda", "primario", 14))
        for i in range(self.menu.count()):
            item = self.menu.item(i)
            key = item.data(_ROL_KEY)
            if key:
                m = next(x for x in self._modulos if x.key == key)
                item.setIcon(icono(m.icon_name, "lateral_texto"))

    @property
    def plegado(self) -> bool:
        return getattr(self, "_plegado", False)

    def set_plegado(self, plegado: bool, *, guardar: bool = True) -> None:
        """Plegada solo quedan logo, avatar e iconos (el texto pasa al tooltip)."""
        self._plegado = plegado
        self.lateral.setFixedWidth(_ANCHO_PLEGADO if plegado else _ANCHO_ABIERTO)
        # Plegada no caben logo y botón en una fila: el botón baja debajo.
        self._cab.setDirection(QBoxLayout.Direction.TopToBottom if plegado
                               else QBoxLayout.Direction.LeftToRight)
        self._cab.setAlignment(self.btn_plegar, Qt.AlignmentFlag.AlignHCenter if plegado
                               else Qt.AlignmentFlag.AlignVCenter)
        for w in (self.titulo_app, self.perfil.datos, self._pie):
            w.setVisible(not plegado)
        self._delegado.plegado = plegado
        for i in range(self.menu.count()):
            item = self.menu.item(i)
            es_seccion = not item.data(_ROL_KEY)
            item.setText("" if plegado else item.data(_ROL_TEXTO))
            item.setHidden(plegado and es_seccion)
        self._refrescar_iconos()
        if guardar:
            self._ajustes.setValue("lateral_plegado", plegado)

    def _al_cambiar_item(self, actual: QListWidgetItem | None, _previo) -> None:
        if actual is not None and actual.data(_ROL_KEY):
            self.abrir(actual.data(_ROL_KEY))

    def _cambiar_tema(self, modo: str) -> None:
        theme.guardar_preferencia(modo)
        theme.aplicar_tema(QApplication.instance(), modo)
        self.acciones_tema[modo].setChecked(True)
        self._refrescar_iconos()
        self.logo.update()
        self.menu.viewport().update()  # pastillas de pendientes con los colores nuevos
        for w in self._abiertos.values():
            if hasattr(w, "al_cambiar_tema"):
                w.al_cambiar_tema()

    # --- Pendientes (consulta de fondo) -------------------------------------

    def consultar_pendientes(self) -> None:
        """Al arrancar: cada plataforma se consulta en su hilo (solo lectura)."""
        pendientes.resumen().actualizar()

    def minutos_auto_actualizar(self) -> int:
        try:
            minutos = int(self._ajustes.value(_CLAVE_AUTO, MINUTOS_AUTO_DEFECTO))
        except (TypeError, ValueError):
            minutos = MINUTOS_AUTO_DEFECTO
        return minutos if minutos in dict(INTERVALOS_AUTO) else MINUTOS_AUTO_DEFECTO

    def cambiar_auto_actualizar(self, minutos: int) -> None:
        self._ajustes.setValue(_CLAVE_AUTO, minutos)
        self._aplicar_auto_actualizar(minutos)

    def _aplicar_auto_actualizar(self, minutos: int) -> None:
        self._timer_pendientes.stop()
        if minutos > 0:
            self._timer_pendientes.start(minutos * 60_000)

    def _auto_actualizar(self) -> None:
        """Solo vuelve a consultar: nunca procesa. Se salta la vuelta si ya hay
        una consulta en marcha o «Procesar todo» está trabajando (las pantallas
        ocupadas o con resultados a la vista no cambian su lista)."""
        if self._procesador is not None or pendientes.resumen().ocupado():
            return
        self.consultar_pendientes()

    def _refrescar_contador(self, key_fuente: str) -> None:
        modulo = pendientes.buscar(key_fuente).modulo
        m = next((x for x in self._modulos if x.key == modulo), None)
        if m is not None:
            self._pintar_contador(m)

    def _pintar_contador(self, m: ModuleDef) -> None:
        fuentes = pendientes.de_modulo(m.key)
        item = self._item_menu(m.key)
        if not fuentes or item is None:
            return
        r = pendientes.resumen()
        total, hay_error = r.total_modulo(m.key)
        if total:
            contador = (str(total), "cuenta")
        elif hay_error:
            contador = ("!", "error")
        else:
            contador = None
        item.setData(_ROL_CONTADOR, contador)
        lineas = []
        for f in fuentes:
            texto = r.estado(f.key).texto()
            lineas.append(f"{f.nombre}: {texto}" if f.nombre else texto)
        item.setToolTip("\n".join([m.descripcion, *lineas]))

    def _item_menu(self, key: str) -> QListWidgetItem | None:
        for i in range(self.menu.count()):
            item = self.menu.item(i)
            if item.data(_ROL_KEY) == key:
                return item
        return None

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
            if hasattr(w, "procesar_todo"):
                w.procesar_todo.connect(self.procesar_todo)
            self._abiertos[key] = w
            self._zona.addWidget(w)
        w = self._abiertos[key]
        self._zona.setCurrentWidget(w)
        self._seleccionar_en_menu(key)
        uso.poner_modulo(key)
        uso.registrar("modulo", key)
        return w

    # --- Procesar todo -------------------------------------------------------

    def pantallas_lote(self) -> list:
        """Las pantallas de lote de los módulos con pendientes de fondo (se crean
        si aún no se habían abierto, sin cambiar la vista)."""
        from vo_tools.ui.lote import PantallaLote
        pantallas = []
        for m in self._modulos:
            if not pendientes.de_modulo(m.key):
                continue
            if m.key not in self._abiertos:
                w = self._crear_widget(m)
                self._abiertos[m.key] = w
                self._zona.addWidget(w)
            w = self._abiertos[m.key]
            encontradas = [w] if isinstance(w, PantallaLote) else []
            pantallas += encontradas + [p for p in w.findChildren(PantallaLote)
                                        if p.FUENTE and p not in encontradas]
        return [p for p in pantallas if p.FUENTE]

    def procesar_todo(self) -> None:
        if pendientes.resumen().ocupado():
            avisar(self, "Procesar todo", "Espera a que acabe la consulta de pendientes.")
            return
        from vo_tools.procesar_todo import ProcesarTodo
        self._procesador = ProcesarTodo(self, self.pantallas_lote())
        self._procesador.acabado.connect(self._al_procesar_todo)
        if not self._procesador.empezar():  # cancelado o nada que hacer
            self._procesador = None

    def _al_procesar_todo(self, resumen: list) -> None:
        texto = "\n".join(f"· {etiqueta}: {detalle}" for etiqueta, detalle in resumen)
        avisar(self, "Procesar todo", "Terminado.\n\n" + texto)
        self._procesador = None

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
