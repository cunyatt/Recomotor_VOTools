"""Pantalla eBay: generar el envío en VO y subir el seguimiento a eBay.

DB Schenker / DSV es semimanual (decisión del usuario 04/11/2026): «Pegar
STT de DSV…» abre la web de seguimiento de DSV con la referencia de VO y
pide el STT; con él la fila pasa al lote «SUBIR SEGUIMIENTO A EBAY».
"""

from __future__ import annotations

import webbrowser

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from vo_tools.ebay import service
from vo_tools.ebay.service import ClasifEbay
from vo_tools.ui.components import Button, InfoBar
from vo_tools.ui.lote import PantallaLote

_ESTADO = {
    service.MODO_SUBIR: ("Subir seguimiento", "ok"),
    service.MODO_GENERAR: ("Generar envío", "aviso"),
    service.MODO_GENERAR_DSV: ("Generar envío (DSV)", "aviso"),
    service.MODO_DSV: ("Falta STT de DSV", "aviso"),
    service.MODO_SIN_VENTA: ("Sin venta en VO", "neutro"),
    service.MODO_REVISAR: ("Revisar", "aviso"),
    service.MODO_FALLO: ("Fallo", "error"),
}
_NOMBRE_TRANSPORTISTA = {service.TRANSPORTISTA_DHL_PARCEL: "DHL Parcel",
                         service.TRANSPORTISTA_DHL_EXPRESS: "DHL Express",
                         service.TRANSPORTISTA_SCHENKER: "DB Schenker / DSV"}


