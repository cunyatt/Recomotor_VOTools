"""Pantalla Neryus / UWP sobre ``PantallaLote``.

Lotes: Neryus y UWP/Desguazon se confirman por separado, igual que la
consola con sus dos "SI".
"""

from __future__ import annotations

from vo_tools.neryus_uwp import service
from vo_tools.neryus_uwp.models import ClasifPro
from vo_tools.ui.lote import PantallaLote
from vo_tools.ui.pestanas import PantallaPestanas

_ESTADO_CLASIF = {
    "neryus": ("Listo (Neryus)", "ok"),
    "uwp": ("Listo (UWP)", "ok"),
    "avisar": ("Revisar", "aviso"),
    "fallo": ("Fallo", "error"),
}


def estado_almacen(c: ClasifPro) -> str:
    """Solo el estado de Almacén («Asignado», «Completado»…). Sin estado
    (fallo de red, plataforma o transportista desconocidos) se enseña el motivo."""
    if c.estado_almacen:
        return c.estado_almacen.strip().capitalize()
    if c.mode == "fallo":
        return "Error"
    return c.aviso


class NeryusUwpWidget(PantallaLote):
    TITULO = "Neryus / UWP"
    SUBTITULO = "Pedidos de PRO pendientes de embalado, comprobados contra Almacén."
    TEXTO_SIMULACION = "Simulación (no escribe nada en PRO)"
    TEXTO_VACIO = "Pulsa «Consultar pendientes» para ver los pedidos de PRO."
    TEXTO_SIN_PENDIENTES = "No hay ningún pedido pendiente de embalado en PRO."
    PIE = "Mostrando {n} pedido(s) pendientes de embalado"
    # La última columna recibe también el detalle al procesar (PantallaLote).
    COLUMNAS = ("PID", "Plataforma", "Estado", "Transportista", "Seguimiento",
                "Estado almacén")
    ESTADISTICAS = (
        ("Listos Neryus", lambda c: c.mode == "neryus"),
        ("Listos UWP", lambda c: c.mode == "uwp"),
        ("Revisar a mano", lambda c: c.mode == "avisar"),
        ("Fallos", lambda c: c.mode == "fallo"),
    )
    FUENTE = "neryus_uwp"

    def fn_clasificar(self):
        return service.clasificar_pendientes

    def fn_procesar(self):
        return service.marcar_enviados

    def clave(self, c: ClasifPro) -> str:
        return c.pid

    def es_procesable(self, c: ClasifPro) -> bool:
        return service.es_procesable(c)

    def codigo_vo(self, c: ClasifPro) -> str:
        return c.pid

    def fila(self, c: ClasifPro) -> tuple[list[str], str, str]:
        estado, tono = _ESTADO_CLASIF.get(c.mode, (c.mode, "neutro"))
        return ([c.pid, c.plataforma, "", c.transportista_nombre or "", c.tracking,
                 estado_almacen(c)], estado, tono)

    def lotes(self, pendientes: list) -> list[tuple[str, list]]:
        return [("NERYUS", [c for c in pendientes if c.mode == "neryus"]),
                ("UWP/DESGUAZON", [c for c in pendientes if c.mode == "uwp"])]

    def linea_confirmacion(self, c: ClasifPro) -> str:
        return c.pid + (f"  {c.tracking}" if c.tracking else "")


class _MarcarEnviadosPestana(NeryusUwpWidget):
    EN_PESTANA = True


class NeryusWidget(PantallaPestanas):
    """Neryus / UWP: crear los pedidos nuevos (PRO «pendiente» → venta en VO)
    y marcar como enviados los ya embalados."""

    def __init__(self) -> None:
        from vo_tools.neryus_uwp.pedidos_widget import CrearPedidosNeryusWidget
        self.pedidos = CrearPedidosNeryusWidget()
        self.enviados = _MarcarEnviadosPestana()
        super().__init__("Neryus / UWP", [("Crear pedidos", self.pedidos),
                                          ("Marcar enviados", self.enviados)])
