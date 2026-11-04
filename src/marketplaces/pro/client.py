"""Client plataforma PRO (pro.mbrev.es) — backoffice únic Neryus / UWP
("Uwp"/"Desguazon", mateix comportament, tractats com un sol "mode_uwp").

Auth: token a la RUTA (/id/<token>/...), NO user/pass ni cookies de
sessió pròpies. Credencials: %APPDATA%\\RecomotorAHK\\cred_pro.json
  {"token": "..."}
Cap login a fer.

Llista pendents (embalado):
    GET /id/<token>/pedido/0/f/b
Cada fila és <div id="pedidoNNNN" class="row pedido">:
  - pid: número dins <span id="pidNNNN"> — codigo_pedido_plataforma
    (identificador per a Almacén) i alhora id de ruta d'acció.
  - plataforma: text de <span title="ID plataforma #NNNN">...</span>
    → "Neryus", "Uwp" o "Desguazon".
Parseig SEMPRE amb BeautifulSoup (mai regex global sobre tot el document).

Neryus — marcar_enviado_neryus(pid):
    GET /id/<token>/pedido/<pid>/e/e — GET pla, sense cos, sense POST.
    CRÍTIC: només es crida des del punt d'execució real, després de
    confirmació explícita "SI" — mai des de cap funció de llistat,
    refresc o classificació d'aquest mòdul (aquest mòdul només exposa
    l'acció; és responsabilitat de qui crida no invocar-la abans d'hora).

UWP/Desguazon — marcar_enviado_uwp(pid, transportista, tracking) —
CONFIRMAT per captura real (23/09/2026, pedido 287663):
    GET  /id/<token>/pedido/<pid>/f/1
      Fitxa del pedido. Conté <datalist id="trans"> amb <option
      value="<id> / <NOMBRE>">...</option> per cada transportista del
      desplegable de PRO (ids propis de PRO, NO els d'Almacén).
    POST /id/<token>/pedido/<pid>/a/rastreo
      Content-Type: application/x-www-form-urlencoded
      Body: trans=<id> / <NOMBRE>&transid=<tracking>
      (el valor de `trans` ha de ser EXACTAMENT una de les opcions del
      datalist — mai inventat). Resposta: sense cos útil.
    El transportista d'Almacén (nom, p.ex. "Fedex", "DB Schenker") es
    resol contra el datalist REAL de la fitxa per coincidència EXACTA
    (case-insensitive) del nom; si hi ha 0 o >1 candidats (hem vist
    entrades ambigües/brutes al datalist real, p.ex. diverses variants
    de "DBSCHENKER") s'atura amb TransportistaProDesconegutError — mai
    es tria a l'atzar.

Verificació d'èxit (Neryus i UWP): verificar_enviado() torna a consultar
GET /id/<token>/pedido/<pid>/f/1 i comprova que el pid mostra el camió
com <span class="bot-2 la-truck" title="enviado"> ESTÀTIC (no com a <a>
enllaç) — confirmat amb la mateixa captura real (secció d'icones d'estat
de la fitxa).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from src.lib.credencials import appdata_dir, leer_json

BASE = "https://pro.mbrev.es"
_TIMEOUT = 30.0

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
       "AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/128.0.0.0 Safari/537.36")
_HEADERS_BASE: dict[str, str] = {"User-Agent": _UA}

_TRUCK_ENVIADO_CLASS = "bot-2 la-truck"
_TRUCK_ENVIADO_TITLE = "enviado"


# --- Errors -------------------------------------------------------------

class SinCredencialesProError(RuntimeError):
    """Falta %APPDATA%\\RecomotorAHK\\cred_pro.json."""


class ProError(RuntimeError):
    """Resposta inesperada o error de xarxa de la plataforma PRO."""


class TransportistaProDesconegutError(ProError):
    """El nom de transportista d'Almacén no té una coincidència EXACTA i
    única al datalist real de transportistes de PRO — mai es tria a
    l'atzar entre candidats ambigus."""


# --- Credencials ----------------------------------------------------------

def _cred_path() -> Path:
    return appdata_dir() / "cred_pro.json"


def cargar_credenciales_pro() -> str:
    """Retorna el token de ruta de PRO."""
    data = leer_json(_cred_path())
    token = str(data.get("token") or "").strip()
    if not token:
        raise SinCredencialesProError(
            f"Falta el token de PRO en {_cred_path()} — "
            "ejecuta set_Credenciales_Pro.bat.")
    return token