class DialogoStt(QDialog):
    """Elige el pedido DSV, abre su seguimiento en DSV y pega el STT."""

    def __init__(self, pendientes: list[ClasifEbay], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("STT de DSV")
        self.setObjectName("Fondo")
        self.pendientes = pendientes
        self.elegido: ClasifEbay | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        ayuda = QLabel("El seguimiento de VO es la referencia de la reserva. Ábrela en DSV, "
                       "copia el «Número de STT» (p. ej. ESLLE264719628) y pégalo aquí.",
                       objectName="TextoSuave")
        ayuda.setWordWrap(True)
        lay.addWidget(ayuda)
        self.combo = QComboBox()
        for c in pendientes:
            self.combo.addItem(f"{c.order_id}  ·  {c.venta}  ·  reserva {c.seguimiento}")
        lay.addWidget(self.combo)
        fila = QHBoxLayout()
        self.stt = QLineEdit()
        self.stt.setPlaceholderText("Número de STT")
        fila.addWidget(self.stt, 1)
        fila.addWidget(Button("Abrir en DSV", "secundario", self.abrir_dsv))
        lay.addLayout(fila)
        self.info = InfoBar()
        lay.addWidget(self.info)
        botones = QHBoxLayout()
        botones.addStretch(1)
        botones.addWidget(Button("Cancelar", "secundario", self.reject))
        botones.addWidget(Button("Guardar", "primario", self.guardar))
        lay.addLayout(botones)

    def actual(self) -> ClasifEbay:
        return self.pendientes[self.combo.currentIndex()]

    def abrir_dsv(self) -> None:
        webbrowser.open(service.url_dsv(self.actual().seguimiento))

    def guardar(self) -> None:
        try:
            stt = service.normalizar_stt(self.stt.text())
        except ValueError as e:
            self.info.mostrar(str(e), "error")
            return
        self.elegido = self.actual()
        self.elegido.stt = stt
        self.accept()


class EbayWidget(PantallaLote):
    TITULO = "eBay"
    SUBTITULO = ("Pedidos sin enviar de eBay: se genera el envío en VO y se sube el "
                 "seguimiento a eBay (DSV: pegando el STT).")
    TEXTO_CONSULTAR = "Consultar pedidos"
    TEXTO_PROCESAR = "Procesar"
    TEXTO_SIMULACION = "Simulación (no escribe nada en VO ni en eBay)"
    TEXTO_HECHO = "Hecho"
    TEXTO_VACIO = "Pulsa «Consultar pedidos» para ver los pedidos sin enviar de eBay."
    TEXTO_SIN_PENDIENTES = "No hay pedidos de eBay sin enviar."
    PIE = "Mostrando {n} pedido(s) de eBay sin enviar"
    COLUMNAS = ("Pedido eBay", "País", "Estado", "Transportista", "Seguimiento", "Detalle")
    ESTADISTICAS = (
        ("Subir seguimiento", lambda c: c.mode == service.MODO_SUBIR),
        ("Generar envío", lambda c: c.mode in (service.MODO_GENERAR,
                                               service.MODO_GENERAR_DSV)),
        ("Falta STT de DSV", lambda c: c.mode == service.MODO_DSV and not c.stt),
        ("Sin venta / revisar", lambda c: c.mode in (service.MODO_SIN_VENTA,
                                                     service.MODO_REVISAR,
                                                     service.MODO_FALLO)),
    )
    FUENTE = "ebay"

    def fn_clasificar(self):
        return service.clasificar_pendientes

    def fn_procesar(self):
        return service.procesar_pendientes

    def clave(self, c: ClasifEbay) -> str:
        return c.order_id

    def es_procesable(self, c: ClasifEbay) -> bool:
        return service.es_procesable(c)

    def codigo_vo(self, c: ClasifEbay) -> str:
        return c.order_id

    def fila(self, c: ClasifEbay) -> tuple[list[str], str, str]:
        estado, tono = _ESTADO.get(c.mode, (c.mode, "neutro"))
        if c.mode == service.MODO_DSV and c.stt:
            estado, tono = "Subir STT", "ok"
        detalle = c.error or c.aviso or (" → ".join(service.pasos(c)) + ".")
        seguimiento = c.stt or c.seguimiento
        return ([c.order_id, c.pais, "", _NOMBRE_TRANSPORTISTA.get(c.transportista_id, ""),
                 seguimiento, detalle], estado, tono)

    def lotes(self, pendientes: list) -> list[tuple[str, list]]:
        nombres = ("GENERAR ENVÍO EN VO", "SUBIR SEGUIMIENTO A EBAY")
        return [(n, [c for c in pendientes if service.lote_de(c) == n]) for n in nombres]

    def lote_delicado(self, nombre_lote: str) -> bool:
        return nombre_lote == "GENERAR ENVÍO EN VO"

    def aviso_confirmacion(self, nombre_lote: str) -> str:
        if nombre_lote == "GENERAR ENVÍO EN VO":
            return "Reserva la recogida real con el transportista y, si es DHL, avisa al comprador."
        return "eBay marcará los pedidos como enviados y avisará al comprador."

    def linea_confirmacion(self, c: ClasifEbay) -> str:
        return f"{c.order_id}  {c.venta}: " + ", ".join(service.pasos(c))

    # --- DSV semimanual -----------------------------------------------------
    def crear_opciones(self, fila: QHBoxLayout) -> None:
        self.btn_stt = Button("Pegar STT de DSV…", "secundario", self.pegar_stt)
        fila.addWidget(self.btn_stt)

    def pendientes_stt(self) -> list[ClasifEbay]:
        return [c for c in self.clasifs if c.mode == service.MODO_DSV and not c.stt]

    def pegar_stt(self) -> None:
        pendientes = self.pendientes_stt()
        if not pendientes:
            self.info.mostrar("No hay ningún envío de DSV esperando el STT.", "info")
            return
        dialogo = DialogoStt(pendientes, self)
        if dialogo.exec() and dialogo.elegido is not None:
            # Si se generó en esta pantalla tiene resultado: se quita para poder subirlo.
            self.resultados.pop(self.clave(dialogo.elegido), None)
            self._pintar()
            self.info.mostrar(f"STT {dialogo.elegido.stt} listo para subir a eBay "
                              f"({dialogo.elegido.order_id}).", "ok")
