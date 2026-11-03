"""Client Ovoko (api.rrr.lt) — pujada de factures de reemborsament
(credit invoices) per a devolucions detectades a VentaOnline.

Auth: username/password/user_token enviats a CADA petició com a camps
del form-data (NO login, NO token de sessió propi) — confirmat per la
documentació oficial (https://api.rrr.lt/docs/, secció "Introduction":
totes les peticions són POST amb aquests 3 camps obligatoris + resposta
JSON amb "status_code").

Credencials: %APPDATA%\\RecomotorAHK\\cred_ovoko.json
  {"username": "...", "password": "...", "user_token": "..."}

Endpoints confirmats (documentació oficial, 29/09/2026):

    POST https://api.rrr.lt/get/order_returns
      Form-data: username, password, user_token
      Query string (!): date_from? (Y-m-d), date_to? (Y-m-d), page?
      — confirmat real (captura directa, 29/09/2026): com a form-data el
      servidor els IGNORA en silenci (sense error, sense metadada de
      paginació a la resposta) i sempre torna els mateixos ~30 primers
      registres. Cal enviar-los a la query string de la URL.
      Resposta: {"list": [[...]], "msg": "OK", "status_code": "R200"}
      "list" és una llista de LLISTES (confirmat real 29/09/2026), no
      d'objectes directament — es tolera també el cas pla per si canvia.
      Cada order_return: id, status, ..., order_return_items[] (amb
      order_id, part_id, ...), refunds[] (amb invoice: null fins que es
      puja una factura de crèdit, després {number, download_url}). NO hi
      ha filtre de status ni d'invoice a la petició — es filtra en
      client: com a mínim un refund amb invoice IS NULL (si tots els
      refunds ja tenen invoice, el return se salta del tot — mai cal
      mostrar-lo ni consultar VO per ell). NO es filtra per l'`status`
      de l'order_return — confirmat real (captura HTML backoffice,
      29/09/2026) que la pestanya "Necesita factura" inclou returns amb
      qualsevol status (NEW, RESOLVED_PARTIALLY_REFUNDED,
      RESOLVED_REFUNDED, etc.), no només "Returned".

    POST https://api.rrr.lt/crm/importInvoice
      multipart/form-data: username, password, user_token, order_id,
      invoice_number, is_credit_invoice (1/0), file (PDF)
      Resposta: {"msg": "OK", "status_code": "R200"}
      "Only one invoice per order is allowed. Multiple credit invoices
      are allowed." (doc oficial) — per això aquest mòdul sempre puja
      amb is_credit_invoice=1 (mai factures normals, només reemborsaments).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import httpx

from src.lib.credencials import appdata_dir, leer_json

BASE = "https://api.rrr.lt"
_TIMEOUT = 40.0


class SinCredencialesOvokoError(RuntimeError):
    """Falta %APPDATA%\\RecomotorAHK\\cred_ovoko.json."""


class OvokoError(RuntimeError):
    """Resposta inesperada o error de xarxa d'Ovoko."""


def _cred_path() -> Path:
    return appdata_dir() / "cred_ovoko.json"


def cargar_credenciales() -> tuple[str, str, str]:
    """(username, password, user_token)."""
    data = leer_json(_cred_path())
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "").strip()
    user_token = str(data.get("user_token") or "").strip()
    if not (username and password and user_token):
        raise SinCredencialesOvokoError(
            f"Faltan credenciales de Ovoko en {_cred_path()} — "
            "ejecuta set_Credenciales_Ovoko.bat.")
    return username, password, user_token


def make_client(timeout: float = _TIMEOUT) -> httpx.Client:
    return httpx.Client(timeout=timeout)


def _auth_fields() -> dict[str, str]:
    username, password, user_token = cargar_credenciales()
    return {"username": username, "password": password, "user_token": user_token}


@dataclass
class DevolucionOvoko:
    """Una devolució (order return) d'Ovoko amb com a mínim un refund
    sense factura de crèdit encara (invoice IS NULL), sigui quin sigui
    l'`status` general del return."""
    return_id: str
    order_id: str


