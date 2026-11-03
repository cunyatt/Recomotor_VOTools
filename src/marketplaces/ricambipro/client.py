"""Client RicambiPro (gestionale-ricambipro.it) — flux "marcar enviado".
Standalone, sense importar RecomotorTools.

Credencials: %APPDATA%\\RecomotorAHK\\cred_ricambipro.json
  {"username": "...", "password": "...", "phpsessid": "..."}
  (phpsessid és opcional: permet forçar una sessió copiada del navegador)

Caché de sessió: %APPDATA%\\RecomotorAHK\\ricambipro_session.json
  {"phpsessid": "..."}  — validada contra el fetch DataTables abans de reutilitzar.

Endpoints (base https://gestionale-ricambipro.it), confirmats per enginyeria inversa:
  POST /pannello/index.php  (m=index, v=login, action=login)
       Èxit: HTTP 302 + Set-Cookie PHPSESSID
  GET  /pannello/index.php  (m=index, v=index, action=fetch, X-Requested-With: XMLHttpRequest)
       JSON DataTables. Redirect = sessió caducada.
  POST /pannello/index.php  (m=documents, v=edit, action=tracking, isAjax=0)
       Èxit: redirect → pàgina amb toastr.success("Ordine contrassegnato come spedito.")
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import httpx

from src.lib.credencials import appdata_dir, leer_json

BASE = "https://gestionale-ricambipro.it"
_PANNELLO_URL = f"{BASE}/pannello/index.php"
_TIMEOUT = 30.0

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
       "AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/130.0.0.0 Safari/537.36")
_HEADERS_BASE: dict[str, str] = {
    "User-Agent": _UA,
    "Accept-Language": "it-IT,it;q=0.9,es;q=0.8,en;q=0.7",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "sec-ch-ua": '"Chromium";v="130", "Google Chrome";v="130", "Not?A_Brand";v="99"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "Sec-Fetch-Site": "same-origin",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Dest": "document",
}

# VO transportista_id → RicambiPro courierId (confirmat per HTML del pannello).
# ids 22 i 39 tots dos → 597 (DHL Express), id 28 → 598 (DB Schenker).
COURIER_MAP: dict[int, int] = {22: 597, 39: 597, 28: 598}

_SUCCESS_TEXT = "Ordine contrassegnato come spedito"


# --- Errors -----------------------------------------------------------------

class SinCredencialesRicambiProError(RuntimeError):
    """Falta %APPDATA%\\RecomotorAHK\\cred_ricambipro.json."""


class RicambiProLoginError(RuntimeError):
    """No s'ha pogut iniciar sessió a RicambiPro."""


class RicambiProError(RuntimeError):
    """Resposta inesperada o error de xarxa."""


class PedidoRicambiProNoEncontradoError(RuntimeError):
    """El número de pedido no existeix a RicambiPro."""


# --- Credencials / sessió ---------------------------------------------------

def _cred_path() -> Path:
    return appdata_dir() / "cred_ricambipro.json"


def _session_path() -> Path:
    return appdata_dir() / "ricambipro_session.json"


def cargar_credenciales() -> tuple[str, str, str]:
    """(username, password, phpsessid_forçat_o_buit)"""
    data = leer_json(_cred_path())
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "").strip()
    phpsessid = str(data.get("phpsessid") or "").strip()
    if not (username and password):
        raise SinCredencialesRicambiProError(
            f"Faltan credenciales de RicambiPro en {_cred_path()} — "
            "ejecuta set_Credenciales_Ricambipro.bat.")
    return username, password, phpsessid


def make_client(timeout: float = _TIMEOUT) -> httpx.Client:
    """httpx.Client sense curl-cffi (no Cloudflare a RicambiPro).
    follow_redirects=True per defecte — el POST tracking segueix la 302 → pàgina d'èxit.
    Per al login (cal capturar la 302) s'usa follow_redirects=False per petició.
    """
    return httpx.Client(timeout=timeout, follow_redirects=True)


# --- Dataclasses ------------------------------------------------------------

