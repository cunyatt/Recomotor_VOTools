"""Pantalla Opisto: dos pestañas (Facturas y Envíos), cada una sobre
``PantallaLote``."""

from __future__ import annotations

import recomotor_conectors.marketplaces.opisto.client as oc
from vo_tools import formato
from vo_tools.opisto import service
from vo_tools.opisto.service import ClasifEnvioOpisto, ClasifParaPreparar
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


_ESTADO_PP = {
    service.MODO_PREPARAR: ("Preparar", "ok"),
    service.MODO_CANCELAR_PP: ("Cancelar", "aviso"),
    service.MODO_REVISAR_PP: ("Revisar", "neutro"),
    service.MODO_FALLO_PP: ("Fallo", "error"),
}


class OpistoPrepararWidget(PantallaLote):
    EN_PESTANA = True
    TITULO = "Opisto"
    SUBTITULO = ("Pedidos «Para preparar»: los cancelados en VO pasan a Cancelado (con su "
                 "factura) y el resto a Preparado.")
    TEXTO_PROCESAR = "Actualizar en Opisto"
    TEXTO_SIMULACION = "Simulación (no escribe nada en Opisto)"
    TEXTO_VACIO = "Pulsa «Consultar pendientes» para ver los pedidos «Para preparar»."
    TEXTO_SIN_PENDIENTES = "Ningún pedido «Para preparar» en Opisto."
    PIE = "Mostrando {n} pedido(s) «Para preparar»"
    TEXTO_HECHO = "Hecho"
    COPIAR_PEDIDO = True
    COLUMNAS = ("Pedido", "Cliente", "Estado", "Venta VO", "Factura", "Detalle")
    ESTADISTICAS = (
        ("A Preparado", lambda c: c.modo == service.MODO_PREPARAR),
        ("A Cancelado", lambda c: c.modo == service.MODO_CANCELAR_PP),
        ("Revisar", lambda c: c.modo in (service.MODO_REVISAR_PP, service.MODO_FALLO_PP)),
    )
    FUENTE = "opisto_preparar"

    def fn_clasificar(self):
        return service.clasificar_para_preparar

    def fn_procesar(self):
        return service.procesar_para_preparar

    def clave(self, c: ClasifParaPreparar) -> str:
        return c.pedido.id

    def es_procesable(self, c: ClasifParaPreparar) -> bool:
        return service.para_preparar_procesable(c)

    def codigo_vo(self, c: ClasifParaPreparar) -> str:
        return c.pedido.id

    def fila(self, c: ClasifParaPreparar) -> tuple[list[str], str, str]:
        estado, tono = _ESTADO_PP.get(c.modo, (c.modo, "neutro"))
        factura = ("Subida" if c.pedido.statut == "CommandeTraitee" else
                   "Se subirá" if c.factura_pendiente else "Pendiente")
        return ([c.pedido.id, c.pedido.cliente, "", c.venta, factura, c.aviso or c.error],
                estado, tono)

    def lotes(self, pendientes: list) -> list[tuple[str, list]]:
        return [("PREPARADO", [c for c in pendientes if c.modo == service.MODO_PREPARAR]),
                ("CANCELADO", [c for c in pendientes if c.modo == service.MODO_CANCELAR_PP])]

    def linea_confirmacion(self, c: ClasifParaPreparar) -> str:
        extra = "  (+ factura)" if c.factura_pendiente else ""
        if c.modo == service.MODO_CANCELAR_PP:
            extra += (f"  (+ reembolso {c.reembolso:.2f} €)" if c.reembolso is not None
                      else "  (reembolso a mano: importe desconocido)")
        return f"{c.pedido.id}  {c.pedido.cliente}  {c.venta}{extra}"

    def aviso_confirmacion(self, nombre_lote: str) -> str:
        if nombre_lote == "CANCELADO":
            return ("Se sube la factura de la venta de VO a los que aún no la tienen, se "
                    "marcan como Cancelado en Opisto y SE REEMBOLSA AL CLIENTE el total pagado "
                    "por MangoPay (abono «Pieza faltante»). Es dinero real: revisa los importes.")
        return ("Se marcan como Preparado en Opisto y se avisa al cliente por email "
                "(«su pedido está preparado»; solo clientes en francés).")


class OpistoWidget(PantallaPestanas):
    def __init__(self) -> None:
        self.facturas = OpistoFacturasWidget()
        self.envios = OpistoEnviosWidget()
        self.preparar = OpistoPrepararWidget()
        super().__init__("Opisto", [("Facturas", self.facturas), ("Envíos", self.envios),
                                    ("Para preparar", self.preparar)])