def _extraer_order_id(order_return: dict) -> str | None:
    """order_id ve dins order_return_items[], no al nivell arrel. Si els
    items d'un mateix return no comparteixen order_id, es considera
    ambigu i no es dona per bo cap (mai es tria a l'atzar)."""
    items = order_return.get("order_return_items") or []
    ids = {str(it.get("order_id") or "").strip()
           for it in items if isinstance(it, dict) and it.get("order_id")}
    if len(ids) == 1:
        return next(iter(ids))
    return None


def _te_refund_sense_factura(order_return: dict) -> bool:
    """True si com a mínim un refund d'aquest order_return encara té
    invoice IS NULL — cal seguir-lo. Senyal real d'Ovoko: refunds[].invoice
    passa de null a {number, download_url} un cop pujada la factura de
    crèdit (confirmat real 29/09/2026). Un return sense cap refund
    (encara no processat per Ovoko) es descarta — no hi ha res a
    inspeccionar. El contingut de invoice.number no es fa servir mai
    (l'usuari ha vist valors duplicats/bruts) — només es mira null/no-null."""
    refunds = order_return.get("refunds") or []
    return any(isinstance(r, dict) and not r.get("invoice") for r in refunds)


_MAX_PAGINES = 500  # salvaguarda — mai s'espera arribar-hi, evita bucle infinit


def _fetch_pagina(cli: httpx.Client, page: int, date_from: str | None,
                   date_to: str | None) -> list[dict]:
    """GET/POST d'una única pàgina d'/get/order_returns. Retorna els
    order_return crus (ja aplanats — veure nota de "list" a la
    docstring del mòdul), sense filtrar per status.

    Bug real confirmat (29/09/2026, captura directa): 'page', 'date_from'
    i 'date_to' com a camps de form-data són IGNORATS pel servidor —
    tornava sempre els mateixos 30 primers registres per molt que
    canviés page/date_to. Calen com a QUERY STRING de la URL (auth
    (username/password/user_token) es queda al form-data com sempre).
    Amb page a la query string: 579 return_id únics totals (coincideix
    exacte amb el "Todo: 579" del backoffice), 344 amb refund pendent."""
    params = {"page": str(page)}
    if date_from:
        params["date_from"] = date_from
    if date_to:
        params["date_to"] = date_to
    try:
        r = cli.post(f"{BASE}/get/order_returns", params=params,
                     data=_auth_fields(), timeout=_TIMEOUT)
        r.raise_for_status()
        cos = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise OvokoError(f"Ovoko: error consultant order_returns (page={page}): {e}") from e

    if not isinstance(cos, dict) or cos.get("status_code") != "R200":
        raise OvokoError(f"Ovoko: resposta inesperada a order_returns (page={page}): {cos!r}")

    crus: list[dict] = []
    for entrada in cos.get("list") or []:
        # Confirmat real (29/09/2026): "list" és una llista de LLISTES
        # (cada entrada és [{...order_return...}]), no d'objectes
        # directament — es tolera també el cas pla per si mai canvia.
        candidats = entrada if isinstance(entrada, list) else [entrada]
        crus.extend(c for c in candidats if isinstance(c, dict))
    return crus


