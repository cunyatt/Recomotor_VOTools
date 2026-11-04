"""Client Almacén (api.almacen.recomotor.com) — font de seguiment per a
Neryus/UWP a la plataforma PRO. NO és VentaOnline (VO): host i endpoints
propis, però MATEIX Keycloak i MATEIXES credencials que vo_client
(cred.json compartit) — es reutilitza `vc.SesionVO` tal qual, sense
duplicar el login ni crear cap fitxer de credencials nou.

Endpoint confirmat:

    GET https://api.almacen.recomotor.com/pedidos?page=1&status=<0|-1>&
        codigo_pedido_plataforma=<codi>
      Header: Authorization: Bearer <token Keycloak compartit amb VO>

  `status` NO és "tots" vs "cap filtre" — és una partició per estado_id,
  confirmada per l'usuari (23/09/2026):
    estado_id 1 Pendiente de Descarga  ┐
    estado_id 2 Descargado             ├─ status=0
    estado_id 3 Asignado (Paqueteria)  ┘
    estado_id 4 Completado             ┐
    estado_id 5 Recogido               ├─ status=-1
    estado_id 6 Cancelado              ┘
  Per trobar un pedido sigui quin sigui el seu estat cal consultar
  TOTES DUES particions (obtener_seguimiento_almacen prova status=-1
  primer — cobreix el cas RECOGIDO, el més freqüent — i cau a status=0
  si no el troba).

Parseig de data.pedidos.rows[0] (si count!=1 o no coincideix
codigo_pedido → avortar amb PedidoAlmacenNoEncontradoError):
  - estado.nombre / estado.id
  - piezas[].numero_seguimiento i piezas[].transportista ({id, nombre})
    — seguiment és PER PEÇA, no per pedido. Els ids de transportista
    d'Almacén són PROPIS (p.ex. 31=Fedex), diferents dels de VO — no
    es barregen amb _TRANSPORTISTA_EC ni COURIER_MAP d'altres clients.
  - numero_presupuesto (PVO-...) i piezas[].id_referencia_plataforma
    disponibles com a identificador alternatiu.

Guarda obligatòria: per defecte només es considera vàlid un pedido en estat
RECOGIDO (estado_id 5) — `obtener_seguimiento_almacen` llença
PedidoNoRecogidoError en qualsevol altre estat. UWP/Desguazon (a PRO)
passa `estados_admitidos=(RECOGIDO, COMPLETADO)` (estado_id 4, també a
status=-1; decisió de l'usuari 26/10/2026); Neryus manté només RECOGIDO.
El tracking buit/"-"
d'una peça concreta NO es valida aquí (és per peça): `pieza_por_referencia`
el retorna tal qual i és el flux qui decideix avisar.

`buscar_estados_almacen` — consulta purament informativa (Ecooparts,
Opisto, RicambiPro), sense guarda ni count==1: `codigo_pedido` coincideix
exactament amb el codi ja usat a cada marketplace (codi EP a Ecooparts,
número de pedido a Opisto/RicambiPro — confirmat 23/09/2026). A
diferència de Neryus/UWP, aquí NO és únic: RicambiPro pot tenir el mateix
`codigo_pedido` repetit a Almacén (confirmat amb el pedido 526374: dos
`id` d'Almacén diferents, un CANCELADO i un RECOGIDO) — la funció mai
llença per ambigüitat, retorna totes les coincidències trobades.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from urllib.parse import quote

import httpx

import src.crm.vo_client as vc

BASE = "https://api.almacen.recomotor.com"
_TIMEOUT = 40.0

ESTAT_RECOGIDO = "RECOGIDO"
ESTAT_COMPLETADO = "COMPLETADO"  # estado_id 4 — també a la partició status=-1


class AlmacenError(RuntimeError):
    """Resposta inesperada o error de xarxa d'Almacén."""


class PedidoAlmacenNoEncontradoError(RuntimeError):
    """El codigo_pedido_plataforma no existeix a Almacén (o hi ha count!=1)."""


class PedidoNoRecogidoError(RuntimeError):
    """El pedido existeix a Almacén però no està en cap dels estats admesos
    (per defecte només RECOGIDO)."""

    def __init__(self, codigo_pedido: str, estado_nombre: str,
                 estados_admitidos: tuple[str, ...] = (ESTAT_RECOGIDO,)) -> None:
        self.codigo_pedido = codigo_pedido
        self.estado_nombre = estado_nombre
        self.estados_admitidos = estados_admitidos
        super().__init__(
            f"Pedido {codigo_pedido}: encara no {'/'.join(estados_admitidos)} "
            f"a Almacén (estat actual: {estado_nombre!r}).")


