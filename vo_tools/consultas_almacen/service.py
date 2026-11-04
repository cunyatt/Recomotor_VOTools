"""Consultas al almacén por Telegram. Sin interfaz.

- ``buscar_pieza``: solo LECTURA en el ERP, por el ID de la pieza (el de las
  plataformas, ``id_referencia_plataforma``; no el id interno de la base de
  datos). Trae nombre y ubicación.
- ``enviar_consulta``: ENVÍA el mensaje al grupo del almacén. Exige
  ``confirmado=True``.

Mensaje (decisión del usuario 04/11/2026): solo ID de la pieza, nombre,
ubicación y la consulta escrita.
"""

from __future__ import annotations

import httpx

import src.crm.vo_client as vc
import src.marketplaces.erp.client as erp
import src.mensajeria.telegram as tg
from vo_tools.lote import exigir_confirmacion

PiezaErp = erp.PiezaErp
SIN_UBICACION = "sin ubicación en el ERP"


class PiezaNoEncontradaError(LookupError):
    pass


def normalizar_id(texto: str) -> str:
    return "".join(str(texto or "").split())


def buscar_pieza(id_pieza: str) -> PiezaErp:
    id_pieza = normalizar_id(id_pieza)
    if not id_pieza:
        raise ValueError("Escribe el ID de la pieza.")
    with httpx.Client(timeout=40.0) as cli:
        pieza = erp.buscar_por_id(vc.SesionVO(), cli, id_pieza)
    if pieza is None:
        raise PiezaNoEncontradaError(f"No hay ninguna pieza con ID {id_pieza} en el ERP.")
    return pieza


def texto_mensaje(pieza: PiezaErp, consulta: str) -> str:
    return (f"ID pieza: {pieza.id_referencia_plataforma}\n"
            f"Pieza: {pieza.nombre or '—'}\n"
            f"Ubicación: {pieza.ubicacion or SIN_UBICACION}\n"
            f"Consulta: {consulta.strip()}")


def enviar_consulta(pieza: PiezaErp, consulta: str, *, confirmado: bool = False) -> str:
    """Envía la consulta al grupo. Devuelve el texto enviado."""
    if not consulta.strip():
        raise ValueError("Escribe la consulta.")
    exigir_confirmacion("Telegram", confirmado=confirmado, dry_run=False)
    token, chat_id = tg.cargar_credenciales()
    texto = texto_mensaje(pieza, consulta)
    with httpx.Client() as cli:
        tg.enviar_mensaje(cli, token, chat_id, texto)
    return texto
