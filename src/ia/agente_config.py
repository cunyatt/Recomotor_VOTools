"""Configuración del asistente de respuestas, la misma para toda la oficina.

Solo el admin (usuario 08/11/2026: «només jo», el usuario de VO ``mcuñat``) la
cambia desde VOTools; se publica en ``VOTools_Memory/agente/`` de Drive y cada PC
la baja con la sincronización (``drive_datos``) a ``datos_ia/agente/``:

- ``config.json``: ``{"modelo", "activo", "clave_cifrada", "actualizado", "por"}``.
- ``instrucciones.md``: tono, normas y lo que nunca se dice (texto libre).

La clave de la API va cifrada (AES-256-GCM) con una clave que lleva la app, como el
paquete de credenciales: evita tenerla en claro en Drive, pero no resiste a quien
descompile el .exe. Por eso conviene una clave con límite de gasto.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from src.ia import almacen as alm_mod
from src.ia.instrucciones_base import INSTRUCCIONES

MODELOS = ("claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5")
MODELO_POR_DEFECTO = "claude-sonnet-5-5"       # decisión del usuario 08/11/2026
ADMINS = ("mcuñat",)
CARPETA = "agente"
FICHERO_CONFIG = "config.json"
FICHERO_INSTRUCCIONES = "instrucciones.md"
_CLAVE = hashlib.sha256(b"Recomotor VOTools - asistente de respuestas v1").digest()


@dataclass
class Config:
    modelo: str = MODELO_POR_DEFECTO
    activo: bool = False
    clave: str = ""            # en claro solo en memoria
    actualizado: str = ""
    por: str = ""


def _normal(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", (texto or "").strip().casefold())
                   if unicodedata.category(c) != "Mn")


def es_admin(usuario: str) -> bool:
    return _normal(usuario) in {_normal(a) for a in ADMINS}


def cifrar(texto: str) -> str:
    if not texto:
        return ""
    nonce = os.urandom(12)
    return base64.b64encode(nonce + AESGCM(_CLAVE).encrypt(nonce, texto.encode(), None)).decode()


def descifrar(texto: str) -> str:
    if not texto:
        return ""
    try:
        crudo = base64.b64decode(texto)
        return AESGCM(_CLAVE).decrypt(crudo[:12], crudo[12:], None).decode()
    except (ValueError, InvalidTag):
        return ""


def a_json(cfg: Config) -> dict:
    return {"modelo": cfg.modelo, "activo": cfg.activo, "clave_cifrada": cifrar(cfg.clave),
            "actualizado": cfg.actualizado, "por": cfg.por}


def de_json(datos: dict) -> Config:
    modelo = str(datos.get("modelo") or MODELO_POR_DEFECTO)
    return Config(modelo=modelo, activo=bool(datos.get("activo")),
                  clave=descifrar(str(datos.get("clave_cifrada") or "")),
                  actualizado=str(datos.get("actualizado") or ""), por=str(datos.get("por") or ""))


def carpeta(alm: alm_mod.Almacen | None = None):
    return (alm or alm_mod.almacen()).raiz / CARPETA


def leer(alm: alm_mod.Almacen | None = None) -> Config:
    try:
        datos = json.loads((carpeta(alm) / FICHERO_CONFIG).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Config()
    return de_json(datos if isinstance(datos, dict) else {})


def instrucciones(alm: alm_mod.Almacen | None = None) -> str:
    try:
        texto = (carpeta(alm) / FICHERO_INSTRUCCIONES).read_text(encoding="utf-8")
    except OSError:
        return INSTRUCCIONES
    return texto if texto.strip() else INSTRUCCIONES


def guardar_local(cfg: Config | None, texto_instrucciones: str | None,
                  alm: alm_mod.Almacen | None = None) -> None:
    """Copia local (lo que se baja de Drive o lo que acaba de publicar el admin)."""
    destino = carpeta(alm)
    destino.mkdir(parents=True, exist_ok=True)
    if cfg is not None:
        (destino / FICHERO_CONFIG).write_text(json.dumps(a_json(cfg), ensure_ascii=False),
                                              encoding="utf-8")
    if texto_instrucciones is not None:
        (destino / FICHERO_INSTRUCCIONES).write_text(texto_instrucciones, encoding="utf-8")


def nueva(modelo: str, activo: bool, clave: str, por: str, anterior: Config | None = None) -> Config:
    """La que guarda el admin: clave vacía = se queda la que había."""
    anterior = anterior or Config()
    return Config(modelo=modelo if modelo in MODELOS else MODELO_POR_DEFECTO, activo=activo,
                  clave=clave.strip() or anterior.clave,
                  actualizado=datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                  por=por)


def disponible(alm: alm_mod.Almacen | None = None) -> bool:
    cfg = leer(alm)
    return cfg.activo and bool(cfg.clave)
