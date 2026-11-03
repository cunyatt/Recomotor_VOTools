"""Cliente VentaOnline (CRM) — SOLO lo necesario para el flujo "subir
facturas pendientes a Opisto": buscar la venta de un pedido de Opisto y
descargar el PDF de su factura. Standalone, sin importar nada de
recomotor_tools/devoluciones_vo.

Reutiliza el MISMO login Keycloak que ya usa RecomotorTools/
devoluciones_vo (password grant, ``client_id="vo"`` con fallback
``"crm"``, contra ``%APPDATA%\\RecomotorAHK\\cred.json`` — el login
normal de VO/CRM, casi seguro YA instalado en esta máquina porque se usa
a diario) — no se importa nada de recomotor_tools, solo se replica el
mismo contrato ya confirmado ahí.

Endpoints confirmados con 3 capturas F12 reales del usuario (14/09/2026):

    GET {VO_BASE}/ventas?archivado=false&page=1&search={pedido}&
        responsable=-1&plataforma=-1&desguace=-1&tipo_pago=-1
      -> lista de ventas que coinciden con `search` (el mismo buscador
         "global" ya confirmado en RecomotorTools para casar un código
         de pedido de plataforma con su venta VO — ver
         casos/service.py::buscar_ventas en RecomotorTools, mismo
         endpoint, solo se replica el contrato).

    GET {VO_BASE}/facturas/generate_pdf/{factura_id}
      -> genera (o recupera) el PDF de esa factura.

    GET {url S3 firmada}
      (recoadmin.s3.eu-north-1.amazonaws.com/CRM_VO/prod/facturas/...)
      -> el PDF en sí. La URL YA lleva su propia firma AWS
         (X-Amz-Signature) — NO se le añade la cabecera Authorization de
         VO ni ninguna otra: S3 valida que solo lleguen los headers
         firmados (`X-Amz-SignedHeaders=host`), añadir uno más
         probablemente la rechazaría con SignatureDoesNotMatch.

## Lo que NO está confirmado

No se ha visto el CUERPO (JSON) de la respuesta de `/ventas` ni de
`generate_pdf` — solo las peticiones (headers/URL). Por eso:

- `buscar_ventas_por_pedido` no asume ninguna forma, expone el JSON
  crudo.
- `extraer_factura_id_de_venta`/`extraer_url_pdf` prueban varias claves
  plausibles y lanzan `VOFormatoInesperadoError` (con el JSON real
  incluido en el mensaje) si no encuentran ninguna — nunca adivinan en
  silencio. Usa `subir_facturas.py inspeccionar-vo <pedido>` para volcar
  la forma real la primera vez y, si hace falta, ajustar las claves
  probadas aquí con el nombre real.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import httpx

VO_BASE = "https://api.ventaonline.recomotor.com/api"
AUTH_URL = "https://accounts.recomotor.com/realms/Recomotor/protocol/openid-connect/token"
VO_CLIENT_IDS = ("vo", "crm")
_TIMEOUT = 40.0

# Confirmado real (15/09/2026, pedido 32050436): transportista_id de VO
# → nombre a mandar a Opisto (SendMailJetEtatColis).
#
# 22 = DHL Parcel (confirmat a Ecooparts: 22 i 39 són tots dos "DHL"). Estava
# FORA d'aquest mapa i `obtener_seguimiento_venta` només torna el seguiment PROPI
# de la venta si el transportista és aquí; per a un id desconegut cau al fallback
# `/envios` per TELÈFON, que agafava l'envio d'ALTRE pedido del mateix client
# (bug trobat 28/10/2026: 7 de 43 pedidos d'Ecooparts amb el tracking equivocat).
_TRANSPORTISTA_NOMBRE: dict[int, str] = {22: "DHL", 39: "DHL", 28: "DB Schenker"}


class SinCredencialesVOError(RuntimeError):
    """Falta %APPDATA%\\RecomotorAHK\\cred.json — es el login normal de
    VentaOnline/CRM que ya usa a diario RecomotorTools; si no está
    instalado en esta máquina, ejecuta el instalador de credenciales del
    CRM que ya usáis (set_credenciales_CRM.bat del sistema AHK, o
    inicia sesión una vez en RecomotorTools con esas credenciales)."""


class AuthVOError(RuntimeError):
    pass


class VOFormatoInesperadoError(RuntimeError):
    """La respuesta de VO no tiene ninguna de las formas/claves
    esperadas — se incluye el JSON real en el mensaje para poder
    ajustar el código sin adivinar."""


def _appdata_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    d = Path(base) / "RecomotorAHK"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cred_path() -> Path:
    return _appdata_dir() / "cred.json"


def _token_cache_path() -> Path:
    # Fichero PROPIO, separado del token_cache_vo.json de RecomotorTools
    # (mismo login, cachés independientes).
    return _appdata_dir() / "vo_facturas_token_cache.json"


@dataclass
class CredencialesVO:
    username: str
    password: str


def cargar_credenciales() -> CredencialesVO:
    p = _cred_path()
    if not p.exists():
        raise SinCredencialesVOError(f"No existe {p}.")
    try:
        raw = p.read_text(encoding="utf-8-sig").strip()
    except OSError as e:
        raise SinCredencialesVOError(f"No se pudo leer {p}: {e}") from e
    if not raw:
        raise SinCredencialesVOError(f"{p} está vacío.")
    data = json.loads(raw)
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", "")).strip()
    if not (username and password):
        raise SinCredencialesVOError(f"{p} no tiene username/password válidos.")
    return CredencialesVO(username=username, password=password)


@dataclass
class SesionVO:
    """Token cacheado con margen de seguridad — mismo criterio que
    VOClient de devoluciones_vo (sin importarlo)."""
    _token: str = ""

    def _cargar_cache(self) -> dict | None:
        p = _token_cache_path()
        if not p.exists():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
        except (json.JSONDecodeError, OSError):
            return None
        if data.get("access_token") and data.get("expires_at"):
            return data
        return None

    def _guardar_cache(self, access_token: str, expires_in: int, client_id: str) -> None:
        secs = max(30, expires_in - 60) if expires_in else 250
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=secs)
        payload = {"access_token": access_token, "expires_at": expires_at.isoformat(),
                  "client": client_id}
        try:
            _token_cache_path().write_text(json.dumps(payload), encoding="utf-8")
        except OSError:
            pass

    def invalidar_token(self) -> None:
        self._token = ""
        p = _token_cache_path()
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass

    def token(self, cli: httpx.Client) -> str:
        if self._token:
            return self._token
        cache = self._cargar_cache()
        if cache:
            try:
                exp = datetime.fromisoformat(cache["expires_at"])
                if exp.tzinfo is None:
                    exp = exp.replace(tzinfo=timezone.utc)
                if exp > datetime.now(timezone.utc) + timedelta(seconds=20):
                    self._token = cache["access_token"]
                    return self._token
            except (ValueError, KeyError):
                pass

        cred = cargar_credenciales()
        last_err = ""
        for cid in VO_CLIENT_IDS:
            body = {"grant_type": "password", "client_id": cid,
                    "username": cred.username, "password": cred.password}
            try:
                r = cli.post(AUTH_URL, data=body,
                             headers={"Content-Type": "application/x-www-form-urlencoded"})
                r.raise_for_status()
                data = r.json()
                token = data.get("access_token")
                if token:
                    self._guardar_cache(token, int(data.get("expires_in") or 0), cid)
                    self._token = token
                    return token
            except (httpx.HTTPError, json.JSONDecodeError) as e:
                last_err = str(e)
        raise AuthVOError(f"No se pudo obtener token VO (probado vo/crm). {last_err}")


def _headers(sesion: SesionVO, cli: httpx.Client) -> dict[str, str]:
    return {"Authorization": f"Bearer {sesion.token(cli)}", "Accept": "application/json"}


def buscar_ventas_por_pedido(sesion: SesionVO, cli: httpx.Client, pedido: str) -> list[dict] | dict:
    """Devuelve el JSON crudo de `/ventas?search={pedido}` — sin asumir
    forma, ver docstring del módulo. `inspeccionar-vo` en
    subir_facturas.py vuelca esto tal cual.

    Reintenta una vez con token fresco si recibe 401 (token caducado
    en la caché sin que el cliente lo detectara)."""
    url = (f"{VO_BASE}/ventas?archivado=false&page=1&search={quote(str(pedido))}"
           "&responsable=-1&plataforma=-1&desguace=-1&tipo_pago=-1")
    for intento in range(2):
        r = cli.get(url, headers=_headers(sesion, cli))
        if r.status_code == 401 and intento == 0:
            sesion.invalidar_token()
            continue
        r.raise_for_status()
        return r.json()
    r.raise_for_status()  # nunca se llega aqui, satisface el tipo


def lista_desde_respuesta(data) -> list[dict]:
    """Normaliza la respuesta de /ventas a una lista de dicts.

    Forma REAL confirmada (14/09/2026, pedido 32050959):
    ``{"success": true, "data": {"total_items": N, "ventas": [...]},
    "message": "..."}`` — un nivel más anidado de lo que se había
    asumido al principio (``data.ventas``, no ``data`` directamente).
    Se prueba esa forma primero y se cae a otras habituales (`results`,
    `items`, `rows`) o a una lista pelada como red de seguridad. Lanza
    VOFormatoInesperadoError con el JSON real si no reconoce nada."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        interior = data.get("data")
        if isinstance(interior, dict):
            v = interior.get("ventas")
            if isinstance(v, list):
                return v
        for clave in ("data", "results", "items", "ventas", "rows"):
            v = data.get(clave)
            if isinstance(v, list):
                return v
    raise VOFormatoInesperadoError(
        f"No se reconoce la forma de la respuesta de /ventas: {data!r}")