@dataclass
class PedidoRicambiPro:
    id_doc: int    # "id" del DataTables — per al POST action=tracking
    number: int    # "number" — codi de pedido (coincideix amb search de VO)
    is_paid: bool
    is_accepted: bool
    is_shipped: bool
    is_cancelled: bool

    @property
    def is_pendent(self) -> bool:
        return (self.is_paid and self.is_accepted
                and not self.is_shipped and not self.is_cancelled)


# --- Sessió -----------------------------------------------------------------

class SesionRicambiPro:
    """Cookie PHPSESSID amb caché en disc, validació i re-login automàtic."""

    def __init__(self) -> None:
        self._username, self._password, phpsessid_forcat = cargar_credenciales()
        self._phpsessid: str = phpsessid_forcat
        self._validated: bool = False

    def _cargar_cache(self) -> str:
        return str(leer_json(_session_path()).get("phpsessid") or "").strip()

    def _guardar_cache(self, phpsessid: str) -> None:
        try:
            _session_path().write_text(
                json.dumps({"phpsessid": phpsessid}), encoding="utf-8")
        except OSError:
            pass

    def _set_cookie(self, cli: httpx.Client) -> None:
        if not self._phpsessid:
            return
        try:
            cli.cookies.set("PHPSESSID", self._phpsessid,
                            domain="gestionale-ricambipro.it")
        except Exception:  # noqa: BLE001
            pass

    def _validar_sessio(self, cli: httpx.Client) -> bool:
        if not self._phpsessid:
            return False
        try:
            r = cli.get(
                _PANNELLO_URL,
                params={"m": "index", "v": "index", "action": "fetch",
                        "draw": "1", "start": "0", "length": "1",
                        "search[value]": ""},
                headers={**_HEADERS_BASE, "X-Requested-With": "XMLHttpRequest"},
                follow_redirects=False,
                timeout=_TIMEOUT)
            data = r.json()
            return "data" in data
        except Exception:  # noqa: BLE001
            return False

    def _login(self, cli: httpx.Client) -> str:
        try:
            r = cli.post(
                _PANNELLO_URL,
                data={
                    "username": self._username,
                    "password": self._password,
                    "m": "index", "v": "login", "t": "a",
                    "action": "login", "redirect_to": "/pannello/",
                },
                headers={
                    **_HEADERS_BASE,
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Referer": f"{BASE}/pannello/",
                    "Origin": BASE,
                },
                follow_redirects=False,
                timeout=_TIMEOUT)
        except httpx.HTTPError as e:
            raise RicambiProLoginError(
                f"RicambiPro: error de xarxa al login: {e}") from e

        if r.status_code != 302:
            raise RicambiProLoginError(
                f"RicambiPro: login fallat (status={r.status_code}, "
                f"s'esperava 302): {r.text[:200]!r}")

        sessid = (r.cookies.get("PHPSESSID")
                  or cli.cookies.get("PHPSESSID")
                  or "")
        if not sessid:
            raise RicambiProLoginError(
                "RicambiPro: login OK (302) però no s'ha rebut PHPSESSID.")
        return sessid

    def cookie(self, cli: httpx.Client) -> str:
        """Retorna un PHPSESSID vàlid. Re-loga si cal."""
        if self._phpsessid and self._validated:
            return self._phpsessid
        if self._phpsessid:
            self._set_cookie(cli)
            if self._validar_sessio(cli):
                self._validated = True
                return self._phpsessid
        cached = self._cargar_cache()
        if cached:
            self._phpsessid = cached
            self._set_cookie(cli)
            if self._validar_sessio(cli):
                self._validated = True
                return self._phpsessid
        self._phpsessid = self._login(cli)
        self._guardar_cache(self._phpsessid)
        self._set_cookie(cli)
        self._validated = True
        return self._phpsessid


# --- Helpers internals ------------------------------------------------------