def make_client(timeout: float = _TIMEOUT) -> httpx.Client:
    return httpx.Client(timeout=timeout, follow_redirects=True)


def _url(token: str, path: str) -> str:
    return f"{BASE}/id/{token}{path}"


# --- Dataclasses ------------------------------------------------------------

@dataclass
class PedidoProPendiente:
    pid: str
    plataforma: str
    cliente: str = ""
    pais: str = ""

    @property
    def es_uwp(self) -> bool:
        return self.plataforma.strip().lower() in ("uwp", "desguazon")

    @property
    def es_neryus(self) -> bool:
        return self.plataforma.strip().lower() == "neryus"


# --- Llistat pendents (embalado) --------------------------------------------

def _text(node) -> str:
    return node.get_text(strip=True) if node else ""


def _parse_fila(div) -> PedidoProPendiente | None:
    div_id = str(div.get("id") or "")
    if not div_id.startswith("pedido"):
        return None
    pid = div_id[len("pedido"):].strip()
    span_pid = div.find("span", id=f"pid{pid}")
    if span_pid is not None:
        pid = _text(span_pid) or pid
    if not pid:
        return None

    span_plataforma = div.find(
        "span", title=lambda t: bool(t) and t.startswith("ID plataforma"))
    plataforma = _text(span_plataforma)

    return PedidoProPendiente(pid=pid, plataforma=plataforma)


def listar_pendientes_embalado(token: str, cli: httpx.Client) -> list[PedidoProPendiente]:
    """GET /pedido/0/f/b — parseig amb BeautifulSoup, una fila a la vegada,
    sense creuar dades entre files."""
    try:
        r = cli.get(_url(token, "/pedido/0/f/b"),
                     headers=_HEADERS_BASE, timeout=_TIMEOUT)
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise ProError(f"PRO: error de xarxa al llistar pendents: {e}") from e

    soup = BeautifulSoup(r.text, "html.parser")
    resultat: list[PedidoProPendiente] = []
    for div in soup.select("div.row.pedido"):
        fila = _parse_fila(div)
        if fila is not None:
            resultat.append(fila)
    return resultat


# --- Fitxa del pedido (compartida Neryus/UWP) -------------------------------

def obtener_pagina_pedido(token: str, cli: httpx.Client, pid: str) -> str:
    """GET /pedido/<pid>/f/1 — fitxa completa del pedido (HTML)."""
    try:
        r = cli.get(_url(token, f"/pedido/{pid}/f/1"),
                     headers=_HEADERS_BASE, timeout=_TIMEOUT)
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise ProError(f"PRO: error de xarxa consultant la fitxa {pid}: {e}") from e
    return r.text


def verificar_enviado(token: str, cli: httpx.Client, pid: str) -> bool:
    """Rellegeix la fitxa del pedido i comprova que el pid mostra el camió
    com a <span class='bot-2 la-truck' title='enviado'> ESTÀTIC (no com
    a <a> enllaç). Serveix tant per Neryus com per UWP/Desguazon — mateixa
    plantilla de fitxa. No dona per fet l'èxit si no ho pot confirmar."""
    html = obtener_pagina_pedido(token, cli, pid)
    soup = BeautifulSoup(html, "html.parser")
    div = soup.find("div", id=f"pedido{pid}")
    if div is None:
        return False
    span = div.find("span", class_=_TRUCK_ENVIADO_CLASS.split(),
                     title=_TRUCK_ENVIADO_TITLE)
    if span is None:
        return False
    return span.name != "a" and span.find_parent("a") is None


# --- Neryus -------------------------------------------------------------

def marcar_enviado_neryus(token: str, cli: httpx.Client, pid: str,
                           *, dry_run: bool = False) -> None:
    """GET /pedido/<pid>/e/e — GET pla. NOMÉS cridar des del punt
    d'execució real, després de confirmació explícita "SI"."""
    url = _url(token, f"/pedido/{pid}/e/e")
    if dry_run:
        print(f"[--dry-run] GET {url}")
        return
    try:
        r = cli.get(url, headers=_HEADERS_BASE, timeout=_TIMEOUT)
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise ProError(f"PRO: error de xarxa marcant enviat Neryus {pid}: {e}") from e


# --- UWP / Desguazon ---------------------------------------------------

