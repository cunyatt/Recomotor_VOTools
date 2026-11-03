"""Lógica del módulo RicambiPro. Sin interfaz; la pantalla lo lanza en un hilo.

- ``clasificar_pendientes``: solo LECTURA (RicambiPro + CRM). Reutiliza
  ``_clasificar_rp`` del flujo de consola.
- ``marcar_enviados``: POST action=tracking por pedido. Exige
  ``confirmado=True`` salvo en simulación. Mismo log que la consola
  (``ecooparts_audit.jsonl``) con ``origen=app``.

Los de transportista desconocido quedan en «Revisar»: en lote la consola
tampoco los procesa (solo el modo de UN pedido pide el courierId a mano).
"""

from __future__ import annotations

from typing import Sequence

import httpx

import src.crm.vo_client as vc
import src.flujos.marcar_enviado as me
import src.marketplaces.ricambipro.client as rp
from src.flujos.marcar_enviado import _ClasifRP as ClasifRP
from vo_tools.lote import (
    ESTADO_ERROR,
    ESTADO_OK,
    ESTADO_SIMULADO,
    Progreso,
    Resultado,
    avisar,
    exigir_confirmacion,
)

__all__ = ["ClasifRP", "clasificar_pendientes", "es_procesable", "marcar_enviados"]


def es_procesable(c: ClasifRP) -> bool:
    """Lo que la pantalla deja marcar (y cuenta como pendiente en el Inicio)."""
    return c.mode == "ok"


def clasificar_pendientes(progreso: Progreso = None) -> list[ClasifRP]:
    sesion_vo = vc.SesionVO()
    sesion_rp = rp.SesionRicambiPro()
    with httpx.Client(timeout=60.0) as cli_vo, rp.make_client(timeout=60.0) as cli_rp:
        avisar(progreso, "Obteniendo pedidos pendientes en RicambiPro…")
        pendientes = rp.listar_pedidos_pendents(sesion_rp, cli_rp)
        resultado: list[ClasifRP] = []
        for i, ped in enumerate(pendientes, 1):
            avisar(progreso, f"Clasificando {i}/{len(pendientes)} — {ped.number}")
            resultado.append(me._clasificar_rp(sesion_vo, cli_vo, ped))
    return resultado


def marcar_enviados(clasifs: Sequence[ClasifRP], *, confirmado: bool = False,
                    dry_run: bool = False, progreso: Progreso = None) -> list[Resultado]:
    exigir_confirmacion("RicambiPro", confirmado=confirmado, dry_run=dry_run)
    seleccion = [c for c in clasifs if c.mode == "ok"]
    resultados: list[Resultado] = []
    sesion_rp = rp.SesionRicambiPro()
    with rp.make_client(timeout=60.0) as cli_rp:
        for i, c in enumerate(seleccion, 1):
            clave = str(c.numero)
            avisar(progreso, f"Marcando {i}/{len(seleccion)} — {clave}")
            try:
                rp.marcar_enviado(sesion_rp, cli_rp, c.id_doc, c.courier_id, c.tracking,
                                  dry_run=dry_run)
            except Exception as e:  # noqa: BLE001 — se informa y se sigue
                if not dry_run:
                    me._audit_log({"accio": "marcar_enviado_ricambipro", "pedido": clave,
                                   "resultat": "ERROR", "error": str(e), "origen": "app"})
                resultados.append(Resultado(clave, ESTADO_ERROR, str(e)))
                continue
            if dry_run:
                resultados.append(Resultado(clave, ESTADO_SIMULADO,
                                            "Simulación: no se ha escrito nada."))
                continue
            me._audit_log({"accio": "marcar_enviado_ricambipro", "pedido": clave,
                           "courier_id": c.courier_id, "tracking": c.tracking,
                           "resultat": "OK", "origen": "app"})
            resultados.append(Resultado(clave, ESTADO_OK, "Marcado como enviado."))
    return resultados
