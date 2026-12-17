"""Actualización de VOTools desde GitHub Releases.

Cada versión nueva la publica GitHub Actions (``.github/workflows/release.yml``)
en el repo privado ``cunyatt/VOTools-releases``, que solo guarda instaladores.
La app lo consulta al arrancar con un token de SOLO LECTURA de ese repo:

- El token viaja en el paquete cifrado de credenciales compartidas
  (``cred_actualizaciones.json``), igual que el resto de cuentas de empresa.
  Quien descompile el .exe podría sacarlo, pero solo daría acceso a los
  instaladores, no al código.
- Sin token (p.ej. en desarrollo) no se busca nada y la app abre igual.

Flujo: ``buscar`` → si hay versión más nueva, la pantalla pregunta →
``descargar`` → ``lanzar_instalador`` (modo silencioso; al acabar vuelve a
abrir la app) y la app se cierra.

Cada release lleva un fichero por sistema y cada app busca el suyo:

- Windows: ``VOTools_Setup.exe`` (Inno Setup, se instala en silencio).
- macOS: ``VOTools_macOS.zip`` con ``VOTools.app``. Un script aparte espera a
  que la app se cierre, cambia el ``.app`` por el nuevo y lo vuelve a abrir. Si
  algo falla deja el ``.app`` de antes y lo reabre.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx

from src.lib.credencials import appdata_dir
from vo_tools import __version__

REPO = "cunyatt/VOTools-releases"
API = "https://api.github.com"
FICHERO_TOKEN = "cred_actualizaciones.json"
ES_MACOS = sys.platform == "darwin"
NOMBRE_INSTALADOR_WINDOWS = "VOTools_Setup.exe"
NOMBRE_INSTALADOR_MACOS = "VOTools_macOS.zip"
NOMBRE_INSTALADOR = NOMBRE_INSTALADOR_MACOS if ES_MACOS else NOMBRE_INSTALADOR_WINDOWS
# /SILENT enseña solo la barra de progreso; el .iss reabre la app al acabar.
ARGUMENTOS_INSTALADOR = ("/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS")


@dataclass(frozen=True)
class NuevaVersion:
    version: str
    url_descarga: str   # URL de la API del asset (necesita el token)
    notas: str = ""


def version_tupla(texto: str) -> tuple[int, ...]:
    """'v1.2.0' -> (1, 2, 0). Lo que no sea número cuenta como 0."""
    partes = []
    for trozo in texto.strip().lstrip("vV").split("."):
        digitos = "".join(c for c in trozo if c.isdigit())
        partes.append(int(digitos) if digitos else 0)
    return tuple(partes)


def leer_token(directorio: Path | None = None) -> str:
    ruta = (directorio or appdata_dir()) / FICHERO_TOKEN
    try:
        return str(json.loads(ruta.read_text(encoding="utf-8-sig")).get("token", "")).strip()
    except (OSError, ValueError, AttributeError):
        return ""


def _cabeceras(token: str, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": f"VOTools/{__version__}",
            **extra}


def buscar(actual: str = __version__, *, token: str | None = None,
           cli: httpx.Client | None = None) -> NuevaVersion | None:
    """Última release publicada si es más nueva que ``actual``; si no, None."""
    token = leer_token() if token is None else token
    if not token:
        return None
    propio = cli is None
    cli = cli or httpx.Client(timeout=20)
    try:
        resp = cli.get(f"{API}/repos/{REPO}/releases/latest", headers=_cabeceras(token))
        if resp.status_code == 404:  # todavía no hay ninguna release
            return None
        resp.raise_for_status()
        datos = resp.json()
    finally:
        if propio:
            cli.close()
    etiqueta = str(datos.get("tag_name", ""))
    if version_tupla(etiqueta) <= version_tupla(actual):
        return None
    asset = next((a for a in datos.get("assets", []) if a.get("name") == NOMBRE_INSTALADOR), None)
    if asset is None:
        return None
    return NuevaVersion(etiqueta.lstrip("vV"), asset["url"], datos.get("body") or "")


def descargar(nueva: NuevaVersion, destino: Path | None = None, *, token: str | None = None,
              cli: httpx.Client | None = None,
              progreso: Callable[[str], None] | None = None) -> Path:
    """Baja el instalador a una carpeta temporal y devuelve su ruta."""
    token = leer_token() if token is None else token
    destino = destino or Path(tempfile.gettempdir()) / "VOTools"
    destino.mkdir(parents=True, exist_ok=True)
    extension = Path(NOMBRE_INSTALADOR).suffix
    ruta = destino / f"{Path(NOMBRE_INSTALADOR).stem}_{nueva.version}{extension}"
    parcial = ruta.with_suffix(".part")
    propio = cli is None
    cli = cli or httpx.Client(timeout=60)
    try:
        # GitHub redirige a su almacén; httpx quita el token al cambiar de dominio.
        with cli.stream("GET", nueva.url_descarga, follow_redirects=True,
                        headers=_cabeceras(token, Accept="application/octet-stream")) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("Content-Length") or 0)
            bajado, ultimo = 0, -1
            with parcial.open("wb") as f:
                for trozo in resp.iter_bytes():
                    f.write(trozo)
                    bajado += len(trozo)
                    pct = bajado * 100 // total if total else 0
                    if progreso is not None and pct != ultimo:
                        ultimo = pct
                        progreso(f"{pct}")
    finally:
        if propio:
            cli.close()
    parcial.replace(ruta)
    return ruta


def lanzar_instalador(ruta: Path) -> None:
    """Arranca el instalador por su cuenta; la app tiene que cerrarse después.
    Si no se puede (p.ej. macOS con la app fuera de Aplicaciones), lanza
    ``ActualizacionImposible`` antes de tocar nada y la app sigue abierta."""
    if ES_MACOS:
        _lanzar_actualizacion_macos(ruta)
        return
    subprocess.Popen([str(ruta), *ARGUMENTOS_INSTALADOR], close_fds=True)  # noqa: S603


# --- macOS ----------------------------------------------------------------------

class ActualizacionImposible(RuntimeError):
    """La versión nueva está bajada pero no se puede instalar sola."""


def ruta_app_macos(ejecutable: str | None = None) -> Path:
    """El ``VOTools.app`` en marcha (…/VOTools.app/Contents/MacOS/VOTools)."""
    exe = Path(ejecutable or sys.executable).resolve()
    app = exe.parents[2] if len(exe.parents) > 2 else exe
    if app.suffix != ".app":
        raise ActualizacionImposible("VOTools no se está ejecutando desde VOTools.app.")
    if "AppTranslocation" in app.parts:
        # macOS abre las apps recién bajadas desde una copia de solo lectura.
        raise ActualizacionImposible(
            "Arrastra VOTools a la carpeta Aplicaciones, ábrelo desde allí y vuelve a "
            "buscar actualizaciones.")
    if not os.access(app.parent, os.W_OK):
        raise ActualizacionImposible(
            f"No hay permiso para cambiar VOTools en «{app.parent}». Pide a alguien con "
            "cuenta de administrador que la actualice, o arrastra VOTools a tu carpeta "
            "Aplicaciones personal (~/Applications).")
    return app


def script_actualizacion_macos(zip_nuevo: Path, app: Path, pid: int) -> str:
    """Shell que espera al cierre de la app, cambia el .app y lo reabre."""
    q = shlex.quote
    temporal = app.parent / f".{app.stem}_actualizacion"
    viejo = app.parent / f".{app.stem}_anterior.app"
    return f"""#!/bin/bash
APP={q(str(app))}
ZIP={q(str(zip_nuevo))}
TMP={q(str(temporal))}
VIEJO={q(str(viejo))}
while kill -0 {pid} 2>/dev/null; do sleep 0.5; done
rm -rf "$TMP" "$VIEJO"
if ditto -x -k "$ZIP" "$TMP" && [ -d "$TMP/{app.name}" ]; then
    xattr -dr com.apple.quarantine "$TMP/{app.name}" 2>/dev/null
    if mv "$APP" "$VIEJO"; then
        if mv "$TMP/{app.name}" "$APP"; then
            rm -rf "$VIEJO"
        else
            mv "$VIEJO" "$APP"
        fi
    fi
fi
rm -rf "$TMP" "$ZIP"
open "$APP"
"""


def _lanzar_actualizacion_macos(zip_nuevo: Path) -> None:
    app = ruta_app_macos()
    script = zip_nuevo.with_suffix(".sh")
    script.write_text(script_actualizacion_macos(zip_nuevo, app, os.getpid()), encoding="utf-8")
    script.chmod(0o755)
    # Sesión propia: sigue vivo cuando la app se cierre.
    subprocess.Popen(["/bin/bash", str(script)], close_fds=True, start_new_session=True,  # noqa: S603
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
