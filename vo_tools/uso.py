"""Registro de cómo se usa VOTools, por usuario (usuario 08/11/2026: «per a un
futur»). Cada evento es una línea en ``almacen`` (tipo ``uso``) que se sube a Drive:

    {"fecha": "2026-11-08T17:02:11+01:00", "usuario": "mcuñat", "pc": "PC-OFICINA",
     "version": "2.1.0", "modulo": "chats", "evento": "boton", "detalle": "Enviar"}

Eventos: ``inicio`` / ``cierre`` de la app, ``modulo`` (abrir un módulo), ``boton``
(el texto del botón pulsado) y ``tarea`` (cada trabajo en segundo plano: nombre de la
función, ``ok`` o el tipo de error y lo que ha tardado en ms).

Nunca se guardan datos de clientes: solo textos de la interfaz y nombres de funciones.
Registrar nunca puede romper la app: cualquier fallo se calla.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from src.ia import almacen as alm

_modulo = ""
_usuario: str | None = None


def poner_modulo(key: str) -> None:
    global _modulo
    _modulo = key


def _usuario_vo() -> str:
    global _usuario
    if _usuario is None:
        try:
            import src.crm.vo_client as vc
            _usuario = vc.cargar_credenciales().username or ""
        except Exception:  # noqa: BLE001 — sin usuario de VO se registra igual
            _usuario = ""
    return _usuario


def olvidar_usuario() -> None:
    """Tras cambiar el usuario de VO en «Contraseñas…»."""
    global _usuario
    _usuario = None


def registrar(evento: str, detalle: str = "", **extra: Any) -> None:
    if alm.desactivado():
        return
    try:
        from vo_tools import __version__
        a = alm.almacen()
        a.anadir(alm.USO, [{
            "fecha": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "usuario": _usuario_vo(), "pc": a.pc, "version": __version__,
            "modulo": _modulo, "evento": evento, "detalle": detalle, **extra}])
    except Exception:  # noqa: BLE001 — el registro nunca rompe nada
        pass
