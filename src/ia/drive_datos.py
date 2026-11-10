"""Sube a Google Drive los datos para la IA (``almacen``)::

    VOTools_Memory/ejemplos/2026-11/2026-11-08_<PC>.jsonl
    VOTools_Memory/uso/2026-11/2026-11-08_<PC>.jsonl

Un fichero por día y por PC, en una carpeta por mes (usuario 08/11/2026: con uno por
día y PC salen más de mil al año; así Drive se puede mirar y limpiar por meses).

Mismo OAuth que Gmail y los adjuntos de Chats (``recomotor_conectors.correo.gmail``, ámbito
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

from src.ia import agente_config
from src.ia.almacen import REMOTOS, TIPOS, Almacen, almacen as almacen_app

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
            "ficheros": dict(datos.get("ficheros") or {}),
            "remotos": dict(datos.get("remotos") or {}),       # clave → modifiedTime
            "agente": dict(datos.get("agente") or {})}         # nombre → id en Drive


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


def _subir_bytes(cli: httpx.Client, cab: dict, nombre: str, contenido: bytes,
                 padre: str) -> dict:
    limite = "votools" + uuid.uuid4().hex
    meta = json.dumps({"name": nombre, "parents": [padre], "mimeType": "text/plain"})
    cuerpo = (f"--{limite}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{meta}\r\n"
              f"--{limite}\r\nContent-Type: text/plain; charset=UTF-8\r\n\r\n").encode() \
        + contenido + f"\r\n--{limite}--\r\n".encode()
    return _comprobar(cli.post(SUBIDA, params={"uploadType": "multipart", "fields": "id,modifiedTime"},
                               headers={**cab, "Content-Type": f"multipart/related; boundary={limite}"},
                               content=cuerpo, timeout=_TIMEOUT), f"no se sube {nombre}")


def _actualizar_bytes(cli: httpx.Client, cab: dict, nombre: str, contenido: bytes,
                      fid: str) -> dict | None:
    """None si en Drive ya no está (borrado a mano): entonces se sube de nuevo."""
    r = cli.patch(f"{SUBIDA}/{fid}", params={"uploadType": "media", "fields": "id,modifiedTime"},
                  headers={**cab, "Content-Type": "text/plain; charset=UTF-8"},
                  content=contenido, timeout=_TIMEOUT)
    if r.status_code == 404:
        return None
    return _comprobar(r, f"no se actualiza {nombre}")


def _subir_nuevo(cli: httpx.Client, cab: dict, ruta: Path, padre: str) -> str:
    return str(_subir_bytes(cli, cab, ruta.name, ruta.read_bytes(), padre)["id"])


def _actualizar(cli: httpx.Client, cab: dict, ruta: Path, fid: str) -> bool:
    return _actualizar_bytes(cli, cab, ruta.name, ruta.read_bytes(), fid) is not None


def _listar(cli: httpx.Client, cab: dict, q: str,
            campos: str = "files(id,name,modifiedTime)") -> list[dict]:
    salida, pagina = [], None
    while True:
        params = {"q": q, "fields": f"nextPageToken,{campos}", "pageSize": "1000",
                  "spaces": "drive"}
        if pagina:
            params["pageToken"] = pagina
        datos = _comprobar(cli.get(f"{API}/files", headers=cab, params=params, timeout=_TIMEOUT),
                           "no se puede listar la carpeta")
        salida += datos.get("files") or []
        pagina = datos.get("nextPageToken")
        if not pagina:
            return salida


def _bajar(cli: httpx.Client, cab: dict, fid: str, nombre: str) -> bytes:
    r = cli.get(f"{API}/files/{fid}", params={"alt": "media"}, headers=cab, timeout=_TIMEOUT)
    if r.status_code != 200:
        raise DriveDatosError(f"Google Drive: no se baja {nombre} (HTTP {r.status_code}).")
    return r.content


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


def traer(cli: httpx.Client, token: Callable[[httpx.Client], str],
          alm: Almacen | None = None) -> int:
    """Baja lo que no es de este PC: la configuración del asistente (``agente/``) y los
    ejemplos de los demás PCs (para buscar respuestas parecidas). Solo lo que ha
    cambiado desde la última vez. Devuelve cuántos ficheros."""
    alm = alm or almacen_app()
    registro = _leer_registro(alm)
    cab = {"Authorization": f"Bearer {token(cli)}"}
    carpetas, remotos = registro["carpetas"], registro["remotos"]
    bajados = 0

    def al_dia(clave: str, f: dict, destino: Path) -> bool:
        return remotos.get(clave) == f.get("modifiedTime") and destino.is_file()

    try:
        if "raiz" not in carpetas:
            carpetas["raiz"] = _carpeta(cli, cab, CARPETA_RAIZ, None)
        if "agente" not in carpetas:
            carpetas["agente"] = _carpeta(cli, cab, agente_config.CARPETA, carpetas["raiz"])
        for f in _listar(cli, cab, f"'{carpetas['agente']}' in parents and trashed=false"):
            if f["name"] not in (agente_config.FICHERO_CONFIG, agente_config.FICHERO_INSTRUCCIONES):
                continue
            clave, destino = f"agente/{f['name']}", agente_config.carpeta(alm) / f["name"]
            registro["agente"][f["name"]] = f["id"]
            if al_dia(clave, f, destino):
                continue
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(_bajar(cli, cab, f["id"], f["name"]))
            remotos[clave] = f.get("modifiedTime")
            bajados += 1
        if "ejemplos" not in carpetas:
            carpetas["ejemplos"] = _carpeta(cli, cab, "ejemplos", carpetas["raiz"])
        meses = _listar(cli, cab, f"'{carpetas['ejemplos']}' in parents and "
                                  f"mimeType='{_CARPETA_MIME}' and trashed=false", "files(id,name)")
        for mes in meses:
            for f in _listar(cli, cab, f"'{mes['id']}' in parents and trashed=false"):
                if f["name"].endswith(f"_{alm.pc}.jsonl"):
                    continue                      # los de este PC ya están en local
                clave = f"ejemplos/{f['name']}"
                destino = alm.raiz / REMOTOS / "ejemplos" / f["name"]
                if al_dia(clave, f, destino):
                    continue
                destino.parent.mkdir(parents=True, exist_ok=True)
                destino.write_bytes(_bajar(cli, cab, f["id"], f["name"]))
                remotos[clave] = f.get("modifiedTime")
                bajados += 1
    finally:
        _guardar_registro(alm, registro)
    return bajados


def publicar_agente(cli: httpx.Client, token: Callable[[httpx.Client], str],
                    cfg: agente_config.Config, instrucciones: str,
                    alm: Almacen | None = None) -> None:
    """El admin guarda la configuración: a Drive (para todos) y a la copia local."""
    alm = alm or almacen_app()
    registro = _leer_registro(alm)
    cab = {"Authorization": f"Bearer {token(cli)}"}
    carpetas = registro["carpetas"]
    contenidos = {
        agente_config.FICHERO_CONFIG:
            json.dumps(agente_config.a_json(cfg), ensure_ascii=False, indent=2).encode("utf-8"),
        agente_config.FICHERO_INSTRUCCIONES: instrucciones.encode("utf-8"),
    }
    try:
        if "raiz" not in carpetas:
            carpetas["raiz"] = _carpeta(cli, cab, CARPETA_RAIZ, None)
        if "agente" not in carpetas:
            carpetas["agente"] = _carpeta(cli, cab, agente_config.CARPETA, carpetas["raiz"])
        if not registro["agente"]:
            for f in _listar(cli, cab, f"'{carpetas['agente']}' in parents and trashed=false"):
                registro["agente"][f["name"]] = f["id"]
        for nombre, contenido in contenidos.items():
            fid = registro["agente"].get(nombre)
            datos = _actualizar_bytes(cli, cab, nombre, contenido, fid) if fid else None
            if datos is None:
                datos = _subir_bytes(cli, cab, nombre, contenido, carpetas["agente"])
            registro["agente"][nombre] = str(datos["id"])
            registro["remotos"][f"agente/{nombre}"] = datos.get("modifiedTime")
    finally:
        _guardar_registro(alm, registro)
    agente_config.guardar_local(cfg, instrucciones, alm)


def _sesion_drive():
    from recomotor_conectors.chats import drive
    from recomotor_conectors.correo import gmail
    if not drive.disponible():
        return None
    return gmail.SesionGmail()


def sincronizar_ahora() -> int:
    """Lo que lanza VOTools cada rato: sube lo de este PC y baja la configuración del
    asistente y los ejemplos de los demás. Sin permiso de Drive en este PC, no hace
    nada (los datos esperan en local hasta que se conecte Gmail con Drive)."""
    from src.ia.almacen import desactivado
    if desactivado():
        return 0
    sesion = _sesion_drive()
    if sesion is None:
        return 0
    with httpx.Client(timeout=_TIMEOUT) as cli:
        try:
            return sincronizar(cli, sesion.token)
        finally:
            traer(cli, sesion.token)


def publicar_agente_ahora(cfg: agente_config.Config, instrucciones: str) -> None:
    sesion = _sesion_drive()
    if sesion is None:
        raise DriveDatosError("Falta el permiso de Google Drive en este PC: en «Correos», pulsa "
                              "«Conectar Gmail» y acepta Drive.")
    with httpx.Client(timeout=_TIMEOUT) as cli:
        publicar_agente(cli, sesion.token, cfg, instrucciones)
