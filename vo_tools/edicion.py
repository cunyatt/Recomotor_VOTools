"""Qué módulos se quedan fuera del instalador de los compañeros.

En el .exe compilado esos módulos no salen en el menú; en desarrollo
(``python -m vo_tools``) se ven todos.
"""

from __future__ import annotations

import sys

# Claves de modules.py que todavía no se reparten.
# «chats»: solo en desarrollo mientras lo prueba Marc (decisión del usuario 07/11/2026).
MODULOS_FUERA_DEL_INSTALADOR: frozenset[str] = frozenset({"chats"})


def es_compilado() -> bool:
    return bool(getattr(sys, "frozen", False))


def modulo_visible(key: str) -> bool:
    return not (es_compilado() and key in MODULOS_FUERA_DEL_INSTALADOR)