def extraer_factura_id_de_venta(venta: dict) -> str:
    """Prueba varias claves plausibles para el id de factura de una
    venta — sin confirmar cuál es la real todavía (ver docstring del
    módulo). Lanza VOFormatoInesperadoError con el dict real si no
    encuentra ninguna, para poder ajustar la clave con el dato real en
    vez de adivinar en silencio."""
    for clave in ("factura_id", "facturaId", "id_factura", "invoice_id"):
        v = venta.get(clave)
        if v:
            return str(v)
    facturas = venta.get("facturas") or venta.get("Facturas")
    if isinstance(facturas, list) and facturas:
        primera = facturas[0]
        if isinstance(primera, dict):
            for clave in ("id", "factura_id", "facturaId"):
                if primera.get(clave):
                    return str(primera[clave])
        elif primera:
            return str(primera)
    raise VOFormatoInesperadoError(
        "No se encontró el id de factura en la venta — revisa el JSON real con "
        f"'inspeccionar-vo'. Venta recibida: {venta!r}")


def extraer_codigo_factura(venta: dict) -> str:
    """El código legible de la factura (p. ej. "VO-2625045", usado como
    nombre de fichero al subir a Opisto) — `numero` es la clave REAL
    confirmada (14/09/2026, pedido 32050959: `numero="VO-2625045"`,
    coincide exactamente con el nombre de fichero de la captura F12
    original de AddCommandeInvoice). Best-effort: cae a "" si no se
    encuentra ninguna clave reconocible (nunca bloquea el flujo por
    esto, a diferencia del id de factura en sí — `subir_facturas.py`
    genera un nombre de repuesto con el factura_id)."""
    for clave in ("numero", "factura_codigo", "codigo_factura", "numero_factura", "factura"):
        v = venta.get(clave)
        if v and isinstance(v, str):
            return v
    return ""


