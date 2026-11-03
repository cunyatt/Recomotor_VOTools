"""Pantalla Neryus / UWP. Solo pinta: la red va por ``run_in_thread``.

Flujo: «Consultar pendientes» (solo lectura) → tabla clasificada →
«Marcar como enviados» pide confirmación por separado para el lote Neryus
y el lote UWP/Desguazon, igual que la consola con sus dos "SI".
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from vo_tools.errores import describir_error
from vo_tools.neryus_uwp import service
from vo_tools.neryus_uwp.models import ClasifPro, ResultadoMarcado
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
from vo_tools.workers import run_in_thread

COLUMNAS = ("PID", "Plataforma", "Estado", "Transportista", "Seguimiento", "Detalle")
_COL_ESTADO = 2

_ESTADO_CLASIF = {
    "neryus": ("Listo (Neryus)", "ok"),
    "uwp": ("Listo (UWP)", "ok"),
    "avisar": ("Revisar", "aviso"),
    "fallo": ("Fallo", "error"),
}
_ESTADO_RESULTADO = {
    "OK": ("Enviado", "ok"),
    "SIMULADO": ("Simulado", "info"),
    "NO_VERIFICADO": ("Sin verificar", "aviso"),
    "ERROR": ("Error", "error"),
}


class NeryusUwpWidget(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.clasifs: list[ClasifPro] = []
        self.resultados: dict[str, ResultadoMarcado] = {}
        self._ocupado = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        self.btn_consultar = Button("Consultar pendientes", "primario", self.consultar)
        self.btn_marcar = Button("Marcar como enviados", "secundario", self.marcar)
        self.btn_marcar.setEnabled(False)
        lay.addWidget(cabecera_modulo(
            "Neryus / UWP", "Pedidos de PRO pendientes de embalado, comprobados contra Almacén.",
            acciones=(self.btn_marcar, self.btn_consultar)))

        opciones = QHBoxLayout()
        self.chk_simulacion = QCheckBox("Simulación (no escribe nada en PRO)")
        opciones.addWidget(self.chk_simulacion)
        opciones.addStretch(1)
        lay.addLayout(opciones)

        stats = QHBoxLayout()
        stats.setSpacing(12)
        self.stat_neryus = StatCard("Listos Neryus")
        self.stat_uwp = StatCard("Listos UWP")
        self.stat_revisar = StatCard("Revisar a mano")
        self.stat_fallos = StatCard("Fallos")
        for s in (self.stat_neryus, self.stat_uwp, self.stat_revisar, self.stat_fallos):
            stats.addWidget(s)
        lay.addLayout(stats)

        self.info = InfoBar()
        lay.addWidget(self.info)

        self.pila = QStackedWidget()
        self.vacio = EmptyState("Pulsa «Consultar pendientes» para ver los pedidos de PRO.")
        self.cargando = LoadingState()
        self.error = ErrorState()
        self.tabla = DataTable(COLUMNAS, columna_tono=_COL_ESTADO, columna_destacada=0)
        for w in (self.vacio, self.cargando, self.error, self.tabla):
            self.pila.addWidget(w)
        lay.addWidget(self.pila, 1)

        lay.addWidget(Divisor())
        self.pie = QLabel("", objectName="Pie")
        lay.addWidget(self.pie)

    def al_cambiar_tema(self) -> None:
        if self.clasifs:
            self._pintar()

    # --- Consultar (solo lectura) -------------------------------------------

    def consultar(self) -> None:
        if self._ocupado:
            return
        self._set_ocupado(True, "Consultando PRO y Almacén…")
        self.info.hide()
        run_in_thread(service.clasificar_pendientes,
                      on_ok=self._al_clasificar, on_error=self._al_fallar,
                      on_progreso=self.cargando.set_texto)

    def _al_clasificar(self, clasifs: list[ClasifPro]) -> None:
        self._set_ocupado(False)
        self.clasifs = list(clasifs)
        self.resultados = {}
        self._pintar()
        if not self.clasifs:
            self.vacio.set_texto("No hay ningún pedido pendiente de embalado en PRO.")
            self.pila.setCurrentWidget(self.vacio)

    # --- Marcar (escribe) ---------------------------------------------------

    def marcar(self) -> None:
        if self._ocupado:
            return
        simulacion = self.chk_simulacion.isChecked()
        elegidos: list[ClasifPro] = []
        for modo, nombre in (("neryus", "NERYUS"), ("uwp", "UWP/DESGUAZON")):
            lote = [c for c in service.marcables(self.clasifs, modo)
                    if c.pid not in self.resultados]
            if not lote:
                continue
            accion = "SIMULAR el marcado de" if simulacion else "Marcar como enviados"
            lista = "\n".join(f"  · {c.pid}" + (f"  {c.tracking}" if c.tracking else "")
                              for c in lote[:15])
            if len(lote) > 15:
                lista += f"\n  … y {len(lote) - 15} más"
            if confirmar(self, f"Lote {nombre}",
                         f"¿{accion} {len(lote)} pedido(s) en {nombre}?\n\n{lista}"):
                elegidos.extend(lote)
        if not elegidos:
            self.info.mostrar("No se ha marcado nada.", "info")
            return
        self._set_ocupado(True, "Marcando en PRO…")
        run_in_thread(service.marcar_enviados, elegidos,
                      confirmado=True, dry_run=simulacion,
                      on_ok=self._al_marcar, on_error=self._al_fallar,
                      on_progreso=self.cargando.set_texto)

    def _al_marcar(self, resultados: list[ResultadoMarcado]) -> None:
        self._set_ocupado(False)
        for r in resultados:
            self.resultados[r.pid] = r
        self._pintar()
        ok = sum(1 for r in resultados if r.correcto)
        mal = len(resultados) - ok
        texto = f"{ok} pedido(s) correctos, {mal} con fallo o sin verificar."
        tono = "ok" if not mal else "aviso"
        self.info.mostrar(texto, tono)
        avisar(self, "Neryus / UWP", texto, tono)

    # --- Comunes ------------------------------------------------------------

    def _al_fallar(self, exc: BaseException) -> None:
        self._set_ocupado(False)
        texto = describir_error(exc)
        if self.clasifs:
            # Fallo al marcar: se mantiene la tabla con lo ya hecho.
            self._pintar()
            self.info.mostrar(texto, "error")
        else:
            self.error.set_texto(texto)
            self.pila.setCurrentWidget(self.error)
        avisar(self, "Neryus / UWP", texto, "error")

    def _set_ocupado(self, ocupado: bool, texto: str = "") -> None:
        self._ocupado = ocupado
        self.btn_consultar.setEnabled(not ocupado)
        self.btn_marcar.setEnabled(not ocupado and self._hay_pendientes_de_marcar())
        if ocupado:
            self.cargando.set_texto(texto)
            self.pila.setCurrentWidget(self.cargando)

    def _hay_pendientes_de_marcar(self) -> bool:
        return any(c.pid not in self.resultados for c in service.marcables(self.clasifs))

    def _pintar(self) -> None:
        filas, tonos = [], []
        for c in self.clasifs:
            r = self.resultados.get(c.pid)
            if r is not None:
                estado, tono = _ESTADO_RESULTADO.get(r.estado, (r.estado, "neutro"))
                detalle = r.detalle
            else:
                estado, tono = _ESTADO_CLASIF.get(c.mode, (c.mode, "neutro"))
                detalle = c.aviso or c.error
            filas.append([c.pid, c.plataforma, estado,
                          c.transportista_nombre or "", c.tracking, detalle])
            tonos.append(tono)
        self.tabla.set_filas(filas, tonos)
        self.pila.setCurrentWidget(self.tabla)
        self.pie.setText(f"Mostrando {len(self.clasifs)} pedido(s) pendientes de embalado")

        self.stat_neryus.set_valor(sum(c.mode == "neryus" for c in self.clasifs))
        self.stat_uwp.set_valor(sum(c.mode == "uwp" for c in self.clasifs))
        self.stat_revisar.set_valor(sum(c.mode == "avisar" for c in self.clasifs))
        self.stat_fallos.set_valor(sum(c.mode == "fallo" for c in self.clasifs))
        self.btn_marcar.setEnabled(not self._ocupado and self._hay_pendientes_de_marcar())
