"""Pantalla base para los módulos "por lotes": consultar pendientes (solo
lectura), ver la tabla clasificada y procesar los listos tras confirmar.

Cada plataforma hereda de ``PantallaLote`` y solo dice qué columnas pinta,
qué funciones de su ``service.py`` llama y cómo se agrupan los lotes a
confirmar. Así todas las pantallas se ven y se comportan igual.

La red siempre va por ``run_in_thread``; escribir solo ocurre después de
``confirmar`` (un diálogo por lote) y se pasa ``confirmado=True`` al
servicio.
"""

from __future__ import annotations

from typing import Any, Callable, Sequence

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from vo_tools import pendientes, presupuestos_vo
from vo_tools.errores import describir_error
from vo_tools.lote import (
    ESTADO_ERROR,
    ESTADO_NO_VERIFICADO,
    ESTADO_OK,
    ESTADO_OMITIDO,
    ESTADO_SIMULADO,
)
from vo_tools.ui.components import (
    Button,
    DataTable,
    Divisor,
    EmptyState,
    ErrorState,
    InfoBar,
    LoadingState,
    StatCard,
    avisar,
    cabecera_modulo,
    confirmar,
)
from vo_tools.ui import theme
from vo_tools.workers import run_in_thread
# Búsqueda de presupuestos: hilo aparte del de consultar/procesar (las
# pruebas sustituyen run_in_thread para hacerlo síncrono y contar tareas).
from vo_tools.workers import run_in_thread as _en_fondo

COLUMNA_PRESUPUESTO = "Presupuesto VO"
_ROL_URL = Qt.ItemDataRole.UserRole + 2

ESTADO_RESULTADO: dict[str, tuple[str, str]] = {
    ESTADO_OK: ("Hecho", "ok"),
    ESTADO_SIMULADO: ("Simulado", "info"),
    ESTADO_NO_VERIFICADO: ("Sin verificar", "aviso"),
    ESTADO_ERROR: ("Error", "error"),
    ESTADO_OMITIDO: ("No procesado", "neutro"),
}

_MAX_LISTA_CONFIRMACION = 15