def generar_pdf_factura(sesion: SesionVO, cli: httpx.Client, factura_id: str):
    """`/facturas/generate_pdf/{factura_id}` — devuelve el JSON crudo tal
    cual (probablemente trae la URL S3 firmada, sin confirmar el nombre
    exacto del campo, ver `extraer_url_pdf`).

    Mismo patrón retry-401 que buscar_ventas_por_pedido — bug real
    (30/09/2026): faltaba aquí, y en un batch largo (339 facturas) el
    token caducaba a mitad de la subida (caché de ~250s si VO no
    devuelve expires_in) provocando 401 en cascada sin reintento."""
    url = f"{VO_BASE}/facturas/generate_pdf/{quote(str(factura_id))}"
    for intento in range(2):
        r = cli.get(url, headers=_headers(sesion, cli))
        if r.status_code == 401 and intento == 0:
            sesion.invalidar_token()
            continue
        r.raise_for_status()
        return r.json()
    r.raise_for_status()  # nunca se llega aqui, satisface el tipo


def extraer_url_pdf(respuesta) -> str:
    """Forma REAL confirmada (15/09/2026, factura_id 282880):
    ``{"success": true, "data": "<url S3 firmada>", "message": "..."}``
    — a diferencia de /ventas, aquí `data` es directamente la URL (un
    string), no un objeto anidado."""
    if isinstance(respuesta, str) and respuesta.startswith("http"):
        return respuesta
    if isinstance(respuesta, dict):
        data_val = respuesta.get("data")
        if isinstance(data_val, str) and data_val.startswith("http"):
            return data_val
        for clave in ("url", "pdf_url", "signed_url", "download_url", "link", "file_url"):
            v = respuesta.get(clave)
            if v:
                return str(v)
    raise VOFormatoInesperadoError(
        "No se encontró la URL del PDF en la respuesta de generate_pdf — revisa el "
        f"JSON real con 'inspeccionar-vo'. Respuesta recibida: {respuesta!r}")