@dataclass
class AlmacenPieza:
    id_referencia_plataforma: str
    numero_seguimiento: str
    transportista_id: int | None
    transportista_nombre: str


@dataclass
class AlmacenSeguimiento:
    codigo_pedido: str
    estado_id: int
    estado_nombre: str
    numero_presupuesto: str
    piezas: list[AlmacenPieza] = field(default_factory=list)


@dataclass
class AlmacenEstadoResumen:
    almacen_id: int
    codigo_pedido: str
    estado_id: int
    estado_nombre: str
    numero_presupuesto: str
    updated_at: str


def _headers(sesion: vc.SesionVO, cli: httpx.Client) -> dict[str, str]:
    return {"Authorization": f"Bearer {sesion.token(cli)}", "Accept": "application/json"}


def _parse_pieza(raw: dict) -> AlmacenPieza:
    transportista = raw.get("transportista") or {}
    tid = transportista.get("id") if isinstance(transportista, dict) else None
    try:
        tid = int(tid) if tid is not None else None
    except (ValueError, TypeError):
        tid = None
    return AlmacenPieza(
        id_referencia_plataforma=str(raw.get("id_referencia_plataforma") or "").strip(),
        numero_seguimiento=str(raw.get("numero_seguimiento") or "").strip(),
        transportista_id=tid,
        transportista_nombre=str(transportista.get("nombre") or "").strip()
        if isinstance(transportista, dict) else "",
    )


def _fetch_pedidos(sesion: vc.SesionVO, cli: httpx.Client,
                    codigo_pedido: str, status: int) -> tuple[int, list[dict]]:
    """GET cru d'una única partició de `status` (veure docstring del mòdul).
    Retorna (count, rows) tal com els dona l'API, sense cap filtre.
    Reintenta un cop amb token fresc si rep 401 (mateix patró que vo_client)."""
    url = (f"{BASE}/pedidos?page=1&status={status}"
           f"&codigo_pedido_plataforma={quote(str(codigo_pedido))}")
    for intento in range(2):
        try:
            r = cli.get(url, headers=_headers(sesion, cli), timeout=_TIMEOUT)
        except httpx.HTTPError as e:
            raise AlmacenError(
                f"Almacén: error de xarxa consultant {codigo_pedido} "
                f"(status={status}): {e}") from e
        if r.status_code == 401 and intento == 0:
            sesion.invalidar_token()
            continue
        try:
            r.raise_for_status()
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise AlmacenError(
                f"Almacén: resposta inesperada consultant {codigo_pedido} "
                f"(status={status}): {e}") from e
        break
    else:
        raise AlmacenError(f"Almacén: no s'ha pogut autenticar consultant {codigo_pedido}.")

    pedidos = (data.get("data") or {}).get("pedidos") or {}
    rows = pedidos.get("rows") or []
    count = pedidos.get("count")
    if count is None:
        count = len(rows)
    return count, rows


def _consultar_status(sesion: vc.SesionVO, cli: httpx.Client,
                       codigo_pedido: str, status: int) -> list[dict]:
    """Consulta una única partició de `status`, amb la guarda count==1
    (Neryus/UWP — un pedido ha de ser únic per ser vàlid). Retorna `[]`
    si aquesta partició no el conté o hi ha ambigüitat."""
    count, rows = _fetch_pedidos(sesion, cli, codigo_pedido, status)
    if count != 1 or not rows:
        return []
    return rows


def obtener_seguimiento_almacen(
        sesion: vc.SesionVO, cli: httpx.Client, codigo_pedido: str,
        estados_admitidos: tuple[str, ...] = (ESTAT_RECOGIDO,)) -> AlmacenSeguimiento:
    """Cerca `codigo_pedido` a Almacén i retorna el seu seguiment.

    Prova les dues particions de `status` (-1 primer, després 0 — veure
    docstring del mòdul) perquè cap de les dues cobreix tots els
    estado_id per si sola. Llença PedidoAlmacenNoEncontradoError si no
    es troba en cap, i PedidoNoRecogidoError si l'estat no és cap dels de
    `estados_admitidos` (nom en majúscules; per defecte només RECOGIDO —
    Neryus. UWP/Desguazon també admet COMPLETADO)."""
    rows = _consultar_status(sesion, cli, codigo_pedido, -1)
    if not rows:
        rows = _consultar_status(sesion, cli, codigo_pedido, 0)
    if not rows:
        raise PedidoAlmacenNoEncontradoError(
            f"Almacén: {codigo_pedido} no trobat (cap partició status=-1/0).")

    row = rows[0]
    if str(row.get("codigo_pedido") or "").strip() != str(codigo_pedido).strip():
        raise PedidoAlmacenNoEncontradoError(
            f"Almacén: la fila retornada no coincideix amb {codigo_pedido} "
            f"(rebut {row.get('codigo_pedido')!r}).")

    estado = row.get("estado") or {}
    estado_nombre = str(estado.get("nombre") or "").strip()
    try:
        estado_id = int(estado.get("id") or 0)
    except (ValueError, TypeError):
        estado_id = 0

    seg = AlmacenSeguimiento(
        codigo_pedido=str(codigo_pedido),
        estado_id=estado_id,
        estado_nombre=estado_nombre,
        numero_presupuesto=str(row.get("numero_presupuesto") or "").strip(),
        piezas=[_parse_pieza(p) for p in (row.get("piezas") or []) if isinstance(p, dict)],
    )

    if estado_nombre.upper() not in estados_admitidos:
        raise PedidoNoRecogidoError(str(codigo_pedido), estado_nombre, estados_admitidos)

    return seg


