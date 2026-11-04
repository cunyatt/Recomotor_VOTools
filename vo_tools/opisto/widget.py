"""Pantalla Opisto: dos pestañas (Facturas y Envíos), cada una sobre
``PantallaLote``."""

from __future__ import annotations

import src.marketplaces.opisto.client as oc
from vo_tools import formato
from vo_tools.opisto import service
from vo_tools.opisto.service import ClasifEnvioOpisto
from vo_tools.ui.lote import PantallaLote
from vo_tools.ui.pestanas import PantallaPestanas


class OpistoFacturasWidget(PantallaLote):
    EN_PESTANA = True
    TITULO = "Opisto"
    SUBTITULO = ("Pedidos con Statut=Commande: se sube el PDF de la factura de VO y el "
                 "pedido queda tramitado.")
    TEXTO_PROCESAR = "Subir facturas"
    TEXTO_SIMULACION = "Simulación (busca la factura y prepara el envío, sin subir nada)"
    TEXTO_VACIO = "Pulsa «Consultar pendientes» para ver los pedidos sin factura."
    TEXTO_SIN_PENDIENTES = "Ningún pedido pendiente de factura en Opisto."
    PIE = "Mostrando {n} pedido(s) con factura pendiente"
    TEXTO_HECHO = "Tramitado"
    COPIAR_PEDIDO = True
    COLUMNAS = ("Pedido", "Cliente", "Estado", "Fecha", "Total", "Detalle")
    ESTADISTICAS = (("Pendientes de factura", lambda p: True),)
    FUENTE = "opisto_facturas"

    def fn_clasificar(self):
        return service.clasificar_facturas

    def fn_procesar(self):
        return service.subir_facturas

    def clave(self, p: oc.PedidoLigero) -> str:
        return p.id

    def es_procesable(self, p: oc.PedidoLigero) -> bool:
        return service.factura_procesable(p)

    def codigo_vo(self, p: oc.PedidoLigero) -> str:
        return p.id

    def fila(self, p: oc.PedidoLigero) -> tuple[list[str], str, str]:
        return ([p.id, p.cliente, "", formato.fecha(p.fecha), formato.importe(p.total), ""],
                "Pendiente de subir", "ok")

    def lotes(self, pendientes: list) -> list[tuple[str, list]]:
        return [("FACTURAS OPISTO", pendientes)]

    def linea_confirmacion(self, p: oc.PedidoLigero) -> str:
        return f"{p.id}  {p.cliente}  {formato.importe(p.total)}"

    def aviso_confirmacion(self, nombre_lote: str) -> str:
        return "Se sube la factura y el pedido queda tramitado en Opisto real."


_ESTADO_ENVIO = {
    "enviar": ("Listo para enviar", "ok"),
    "cancelar": ("Cancelar (reembolsado)", "aviso"),
    "sin_seguimiento": ("Sin seguimiento", "neutro"),
    "fallo": ("Fallo", "error"),
}


class OpistoEnviosWidget(PantallaLote):
    EN_PESTANA = True
    TITULO = "Opisto"
    SUBTITULO = ("Pedidos no enviados: se marcan como enviados con el seguimiento, o como "
                 "cancelados si están reembolsados en VO.")
    TEXTO_PROCESAR = "Actualizar en Opisto"
    TEXTO_SIMULACION = "Simulación (no escribe nada en Opisto)"
    TEXTO_VACIO = "Pulsa «Consultar pendientes» para revisar los pedidos no enviados."
    TEXTO_SIN_PENDIENTES = "Ningún pedido de Opisto pendiente de marcar."
    PIE = "Mostrando {n} pedido(s) no enviados"
    TEXTO_HECHO = "Hecho"
    COPIAR_PEDIDO = True
    COLUMNAS = ("Pedido", "Cliente", "Estado", "Transportista", "Seguimiento", "Detalle")
    ESTADISTICAS = (
        ("Listos para enviar", lambda c: c.modo == "enviar"),
        ("A cancelar", lambda c: c.modo == "cancelar"),
        ("Sin seguimiento", lambda c: c.modo == "sin_seguimiento"),
        ("Fallos", lambda c: c.modo == "fallo"),
    )
    FUENTE = "opisto_envios"

    def fn_clasificar(self):
        return service.clasificar_envios

    def fn_procesar(self):
        return service.procesar_envios

    def clave(self, c: ClasifEnvioOpisto) -> str:
        return c.pedido.id

    def es_procesable(self, c: ClasifEnvioOpisto) -> bool:
        return service.envio_procesable(c)

    def codigo_vo(self, c: ClasifEnvioOpisto) -> str:
        return c.pedido.id

    def fila(self, c: ClasifEnvioOpisto) -> tuple[list[str], str, str]:
        estado, tono = _ESTADO_ENVIO.get(c.modo, (c.modo, "neutro"))
        datos = c.datos or {}
        return ([c.pedido.id, c.pedido.cliente, "", datos.get("transportista", ""),
                 datos.get("num_seguimiento", ""), c.aviso or c.error], estado, tono)

    def lotes(self, pendientes: list) -> list[tuple[str, list]]:
        return [("ENVIADOS", [c for c in pendientes if c.modo == "enviar"]),
                ("CANCELADOS", [c for c in pendientes if c.modo == "cancelar"])]

    def linea_confirmacion(self, c: ClasifEnvioOpisto) -> str:
        datos = c.datos or {}
        return f"{c.pedido.id}  {c.pedido.cliente}  {datos.get('num_seguimiento', '')}".rstrip()

    def aviso_confirmacion(self, nombre_lote: str) -> str:
        if nombre_lote == "CANCELADOS":
            return "Se marcarán como CANCELADO en Opisto (pedidos reembolsados en VO)."
        return "Opisto avisa por email al cliente de cada envío."


class OpistoWidget(PantallaPestanas):
    def __init__(self) -> None:
        self.facturas = OpistoFacturasWidget()
        self.envios = OpistoEnviosWidget()
        super().__init__("Opisto", [("Facturas", self.facturas), ("Envíos", self.envios)])
