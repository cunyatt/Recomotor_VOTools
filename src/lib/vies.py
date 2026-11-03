"""Validació de NIF-IVA intracomunitari al VIES (Comissió Europea).

    GET https://ec.europa.eu/taxation_customs/vies/rest-api/ms/{pais}/vat/{numero}
    -> {"isValid": true|false, "userError": "VALID"|..., "vatNumber": ..., ...}

`validar` només dona OK si la resposta és 200 amb `isValid` exactament `true`.
Qualsevol altra cosa (isValid fals, error HTTP, VIES caigut) és "no verificat":
el cridant NO ha de tractar el client com a intracomunitari.
"""
from __future__ import annotations

import re
import time

import httpx

VIES_URL = "https://ec.europa.eu/taxation_customs/vies/rest-api/ms/{pais}/vat/{numero}"
_TIMEOUT = 20.0
_REINTENTOS = 3

# ISO 3166 -> prefix de NIF-IVA quan difereixen (Grècia)
_PREFIJO_VIES = {"GR": "EL"}


class ViesError(RuntimeError):
    """No s'ha pogut consultar o interpretar el VIES."""


def separar_vat(cif: str, pais_codigo: str = "") -> tuple[str, str]:
    """(país, número) a partir del CIF del CRM ("PT212676202") i, si no porta
    prefix de país, del codi ISO del país de facturació."""
    c = re.sub(r"[\s.\-]", "", (cif or "").upper())
    if not c:
        raise ViesError("el client no té CIF")
    if len(c) > 2 and c[:2].isalpha():
        return c[:2], c[2:]
    pais = (pais_codigo or "").upper()
    if not pais:
        raise ViesError(f"el CIF {c!r} no porta prefix de país i no hi ha país de facturació")
    return _PREFIJO_VIES.get(pais, pais), c


def consultar(pais: str, numero: str) -> dict:
    url = VIES_URL.format(pais=pais, numero=numero)
    err = ""
    for intento in range(_REINTENTOS):
        try:
            r = httpx.get(url, headers={"Accept": "application/json"}, timeout=_TIMEOUT)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, dict):
                    return data
                err = f"resposta inesperada: {str(data)[:200]}"
            else:
                err = f"HTTP {r.status_code}: {r.text[:200]}"
        except (httpx.HTTPError, ValueError) as e:
            err = str(e)
        if intento < _REINTENTOS - 1:
            time.sleep(2 * (intento + 1))
    raise ViesError(f"VIES no disponible per a {pais}{numero}: {err}")


def validar(cif: str, pais_codigo: str = "") -> tuple[bool, str]:
    """(és vàlid, text per al log). Llença ViesError si no es pot consultar."""
    pais, numero = separar_vat(cif, pais_codigo)
    data = consultar(pais, numero)
    ok = data.get("isValid") is True
    return ok, f"VIES {pais}{numero}: isValid={data.get('isValid')} userError={data.get('userError')}"