def _parse_resumen(row: dict) -> AlmacenEstadoResumen:
    estado = row.get("estado") or {}
    try:
        estado_id = int(estado.get("id") or 0)
    except (ValueError, TypeError):
        estado_id = 0
    try:
        almacen_id = int(row.get("id") or 0)
    except (ValueError, TypeError):
        almacen_id = 0
    return AlmacenEstadoResumen(
        almacen_id=almacen_id,
        codigo_pedido=str(row.get("codigo_pedido") or "").strip(),
        estado_id=estado_id,
        estado_nombre=str(estado.get("nombre") or "").strip(),
        numero_presupuesto=str(row.get("numero_presupuesto") or "").strip(),
        updated_at=str(row.get("updatedAt") or "").strip(),
    )


def buscar_estados_almacen(sesion: vc.SesionVO, cli: httpx.Client,
                            codigo_pedido: str) -> list[AlmacenEstadoResumen]:
    """Consulta purament informativa (Ecooparts/Opisto/RicambiPro): consulta
    les dues particions de `status` i retorna TOTES les coincidències
    trobades — mai llença per count!=1 ni per ambigüitat (a diferència
    d'`obtener_seguimiento_almacen`). Llista buida si no es troba en cap
    partició."""
    resultat: list[AlmacenEstadoResumen] = []
    for status in (-1, 0):
        _, rows = _fetch_pedidos(sesion, cli, codigo_pedido, status)
        for row in rows:
            if str(row.get("codigo_pedido") or "").strip() != str(codigo_pedido).strip():
                continue
            resultat.append(_parse_resumen(row))
    return resultat


def formatear_estados(resultats: list[AlmacenEstadoResumen]) -> str:
    """Text curt per a missatges d'error/avís. Si n'hi ha més d'un (codi
    no únic a Almacén — vist amb RicambiPro), mostra el més recent per
    `updated_at` i ho indica."""
    if not resultats:
        return "Almacén: no trobat"
    if len(resultats) == 1:
        return f"Almacén: {resultats[0].estado_nombre}"
    mes_recent = max(resultats, key=lambda r: r.updated_at)
    return (f"Almacén: {mes_recent.estado_nombre} "
            f"({len(resultats)} resultats amb aquest codi, mostrant el més recent)")


def pieza_por_referencia(seg: AlmacenSeguimiento,
                          id_referencia_plataforma: str | None) -> AlmacenPieza | None:
    """Retorna la peça que coincideix amb `id_referencia_plataforma`, o la
    primera peça si no se n'especifica cap (pedido d'una sola peça).
    No valida tracking buit — responsabilitat de qui crida."""
    if not seg.piezas:
        return None
    if id_referencia_plataforma:
        for p in seg.piezas:
            if p.id_referencia_plataforma == id_referencia_plataforma:
                return p
        return None
    return seg.piezas[0]


# --- Escriptura: descarregar / eliminar un pedido (captures reals 20/10/2026) ---
#
#   GET https://api.almacen.recomotor.com/pedidos?page=1&status=<0|-1>&
#       id_referencia_plataforma=<id>
#     -> data.pedidos.rows[]: id, origin_id (= id de la VENDA de VO),
#        codigo_pedido, presupuesto_id, estado{id,nombre}, plataforma_id, piezas[]
#   PUT https://api.almacen.recomotor.com/pedidos/{id}
#     {"user_id": <sub del token Keycloak>, "estado_id": N,
#      "isForDelete": null|false, "forceToAssign": null}
#     estado_id 2 (isForDelete null)  -> "Pedido descargado correctamente!"
#                                        (activa un procés en segon pla)
#     estado_id 6 (isForDelete false) -> "Pedido rechazado correctamente!" (eliminar)

