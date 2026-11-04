"""Pantalla RicambiPro sobre ``PantallaLote``: un solo lote, como la consola."""

from __future__ import annotations

from vo_tools.ricambipro import service
from vo_tools.ricambipro.service import ClasifRP
from vo_tools.ui.lote import PantallaLote

_ESTADO_CLASIF = {
    "ok": ("Listo", "ok"),
    "avisar": ("Revisar", "aviso"),
    "fallo": ("Fallo", "error"),
}

# courierId de RicambiPro → nombre legible (597=DHL, 598=Schenker, ver COURIER_MAP).
_COURIER_NOMBRE = {597: "DHL", 598: "DB Schenker"}


class RicambiProWidget(PantallaLote):
    TITULO = "RicambiPro"
    SUBTITULO = "Pedidos pagados y aceptados sin enviar: se carga el seguimiento del CRM."
    TEXTO_SIMULACION = "Simulación (no escribe nada en RicambiPro)"
    TEXTO_VACIO = "Pulsa «Consultar pendientes» para ver los pedidos de RicambiPro."
    TEXTO_SIN_PENDIENTES = "No hay ningún pedido pendiente en RicambiPro."
    PIE = "Mostrando {n} pedido(s) pendientes"
    COLUMNAS = ("Pedido", "id_doc", "Estado", "Transportista", "Seguimiento", "Detalle")
    ESTADISTICAS = (
        ("Listos para enviar", lambda c: c.mode == "ok"),
        ("Revisar a mano", lambda c: c.mode == "avisar"),
        ("Fallos", lambda c: c.mode == "fallo"),
    )
    FUENTE = "ricambipro"

    def fn_clasificar(self):
        return service.clasificar_pendientes

    def fn_procesar(self):
        return service.marcar_enviados

    def clave(self, c: ClasifRP) -> str:
        return str(c.numero)

    def es_procesable(self, c: ClasifRP) -> bool:
        return service.es_procesable(c)

    def codigo_vo(self, c: ClasifRP) -> str:
        return str(c.numero)

    def fila(self, c: ClasifRP) -> tuple[list[str], str, str]:
        estado, tono = _ESTADO_CLASIF.get(c.mode, (c.mode, "neutro"))
        transportista = (_COURIER_NOMBRE.get(c.courier_id, f"courierId {c.courier_id}")
                         if c.courier_id else "")
        return ([str(c.numero), str(c.id_doc), "", transportista, c.tracking,
                 c.aviso or c.error], estado, tono)

    def linea_confirmacion(self, c: ClasifRP) -> str:
        return f"{c.numero}  {c.tracking}"
