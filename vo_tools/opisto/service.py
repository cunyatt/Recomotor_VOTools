"""Lógica del módulo Opisto. Sin interfaz; la pantalla lo lanza en un hilo.

Facturas
- ``clasificar_facturas``: solo LECTURA, los pedidos con Statut=Commande.
- ``subir_facturas``: por pedido, ``_subir_factura_pedido`` de la consola
  (PDF de VO → AddCommandeInvoice → AlterCommande → relectura).

Envíos
- ``clasificar_envios``: solo LECTURA, ``_clasificar_envio_opisto`` de la
  consola para cada pedido no enviado (enviar / cancelar / sin seguimiento).
- ``procesar_envios``: ``_actualizar_estado_opisto`` (estado 3 o 5).

Todo lo que escribe exige ``confirmado=True`` salvo en simulación. Igual que
en consola, Opisto no tiene log de auditoría propio.
"""

from __future__ import annotations

from typing import Sequence

import httpx

import src.crm.vo_client as vc
import src.flujos.marcar_enviado as me
import src.flujos.subir_factura as sf
import src.marketplaces.opisto.client as oc
from src.flujos.marcar_enviado import _ClasifOpisto as ClasifEnvioOpisto
from vo_tools.lote import (
    ESTADO_ERROR,
    ESTADO_NO_VERIFICADO,
    ESTADO_OK,
    ESTADO_SIMULADO,
    Progreso,
    Resultado,
    avisar,
    exigir_confirmacion,
)

__all__ = ["ClasifEnvioOpisto", "clasificar_envios", "clasificar_facturas",
           "procesar_envios", "subir_facturas", "MODOS_ENVIO", "factura_procesable",
           "envio_procesable"]

MODOS_ENVIO = ("enviar", "cancelar")

# resultado de _subir_factura_pedido → estado de la app. «omitido» es que ya
# estaba tramitado (Statut≠Commande): no es un fallo, no se ha tocado nada.
_ESTADO_FACTURA = {
    "ok": ESTADO_OK,
    "omitido": ESTADO_OK,
    "simulado": ESTADO_SIMULADO,
    "no_verificado": ESTADO_NO_VERIFICADO,
    "fallo": ESTADO_ERROR,
}


def _casse_id(sesion_op: oc.SesionOpisto) -> int:
    return int(sesion_op.casse_id)


# --- Facturas ----------------------------------------------------------------

def factura_procesable(p: oc.PedidoLigero) -> bool:
    """Todo pedido con Statut=Commande se puede subir (cuenta como pendiente)."""
    return True


def envio_procesable(c: ClasifEnvioOpisto) -> bool:
    """Lo que la pantalla deja marcar (y cuenta como pendiente en el Inicio)."""
    return c.modo in MODOS_ENVIO


def clasificar_facturas(progreso: Progreso = None) -> list[oc.PedidoLigero]:
    sesion_op = oc.SesionOpisto()
    with httpx.Client(timeout=60.0) as cli:
        avisar(progreso, "Obteniendo pedidos con factura pendiente en Opisto…")
        return oc.listar_pedidos_pendientes(sesion_op, cli, _casse_id(sesion_op))


def subir_facturas(pedidos: Sequence[oc.PedidoLigero], *, confirmado: bool = False,
                   dry_run: bool = False, progreso: Progreso = None) -> list[Resultado]:
    exigir_confirmacion("Opisto", confirmado=confirmado, dry_run=dry_run)
    sesion_op = oc.SesionOpisto()
    casse_id = _casse_id(sesion_op)
    resultados: list[Resultado] = []
    with httpx.Client(timeout=60.0) as cli:
        for i, p in enumerate(pedidos, 1):
            avisar(progreso, f"Subiendo factura {i}/{len(pedidos)} — pedido {p.id}")
            resultado, detalle = sf._subir_factura_pedido(
                sesion_op, cli, casse_id, p.id, dry_run=dry_run, log=lambda _texto: None)
            if resultado == "omitido":
                detalle = f"Ya estaba tramitado, no se ha tocado. {detalle}"
            resultados.append(Resultado(p.id, _ESTADO_FACTURA.get(resultado, ESTADO_ERROR),
                                        detalle))
    return resultados


# --- Envíos ------------------------------------------------------------------

def clasificar_envios(progreso: Progreso = None) -> list[ClasifEnvioOpisto]:
    sesion_op = oc.SesionOpisto()
    sesion_vo = vc.SesionVO()
    casse_id = _casse_id(sesion_op)
    with httpx.Client(timeout=60.0) as cli:
        avisar(progreso, "Obteniendo pedidos de Opisto…")
        candidatos = [p for p in oc.listar_pedidos(sesion_op, cli, casse_id)
                      if p.statut_livraison != "Send"]
        resultado: list[ClasifEnvioOpisto] = []
        for i, p in enumerate(candidatos, 1):
            avisar(progreso, f"Clasificando {i}/{len(candidatos)} — pedido {p.id}")
            resultado.append(me._clasificar_envio_opisto(sesion_op, sesion_vo, cli,
                                                         casse_id, p))
    return resultado


def procesar_envios(clasifs: Sequence[ClasifEnvioOpisto], *, confirmado: bool = False,
                    dry_run: bool = False, progreso: Progreso = None) -> list[Resultado]:
    exigir_confirmacion("Opisto", confirmado=confirmado, dry_run=dry_run)
    seleccion = [c for c in clasifs if c.modo in MODOS_ENVIO]
    if dry_run:
        return [Resultado(c.pedido.id, ESTADO_SIMULADO,
                          "Simulación: se marcaría como "
                          + ("CANCELADO (5)." if c.modo == "cancelar" else "ENVIADO (3)."))
                for c in seleccion]
    resultados: list[Resultado] = []
    with httpx.Client(timeout=60.0) as cli:
        avisar(progreso, "Autenticando en la API de Opisto (opisto.pro)…")
        token = oc.auth_opisto_pro(cli)
        for i, c in enumerate(seleccion, 1):
            avisar(progreso, f"Actualizando {i}/{len(seleccion)} — pedido {c.pedido.id}")
            try:
                me._actualizar_estado_opisto(cli, token, c)
            except Exception as e:  # noqa: BLE001 — se informa y se sigue
                resultados.append(Resultado(c.pedido.id, ESTADO_ERROR, str(e)))
                continue
            resultados.append(Resultado(
                c.pedido.id, ESTADO_OK,
                "Marcado como cancelado." if c.modo == "cancelar"
                else "Marcado como enviado."))
    return resultados
