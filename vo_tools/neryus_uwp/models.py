"""Datos del módulo Neryus / UWP.

La clasificación de cada pendiente es la misma que usa el menú de consola
(``src/flujos/marcar_enviado_pro._ClasifPro``): no se duplica.
"""

from __future__ import annotations

from dataclasses import dataclass

from src.flujos.marcar_enviado_pro import _ClasifPro as ClasifPro
from vo_tools.lote import (
    ESTADO_ERROR,
    ESTADO_NO_VERIFICADO,
    ESTADO_OK,
    ESTADO_SIMULADO,
    Resultado,
)

__all__ = ["ClasifPro", "ResultadoMarcado", "MODOS_MARCABLES",
           "ESTADO_OK", "ESTADO_NO_VERIFICADO", "ESTADO_ERROR", "ESTADO_SIMULADO"]

# Solo estos modos se pueden marcar como enviados; "avisar" y "fallo" no.
MODOS_MARCABLES = ("neryus", "uwp")


@dataclass
class ResultadoMarcado(Resultado):
    """``Resultado`` con la plataforma y el modo del pid (``clave`` = pid)."""
    plataforma: str = ""
    modo: str = ""

    @property
    def pid(self) -> str:
        return self.clave
