"""Pantalla Ecooparts: dos pestañas (Envíos y roturas · Facturas de enviados),
cada una sobre ``PantallaLote``."""

from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel

from vo_tools.ecooparts import service
from vo_tools.ecooparts.service import ClasifEnvioEc, ClasifFacturaEc
from vo_tools.ui.lote import PantallaLote
from vo_tools.ui.pestanas import PantallaPestanas

_ESTADO_ENVIO = {
    "enviado_normal": ("Enviar (con factura)", "ok"),
    "rotura_parcial": ("Enviar + rotura parcial", "info"),
    "rotura_total": ("Rotura total", "error"),
    "avisar": ("Revisar", "aviso"),
    "fallo": ("Fallo", "error"),
}


class EcoopartsEnviosWidget(PantallaLote):
    EN_PESTANA = True
    TITULO = "Ecooparts"
    SUBTITULO = ("Pedidos Pagado: envío con seguimiento del CRM (los normales suben antes "
                 "la factura de VO) o rotura de stock.")
    TEXTO_PROCESAR = "Procesar"
    TEXTO_SIMULACION = "Simulación (no escribe nada en Ecooparts)"
    TEXTO_VACIO = "Pulsa «Consultar pendientes» para ver los pedidos Pagado."
    TEXTO_SIN_PENDIENTES = "Ningún pedido en estado Pagado en Ecooparts."
    PIE = "Mostrando {n} pedido(s) Pagado"
    TEXTO_HECHO = "Hecho"
    COLUMNAS = ("Pedido", "Estado", "Transportista", "Seguimiento", "Piezas a cancelar",
                "Detalle")
    COL_ESTADO = 1
    ESTADISTICAS = (
        ("Envíos", lambda c: c.mode in service.MODOS_ENVIO),
        ("Roturas totales", lambda c: c.mode == service.MODO_ROTURA),
        ("Revisar a mano", lambda c: c.mode == "avisar"),
        ("Fallos", lambda c: c.mode == "fallo"),
    )
    FUENTE = "ecooparts_envios"

    def fn_clasificar(self):
        return service.clasificar_envios

    def fn_procesar(self):
        return service.procesar_envios

    def clave(self, c: ClasifEnvioEc) -> str:
        return c.codigo_pedido

    def es_procesable(self, c: ClasifEnvioEc) -> bool:
        return service.envio_procesable(c)

    def codigo_vo(self, c: ClasifEnvioEc) -> str:
        return c.codigo_pedido

    def fila(self, c: ClasifEnvioEc) -> tuple[list[str], str, str]:
        estado, tono = _ESTADO_ENVIO.get(c.mode, (c.mode, "neutro"))
        return ([c.codigo_pedido, "", c.transportista, c.tracking,
                 ", ".join(c.codis_cancelats), c.aviso or c.error], estado, tono)

    def lotes(self, pendientes: list) -> list[tuple[str, list]]:
        return [("ENVÍOS", [c for c in pendientes if c.mode in service.MODOS_ENVIO]),
                ("ROTURAS TOTALES", [c for c in pendientes if c.mode == service.MODO_ROTURA])]

    def linea_confirmacion(self, c: ClasifEnvioEc) -> str:
        if c.mode == service.MODO_ROTURA:
            return f"{c.codigo_pedido}  piezas: {', '.join(c.codis_cancelats)}"
        extra = (f"  (cancela {', '.join(c.codis_cancelats)})"
                 if c.mode == "rotura_parcial" else "")
        return f"{c.codigo_pedido}  {c.transportista}  {c.tracking}{extra}"

    def lote_delicado(self, nombre_lote: str) -> bool:
        return nombre_lote == "ROTURAS TOTALES"  # irreversible

    def aviso_confirmacion(self, nombre_lote: str) -> str:
        if nombre_lote == "ROTURAS TOTALES":
            return ("⚠ IRREVERSIBLE: se cancelan las piezas en Ecooparts y el pedido "
                    "queda sin transporte.")
        return ("En los envíos normales primero se sube la factura de VO y después el "
                "seguimiento.")


_ESTADO_FACTURA = {
    "a_pujar": ("Lista para subir", "ok"),
    "avisar": ("Revisar", "aviso"),
    "fallo": ("Fallo", "error"),
}

_TEXTO_LIMITE = {20: "Últimos 20", 100: "Últimos 100", 0: "Todos"}


class EcoopartsFacturasWidget(PantallaLote):
    EN_PESTANA = True
    TITULO = "Ecooparts"
    SUBTITULO = ("Pedidos Enviado sin factura: se sube la de VO y se vuelve a marcar el "
                 "envío (Ecooparts lo devuelve a Pagado al subirla).")
    TEXTO_PROCESAR = "Subir facturas"
    TEXTO_SIMULACION = "Simulación (no sube ni restaura nada)"
    TEXTO_VACIO = "Pulsa «Consultar pendientes» para buscar pedidos Enviado sin factura."
    TEXTO_SIN_PENDIENTES = "Todos los pedidos Enviado revisados ya tienen factura."
    PIE = "Mostrando {n} pedido(s) Enviado sin factura"
    TEXTO_HECHO = "Subida"
    COLUMNAS = ("Pedido", "Factura VO", "Estado", "Transportista", "Seguimiento", "Detalle")
    ESTADISTICAS = (
        ("Listas para subir", lambda c: c.mode == "a_pujar"),
        ("Revisar a mano", lambda c: c.mode == "avisar"),
        ("Fallos", lambda c: c.mode == "fallo"),
    )
    FUENTE = "ecooparts_facturas"

    def crear_opciones(self, fila: QHBoxLayout) -> None:
        fila.addWidget(QLabel("Revisar:", objectName="Etiqueta"))
        self.selector_limite = QComboBox()
        for limite in service.LIMITES_FACTURAS:
            self.selector_limite.addItem(_TEXTO_LIMITE[limite], limite)
        fila.addWidget(self.selector_limite)

    def kwargs_clasificar(self) -> dict:
        return {"limite": self.selector_limite.currentData()}

    def fn_clasificar(self):
        return service.clasificar_facturas

    def fn_procesar(self):
        return service.subir_facturas

    def clave(self, c: ClasifFacturaEc) -> str:
        return c.codigo

    def es_procesable(self, c: ClasifFacturaEc) -> bool:
        return service.factura_procesable(c)

    def codigo_vo(self, c: ClasifFacturaEc) -> str:
        return c.codigo

    def fila(self, c: ClasifFacturaEc) -> tuple[list[str], str, str]:
        estado, tono = _ESTADO_FACTURA.get(c.mode, (c.mode, "neutro"))
        return ([c.codigo, c.nombre_pdf, "", c.transportista, c.tracking,
                 c.aviso or c.error], estado, tono)

    def lotes(self, pendientes: list) -> list[tuple[str, list]]:
        return [("FACTURAS ECOOPARTS", pendientes)]

    def linea_confirmacion(self, c: ClasifFacturaEc) -> str:
        return f"{c.codigo}  {c.nombre_pdf}  (envío: {c.transportista} {c.tracking})"

    def aviso_confirmacion(self, nombre_lote: str) -> str:
        return ("Cada pedido se vuelve a marcar como Enviado después de subir la factura; "
                "no se sabe si Ecooparts reenvía el email de envío al cliente.")


class EcoopartsWidget(PantallaPestanas):
    def __init__(self) -> None:
        self.envios = EcoopartsEnviosWidget()
        self.facturas = EcoopartsFacturasWidget()
        super().__init__("Ecooparts", [("Envíos y roturas", self.envios),
                                       ("Facturas de enviados", self.facturas)])
