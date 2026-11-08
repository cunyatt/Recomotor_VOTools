"""Copia local de los datos para la IA, antes de subirlos a Google Drive.

``%APPDATA%\\RecomotorAHK\\datos_ia\\<tipo>\\<AAAA-MM-DD>_<PC>.jsonl``: un fichero por
día y por PC (así dos PCs nunca escriben en el mismo fichero de Drive). Tipos:
``ejemplos`` (cómo contestamos, ya anonimizado) y ``uso`` (qué se hace en VOTools).

Los ejemplos no se repiten: los ids ya guardados van a ``vistos_ejemplos.txt``. Los
ficheros locales de más de ``DIAS_LOCAL`` días se borran una vez subidos.
"""

from __future__ import annotations

import json
import os
import re
import socket
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from src.lib.credencials import appdata_dir

CARPETA = "datos_ia"
# Con esta variable no se registra ni se sube nada: pruebas y «--comprobar».
SIN_DATOS = "VOTOOLS_SIN_DATOS_IA"
EJEMPLOS, USO, SUGERENCIAS = "ejemplos", "uso", "sugerencias"
TIPOS = (EJEMPLOS, USO, SUGERENCIAS)
# Copia de lo que han subido los demás PCs (para el asistente): raiz/drive/<tipo>/.
REMOTOS = "drive"
DIAS_LOCAL = 30
_CERROJO = threading.Lock()


def desactivado() -> bool:
    return os.environ.get(SIN_DATOS) == "1"


def nombre_pc() -> str:
    return re.sub(r"[^A-Za-z0-9-]+", "-", socket.gethostname() or "PC").strip("-") or "PC"


class Almacen:
    def __init__(self, raiz: Path | None = None, pc: str | None = None) -> None:
        self.raiz = raiz or appdata_dir() / CARPETA
        self.pc = pc or nombre_pc()
        self._vistos: set[str] | None = None

    # --- Escribir -----------------------------------------------------------------
    def ruta_del_dia(self, tipo: str, ahora: datetime | None = None) -> Path:
        dia = (ahora or datetime.now(timezone.utc)).astimezone().strftime("%Y-%m-%d")
        return self.raiz / tipo / f"{dia}_{self.pc}.jsonl"

    def _ruta_vistos(self) -> Path:
        return self.raiz / "vistos_ejemplos.txt"

    def _cargar_vistos(self) -> set[str]:
        if self._vistos is None:
            try:
                texto = self._ruta_vistos().read_text(encoding="utf-8")
            except OSError:
                texto = ""
            self._vistos = {x for x in texto.splitlines() if x}
        return self._vistos

    def anadir(self, tipo: str, registros: Iterable[dict[str, Any]],
               ahora: datetime | None = None) -> int:
        """Añade al fichero del día; los ejemplos ya guardados se saltan. Devuelve
        cuántos se han escrito."""
        if tipo not in TIPOS:
            raise ValueError(f"Tipo desconocido: {tipo}")
        with _CERROJO:
            nuevos = list(registros)
            if tipo == EJEMPLOS:
                vistos = self._cargar_vistos()
                unicos: dict[str, dict] = {}
                for r in nuevos:
                    if r.get("id") and r["id"] not in vistos:
                        unicos.setdefault(r["id"], r)
                nuevos = list(unicos.values())
            if not nuevos:
                return 0
            ruta = self.ruta_del_dia(tipo, ahora)
            ruta.parent.mkdir(parents=True, exist_ok=True)
            with ruta.open("a", encoding="utf-8") as f:
                for r in nuevos:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            if tipo == EJEMPLOS:
                with self._ruta_vistos().open("a", encoding="utf-8") as f:
                    f.write("".join(r["id"] + "\n" for r in nuevos))
                self._vistos.update(r["id"] for r in nuevos)
            return len(nuevos)

    # --- Leer y limpiar -----------------------------------------------------------
    def ficheros(self, tipo: str) -> list[Path]:
        carpeta = self.raiz / tipo
        return sorted(carpeta.glob("*.jsonl")) if carpeta.is_dir() else []

    def leer(self, tipo: str) -> list[dict[str, Any]]:
        salida = []
        for ruta in self.ficheros(tipo):
            for linea in ruta.read_text(encoding="utf-8").splitlines():
                try:
                    salida.append(json.loads(linea))
                except ValueError:
                    continue
        return salida

    def leer_remotos(self, tipo: str) -> list[dict[str, Any]]:
        """Lo de los demás PCs que ha bajado la sincronización."""
        salida = []
        carpeta = self.raiz / REMOTOS / tipo
        for ruta in sorted(carpeta.glob("*.jsonl")) if carpeta.is_dir() else []:
            for linea in ruta.read_text(encoding="utf-8").splitlines():
                try:
                    salida.append(json.loads(linea))
                except ValueError:
                    continue
        return salida

    def purgar(self, subidos: set[Path], ahora: datetime | None = None) -> int:
        """Borra los ficheros locales viejos que ya están en Drive."""
        limite = ((ahora or datetime.now(timezone.utc)).astimezone()
                  - timedelta(days=DIAS_LOCAL)).strftime("%Y-%m-%d")
        borrados = 0
        for tipo in TIPOS:
            for ruta in self.ficheros(tipo):
                if ruta.name[:10] < limite and ruta in subidos:
                    ruta.unlink(missing_ok=True)
                    borrados += 1
        return borrados


_almacen: Almacen | None = None


def almacen() -> Almacen:
    """El de este PC (uno para toda la app)."""
    global _almacen
    if _almacen is None:
        _almacen = Almacen()
    return _almacen


def usar(otro: Almacen | None) -> None:
    """Cambia el almacén de toda la app (pruebas: una carpeta temporal)."""
    global _almacen
    _almacen = otro
