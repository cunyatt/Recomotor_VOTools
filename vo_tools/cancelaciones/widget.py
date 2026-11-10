"""Pantalla «Cancelaciones»: correos de pedidos cancelados de Ovoko y B-Parts
con su venta de VO y su estado en Almacén. Fase 1: solo consulta."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout

from recomotor_conectors.correo import gmail
from vo_tools import formato
from vo_tools.cancelaciones import recogidas, service
from vo_tools.cancelaciones.service import ClasifCancelacion
from vo_tools.errores import describir_error
from vo_tools.ui.components import Button
from vo_tools.ui.lote import PantallaLote
from vo_tools.ui.pestanas import PantallaPestanas
from vo_tools.workers import run_in_thread

_ACCION = {
    service.MODO_CANCELAR: ("Cancelar", "ok", ""),
    service.MODO_PENDIENTE_DESCARGA: ("Pendiente de descarga", "aviso", ""),
    service.MODO_EN_CANCELACION: ("En cancelación", "neutro", ""),
    service.MODO_YA_RECOGIDO: ("Ya recogido", "error",
                               "No se puede anular: ya ha salido de nuestras instalaciones."),
    service.MODO_YA_CANCELADO: ("Ya cancelado", "neutro", ""),
    service.MODO_REVISAR: ("Revisar", "aviso", ""),
    service.MODO_FALLO: ("Fallo", "error", ""),
}


class CancelacionesWidget(PantallaLote):
    TITULO = "Cancelaciones"
    SUBTITULO = ("Correos sin leer de pedidos cancelados (Ovoko, B-Parts y RecambioFácil) con "
                 "su venta en VO "
                 "y su estado en Almacén.")
    TEXTO_CONSULTAR = "Consultar correos"
    TEXTO_PROCESAR = "Procesar cancelaciones"
    TEXTO_SIMULACION = "Simulación (no escribe nada)"
    TEXTO_VACIO = "Pulsa «Consultar correos» para ver los pedidos cancelados."
    TEXTO_SIN_PENDIENTES = "No hay correos de cancelación sin leer."
    PIE = "Mostrando {n} cancelación(es)"
    TEXTO_HECHO = "Cancelado"
    COLUMNAS = ("Pedido", "Plataforma", "Estado", "Correo", "Pieza", "Almacén", "Detalle")
    ESTADISTICAS = (
        ("Cancelar", lambda c: c.mode == service.MODO_CANCELAR),
        ("Pendiente de descarga", lambda c: c.mode == service.MODO_PENDIENTE_DESCARGA),
        ("Ya recogidos", lambda c: c.mode == service.MODO_YA_RECOGIDO),
        ("Revisar / fallos", lambda c: c.mode in (service.MODO_REVISAR, service.MODO_FALLO)),
    )

    def fn_clasificar(self):
        return service.clasificar_cancelaciones

    def fn_procesar(self):
        return service.procesar_cancelaciones

    def clave(self, c: ClasifCancelacion) -> str:
        return c.clave

    def es_procesable(self, c: ClasifCancelacion) -> bool:
        return service.es_procesable(c)

    def codigo_vo(self, c: ClasifCancelacion) -> str:
        return c.correo.pedido

    def fila(self, c: ClasifCancelacion) -> tuple[list[str], str, str]:
        estado, tono, detalle = _ACCION.get(c.mode, (c.mode, "neutro", ""))
        if service.es_procesable(c):
            detalle = " → ".join(service.pasos(c)) + "."
        elif c.mode == service.MODO_YA_RECOGIDO:
            detalle += " Revisar a mano."
        pieza = " · ".join(f"{i} {n}".strip() for i, n in c.piezas) or c.correo.pieza
        if c.correo.motivo:
            detalle = f"Motivo: {c.correo.motivo}. " + detalle
        if c.venta_cancelada:
            detalle = f"La venta {c.venta} ya tiene devolución en VO. " + detalle
        return ([c.correo.pedido or "—", c.correo.nombre_plataforma, "",
                 formato.fecha(c.correo.fecha) if c.correo.fecha else "", pieza,
                 c.almacen_estado, c.error or c.aviso or detalle], estado, tono)

    def linea_confirmacion(self, c: ClasifCancelacion) -> str:
        return (f"{c.correo.nombre_plataforma} {c.correo.pedido}: "
                + ", ".join(service.pasos(c)))

    def aviso_confirmacion(self, nombre_lote: str) -> str:
        return ("Cancela en Almacén y anula las ventas en VO (devolución total). "
                "No se puede deshacer desde aquí.")

    # --- Conectar Gmail (primera vez en cada PC) ----------------------------
    def crear_opciones(self, fila: QHBoxLayout) -> None:
        self.btn_gmail = Button("Conectar Gmail", "secundario", self.conectar_gmail)
        self.btn_gmail.setToolTip(f"Entrar en Google con {gmail.CUENTA} (solo la primera vez).")
        fila.addWidget(self.btn_gmail)
        self._pintar_gmail()

    def _pintar_gmail(self) -> None:
        conectado = gmail.autorizado()
        self.btn_gmail.setText("Gmail conectado" if conectado else "Conectar Gmail")

    def conectar_gmail(self) -> None:
        self.btn_gmail.setEnabled(False)
        self.info.mostrar(f"Se ha abierto el navegador: entra con {gmail.CUENTA} y acepta.",
                          "info")
        run_in_thread(gmail.autorizar, on_ok=self._gmail_ok, on_error=self._gmail_error)

    def _gmail_ok(self, correo: str) -> None:
        self.btn_gmail.setEnabled(True)
        self._pintar_gmail()
        self.info.mostrar(f"Gmail conectado con {correo}.", "ok")

    def _gmail_error(self, exc: BaseException) -> None:
        self.btn_gmail.setEnabled(True)
        self._pintar_gmail()
        self.info.mostrar(describir_error(exc), "error")


# --- Consultas de recogida de B-Parts ------------------------------------------

_ACCION_RECOGIDA = {
    recogidas.MODO_PENDIENTE: ("Pendiente de recogida", "ok",
                               "Contestar «pendiente de recogida»."),
    recogidas.MODO_PREPARAR: ("Preparar ya", "aviso",
                              "Avisar al almacén por Telegram y contestar «estamos "
                              "preparando el pedido»."),
    recogidas.MODO_RECOGIDO: ("Recogido", "ok", "Contestar «ya recogido, manifiesto subido»."),
    recogidas.MODO_NO_CONTESTAR: ("No contestar", "neutro",
                                  "Cancelado en Almacén: no se informa de nada."),
    recogidas.MODO_REVISAR: ("Revisar", "aviso", ""),
    recogidas.MODO_FALLO: ("Fallo", "error", ""),
}


class RecogidasWidget(PantallaLote):
    TITULO = "Consultas de recogida"
    SUBTITULO = ("Correos sin leer de B-Parts que preguntan si el pedido está listo: se contesta "
                 "según su estado en Almacén.")
    TEXTO_CONSULTAR = "Consultar correos"
    TEXTO_PROCESAR = "Contestar"
    TEXTO_SIMULACION = "Simulación (no envía nada)"
    TEXTO_HECHO = "Contestado"
    TEXTO_VACIO = "Pulsa «Consultar correos» para ver las preguntas de B-Parts."
    TEXTO_SIN_PENDIENTES = "No hay preguntas de recogida sin leer."
    PIE = "Mostrando {n} pregunta(s) de recogida"
    COLUMNAS = ("Pedido", "Correo", "Estado", "Almacén", "Detalle")
    ESTADISTICAS = (
        ("Contestar", lambda c: c.mode in (recogidas.MODO_PENDIENTE, recogidas.MODO_RECOGIDO)),
        ("Preparar ya", lambda c: c.mode == recogidas.MODO_PREPARAR),
        ("Sin contestar", lambda c: not recogidas.es_procesable(c)),
    )

    def fn_clasificar(self):
        return recogidas.clasificar_recogidas

    def fn_procesar(self):
        return recogidas.procesar_recogidas

    def clave(self, c) -> str:
        return c.clave

    def es_procesable(self, c) -> bool:
        return recogidas.es_procesable(c)

    def codigo_vo(self, c) -> str:
        return c.correo.pedido

    def fila(self, c) -> tuple[list[str], str, str]:
        estado, tono, detalle = _ACCION_RECOGIDA.get(c.mode, (c.mode, "neutro", ""))
        return ([c.correo.pedido or "—",
                 formato.fecha(c.correo.fecha) if c.correo.fecha else "", "",
                 c.almacen_estado, c.error or c.aviso or detalle], estado, tono)

    def lotes(self, pendientes: list) -> list[tuple[str, list]]:
        return [("CONTESTAR A B-PARTS", pendientes)]

    def linea_confirmacion(self, c) -> str:
        texto = {recogidas.MODO_RECOGIDO: "ya recogido",
                 recogidas.MODO_PREPARAR: "estamos preparando el pedido"}.get(
            c.mode, "pendiente de recogida")
        extra = " + aviso al almacén" if c.mode == recogidas.MODO_PREPARAR else ""
        return f"{c.correo.pedido}: {texto}{extra}"


class _CancelacionesPestana(CancelacionesWidget):
    EN_PESTANA = True


class _RecogidasPestana(RecogidasWidget):
    EN_PESTANA = True


class CorreosWidget(PantallaPestanas):
    """Correos de las plataformas: cancelaciones y preguntas de recogida."""

    def __init__(self) -> None:
        self.cancelaciones = _CancelacionesPestana()
        self.recogidas = _RecogidasPestana()
        super().__init__("Correos", [("Cancelaciones", self.cancelaciones),
                                     ("Consultas de recogida", self.recogidas)])