def _parse_datalist_transportistas(html: str) -> dict[str, list[str]]:
    """Extreu <datalist id="trans"><option value="<id> / <NOMBRE>">...
    Retorna {nom_normalitzat (casefold del tros després de "/"): [valors
    crus que hi coincideixen]} — una llista per detectar ambigüitats
    (el datalist real té entrades brutes/duplicades)."""
    soup = BeautifulSoup(html, "html.parser")
    datalist = soup.find("datalist", id="trans")
    resultat: dict[str, list[str]] = {}
    if datalist is None:
        return resultat
    for option in datalist.find_all("option"):
        valor = str(option.get("value") or "").strip()
        if not valor:
            continue
        nom = valor.split("/", 1)[1].strip() if "/" in valor else valor
        clau = nom.casefold()
        resultat.setdefault(clau, []).append(valor)
    return resultat


# Noms d'Almacén que PRO no té tal qual → nom normalitzat (casefold) de PRO.
# Confirmat per l'usuari (16/10/2026): Almacén envia "DHL-EXPRESS" i a PRO la
# opció és "74 / DHL".
_ALIAS_TRANSPORTISTA: dict[str, str] = {"dhl-express": "dhl"}

# Nom normalitzat de PRO → id de PRO a preferir quan el datalist en té
# diverses entrades amb el mateix nom (entrades brutes/duplicades). Només si
# aquest id hi és al datalist real; si no, segueix sent ambigu/desconegut.
_ID_PRO_PREFERIT: dict[str, str] = {"dhl": "74"}


def resolver_transportista(token: str, cli: httpx.Client, pid: str,
                            transportista_nombre: str) -> str:
    """Resol `transportista_nombre` (d'Almacén) contra el datalist REAL de
    transportistes de la fitxa del pid. Només accepta coincidència EXACTA
    (case-insensitive) i única, un cop aplicat l'àlies d'Almacén→PRO
    (_ALIAS_TRANSPORTISTA) i, si n'hi ha, la preferència d'id de PRO
    (_ID_PRO_PREFERIT). Llença TransportistaProDesconegutError si hi ha 0 o
    >1 candidats — mai en tria un a l'atzar."""
    html = obtener_pagina_pedido(token, cli, pid)
    candidats = _parse_datalist_transportistas(html)
    clau = transportista_nombre.strip().casefold()
    clau = _ALIAS_TRANSPORTISTA.get(clau, clau)
    opcions = candidats.get(clau) or []
    id_preferit = _ID_PRO_PREFERIT.get(clau)
    if id_preferit:
        opcions = [o for o in opcions if o.split("/", 1)[0].strip() == id_preferit]
    if not opcions:
        raise TransportistaProDesconegutError(
            f"PRO: cap opció al desplegable de transportistes de {pid} "
            f"coincideix amb {transportista_nombre!r}.")
    if len(opcions) > 1:
        raise TransportistaProDesconegutError(
            f"PRO: {len(opcions)} opcions ambigües per a "
            f"{transportista_nombre!r} a {pid}: {opcions!r} — cal triar manualment.")
    return opcions[0]


def marcar_enviado_uwp(token: str, cli: httpx.Client, pid: str,
                        transportista: str, tracking: str,
                        *, trans_value: str | None = None,
                        dry_run: bool = False) -> None:
    """POST /pedido/<pid>/a/rastreo amb trans=<id> / <NOMBRE> i
    transid=<tracking>. Si no es passa `trans_value` ja resolt, es resol
    aquí mateix contra el datalist real (veure resolver_transportista).
    NOMÉS cridar amb dry_run=False des del punt d'execució real, després
    de confirmació explícita "SI"."""
    if trans_value is None:
        trans_value = resolver_transportista(token, cli, pid, transportista)

    url = _url(token, f"/pedido/{pid}/a/rastreo")
    if dry_run:
        print(f"[--dry-run] POST {url}")
        print(f"  trans={trans_value}  transid={tracking}")
        return

    try:
        r = cli.post(
            url,
            data={"trans": trans_value, "transid": tracking},
            headers={
                **_HEADERS_BASE,
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": _url(token, f"/pedido/{pid}/f/1"),
                "Origin": BASE,
            },
            timeout=_TIMEOUT)
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise ProError(f"PRO: error de xarxa marcant enviat UWP {pid}: {e}") from e


# --- Pedidos nous per verificar (crear pedido a VO) -------------------------
#
# Captura real 04/11/2026 (pedidos 296187 i 296149): la llista "pendiente"
# és GET /pedido/0/f/p; cada fila porta el pid, la plataforma, l'id de la peça
# a jgrmp (<a id="copy<pid>">810224</a>), el nom de la peça (<strong>) i el
# vehicle (<span class="text-uppercase">). Verificar és un formulari:
# el ✓ (GET /pedido/<pid>/e/v) només obre /a/verificar; el que escriu és
# POST /pedido/<pid>/a/verificarguardar amb motivo (radio) i otro (text).

