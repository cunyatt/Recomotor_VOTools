"""Paquete cifrado con las credenciales COMPARTIDAS (cuentas de empresa de cada
plataforma), para que viajen dentro del instalador.

- ``empaquetar`` (lo llama COMPILAR_APP.bat): lee los ``cred_*.json`` del PC que
  compila y escribe ``assets/credenciales.bin`` cifrado con AES-256-GCM.
- ``restaurar`` (lo llama la app al arrancar): copia cada fichero a
  ``%APPDATA%\\RecomotorAHK\\`` solo si falta, o todos si el paquete es más
  nuevo que el último restaurado en este PC.

Si al PC que compila le falta alguno, va igualmente con sus campos VACÍOS (usuario
08/11/2026): así sale en «Contraseñas…» para rellenarlo. Uno vacío nunca pisa uno
que ya exista en el PC del compañero.

El login PERSONAL de VO (``cred.json``) nunca va en el paquete: cada uno lo
escribe en el primer arranque (``login_crm.py``).

Seguridad (igual que RecomotorTools, 03/11/2026): la clave va dentro de la
app. Evita contraseñas en claro en el instalador, pero NO resiste a quien
descompile el .exe. No meter aquí nada que no se pueda dar a cualquier
compañero que tenga el instalador.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from src.lib.credencials import appdata_dir

# Cuentas de empresa (compartidas). El login personal de VO queda fuera.
FICHEROS_COMPARTIDOS: tuple[str, ...] = (
    "cred_opisto.json",
    "cred_ecooparts.json",
    "cred_ricambipro.json",
    "cred_francecasse.json",
    "cred_pro.json",
    "cred_ovoko.json",
    "cred_ovoko_web.json",        # login web de Ovoko (chats)
    "cred_recambiofacil.json",    # login web de Recambiofacil (chats)
    "cred_ebay.json",             # API de eBay (seguimiento de envíos)
    "cred_gmail_cliente.json",    # cliente OAuth de Google Cloud (Cancelaciones)
    "cred_telegram.json",         # bot del grupo del almacén (Consultas almacén)
    "cred_deepl.json",            # traducciones de los chats
    "cred_actualizaciones.json",  # token de solo lectura de VOTools-releases
)

_MAGIA = b"VOT1"
_CLAVE = hashlib.sha256(b"Recomotor VOTools - paquete de credenciales compartidas v1").digest()
_MARCA = "votools_credenciales_version.txt"


class PaqueteCredencialesError(RuntimeError):
    """El paquete no existe, está dañado o no es de esta app."""


def ruta_paquete() -> Path:
    """assets/credenciales.bin junto al código, o dentro del .exe compilado."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / "credenciales.bin"


def _cifrar(datos: bytes) -> bytes:
    nonce = os.urandom(12)
    return _MAGIA + nonce + AESGCM(_CLAVE).encrypt(nonce, datos, _MAGIA)


def _descifrar(paquete: bytes) -> bytes:
    if not paquete.startswith(_MAGIA) or len(paquete) < len(_MAGIA) + 12 + 16:
        raise PaqueteCredencialesError("El paquete de credenciales no es de VOTools.")
    nonce = paquete[len(_MAGIA):len(_MAGIA) + 12]
    try:
        return AESGCM(_CLAVE).decrypt(nonce, paquete[len(_MAGIA) + 12:], _MAGIA)
    except InvalidTag as e:
        raise PaqueteCredencialesError("El paquete de credenciales está dañado.") from e


def plantilla_vacia(nombre: str) -> str | None:
    """Los campos de la cuenta de «Contraseñas…» con ``nombre``, vacíos (None si no
    hay cuenta con ese fichero)."""
    from vo_tools.credenciales import CUENTAS
    cuenta = next((c for c in CUENTAS if c.fichero == nombre), None)
    if cuenta is None:
        return None
    return json.dumps({c.clave: "" for c in cuenta.campos}, ensure_ascii=False)


def empaquetar(origen: Path | None = None, destino: Path | None = None,
               ficheros: tuple[str, ...] = FICHEROS_COMPARTIDOS) -> list[str]:
    """Cifra los ficheros compartidos que existan en ``origen`` (los que falten van
    vacíos, ver ``plantilla_vacia``). Devuelve los nombres de los que existían."""
    origen = origen or appdata_dir()
    destino = destino or ruta_paquete()
    incluidos = {n: (origen / n).read_text(encoding="utf-8-sig")
                 for n in ficheros if (origen / n).is_file()}
    vacios = {n: p for n in ficheros if n not in incluidos
              for p in (plantilla_vacia(n),) if p is not None}
    contenido = {"version": datetime.now(timezone.utc).isoformat(),
                 "ficheros": {**incluidos, **vacios}, "vacios": sorted(vacios)}
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(_cifrar(json.dumps(contenido, ensure_ascii=False).encode("utf-8")))
    return sorted(incluidos)


def leer(paquete: Path | None = None) -> dict:
    paquete = paquete or ruta_paquete()
    if not paquete.is_file():
        raise PaqueteCredencialesError(f"No existe {paquete}.")
    return json.loads(_descifrar(paquete.read_bytes()).decode("utf-8"))


def restaurar(paquete: Path | None = None, destino: Path | None = None) -> list[str]:
    """Copia los ficheros que falten (o todos, si el paquete es más nuevo que el
    último restaurado aquí). Devuelve los copiados. Sin paquete no hace nada."""
    paquete = paquete or ruta_paquete()
    if not paquete.is_file():
        return []
    destino = destino or appdata_dir()
    contenido = leer(paquete)
    version = str(contenido.get("version", ""))
    marca = destino / _MARCA
    anterior = marca.read_text(encoding="utf-8").strip() if marca.is_file() else ""
    mas_nuevo = version > anterior  # fechas ISO en UTC: el orden de texto es el temporal

    vacios = set(contenido.get("vacios") or [])
    copiados: list[str] = []
    for nombre, texto in contenido.get("ficheros", {}).items():
        if nombre not in FICHEROS_COMPARTIDOS:
            continue  # nunca escribir otra cosa (p.ej. cred.json) desde el paquete
        ruta = destino / nombre
        if ruta.exists() and (not mas_nuevo or nombre in vacios):
            continue  # uno vacío nunca pisa el que ya tiene el compañero
        ruta.write_text(texto, encoding="utf-8")
        copiados.append(nombre)
    if mas_nuevo:
        marca.write_text(version, encoding="utf-8")
    return sorted(copiados)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] != ["empaquetar"]:
        print("Uso: python -m vo_tools.credenciales_bundle empaquetar")
        return 2
    incluidos = empaquetar()
    faltan = [n for n in FICHEROS_COMPARTIDOS if n not in incluidos]
    print(f"Paquete creado en {ruta_paquete()} con {len(incluidos)} credencial(es): "
          + ", ".join(incluidos))
    if faltan:
        sin_plantilla = [n for n in faltan if plantilla_vacia(n) is None]
        vacios = [n for n in faltan if n not in sin_plantilla]
        if vacios:
            print("Aviso: faltan en este PC; irán VACÍAS (rellenar en «Contraseñas…»): "
                  + ", ".join(vacios))
        if sin_plantilla:
            print("Aviso: faltan en este PC (no irán en el instalador): "
                  + ", ".join(sin_plantilla))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
