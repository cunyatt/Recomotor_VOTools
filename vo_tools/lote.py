"""Piezas comunes de los módulos "por lotes" (listar → clasificar → procesar).

Cada ``service.py`` de plataforma devuelve ``Resultado`` al procesar, y
exige ``confirmado=True`` para escribir (el "SI" de la consola), salvo en
simulación.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

Progreso = Callable[[str], None] | None

ESTADO_OK = "OK"
ESTADO_NO_VERIFICADO = "NO_VERIFICADO"
ESTADO_ERROR = "ERROR"
ESTADO_SIMULADO = "SIMULADO"
ESTADO_OMITIDO = "OMITIDO"  # no se ha llegado a procesar (lote detenido); se puede reintentar


class ConfirmacionRequeridaError(RuntimeError):
    """Se ha intentado escribir en una plataforma sin la confirmación del usuario."""


def exigir_confirmacion(plataforma: str, *, confirmado: bool, dry_run: bool) -> None:
    if not dry_run and not confirmado:
        raise ConfirmacionRequeridaError(
            f"No se escribe nada en {plataforma} sin confirmación explícita del usuario.")


def avisar(progreso: Progreso, texto: str) -> None:
    if progreso is not None:
        progreso(texto)


@dataclass
class Resultado:
    clave: str        # misma clave que usa la pantalla para la fila
    estado: str       # ESTADO_*
    detalle: str = ""

    @property
    def correcto(self) -> bool:
        return self.estado in (ESTADO_OK, ESTADO_SIMULADO)
