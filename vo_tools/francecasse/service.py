"""Lógica del módulo FranceCasse. Sin interfaz; la pantalla lo lanza en un hilo.

- ``clasificar_pendientes``: solo LECTURA (FranceCasse + CRM). Reutiliza
  ``_clasificar_en_vo`` del flujo de consola.
- ``marcar_enviados``: un POST por pedido (transportista + seguimiento, que
  también pasa el estado a "Expédié"). Exige ``confirmado=True`` salvo en
  simulación. Mismo log que la consola (``ecooparts_audit.jsonl``) con
  ``origen=app``.
"""

from __future__ import annotations

from typing import Sequence

import httpx

import src.crm.vo_client as vc
import src.flujos.marcar_enviado_francecasse as ffc
import recomotor_conectors.marketplaces.francecasse.client as fc
from src.flujos.marcar_enviado import _audit_log
from src.flujos.marcar_enviado_francecasse import _ClasifFC as ClasifFC
from vo_tools.lote import (
    ESTADO_ERROR,
    ESTADO_OK,
    ESTADO_SIMULADO,
    Progreso,
    Resultado,
    avisar,
    exigir_confirmacion,
)

__all__ = ["ClasifFC", "clasificar_pendientes", "es_procesable", "marcar_enviados"]


def es_procesable(c: ClasifFC) -> bool:
    """Lo que la pantalla deja marcar (y cuenta como pendiente en el Inicio)."""
    return c.mode == "ok"


def clasificar_pendientes(progreso: Progreso = None) -> list[ClasifFC]:
    sesion_vo = vc.SesionVO()
    sesion_fc = fc.SesionFranceCasse()
    with httpx.Client(timeout=60.0) as cli_vo, fc.make_client(timeout=60.0) as cli_fc:
        avisar(progreso, "Obteniendo pedidos pendientes en FranceCasse…")
        pendientes = fc.listar_pedidos_pendents(sesion_fc, cli_fc)
        resultado: list[ClasifFC] = []
        for i, ped in enumerate(pendientes, 1):
            avisar(progreso, f"Clasificando {i}/{len(pendientes)} — {ped.id_order}")
            try:
                resultado.append(ffc._clasificar_en_vo(sesion_vo, cli_vo,
                                                       ped.id_order, ped.referencia))
            except vc.SinCredencialesVOError:
                raise  # como en consola: sin login de VO no se sigue
            except Exception as e:  # noqa: BLE001
                resultado.append(ClasifFC(ped.id_order, ped.referencia, error=str(e)))
    return resultado


def marcar_enviados(clasifs: Sequence[ClasifFC], *, confirmado: bool = False,
                    dry_run: bool = False, progreso: Progreso = None) -> list[Resultado]:
    exigir_confirmacion("FranceCasse", confirmado=confirmado, dry_run=dry_run)
    seleccion = [c for c in clasifs if c.mode == "ok"]
    resultados: list[Resultado] = []
    sesion_fc = fc.SesionFranceCasse()
    with fc.make_client(timeout=60.0) as cli_fc:
        for i, c in enumerate(seleccion, 1):
            clave = str(c.id_order)
            avisar(progreso, f"Marcando {i}/{len(seleccion)} — {clave}")
            try:
                fc.marcar_enviado(sesion_fc, cli_fc, c.id_order, c.carrier_name, c.tracking,
                                  dry_run=dry_run)
            except Exception as e:  # noqa: BLE001 — se informa y se sigue
                if not dry_run:
                    _audit_log({"accio": "marcar_enviado_francecasse", "pedido": clave,
                                "resultat": "ERROR", "error": str(e), "origen": "app"})
                resultados.append(Resultado(clave, ESTADO_ERROR, str(e)))
                continue
            if dry_run:
                resultados.append(Resultado(clave, ESTADO_SIMULADO,
                                            "Simulación: no se ha escrito nada."))
                continue
            _audit_log({"accio": "marcar_enviado_francecasse", "pedido": clave,
                        "carrier_name": c.carrier_name, "tracking": c.tracking,
                        "resultat": "OK", "origen": "app"})
            resultados.append(Resultado(clave, ESTADO_OK, "Marcado como enviado."))
    return resultados
