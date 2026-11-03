"""Lógica del módulo Neryus / UWP. Sin nada de interfaz: métodos síncronos
que abren los clientes, hacen el trabajo y cierran. La pantalla los lanza
con ``run_in_thread``.

- ``clasificar_pendientes``: solo LECTURA (PRO + Almacén). Reutiliza
  ``_decidir_pid`` del flujo de consola, así las dos vías deciden igual.
- ``marcar_enviados``: ESCRIBE en PRO. Exige ``confirmado=True`` (el
  equivalente al "SI" de la consola, que la pantalla solo pasa después del
  diálogo de confirmación) salvo en simulación.
"""

from __future__ import annotations

from typing import Sequence

import httpx

import src.crm.vo_client as vc
import src.flujos.marcar_enviado_pro as fp
import src.marketplaces.pro.client as pro
from vo_tools.neryus_uwp.models import (
    ESTADO_ERROR,
    ESTADO_NO_VERIFICADO,
    ESTADO_OK,
    ESTADO_SIMULADO,
    MODOS_MARCABLES,
    ClasifPro,
    ResultadoMarcado,
)
from vo_tools.lote import ConfirmacionRequeridaError, Progreso, exigir_confirmacion
from vo_tools.lote import avisar as _avisar

__all__ = ["ConfirmacionRequeridaError", "clasificar_pendientes", "es_procesable",
           "marcables", "marcar_enviados"]


def clasificar_pendientes(progreso: Progreso = None) -> list[ClasifPro]:
    token = pro.cargar_credenciales_pro()
    sesion_vo = vc.SesionVO()
    with httpx.Client(timeout=60.0) as cli_vo, pro.make_client() as cli_pro:
        _avisar(progreso, "Obteniendo pedidos pendientes (embalado) en PRO…")
        pendientes = pro.listar_pendientes_embalado(token, cli_pro)
        resultado: list[ClasifPro] = []
        for i, fila in enumerate(pendientes, 1):
            _avisar(progreso, f"Clasificando {i}/{len(pendientes)} — {fila.pid} "
                              f"({fila.plataforma})")
            try:
                resultado.append(fp._decidir_pid(sesion_vo, cli_vo, token, cli_pro, fila))
            except Exception as e:  # noqa: BLE001 — un pid roto no para el resto
                resultado.append(ClasifPro(fila.pid, fila.plataforma, mode="fallo",
                                           error=str(e)))
    return resultado


def es_procesable(c: ClasifPro) -> bool:
    """Lo que la pantalla deja marcar (y cuenta como pendiente en el Inicio)."""
    return c.mode in MODOS_MARCABLES


def marcables(clasifs: Sequence[ClasifPro], modo: str | None = None) -> list[ClasifPro]:
    return [c for c in clasifs
            if c.mode in MODOS_MARCABLES and (modo is None or c.mode == modo)]


def marcar_enviados(clasifs: Sequence[ClasifPro], *, confirmado: bool = False,
                    dry_run: bool = False,
                    progreso: Progreso = None) -> list[ResultadoMarcado]:
    exigir_confirmacion("PRO", confirmado=confirmado, dry_run=dry_run)

    seleccion = marcables(clasifs)
    resultados: list[ResultadoMarcado] = []
    token = pro.cargar_credenciales_pro()
    with pro.make_client() as cli_pro:
        for i, c in enumerate(seleccion, 1):
            _avisar(progreso, f"Marcando {i}/{len(seleccion)} — {c.pid} ({c.plataforma})")
            resultados.append(_marcar_uno(token, cli_pro, c, dry_run=dry_run))
    return resultados


def _marcar_uno(token: str, cli_pro: httpx.Client, c: ClasifPro, *,
                dry_run: bool) -> ResultadoMarcado:
    accion = f"marcar_enviado_{c.mode}"
    auditoria: dict = {"accio": accion, "pid": c.pid, "origen": "app"}
    if c.mode == "uwp":
        auditoria.update(tracking=c.tracking, trans=c.trans_value)

    def resultado(estado: str, detalle: str) -> ResultadoMarcado:
        return ResultadoMarcado(c.pid, estado, detalle, plataforma=c.plataforma, modo=c.mode)

    try:
        if c.mode == "neryus":
            pro.marcar_enviado_neryus(token, cli_pro, c.pid, dry_run=dry_run)
        else:
            pro.marcar_enviado_uwp(token, cli_pro, c.pid, c.transportista_nombre,
                                   c.tracking, trans_value=c.trans_value, dry_run=dry_run)
        if dry_run:
            return resultado(ESTADO_SIMULADO, "Simulación: no se ha escrito nada.")
        if pro.verificar_enviado(token, cli_pro, c.pid):
            fp._audit_log({**auditoria, "resultat": "OK"})
            return resultado(ESTADO_OK, "Marcado como enviado (verificado).")
        fp._audit_log({**auditoria, "resultat": "NO_VERIFICAT"})
        return resultado(ESTADO_NO_VERIFICADO,
                         "No se ha podido confirmar el cambio de estado — revisar a mano.")
    except pro.ProError as e:
        if not dry_run:
            fp._audit_log({**auditoria, "resultat": "ERROR", "error": str(e)})
        return resultado(ESTADO_ERROR, str(e))
