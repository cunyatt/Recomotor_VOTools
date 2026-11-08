"""Sube a Google Drive los datos para la IA (``almacen``)::

    VOTools_Memory/ejemplos/2026-11/2026-11-08_<PC>.jsonl
    VOTools_Memory/uso/2026-11/2026-11-08_<PC>.jsonl

Un fichero por día y por PC, en una carpeta por mes (usuario 08/11/2026: con uno por
día y PC salen más de mil al año; así Drive se puede mirar y limpiar por meses).

Mismo OAuth que Gmail y los adjuntos de Chats (``src.correo.gmail``, ámbito
``drive.file``: VOTools solo ve lo que crea él). Todos los PCs entran con la misma
cuenta de Google (usuario 08/11/2026), así que todos ven la misma carpeta.
La carpeta (``VOTools_Memory``, nombre del usuario 08/11/2026) la crea VOTools la
primera vez: una creada a mano en Drive NO la ve (``drive.file``) y acabaría habiendo
dos con el mismo nombre.

Drive API v3:
- Buscar carpeta: ``GET /drive/v3/files?q=name='…' and mimeType='…folder' and
  trashed=false``.
- Crear carpeta: ``POST /drive/v3/files {name, mimeType: folder, parents}``.
- Fichero nuevo: ``POST /upload/drive/v3/files?uploadType=multipart``.
- Fichero que ha crecido: ``PATCH /upload/drive/v3/files/{id}?uploadType=media``
  (se sube entero: los del día son pequeños).
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Callable

import httpx

from src.ia.almacen import TIPOS, Almacen, almacen as almacen_app

API = "https://www.googleapis.com/drive/v3"
SUBIDA = "https://www.googleapis.com/upload/drive/v3/files"
CARPETA_RAIZ = "VOTools_Memory"
_CARPETA_MIME = "application/vnd.google-apps.folder"
REGISTRO = "drive_subidos.json"
_TIMEOUT = 60.0


class DriveDatosError(RuntimeError):
    pass


def _leer_registro(alm: Almacen) -> dict:
    try:
        datos = json.loads((alm.raiz / REGISTRO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        datos = {}
    return {"carpetas": dict(datos.get("carpetas") or {}),
            "ficheros": dict(datos.get("ficheros") or {})}


def _guardar_registro(alm: Almacen, registro: dict) -> None:
    alm.raiz.mkdir(parents=True, exist_ok=True)
    (alm.raiz / REGISTRO).write_text(json.dumps(registro, ensure_ascii=False), encoding="utf-8")


def _comprobar(r: httpx.Response, que: str) -> dict:
    if r.status_code not in (200, 201):
        raise DriveDatosError(f"Google Drive: {que} (HTTP {r.status_code}).")
    try:
        return r.json() or {}
    except ValueError:
        return {}


def _carpeta(cli: httpx.Client, cab: dict, nombre: str, padre: str | None) -> str:
    q = f"name='{nombre}' and mimeType='{_CARPETA_MIME}' and trashed=false"
    if padre:
        q += f" and '{padre}' in parents"
    datos = _comprobar(cli.get(f"{API}/files", headers=cab, timeout=_TIMEOUT,
                               params={"q": q, "fields": "files(id)", "orderBy": "createdTime",
                                       "spaces": "drive"}), f"no se encuentra «{nombre}»")
    if datos.get("files"):
        return str(datos["files"][0]["id"])
    meta = {"name": nombre, "mimeType": _CARPETA_MIME, **({"parents": [padre]} if padre else {})}
    creada = _comprobar(cli.post(f"{API}/files", headers=cab, timeout=_TIMEOUT, json=meta,
                                 params={"fields": "id"}), f"no se puede crear «{nombre}»")
    return str(creada["id"])


def _subir_nuevo(cli: httpx.Client, cab: dict, ruta: Path, padre: str) -> str:
    limite = "votools" + uuid.uuid4().hex
    meta = json.dumps({"name": ruta.name, "parents": [padre], "mimeType": "text/plain"})
    cuerpo = (f"--{limite}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{meta}\r\n"
              f"--{limite}\r\nContent-Type: text/plain; charset=UTF-8\r\n\r\n").encode() \
        + ruta.read_bytes() + f"\r\n--{limite}--\r\n".encode()
    datos = _comprobar(cli.post(SUBIDA, params={"uploadType": "multipart", "fields": "id"},
                                headers={**cab, "Content-Type": f"multipart/related; boundary={limite}"},
                                content=cuerpo, timeout=_TIMEOUT), f"no se sube {ruta.name}")
    return str(datos["id"])


def _actualizar(cli: httpx.Client, cab: dict, ruta: Path, fid: str) -> bool:
    """False si en Drive ya no está (borrado a mano): entonces se sube de nuevo."""
    r = cli.patch(f"{SUBIDA}/{fid}", params={"uploadType": "media", "fields": "id"},
                  headers={**cab, "Content-Type": "text/plain; charset=UTF-8"},
                  content=ruta.read_bytes(), timeout=_TIMEOUT)
    if r.status_code == 404:
        return False
    _comprobar(r, f"no se actualiza {ruta.name}")
    return True


def sincronizar(cli: httpx.Client, token: Callable[[httpx.Client], str],
                alm: Almacen | None = None) -> int:
    """Sube lo nuevo o lo que ha crecido desde la última vez. Devuelve cuántos ficheros."""
    alm = alm or almacen_app()
    registro = _leer_registro(alm)
    cab = {"Authorization": f"Bearer {token(cli)}"}
    subidos = 0
    try:
        for tipo in TIPOS:
            pendientes = [r for r in alm.ficheros(tipo)
                          if registro["ficheros"].get(f"{tipo}/{r.name}", {}).get("tam")
                          != r.stat().st_size]
            if not pendientes:
                continue
            carpetas = registro["carpetas"]
            if "raiz" not in carpetas:
                carpetas["raiz"] = _carpeta(cli, cab, CARPETA_RAIZ, None)
            if tipo not in carpetas:
                carpetas[tipo] = _carpeta(cli, cab, tipo, carpetas["raiz"])
            for ruta in pendientes:
                clave = f"{tipo}/{ruta.name}"
                tam = ruta.stat().st_size
                mes = f"{tipo}/{ruta.name[:7]}"            # «2026-11-08_PC» → «2026-11»
                if mes not in carpetas:
                    carpetas[mes] = _carpeta(cli, cab, ruta.name[:7], carpetas[tipo])
                fid = registro["ficheros"].get(clave, {}).get("id")
                if not (fid and _actualizar(cli, cab, ruta, fid)):
                    fid = _subir_nuevo(cli, cab, ruta, carpetas[mes])
                registro["ficheros"][clave] = {"id": fid, "tam": tam}
                subidos += 1
    finally:
        _guardar_registro(alm, registro)
    al_dia = {alm.raiz / clave for clave, x in registro["ficheros"].items()
              if (alm.raiz / clave).is_file() and (alm.raiz / clave).stat().st_size == x.get("tam")}
    alm.purgar(al_dia)
    return subidos


def sincronizar_ahora() -> int:
    """Lo que lanza VOTools cada rato. Sin permiso de Drive en este PC, no hace nada
    (los datos esperan en local hasta que se conecte Gmail con Drive)."""
    from src.chats import drive
    from src.correo import gmail
    from src.ia.almacen import desactivado
    if desactivado() or not drive.disponible():
        return 0
    sesion = gmail.SesionGmail()
    with httpx.Client(timeout=_TIMEOUT) as cli:
        return sincronizar(cli, sesion.token)
