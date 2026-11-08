"""Orden de las opciones de «Asignado a» (respond.io), como su menú (usuario
08/11/2026): el asignado actual, «Desasignar», los agentes sin equipo y después
cada equipo con su cabecera. Lo pinta el desplegable de ``widget.py``."""

from __future__ import annotations

DESASIGNAR = "Desasignar"
ACTUAL, QUITAR, AGENTE, EQUIPO = "actual", "quitar", "agente", "equipo"

Agente = tuple[str, str, str]          # (id, nombre, equipo)


def filas(agentes: list[Agente], actual: str = "") -> list[tuple[str, str, Agente | None]]:
    """(tipo, texto, agente) en el orden del menú de respond.io. ``agentes`` ya viene
    ordenado (sin equipo primero, luego por equipo). El asignado actual sale arriba
    (y no dentro de su equipo); «Desasignar» solo si hay alguien asignado."""
    actual = (actual or "").strip()
    del_actual = next((a for a in agentes if a[1] == actual), None) if actual else None
    salida: list[tuple[str, str, Agente | None]] = []
    if actual:
        salida += [(ACTUAL, actual, del_actual), (QUITAR, DESASIGNAR, None)]
    resto = [a for a in agentes if a is not del_actual]
    salida += [(AGENTE, a[1], a) for a in resto if not a[2]]
    equipo = None
    for a in (a for a in resto if a[2]):
        if a[2] != equipo:
            equipo = a[2]
            salida.append((EQUIPO, equipo, None))
        salida.append((AGENTE, a[1], a))
    return salida