def _parse_row(row: dict) -> PedidoRicambiPro:
    status = row.get("status") or {}
    return PedidoRicambiPro(
        id_doc=int(row.get("id") or 0),
        number=int(row.get("number") or 0),
        is_paid=bool(status.get("isPaid")),
        is_accepted=bool(status.get("isAccepted")),
        is_shipped=bool(status.get("isShipped")),
        is_cancelled=bool(status.get("isCancelled")),
    )


def _fetch_raw(sesion: SesionRicambiPro, cli: httpx.Client,
               search: str, start: int = 0, length: int = 50) -> dict:
    sesion.cookie(cli)
    params = {
        "m": "index", "v": "index", "action": "fetch",
        "draw": "1", "start": str(start), "length": str(length),
        "search[value]": search,
    }
    try:
        r = cli.get(
            _PANNELLO_URL, params=params,
            headers={**_HEADERS_BASE, "X-Requested-With": "XMLHttpRequest"},
            follow_redirects=False,
            timeout=_TIMEOUT)
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise RicambiProError(
            f"RicambiPro: error al fetch DataTables: {e}") from e


# --- Operacions -------------------------------------------------------------

def buscar_pedido(sesion: SesionRicambiPro, cli: httpx.Client,
                  numero_str: str) -> PedidoRicambiPro:
    """Cerca per número de pedido exacte. Lança PedidoRicambiProNoEncontradoError
    si no existeix. Filtra en local per number exacte (defensa si DataTables no filtra)."""
    try:
        numero = int(numero_str)
    except ValueError as e:
        raise PedidoRicambiProNoEncontradoError(
            f"Número de pedido RicambiPro invàlid: {numero_str!r}") from e

    data = _fetch_raw(sesion, cli, search=numero_str, start=0, length=10)
    rows = data.get("data") or []
    for row in rows:
        p = _parse_row(row)
        if p.number == numero:
            return p
    raise PedidoRicambiProNoEncontradoError(
        f"El pedido {numero} no s'ha trobat a RicambiPro.")


def listar_pedidos_pendents(sesion: SesionRicambiPro, cli: httpx.Client,
                             page_size: int = 50) -> list[PedidoRicambiPro]:
    """Retorna tots els pedidos amb is_pendent=True, paginant via DataTables."""
    sesion.cookie(cli)
    result: list[PedidoRicambiPro] = []
    start = 0
    total: int | None = None

    while True:
        data = _fetch_raw(sesion, cli, search="", start=start, length=page_size)
        rows = data.get("data") or []
        if total is None:
            total = int(data.get("recordsFiltered") or 0)
        for row in rows:
            p = _parse_row(row)
            if p.is_pendent:
                result.append(p)
        start += len(rows)
        if not rows or start >= total:
            break

    return result


def marcar_enviado(sesion: SesionRicambiPro, cli: httpx.Client,
                   id_doc: int, courier_id: int, tracking_number: str,
                   *, dry_run: bool = False) -> None:
    """POST action=tracking. Èxit = resposta conté el text de toastr.success."""
    if dry_run:
        print(f"[--dry-run] POST {_PANNELLO_URL}")
        print(f"  action=tracking  d={id_doc}  courierId={courier_id}"
              f"  trackingNumber={tracking_number}")
        return

    sesion.cookie(cli)
    try:
        r = cli.post(
            _PANNELLO_URL,
            data={
                "courierId": str(courier_id),
                "trackingNumber": tracking_number,
                "d": str(id_doc),
                "m": "documents",
                "v": "edit",
                "isAjax": "0",
                "action": "tracking",
            },
            headers={
                **_HEADERS_BASE,
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": f"{BASE}/pannello/index.php?m=documents&v=edit&d={id_doc}",
                "Origin": BASE,
            },
            timeout=_TIMEOUT)
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise RicambiProError(
            f"RicambiPro: error de xarxa al marcar enviament (d={id_doc}): {e}") from e

    if _SUCCESS_TEXT not in r.text:
        raise RicambiProError(
            f"RicambiPro: resposta inesperada al marcar enviament (d={id_doc}): "
            f"{r.text[:300]!r}")