def extraer_datos_seguimiento_de_venta(venta: dict) -> dict | None:
    """Extrae transportista/seguimiento/referencia desde una venta de /ventas.

    Campos confirmados (15/09/2026, pedido 32050436):
    - transportista_id: venta.presupuesto.servicios_envio[0].transportista_id
      (22=DHL Parcel, 39=DHL, 28=DB Schenker — ver _TRANSPORTISTA_NOMBRE)
    - numero_seguimiento: venta.envios[0].numero_seguimiento
    - id_referencia_plataforma: venta.piezas[i].id_referencia_plataforma
      (primera no vacía basta aunque haya varias piezas)

    Devuelve None si no hay ningún envío con número de seguimiento cargado.
    """
    # numero_seguimiento + fecha desde envios (primera no cancelada con nº válido)
    num_seguimiento = ""
    fecha_envio = ""
    for envio in (venta.get("envios") or []):
        if not isinstance(envio, dict) or envio.get("cancelado"):
            continue
        ns = str(envio.get("numero_seguimiento") or "").strip()
        if not ns or ns in ("-", "0"):
            continue
        num_seguimiento = ns
        fecha_raw = str(envio.get("fecha") or "").strip()
        if fecha_raw:
            try:
                fecha_envio = datetime.fromisoformat(
                    fecha_raw.split(".")[0].replace(" ", "T")).strftime("%d/%m/%Y")
            except ValueError:
                fecha_envio = fecha_raw
        break

    if not num_seguimiento:
        return None

    # transportista_id desde presupuesto.servicios_envio
    transportista_id: int | None = None
    presupuesto = venta.get("presupuesto") or {}
    servicios = presupuesto.get("servicios_envio") or []
    if servicios and isinstance(servicios[0], dict):
        tid = servicios[0].get("transportista_id")
        if tid is not None:
            try:
                transportista_id = int(tid)
            except (ValueError, TypeError):
                pass
    transportista_nombre = _TRANSPORTISTA_NOMBRE.get(
        transportista_id, str(transportista_id or ""))

    # id_referencia_plataforma desde piezas (primera no vacía)
    id_referencia = ""
    for pieza in (venta.get("piezas") or []):
        if isinstance(pieza, dict):
            ref = str(pieza.get("id_referencia_plataforma") or "").strip()
            if ref:
                id_referencia = ref
                break

    return {
        "transportista": transportista_nombre,
        "transportista_id": transportista_id,
        "num_seguimiento": num_seguimiento,
        "fecha_envio": fecha_envio,
        "id_referencia_plataforma": id_referencia,
    }


