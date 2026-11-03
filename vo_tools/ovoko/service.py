"""Lógica del módulo Ovoko. Sin interfaz; la pantalla lo lanza en un hilo.

- ``clasificar_pendientes``: solo LECTURA (Ovoko + VO). Reutiliza
  ``_decidir_order`` del flujo de consola: una devolución de Ovoko puede dar
  varias facturas de crédito de VO (DVO/CVO), una fila por cada una.
- ``subir_facturas``: descarga el PDF de VO y lo sube a Ovoko con
  ``is_credit_invoice=1``. Exige ``confirmado=True`` salvo en simulación.

Igual que en consola, no hay log de auditoría propio: Ovoko ya marca el
refund como facturado y es la fuente de verdad.
"""

from __future__ import annotations

from typing import Sequence

import httpx

import src.crm.vo_client as vc
import src.flujos.reembolsos_ovoko as fo
import src.marketplaces.ovoko.client as ovoko
from src.flujos.reembolsos_ovoko import _ClasifOvoko as ClasifOvoko
from vo_tools.lote import (
    ESTADO_ERROR,
    ESTADO_OK,
    ESTADO_SIMULADO,
    Progreso,
    Resultado,
    avisar,
    exigir_confirmacion,
)

__all__ = ["ClasifOvoko", "clasificar_pendientes", "clave", "es_procesable",
           "subir_facturas"]


def clave(c: ClasifOvoko) -> str:
    return f"{c.order_id}/{c.invoice_number or c.return_id}"


def es_procesable(c: ClasifOvoko) -> bool:
    """Lo que la pantalla deja subir (y cuenta como pendiente en el Inicio)."""
    return c.mode == "a_pujar"


def clasificar_pendientes(progreso: Progreso = None) -> list[ClasifOvoko]:
    sesion_vo = vc.SesionVO()
    with httpx.Client(timeout=60.0) as cli_vo, ovoko.make_client() as cli_ovoko:
        avisar(progreso, "Obteniendo devoluciones pendientes de factura en Ovoko…")
        devoluciones = ovoko.listar_devoluciones_pendientes(cli_ovoko)
        resultado: list[ClasifOvoko] = []
        for i, dev in enumerate(devoluciones, 1):
            avisar(progreso, f"Clasificando {i}/{len(devoluciones)} — order {dev.order_id}")
            try:
                resultado.extend(fo._decidir_order(sesion_vo, cli_vo, dev))
            except Exception as e:  # noqa: BLE001 — un order roto no para el resto
                resultado.append(ClasifOvoko(order_id=dev.order_id, return_id=dev.return_id,
                                             mode="fallo", error=str(e)))
    return resultado


def subir_facturas(clasifs: Sequence[ClasifOvoko], *, confirmado: bool = False,
                   dry_run: bool = False, progreso: Progreso = None) -> list[Resultado]:
    exigir_confirmacion("Ovoko", confirmado=confirmado, dry_run=dry_run)
    seleccion = [c for c in clasifs if c.mode == "a_pujar"]
    resultados: list[Resultado] = []
    sesion_vo = vc.SesionVO()
    with httpx.Client(timeout=60.0) as cli_vo, ovoko.make_client() as cli_ovoko:
        for i, c in enumerate(seleccion, 1):
            avisar(progreso, f"Subiendo {i}/{len(seleccion)} — {clave(c)}")
            try:
                pdf = fo._descargar_pdf_devolucion(sesion_vo, cli_vo, c.factura_id)
                ovoko.importar_factura(cli_ovoko, c.order_id, c.invoice_number, pdf,
                                       dry_run=dry_run)
            except Exception as e:  # noqa: BLE001 — se informa y se sigue
                resultados.append(Resultado(clave(c), ESTADO_ERROR, str(e)))
                continue
            if dry_run:
                resultados.append(Resultado(clave(c), ESTADO_SIMULADO,
                                            "Simulación: PDF descargado, no se ha subido."))
            else:
                resultados.append(Resultado(clave(c), ESTADO_OK,
                                            f"Factura {c.invoice_number} subida."))
    return resultados