class PantallaLote(QWidget):
    # Fin de un procesado (bien o mal): lo usa «Procesar todo» del Inicio.
    terminado = Signal()

    # --- Lo que define cada plataforma -------------------------------------
    TITULO = ""
    SUBTITULO = ""
    TEXTO_CONSULTAR = "Consultar pendientes"
    TEXTO_PROCESAR = "Marcar como enviados"
    TEXTO_SIMULACION = "Simulación (no escribe nada)"
    TEXTO_VACIO = "Pulsa «Consultar pendientes» para ver los pedidos."
    TEXTO_SIN_PENDIENTES = "No hay nada pendiente."
    PIE = "Mostrando {n} pendiente(s)"
    TEXTO_HECHO = "Enviado"  # estado de la fila tras procesarla bien
    COLUMNAS: Sequence[str] = ()  # la última debe ser «Detalle»
    COL_ESTADO = 2
    COL_DESTACADA = 0
    # (título de la tarjeta, condición sobre cada clasificación)
    ESTADISTICAS: Sequence[tuple[str, Callable[[Any], bool]]] = ()

    def fn_clasificar(self) -> Callable[..., list]:
        """Función del servicio que clasifica (se busca al llamar, para que
        las pruebas puedan sustituirla)."""
        raise NotImplementedError

    def fn_procesar(self) -> Callable[..., list]:
        raise NotImplementedError

    def clave(self, c: Any) -> str:
        raise NotImplementedError

    def es_procesable(self, c: Any) -> bool:
        raise NotImplementedError

    def fila(self, c: Any) -> tuple[list[str], str, str]:
        """(celdas, texto de estado, tono) de una clasificación sin procesar.
        La celda de ``COL_ESTADO`` se sustituye por el texto de estado."""
        raise NotImplementedError

    def lotes(self, pendientes: list) -> list[tuple[str, list]]:
        """Grupos a confirmar por separado. Por defecto, uno solo."""
        return [(self.TITULO.upper(), pendientes)]

    def linea_confirmacion(self, c: Any) -> str:
        return self.clave(c)

    def aviso_confirmacion(self, nombre_lote: str) -> str:
        """Texto extra para el diálogo de un lote (p.ej. «IRREVERSIBLE»)."""
        return ""

    def crear_opciones(self, fila: QHBoxLayout) -> None:
        """Controles extra en la fila de opciones (junto a «Simulación»)."""

    def kwargs_clasificar(self) -> dict:
        """Argumentos extra para ``fn_clasificar`` (p.ej. un límite)."""
        return {}

    def codigo_vo(self, c: Any) -> str:
        """Código con el que se busca el pedido en VO (``/ventas?search=``).
        Si la plataforma lo define, la tabla gana la columna «Presupuesto VO»
        (antes de «Detalle») y pulsarla abre el presupuesto en el navegador."""
        return ""

    # Pulsar el pedido (columna destacada) lo copia al portapapeles: para
    # plataformas sin web donde abrirlo (Opisto va por aplicación).
    COPIAR_PEDIDO = False

    # Dentro de PantallaPestanas el título grande lo pone el contenedor.
    EN_PESTANA = False

    # Clave en ``vo_tools.pendientes``: al abrirse se enseña la lista que trajo
    # la consulta de fondo y lo que consulta o procesa la pantalla actualiza
    # los contadores del Inicio y del menú.
    FUENTE = ""

    # --- Montaje -------------------------------------------------------------

    def __init__(self) -> None:
        super().__init__()
        self.clasifs: list = []
        self.resultados: dict[str, Any] = {}
        self._ocupado = False
        self._procesando = False
        self._silencioso = False
        self.ultimo_resumen = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        self.btn_consultar = Button(self.TEXTO_CONSULTAR, "primario", self.consultar)
        self.btn_marcar = Button(self.TEXTO_PROCESAR, "secundario", self.marcar)
        self.btn_marcar.setEnabled(False)
        lay.addWidget(cabecera_modulo("" if self.EN_PESTANA else self.TITULO, self.SUBTITULO,
                                      acciones=(self.btn_marcar, self.btn_consultar)))

        opciones = QHBoxLayout()
        self.chk_simulacion = QCheckBox(self.TEXTO_SIMULACION)
        opciones.addWidget(self.chk_simulacion)
        opciones.addSpacing(16)
        self.crear_opciones(opciones)
        opciones.addStretch(1)
        lay.addLayout(opciones)

        fila_stats = QHBoxLayout()
        fila_stats.setSpacing(12)
        self.stats: list[StatCard] = []
        for titulo, _ in self.ESTADISTICAS:
            s = StatCard(titulo)
            self.stats.append(s)
            fila_stats.addWidget(s)
        lay.addLayout(fila_stats)

        self.info = InfoBar()
        lay.addWidget(self.info)

        self.pila = QStackedWidget()
        self.vacio = EmptyState(self.TEXTO_VACIO)
        self.cargando = LoadingState()
        self.error = ErrorState()
        columnas = tuple(self.COLUMNAS)
        self._con_presupuesto = type(self).codigo_vo is not PantallaLote.codigo_vo
        self.col_presupuesto = len(columnas) - 1 if self._con_presupuesto else -1
        if self._con_presupuesto:
            columnas = columnas[:-1] + (COLUMNA_PRESUPUESTO,) + columnas[-1:]
        self._presupuestos_intentados: set[str] = set()
        self._buscando_presupuestos = False
        self.tabla = DataTable(columnas, columna_tono=self.COL_ESTADO,
                               columna_destacada=self.COL_DESTACADA)
        self.tabla.cellClicked.connect(self._al_pulsar_celda)
        for w in (self.vacio, self.cargando, self.error, self.tabla):
            self.pila.addWidget(w)
        lay.addWidget(self.pila, 1)

        lay.addWidget(Divisor())
        self.pie = QLabel("", objectName="Pie")
        lay.addWidget(self.pie)

        # Versión de la lista de fondo que se enseña; deja de seguirla si la
        # pantalla consulta con otros argumentos (p.ej. otro límite).
        self._version_resumen = 0
        self._sigue_resumen = True
        self._publicando = False
        if self.FUENTE:
            pendientes.resumen().cambiado.connect(self._al_cambiar_resumen)
            self._al_cambiar_resumen(self.FUENTE)

    # --- Consulta de fondo (vo_tools.pendientes) ----------------------------

    def _al_cambiar_resumen(self, key: str) -> None:
        """Adopta la lista nueva de fondo si la pantalla no tiene trabajo propio
        (ni está ocupada ni tiene resultados de procesar a la vista)."""
        if key != self.FUENTE or self._publicando or not self._sigue_resumen:
            return
        estado = pendientes.resumen().estado(key)
        if self._ocupado or self.resultados:
            return
        if estado.clasifs is None or estado.version == self._version_resumen:
            if self._version_resumen == 0 and self.pila.currentWidget() is self.vacio:
                self.vacio.set_texto("Consultando pendientes en segundo plano…"
                                     if estado.cargando else self.TEXTO_VACIO)
            return
        self._version_resumen = estado.version
        self._al_clasificar(estado.clasifs)
        self.info.mostrar(f"Lista consultada a las {estado.hora:%H:%M}. Pulsa "
                          f"«{self.TEXTO_CONSULTAR}» para volver a consultarla.", "info")

    def _publicar_resumen(self, clasifs: list, kwargs: dict) -> None:
        if not self.FUENTE:
            return
        self._sigue_resumen = kwargs == dict(pendientes.buscar(self.FUENTE).kwargs)
        if not self._sigue_resumen:
            return
        r = pendientes.resumen()
        self._publicando = True
        try:
            r.guardar(self.FUENTE, clasifs)
        finally:
            self._publicando = False
        self._version_resumen = r.estado(self.FUENTE).version

    def al_cambiar_tema(self) -> None:
        if self.clasifs:
            self._pintar()

    # --- Consultar (solo lectura) -------------------------------------------

    def consultar(self) -> None:
        if self._ocupado:
            return
        self._set_ocupado(True, "Consultando…")
        self.info.hide()
        kwargs = self.kwargs_clasificar()
        run_in_thread(self.fn_clasificar(), **kwargs,
                      on_ok=lambda clasifs: self._al_consultar(clasifs, kwargs),
                      on_error=self._al_fallar,
                      on_progreso=self.cargando.set_texto)

    def _al_consultar(self, clasifs: list, kwargs: dict) -> None:
        self._al_clasificar(clasifs)
        self._publicar_resumen(clasifs, kwargs)

    def _al_clasificar(self, clasifs: list) -> None:
        self._set_ocupado(False)
        self.clasifs = list(clasifs)
        self.resultados = {}
        self._pintar()
        if not self.clasifs:
            self.vacio.set_texto(self.TEXTO_SIN_PENDIENTES)
            self.pila.setCurrentWidget(self.vacio)

    # --- Procesar (escribe) -------------------------------------------------

    def pendientes_de_procesar(self) -> list:
        """Procesables sin resultado todavía (o «No procesado», que se reintenta)."""
        def libre(c) -> bool:
            r = self.resultados.get(self.clave(c))
            return r is None or r.estado == ESTADO_OMITIDO
        return [c for c in self.clasifs if self.es_procesable(c) and libre(c)]

    # --- «Procesar todo» del Inicio -----------------------------------------

    def lote_delicado(self, nombre_lote: str) -> bool:
        """Lotes que «Procesar todo» vuelve a confirmar uno a uno (irreversibles
        o que avisan a la plataforma)."""
        return False

    def preparar_proceso(self) -> bool:
        """Último paso antes de escribir (p.ej. elegir usuario). False = no seguir."""
        return True

    def etiqueta_fuente(self) -> str:
        nombre = pendientes.buscar(self.FUENTE).nombre if self.FUENTE else ""
        return f"{self.TITULO} — {nombre}" if nombre else self.TITULO

    def lotes_pendientes(self) -> list[tuple[str, list]]:
        if self._ocupado:
            return []
        return [(n, lote) for n, lote in self.lotes(self.pendientes_de_procesar()) if lote]

    def procesar_lotes(self, lotes: Sequence[tuple[str, list]], *, simulacion: bool = False,
                       silencioso: bool = False) -> bool:
        """Lanza el procesado de lotes YA confirmados. ``silencioso``: sin el
        aviso final (lo resume «Procesar todo»). Al acabar emite ``terminado``."""
        elegidos = [c for _, lote in lotes for c in lote]
        if self._ocupado or not elegidos:
            return False
        self._silencioso = silencioso
        self._procesando = True
        self.ultimo_resumen = ""
        self._set_ocupado(True, "Procesando…")
        run_in_thread(self.fn_procesar(), elegidos,
                      confirmado=True, dry_run=simulacion,
                      on_ok=self._al_procesar, on_error=self._al_fallar,
                      on_progreso=self.cargando.set_texto)
        return True

    def marcar(self) -> None:
        if self._ocupado:
            return
        simulacion = self.chk_simulacion.isChecked()
        if not simulacion and not self.preparar_proceso():
            return
        elegidos: list = []
        for nombre, lote in self.lotes(self.pendientes_de_procesar()):
            if not lote:
                continue
            lista = "\n".join(f"  · {self.linea_confirmacion(c)}"
                              for c in lote[:_MAX_LISTA_CONFIRMACION])
            if len(lote) > _MAX_LISTA_CONFIRMACION:
                lista += f"\n  … y {len(lote) - _MAX_LISTA_CONFIRMACION} más"
            accion = (f"SIMULAR «{self.TEXTO_PROCESAR.lower()}»" if simulacion
                      else self.TEXTO_PROCESAR)
            aviso = self.aviso_confirmacion(nombre)
            if confirmar(self, f"Lote {nombre}",
                         f"¿{accion}: {len(lote)} en {nombre}?\n\n{lista}"
                         + (f"\n\n{aviso}" if aviso else "")):
                elegidos.extend(lote)
        if not elegidos:
            self.info.mostrar("No se ha procesado nada.", "info")
            return
        self.procesar_lotes([("", elegidos)], simulacion=simulacion)

    def _al_procesar(self, resultados: list) -> None:
        self._set_ocupado(False)
        for r in resultados:
            self.resultados[r.clave] = r
        self._pintar()
        if self.FUENTE and self._sigue_resumen:
            pendientes.resumen().fijar_pendientes(self.FUENTE,
                                                  len(self.pendientes_de_procesar()))
        ok = sum(1 for r in resultados if r.correcto)
        omitidos = sum(1 for r in resultados if r.estado == ESTADO_OMITIDO)
        mal = len(resultados) - ok - omitidos
        texto = f"{ok} correcto(s), {mal} con fallo o sin verificar."
        if omitidos:
            texto += f" {omitidos} sin procesar (lote detenido): se pueden reintentar."
        tono = "ok" if not (mal or omitidos) else "aviso"
        self.info.mostrar(texto, tono)
        self.ultimo_resumen = texto
        if not self._silencioso:
            avisar(self, self.TITULO, texto, tono)
        self._fin_procesado()

    def _fin_procesado(self) -> None:
        if self._procesando:
            self._procesando = False
            self._silencioso = False
            self.terminado.emit()

    # --- Presupuesto de VO (solo lectura, en segundo plano) -------------------

    def _codigos_vo(self) -> dict[str, str]:
        """clave de fila -> código para buscar en VO."""
        return {self.clave(c): str(self.codigo_vo(c) or "").strip() for c in self.clasifs}

    def _buscar_presupuestos(self) -> None:
        if not self._con_presupuesto or self._buscando_presupuestos:
            return
        faltan = [cod for cod in dict.fromkeys(self._codigos_vo().values())
                  if cod and cod not in self._presupuestos_intentados
                  and not presupuestos_vo.conocido(cod)[0]]
        if not faltan:
            return
        self._buscando_presupuestos = True

        def fin(_resultado) -> None:
            self._buscando_presupuestos = False
            self._presupuestos_intentados.update(faltan)
            self._pintar_presupuestos()

        _en_fondo(presupuestos_vo.buscar, faltan, on_ok=fin, on_error=fin,
                  on_progreso=lambda _cod: self._pintar_presupuestos())

    def _pintar_presupuestos(self) -> None:
        if not self._con_presupuesto:
            return
        codigos = self._codigos_vo()
        col = self.col_presupuesto
        for fila in range(self.tabla.rowCount()):
            item = self.tabla.item(fila, col)
            codigo = codigos.get(self.tabla.clave_de_fila(fila), "")
            if item is None:
                continue
            buscado, p = presupuestos_vo.conocido(codigo) if codigo else (True, None)
            if p is not None:
                texto, url = p.numero, p.url
            elif buscado or codigo in self._presupuestos_intentados:
                texto, url = "", ""
            else:
                texto, url = "…", ""
            item.setText(texto)
            item.setData(Qt.ItemDataRole.UserRole, texto)
            item.setData(_ROL_URL, url)
            fuente = item.font()
            fuente.setUnderline(bool(url))
            item.setFont(fuente)
            item.setForeground(theme.color("enlace" if url else "texto_suave"))
            item.setToolTip("Abrir el presupuesto en VentaOnline" if url else "")

    def _al_pulsar_celda(self, fila: int, columna: int) -> None:
        if self.COPIAR_PEDIDO and columna == self.COL_DESTACADA:
            pedido = self.tabla.valor(fila, columna)
            if pedido:
                QGuiApplication.clipboard().setText(pedido)
                self.info.mostrar(f"Pedido {pedido} copiado: pégalo en el buscador de "
                                  f"{self.TITULO}.", "ok")
            return
        if columna == self.tabla.columnCount() - 1:
            # «Detalle» puede salir cortado: entero en una ventana (se puede copiar).
            detalle = self.tabla.valor(fila, columna)
            if detalle:
                avisar(self, f"Detalle · {self.tabla.valor(fila, self.COL_DESTACADA)}", detalle)
            return
        if columna != self.col_presupuesto:
            return
        item = self.tabla.item(fila, columna)
        url = item.data(_ROL_URL) if item else ""
        if url:
            QDesktopServices.openUrl(QUrl(url))

    # --- Comunes ------------------------------------------------------------

    def _al_fallar(self, exc: BaseException) -> None:
        self._set_ocupado(False)
        texto = describir_error(exc)
        if self.clasifs:
            # Fallo al procesar: se mantiene la tabla con lo ya hecho.
            self._pintar()
            self.info.mostrar(texto, "error")
        else:
            self.error.set_texto(texto)
            self.pila.setCurrentWidget(self.error)
        if self._procesando:
            self.ultimo_resumen = f"Error: {texto}"
        if not self._silencioso:
            avisar(self, self.TITULO, texto, "error")
        self._fin_procesado()

    def _set_ocupado(self, ocupado: bool, texto: str = "") -> None:
        self._ocupado = ocupado
        self.btn_consultar.setEnabled(not ocupado)
        self.btn_marcar.setEnabled(not ocupado and bool(self.pendientes_de_procesar()))
        if ocupado:
            self.cargando.set_texto(texto)
            self.pila.setCurrentWidget(self.cargando)

    def _pintar(self) -> None:
        filas, tonos = [], []
        for c in self.clasifs:
            celdas, estado, tono = self.fila(c)
            r = self.resultados.get(self.clave(c))
            if r is not None:
                estado, tono = ESTADO_RESULTADO.get(r.estado, (r.estado, "neutro"))
                if r.estado == ESTADO_OK:
                    estado = self.TEXTO_HECHO
                celdas[-1] = r.detalle  # la última columna siempre es «Detalle»
            celdas[self.COL_ESTADO] = estado
            if self._con_presupuesto:
                celdas.insert(self.col_presupuesto, "")  # lo rellena _pintar_presupuestos
            filas.append(celdas)
            tonos.append(tono)
        self.tabla.set_filas(filas, tonos, claves=[self.clave(c) for c in self.clasifs])
        for f in range(self.tabla.rowCount()):
            detalle = self.tabla.item(f, self.tabla.columnCount() - 1)
            detalle.setToolTip(detalle.text())
        if self.COPIAR_PEDIDO:
            for f in range(self.tabla.rowCount()):
                self.tabla.item(f, self.COL_DESTACADA).setToolTip("Pulsa para copiar el pedido")
        self._pintar_presupuestos()
        self._buscar_presupuestos()
        self.pila.setCurrentWidget(self.tabla)
        self.pie.setText(self.PIE.format(n=len(self.clasifs)))
        for s, (_, condicion) in zip(self.stats, self.ESTADISTICAS):
            s.set_valor(sum(1 for c in self.clasifs if condicion(c)))
        self.btn_marcar.setEnabled(not self._ocupado and bool(self.pendientes_de_procesar()))
