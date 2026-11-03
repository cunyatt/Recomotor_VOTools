"""Datos del módulo Neryus / UWP.

La clasificación de cada pendiente es la misma que usa el menú de consola
(``src/flujos/marcar_enviado_pro._ClasifPro``): no se duplica.
"""

from __future__ import annotations

from dataclasses import dataclass

from src.flujos.marcar_enviado_pro import _ClasifPro as ClasifPro

__all__ = ["ClasifPro", "ResultadoMarcado", "MODOS_MARCABLES",
           "ESTADO_OK", "ESTADO_NO_VERIFICADO", "ESTADO_ERROR", "ESTADO_SIMULADO"]

# Solo estos modos se pueden marcar como enviados; "avisar" y "fallo" no.
MODOS_MARCABLES = ("neryus", "uwp")

ESTADO_OK = "OK"
ESTADO_NO_VERIFICADO = "NO_VERIFICADO"
ESTADO_ERROR = "ERROR"
ESTADO_SIMULADO = "SIMULADO"


@dataclass
class ResultadoMarcado:
    pid: str
    plataforma: str
    modo: str
    estado: str  # ESTADO_*
    detalle: str = ""

    @property
    def correcto(self) -> bool:
        return self.estado in (ESTADO_OK, ESTADO_SIMULADO)