ESTADO_PENDIENTE_DESCARGA = 1
ESTADO_DESCARGADO = 2
ESTADO_CANCELADO = 6


def user_id_de_token(token: str) -> str:
    """`sub` del JWT Keycloak: és el `user_id` que la UI d'Almacén envia al PUT."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        sub = json.loads(base64.urlsafe_b64decode(payload)).get("sub")
    except (IndexError, ValueError):
        sub = None
    if not sub:
        raise AlmacenError("Almacén: no s'ha pogut obtenir el user_id (sub) del token.")
    return str(sub)


def buscar_pedidos_por_referencia(sesion: vc.SesionVO, cli: httpx.Client,
                                   id_referencia_plataforma: str, status: int) -> list[dict]:
    """Files crues d'una partició de `status` filtrades per id_referencia_plataforma
    (cerca àmplia: el cridant ha de filtrar pel codi/origin_id)."""
    url = (f"{BASE}/pedidos?page=1&status={status}"
           f"&id_referencia_plataforma={quote(str(id_referencia_plataforma))}")
    for intento in range(2):
        try:
            r = cli.get(url, headers=_headers(sesion, cli), timeout=_TIMEOUT)
        except httpx.HTTPError as e:
            raise AlmacenError(f"Almacén: error de xarxa cercant {id_referencia_plataforma}: {e}") from e
        if r.status_code == 401 and intento == 0:
            sesion.invalidar_token()
            continue
        try:
            r.raise_for_status()
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise AlmacenError(f"Almacén: resposta inesperada cercant {id_referencia_plataforma}: {e}") from e
        return ((data.get("data") or {}).get("pedidos") or {}).get("rows") or []
    raise AlmacenError("Almacén: no s'ha pogut autenticar.")


def _cambiar_estado(sesion: vc.SesionVO, cli: httpx.Client, pedido_id: int,
                    estado_id: int, is_for_delete: bool | None) -> dict:
    body = {"user_id": user_id_de_token(sesion.token(cli)), "estado_id": estado_id,
            "isForDelete": is_for_delete, "forceToAssign": None}
    for intento in range(2):
        try:
            r = cli.put(f"{BASE}/pedidos/{pedido_id}", json=body,
                        headers=_headers(sesion, cli), timeout=_TIMEOUT)
        except httpx.HTTPError as e:
            raise AlmacenError(f"Almacén: error de xarxa canviant l'estat de {pedido_id}: {e}") from e
        if r.status_code == 401 and intento == 0:
            sesion.invalidar_token()  # 401 = no s'ha executat; reintent segur
            continue
        if r.status_code >= 400:
            raise AlmacenError(f"Almacén: PUT /pedidos/{pedido_id} HTTP {r.status_code}: {r.text[:300]}")
        try:
            data = r.json()
        except ValueError as e:
            raise AlmacenError(f"Almacén: resposta no JSON: {r.text[:300]}") from e
        pedido = data.get("pedido") or {}
        if not data.get("success") or pedido.get("estado_id") != estado_id:
            raise AlmacenError(
                f"Almacén: pedido {pedido_id} no ha quedat a estado {estado_id}: {str(data)[:300]}")
        return pedido
    raise AlmacenError("Almacén: no s'ha pogut autenticar.")


def descargar_pedido(sesion: vc.SesionVO, cli: httpx.Client, pedido_id: int) -> dict:
    return _cambiar_estado(sesion, cli, pedido_id, ESTADO_DESCARGADO, None)


def eliminar_pedido(sesion: vc.SesionVO, cli: httpx.Client, pedido_id: int) -> dict:
    return _cambiar_estado(sesion, cli, pedido_id, ESTADO_CANCELADO, False)


# --- Cancelación pedida por la plataforma (captura real 04/11/2026, RF 5054436,
# pedido 72424 en «Pendiente de descarga»):
#   «Cancelar pedido»  PUT {"estado_id": 7, "isForDelete": null}
#       -> "Pedido pendiente de cancelación correctamente!"
#   «Eliminar pedido» (pestaña Pendiente de cancelación)
#       PUT {"estado_id": 6, "isForDelete": true} -> "Pedido rechazado correctamente!"

ESTADO_PENDIENTE_CANCELACION = 7


def cancelar_pedido(sesion: vc.SesionVO, cli: httpx.Client, pedido_id: int) -> dict:
    return _cambiar_estado(sesion, cli, pedido_id, ESTADO_PENDIENTE_CANCELACION, None)


def eliminar_pendiente_cancelacion(sesion: vc.SesionVO, cli: httpx.Client,
                                   pedido_id: int) -> dict:
    return _cambiar_estado(sesion, cli, pedido_id, ESTADO_CANCELADO, True)