def listar_devoluciones_pendientes(cli: httpx.Client, *,
                                    date_from: str | None = None,
                                    date_to: str | None = None) -> list[DevolucionOvoko]:
    """POST /get/order_returns — pagina TOTES les pàgines (confirmat real
    30/09/2026: sense paginar només es veien 28 devolucions d'un total de
    ~406 pendents a Ovoko).

    Deduplica per `return_id` i s'atura quan DUES pàgines seguides no
    aporten cap `return_id` NOU — no simplement quan són buides.
    Confirmat real (30/09/2026): l'API no torna mai pàgina buida al
    final del llistat, repeteix indefinidament l'última pàgina real —
    fiar-se només de "pàgina buida" va fer un bucle de 500 pàgines (el
    topall de seguretat) acumulant 2500 duplicats dels mateixos 5
    returns. També es va veure que UNA pàgina buida sola pot ser un
    fals negatiu puntual (page=2 buida, page=3 amb dades reals) — per
    això la condició d'aturada és "sense novetats", no "buida", i
    també calen DUES seguides.

    Bug real confirmat (01/10/2026): la "novetat" es mesurava NOMÉS amb
    returns pendents (_te_refund_sense_factura), no amb qualsevol
    return_id nou. Quan la majoria dels returns ja estan facturats
    (pocs pendents, ex. 54 de 579), és fàcil que DUES pàgines seguides
    caiguin sobre un bloc de returns ja facturats — pàgina ni buida ni
    repetida, però zero pendents — disparant l'aturada prematura abans
    d'arribar a la resta de pendents més endavant (run real: 0
    trobades quan la web en mostrava 54). Ara "novetat" es mesura amb
    QUALSEVOL return_id nou vist (pendent o no); el filtre de pendents
    s'aplica per separat només per decidir què es retorna.

    Filtra client-side: com a mínim un refund amb invoice IS NULL
    (_te_refund_sense_factura) — NO es filtra per l'`status` de
    l'order_return. Confirmat real (captura HTML del backoffice,
    29/09/2026): la pestanya "Necesita factura" (invoice_status=NEEDED)
    del backoffice inclou returns amb qualsevol `status` (NEW,
    RESOLVED_PARTIALLY_REFUNDED, RESOLVED_REFUNDED, etc.), no només
    "Returned" — el que determina "necessita factura" és el camp
    invoice_requirements/invoice del refund, no l'status general del
    return. Filtrar per status=='Returned' descartava la gran majoria
    (~397 esperats al backoffice vs només 5 trobats amb aquest filtre)."""
    per_return_id: dict[str, DevolucionOvoko] = {}
    tots_els_ids_vistos: set[str] = set()
    pagines_sense_novetat_seguides = 0
    for page in range(1, _MAX_PAGINES + 1):
        print(f"  pàgina {page}... ({len(per_return_id)} trobades fins ara)", end="\r")
        crus = _fetch_pagina(cli, page, date_from, date_to)

        hi_ha_novetat = False
        for ret in crus:
            return_id = str(ret.get("id") or "").strip()
            if not return_id:
                continue
            if return_id not in tots_els_ids_vistos:
                # Novetat = qualsevol return_id no vist encara, pendent o
                # no — un bloc de returns ja facturats no és "sense
                # novetat" si són returns que no havíem vist.
                hi_ha_novetat = True
                tots_els_ids_vistos.add(return_id)

            if not _te_refund_sense_factura(ret):
                continue
            order_id = _extraer_order_id(ret)
            if not order_id:
                continue
            if return_id in per_return_id:
                continue
            per_return_id[return_id] = DevolucionOvoko(return_id=return_id, order_id=order_id)

        if hi_ha_novetat:
            pagines_sense_novetat_seguides = 0
        else:
            pagines_sense_novetat_seguides += 1
            if pagines_sense_novetat_seguides >= 2:
                break
    print(" " * 60, end="\r")
    return list(per_return_id.values())


def importar_factura(cli: httpx.Client, order_id: str, invoice_number: str,
                      pdf_bytes: bytes, *, dry_run: bool = False) -> None:
    """POST /crm/importInvoice amb is_credit_invoice=1 (fix — aquest mòdul
    només puja factures de crèdit/reemborsament, mai factures normals)."""
    if dry_run:
        print(f"[--dry-run] POST {BASE}/crm/importInvoice")
        print(f"  order_id={order_id}  invoice_number={invoice_number}  "
              f"is_credit_invoice=1  file=({len(pdf_bytes)} bytes)")
        return

    data = {**_auth_fields(), "order_id": str(order_id),
            "invoice_number": invoice_number, "is_credit_invoice": "1"}
    files = {"file": (f"{invoice_number}.pdf", pdf_bytes, "application/pdf")}
    try:
        r = cli.post(f"{BASE}/crm/importInvoice", data=data, files=files, timeout=_TIMEOUT)
        r.raise_for_status()
        cos = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise OvokoError(
            f"Ovoko: error important factura {invoice_number} (order {order_id}): {e}") from e

    if not isinstance(cos, dict) or cos.get("status_code") != "R200":
        raise OvokoError(
            f"Ovoko: resposta inesperada important factura {invoice_number} "
            f"(order {order_id}): {cos!r}")
