"""Pantalla FranceCasse sobre ``PantallaLote``: un solo lote, como la consola."""

from __future__ import annotations

from vo_tools.francecasse import service
from vo_tools.francecasse.service import ClasifFC
from vo_tools.ui.lote import PantallaLote

_ESTADO_CLASIF = {
    "ok": ("Listo", "ok"),
    "avisar": ("Revisar", "aviso"),
    "fallo": ("Fallo", "error"),
}


class FranceCasseWidget(PantallaLote):
    TITULO = "FranceCasse"
    SUBTITULO = "Pedidos en «Paiement accepté»: se cargan transportista y seguimiento del CRM."
    TEXTO_SIMULACION = "Simulación (no escribe nada en FranceCasse)"
    TEXTO_VACIO = "Pulsa «Consultar pendientes» para ver los pedidos de FranceCasse."
    TEXTO_SIN_PENDIENTES = "No hay ningún pedido pendiente en FranceCasse."
    PIE = "Mostrando {n} pedido(s) pendientes"
    COLUMNAS = ("id_order", "Referencia", "Estado", "Transportista", "Seguimiento", "Detalle")
    ESTADISTICAS = (
        ("Listos para enviar", lambda c: c.mode == "ok"),
        ("Revisar a mano", lambda c: c.mode == "avisar"),
        ("Fallos", lambda c: c.mode == "fallo"),
    )
    FUENTE = "francecasse"

    def fn_clasificar(self):
        return service.clasificar_pendientes

    def fn_procesar(self):
        return service.marcar_enviados

    def clave(self, c: ClasifFC) -> str:
        return str(c.id_order)

    def es_procesable(self, c: ClasifFC) -> bool:
        return service.es_procesable(c)

    def codigo_vo(self, c: ClasifFC) -> str:
        return str(c.id_order)

    def fila(self, c: ClasifFC) -> tuple[list[str], str, str]:
        estado, tono = _ESTADO_CLASIF.get(c.mode, (c.mode, "neutro"))
        return ([str(c.id_order), c.referencia, "", c.carrier_name, c.tracking,
                 c.aviso or c.error], estado, tono)

    def linea_confirmacion(self, c: ClasifFC) -> str:
        return f"{c.id_order}  {c.carrier_name}  {c.tracking}"
