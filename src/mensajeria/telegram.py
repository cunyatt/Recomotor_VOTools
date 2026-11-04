"""Bot de Telegram del almacén: envía mensajes de texto a un grupo.

API oficial (https://core.telegram.org/bots/api):

- ``POST https://api.telegram.org/bot<token>/sendMessage`` JSON
  ``{"chat_id", "text"}`` → ``{"ok": true, "result": {...}}`` o
  ``{"ok": false, "description": "..."}``.
- ``GET .../getUpdates`` lista lo que ha visto el bot (sirve para saber el
  ``chat_id`` del grupo: es negativo, p. ej. -100123…).

Credenciales en ``%APPDATA%\\RecomotorAHK\\cred_telegram.json``
``{"bot_token": "...", "chat_id": "..."}`` (cuenta compartida). El token va
dentro de la URL: nunca se pone en un mensaje de error.
"""

from __future__ import annotations

import re

import httpx

from src.lib.credencials import appdata_dir, leer_json

API = "https://api.telegram.org"
FICHERO = "cred_telegram.json"
_TIMEOUT = 20.0
LIMITE_TEXTO = 4096  # máximo de Telegram por mensaje


class TelegramError(RuntimeError):
    pass


class SinCredencialesTelegramError(TelegramError):
    pass


def cargar_credenciales() -> tuple[str, str]:
    datos = leer_json(appdata_dir() / FICHERO)
    token = str(datos.get("bot_token") or "").strip()
    chat_id = str(datos.get("chat_id") or "").strip()
    if not token or not chat_id:
        raise SinCredencialesTelegramError(
            "Faltan el token del bot de Telegram o el ID del grupo del almacén.")
    return token, chat_id


def _sin_token(texto: str, token: str) -> str:
    texto = texto.replace(token, "<token>") if token else texto
    return re.sub(r"/bot[^/\s]+/", "/bot<token>/", texto)


def _llamar(cli: httpx.Client, token: str, metodo: str, *, verbo: str = "POST",
            **kwargs):
    try:
        r = cli.request(verbo, f"{API}/bot{token}/{metodo}", timeout=_TIMEOUT, **kwargs)
    except httpx.HTTPError as e:
        raise TelegramError(f"Telegram: error de red: {_sin_token(str(e), token)}") from None
    try:
        datos = r.json()
    except ValueError:
        raise TelegramError(f"Telegram: respuesta inesperada (HTTP {r.status_code}).") from None
    if not isinstance(datos, dict) or not datos.get("ok"):
        desc = datos.get("description") if isinstance(datos, dict) else ""
        raise TelegramError(f"Telegram: {_sin_token(str(desc or r.status_code), token)}")
    return datos.get("result")


def enviar_mensaje(cli: httpx.Client, token: str, chat_id: str, texto: str) -> dict:
    """Envía ``texto`` tal cual (sin formato, así no hay que escapar nada)."""
    if not texto.strip():
        raise ValueError("El mensaje está vacío.")
    if len(texto) > LIMITE_TEXTO:
        raise ValueError(f"El mensaje pasa de {LIMITE_TEXTO} caracteres.")
    resultado = _llamar(cli, token, "sendMessage", json={"chat_id": chat_id, "text": texto})
    return resultado if isinstance(resultado, dict) else {}


def grupos_vistos(cli: httpx.Client, token: str) -> dict[str, str]:
    """{chat_id: título} de los grupos que aparecen en getUpdates (para
    encontrar el ID del grupo la primera vez)."""
    grupos: dict[str, str] = {}
    for upd in _llamar(cli, token, "getUpdates", verbo="GET") or []:
        for clave in ("message", "my_chat_member", "channel_post", "edited_message"):
            chat = (upd.get(clave) or {}).get("chat") or {}
            if chat.get("type") in ("group", "supergroup", "channel"):
                grupos[str(chat["id"])] = str(chat.get("title") or "")
    return grupos