MOTIVO_DISPONIBLE = "0"
MOTIVO_NO_DISPONIBLE = "1"
MOTIVO_NO_EXISTE_ID = "2"
MOTIVO_DEFECTUOSA = "3"
MOTIVO_NO_COINCIDE_MODELO = "4"
MOTIVO_OTRO = "10"


@dataclass
class PedidoProNuevo:
    pid: str
    plataforma: str
    jgrmp: str = ""      # id de la peça a la integració / ERP (id_referencia_plataforma)
    pieza: str = ""
    vehiculo: str = ""

    @property
    def es_neryus(self) -> bool:
        return self.plataforma.strip().lower() == "neryus"


def _parse_fila_nueva(div) -> PedidoProNuevo | None:
    base = _parse_fila(div)
    if base is None:
        return None
    col = div.find("div", class_="col-8")
    jgrmp = div.find("a", id=f"copy{base.pid}")
    return PedidoProNuevo(
        pid=base.pid, plataforma=base.plataforma,
        jgrmp=_text(jgrmp),
        pieza=_text(col.find("strong")) if col else "",
        vehiculo=_text(col.find("span", class_="text-uppercase")) if col else "")


def parsear_pendientes_verificar(html: str) -> list[PedidoProNuevo]:
    soup = BeautifulSoup(html, "html.parser")
    resultat: list[PedidoProNuevo] = []
    for div in soup.select("div.row.pedido"):
        fila = _parse_fila_nueva(div)
        if fila is not None:
            resultat.append(fila)
    return resultat


def listar_pendientes_verificar(token: str, cli: httpx.Client) -> list[PedidoProNuevo]:
    """GET /pedido/0/f/p — pedidos en estat "pendiente" (encara sense verificar)."""
    try:
        r = cli.get(_url(token, "/pedido/0/f/p"), headers=_HEADERS_BASE, timeout=_TIMEOUT)
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise ProError(f"PRO: error de xarxa al llistar pendents de verificar: {e}") from e
    return parsear_pendientes_verificar(r.text)


def _num(txt: str) -> float:
    return float(txt.strip().replace(".", "").replace(",", "."))


def precios_pedido(html: str) -> tuple[float | None, float | None]:
    """(net, total amb IVA) de la taula "venta plataforma" de la fitxa.
    El net és la 3a columna de la fila "Descuento …" (p.ex. 17,28): és el preu
    que va a VO. Sense fila de descompte torna None (no s'endevina res)."""
    soup = BeautifulSoup(html, "html.parser")
    neto = total = None
    for tr in soup.select("table tbody tr"):
        tds = [td.get_text(strip=True) for td in tr.find_all("td")]
        if len(tds) != 3:
            continue
        try:
            if tds[0].lower().startswith("descuento"):
                neto = _num(tds[2])
            elif tds[0].upper() == "TOTAL":
                total = _num(tds[2])
        except ValueError:
            continue
    return neto, total


def verificar_pedido(token: str, cli: httpx.Client, pid: str, motivo: str,
                     otro: str = "") -> None:
    """POST /pedido/<pid>/a/verificarguardar. motivo=0 Disponible (verificat),
    1 Pieza no disponible… NOMÉS cridar després de confirmació explícita."""
    try:
        r = cli.post(
            _url(token, f"/pedido/{pid}/a/verificarguardar"),
            data={"motivo": motivo, "otro": otro},
            headers={
                **_HEADERS_BASE,
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": _url(token, f"/pedido/{pid}/a/verificar"),
                "Origin": BASE,
            },
            timeout=_TIMEOUT)
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise ProError(f"PRO: error de xarxa verificant {pid}: {e}") from e


def esta_verificado(html: str, pid: str) -> bool:
    """Captura real 04/11/2026 (296149 ja verificat): a la fitxa el pas fet surt
    com <span class="bot-si … la-check" title="verificado"> i, a la línia de
    temps, <span class="col granmarcado … la-check"> amb la data (pendent:
    «granpendiente» i «----»)."""
    soup = BeautifulSoup(html, "html.parser")
    div = soup.find("div", id=f"pedido{pid}")
    if div is None:
        return False
    for span in div.find_all("span", title="verificado"):
        clases = span.get("class") or []
        if "la-check" in clases and ("bot-si" in clases or "granmarcado" in clases):
            return True
    return False