def _telefono_de_venta(venta: dict) -> str:
    """Teléfono del destinatario desde la venta — para buscar en /envios.
    Prueba venta.envios[i].destinatario.telefono (primer no vacío)."""
    for envio in (venta.get("envios") or []):
        if not isinstance(envio, dict):
            continue
        dest = envio.get("destinatario") or {}
        if isinstance(dest, dict):
            tel = str(dest.get("telefono") or "").strip()
            if tel:
                return tel
    return ""


def buscar_envios_por_telefono(sesion: SesionVO, cli: httpx.Client,
                                telefono: str) -> list[dict]:
    """GET /envios?search={telefono} — todos los envíos del destinatario.
    Mismo patrón retry-401 que buscar_ventas_por_pedido."""
    url = (f"{VO_BASE}/envios?page=1&search={quote(str(telefono))}"
           "&responsable=-1&transportista=-1")
    for intento in range(2):
        r = cli.get(url, headers=_headers(sesion, cli))
        if r.status_code == 401 and intento == 0:
            sesion.invalidar_token()
            continue
        r.raise_for_status()
        data = r.json()
        interior = (data.get("data") or {}) if isinstance(data, dict) else {}
        if isinstance(interior, dict):
            envios = interior.get("envios")
            if isinstance(envios, list):
                return envios
        return []
    return []


def extraer_mejor_envio(envios: list[dict]) -> dict | None:
    """Envio con seguimiento válido de mayor codigo_transporte (EVO-XXXXXXX)
    entre los no cancelados — el número más alto = el envio real más reciente
    (confirmado con EVO-2627979 > EVO-2627906 en producción 15/09/2026)."""
    candidatos: list[tuple[int, dict]] = []
    for envio in envios:
        if not isinstance(envio, dict) or envio.get("cancelado"):
            continue
        ns = str(envio.get("numero_seguimiento") or "").strip()
        if not ns or ns in ("-", "0"):
            continue
        codigo = str(envio.get("codigo_transporte") or "")
        try:
            num = int(codigo.rsplit("-", 1)[-1])
        except (ValueError, IndexError):
            num = 0
        candidatos.append((num, envio))
    if not candidatos:
        return None
    return max(candidatos, key=lambda x: x[0])[1]


def obtener_seguimiento_venta(sesion: SesionVO, cli: httpx.Client,
                               venta: dict) -> dict | None:
    """Seguimiento completo para una venta — con fallback a /envios cuando
    el transportista es desconocido (id=1 "Proveedor") o el numero_seguimiento
    de la venta está vacío/placeholder.

    Flujo:
    1. extraer_datos_seguimiento_de_venta(venta) — lee /ventas
    2. Si transportista_id conocido (DHL/DB Schenker) → devuelve directo
    3. Si transportista desconocido o sin seguimiento → busca en /envios
       por telefono del destinatario y escoge el mejor envio (mayor EVO-N)
    4. Mezcla: tracking de /envios + id_referencia_plataforma de /ventas"""
    datos = extraer_datos_seguimiento_de_venta(venta)

    if datos is not None and datos.get("transportista_id") in _TRANSPORTISTA_NOMBRE:
        return datos

    # Carrier desconocido (p.ej. id=1 "Proveedor") o sin seguimiento válido
    telefono = _telefono_de_venta(venta)
    if not telefono:
        return datos if (datos and datos.get("num_seguimiento")) else None

    try:
        envios = buscar_envios_por_telefono(sesion, cli, telefono)
        mejor = extraer_mejor_envio(envios)
    except Exception:  # noqa: BLE001
        return datos if (datos and datos.get("num_seguimiento")) else None

    if not mejor:
        return datos if (datos and datos.get("num_seguimiento")) else None

    ns = str(mejor.get("numero_seguimiento") or "").strip()
    if not ns:
        return datos if (datos and datos.get("num_seguimiento")) else None

    # Normalizar nombre transportista: usar _TRANSPORTISTA_NOMBRE por id si existe,
    # así "DHL-EXPRESS" (id=39) → "DHL", igual que el path normal de /ventas.
    transportista_obj = mejor.get("transportista") or {}
    try:
        tid_envio = int(transportista_obj.get("id") or 0) or None
    except (ValueError, TypeError):
        tid_envio = None
    carrier_nombre = (_TRANSPORTISTA_NOMBRE.get(tid_envio)
                      or str(transportista_obj.get("nombre") or ""))
    if not carrier_nombre:
        return datos if (datos and datos.get("num_seguimiento")) else None

    # id_referencia_plataforma: de /ventas si existe, si no de /envios
    id_ref = (datos or {}).get("id_referencia_plataforma", "")
    if not id_ref:
        for envio in envios:
            for pieza in (envio.get("piezas") or []):
                ref = str((pieza or {}).get("id_referencia_plataforma") or "").strip()
                if ref:
                    id_ref = ref
                    break
            if id_ref:
                break

    fecha_envio = ""
    fecha_raw = str(mejor.get("fecha") or "").strip()
    if fecha_raw:
        try:
            fecha_envio = datetime.fromisoformat(
                fecha_raw.split(".")[0].replace(" ", "T")).strftime("%d/%m/%Y")
        except ValueError:
            fecha_envio = fecha_raw

    return {
        "transportista": carrier_nombre,
        "transportista_id": tid_envio,
        "num_seguimiento": ns,
        "fecha_envio": fecha_envio,
        "id_referencia_plataforma": id_ref,
    }


