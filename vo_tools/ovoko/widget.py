"""Pantalla Ovoko sobre ``PantallaLote``: un solo lote, como la consola."""

from __future__ import annotations

from vo_tools.ovoko import service
from vo_tools.ovoko.service import ClasifOvoko
from vo_tools.ui.lote import PantallaLote

_ESTADO_CLASIF = {
    "a_pujar": ("Lista para subir", "ok"),
    "avisar": ("Revisar", "aviso"),
    "fallo": ("Fallo", "error"),
}


class OvokoWidget(PantallaLote):
    TITULO = "Ovoko"
    SUBTITULO = ("Devoluciones con reembolso sin factura: se sube la factura de crédito "
                 "de VO (is_credit_invoice=1).")
    TEXTO_PROCESAR = "Subir facturas"
    TEXTO_SIMULACION = "Simulación (descarga el PDF pero no sube nada a Ovoko)"
    TEXTO_VACIO = "Pulsa «Consultar pendientes» para ver las devoluciones de Ovoko."
    TEXTO_SIN_PENDIENTES = "No hay ninguna devolución pendiente de factura en Ovoko."
    PIE = "Mostrando {n} factura(s) de devolución"
    TEXTO_HECHO = "Subida"
    COLUMNAS = ("Order", "Factura VO", "Estado", "Return", "Detalle")
    ESTADISTICAS = (
        ("Listas para subir", lambda c: c.mode == "a_pujar"),
        ("Revisar a mano", lambda c: c.mode == "avisar"),
        ("Fallos", lambda c: c.mode == "fallo"),
    )
    FUENTE = "ovoko"

    def fn_clasificar(self):
        return service.clasificar_pendientes

    def fn_procesar(self):
        return service.subir_facturas

    def clave(self, c: ClasifOvoko) -> str:
        return service.clave(c)

    def es_procesable(self, c: ClasifOvoko) -> bool:
        return service.es_procesable(c)

    def codigo_vo(self, c: ClasifOvoko) -> str:
        return c.order_id

    def fila(self, c: ClasifOvoko) -> tuple[list[str], str, str]:
        estado, tono = _ESTADO_CLASIF.get(c.mode, (c.mode, "neutro"))
        return ([c.order_id, c.invoice_number, "", c.return_id,
                 c.aviso or c.error], estado, tono)

    def linea_confirmacion(self, c: ClasifOvoko) -> str:
        return f"order {c.order_id}  {c.invoice_number}"