def es_venta_cancelada(venta: dict) -> bool:
    """True si la venta tiene devolución registrada (es_devolucion no vacío).
    Confirmado real (15/09/2026, pedido 30577826): estado_venta_id queda en 2
    ("cobrado") aunque haya devolucion — es_devolucion no vacío es el indicador
    fiable. estado_venta_id=8 ("reembolsado") puede aparecer en algunos casos
    pero no siempre se actualiza.
    Usar junto con len(ventas)==1 — si hay más de una venta para el mismo código
    de pedido significa que se envió una comanda de reemplazo y NO hay que cancelar."""
    return bool(venta.get("es_devolucion"))


def descargar_pdf(url: str) -> bytes:
    """Descarga el PDF desde la URL S3 firmada — cliente HTTP LIMPIO,
    sin ninguna cabecera de VO (ver docstring del módulo, S3 rechaza
    headers no firmados)."""
    with httpx.Client(timeout=_TIMEOUT) as cli:
        r = cli.get(url)
        r.raise_for_status()
        return r.content


# ---------------------------------------------------------------------------
# Devolucions i incidències (rotura de stock)
# ---------------------------------------------------------------------------

@dataclass
class PiezaDevolucion:
    id_referencia_plataforma: str


@dataclass
class Devolucion:
    numero: str
    piezas: list[PiezaDevolucion]
    factura_id: str = ""
    fecha: str = ""
    total_iva: float | None = None


@dataclass
class IncidenciaStep:
    step_id: int
    step_nombre: str
    comentario: str


@dataclass
class Incidencia:
    id: int
    venta_id: int
    tipo_incidencia_id: int
    tipo_nombre: str
    estado_nombre: str
    piezas: list[PiezaDevolucion]
    steps: list[IncidenciaStep]


def _list_from_response(data, *claves: str) -> list:
    """Normalitza la resposta d'un endpoint CRM a llista, provant diverses claus.

    Gestiona dos nivells de nidament:
    - data.clave = llista (ex. devoluciones)
    - data.clave.items = llista (ex. incidencias: data.incidencias.items)
    """
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        interior = data.get("data")
        if isinstance(interior, dict):
            for k in claves:
                v = interior.get(k)
                if isinstance(v, list):
                    return v
                if isinstance(v, dict):
                    items = v.get("items")
                    if isinstance(items, list):
                        return items
        for k in (*claves, "results", "items", "rows"):
            v = data.get(k)
            if isinstance(v, list):
                return v
    return []


def obtener_devoluciones(sesion: SesionVO, cli: httpx.Client,
                          search: str) -> list[Devolucion]:
    """GET /devoluciones?page=1&search=<search>&responsable=-1 — devolucions
    del pedido (search pot ser un codigo_pedido/EP o un numero_presupuesto
    PVO-... — l'endpoint és el mateix, confirmat real amb tots dos)."""
    url = (f"{VO_BASE}/devoluciones?page=1&search={quote(str(search))}"
           "&responsable=-1")
    for intento in range(2):
        r = cli.get(url, headers=_headers(sesion, cli))
        if r.status_code == 401 and intento == 0:
            sesion.invalidar_token()
            continue
        r.raise_for_status()
        data = r.json()
        break

    result = []
    for dev in _list_from_response(data, "devoluciones"):
        if not isinstance(dev, dict):
            continue
        numero = str(dev.get("numero") or "").strip()
        factura_id = str(dev.get("factura_id") or "").strip()
        piezas = [
            PiezaDevolucion(id_referencia_plataforma=str(p.get("id_referencia_plataforma") or "").strip())
            for p in (dev.get("piezas") or [])
            if isinstance(p, dict)
            and str(p.get("id_referencia_plataforma") or "").strip()
        ]
        total_iva = dev.get("total_iva")
        result.append(Devolucion(
            numero=numero, piezas=piezas, factura_id=factura_id,
            fecha=str(dev.get("fecha") or "").strip(),
            total_iva=float(total_iva) if isinstance(total_iva, (int, float)) else None))
    return result


def obtener_incidencias(sesion: SesionVO, cli: httpx.Client,
                         search: str, venta_id: int) -> list[Incidencia]:
    """GET /incidencias?page=1&search=<search>&seccion=finanzas — incidències filtrades per venta_id.

    Mergetja data.incidencias.items ∪ data.activas: les incidències obertes
    van a 'activas' (no a 'incidencias.items', que queda buit fins que es tanca).
    """
    url = f"{VO_BASE}/incidencias?page=1&search={quote(str(search))}&seccion=finanzas"
    for intento in range(2):
        r = cli.get(url, headers=_headers(sesion, cli))
        if r.status_code == 401 and intento == 0:
            sesion.invalidar_token()
            continue
        r.raise_for_status()
        data = r.json()
        break

    data_inner = data.get("data") if isinstance(data, dict) else data
    totes: list[dict] = []
    if isinstance(data_inner, dict):
        inc_val = data_inner.get("incidencias")
        if isinstance(inc_val, dict):
            totes += [i for i in (inc_val.get("items") or []) if isinstance(i, dict)]
        elif isinstance(inc_val, list):
            totes += [i for i in inc_val if isinstance(i, dict)]
        activas = data_inner.get("activas") or []
        if isinstance(activas, list):
            totes += [i for i in activas if isinstance(i, dict)]
    else:
        totes = _list_from_response(data, "incidencias")

    result = []
    for inc in totes:
        if int(inc.get("venta_id") or 0) != venta_id:
            continue

        piezas = [
            PiezaDevolucion(id_referencia_plataforma=str(p.get("id_referencia_plataforma") or "").strip())
            for p in (inc.get("piezas") or [])
            if isinstance(p, dict)
            and str(p.get("id_referencia_plataforma") or "").strip()
        ]
        steps = [
            IncidenciaStep(
                # incidencia_step_id = tipus de step (42="abono?", etc.)
                # id = id de fila (63554...) — NO és el tipus
                step_id=int(s.get("incidencia_step_id") or s.get("step_id") or s.get("id") or 0),
                step_nombre=str((s.get("step") or {}).get("nombre")
                                or s.get("step_nombre") or s.get("nombre") or "").strip(),
                comentario=str(s.get("comentario") or "").strip(),
            )
            for s in (inc.get("steps") or inc.get("historial") or [])
            if isinstance(s, dict)
        ]
        result.append(Incidencia(
            id=int(inc.get("id") or 0),
            venta_id=int(inc.get("venta_id") or 0),
            tipo_incidencia_id=int(inc.get("tipo_incidencia_id") or 0),
            tipo_nombre=str(inc.get("tipo_nombre") or inc.get("tipo") or "").strip(),
            estado_nombre=str(inc.get("estado_nombre") or inc.get("estado") or "").strip(),
            piezas=piezas,
            steps=steps,
        ))
    return result
