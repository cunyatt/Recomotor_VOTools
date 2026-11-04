"""Client de l'ERP Prometeo (api.erp.recomotor.com), NOMÉS LECTURA.

Serveix per saber si una peça es pot vendre abans de crear res a VO.
Captura real 04/11/2026 (peces 810224 i 640023, referència 9802977380):

- Login: el mateix Keycloak que VO. El token de VO ja porta "prometeo"
  a `aud` i l'API l'accepta (provat), així que es reutilitza SesionVO.
- GET /api/piezas?page=1&search=<id>  → data.piezas.{count, rows[]}
- GET /api/piezas?page=1&ref=<ref>[&status=<estado_id>] → mateix format;
  també troba la referència a referencia2/3; 15 files per pàgina.
- estado_id: 1 MONTADA, 2 EN CONTROL DE CALIDAD, 3 DESMONTADA REVISADA,
  4 ALMACENADA, 5 RESERVADA, 6 VENDIDA, 7 DESECHADA. Només ALMACENADA es
  pot vendre (decisió de l'usuari).
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

import src.crm.vo_client as vc

BASE = "https://api.erp.recomotor.com/api"

ESTADO_ALMACENADA = 4
NOMBRES_ESTADO = {1: "Montada", 2: "En control de calidad", 3: "Desmontada revisada",
                  4: "Almacenada", 5: "Reservada", 6: "Vendida", 7: "Desechada"}


class ErpError(RuntimeError):
    pass


@dataclass(frozen=True)
class PiezaErp:
    id: int
    id_referencia_plataforma: str
    estado_id: int
    referencia: str
    nombre: str = ""
    precio_venta: str = ""
    ubicacion: str = ""

    @property
    def almacenada(self) -> bool:
        return self.estado_id == ESTADO_ALMACENADA

    @property
    def estado(self) -> str:
        return NOMBRES_ESTADO.get(self.estado_id, f"estado {self.estado_id}")


def _pieza(row: dict) -> PiezaErp:
    return PiezaErp(
        id=int(row["id"]),
        id_referencia_plataforma=str(row.get("id_referencia_plataforma") or ""),
        estado_id=int(row.get("estado_id") or 0),
        referencia=str(row.get("referencia") or ""),
        nombre=str(row.get("nombre") or ""),
        precio_venta=str(row.get("precio_venta") or ""),
        ubicacion=str(row.get("ubicacion_string") or ""))


def _get(sesion: vc.SesionVO, cli: httpx.Client, params: dict) -> list[PiezaErp]:
    for intento in range(2):
        try:
            r = cli.get(f"{BASE}/piezas", params=params,
                        headers={"Authorization": f"Bearer {sesion.token(cli)}",
                                 "Accept": "application/json"})
        except httpx.HTTPError as e:
            raise ErpError(f"ERP: error de xarxa: {e}") from e
        if r.status_code == 401 and intento == 0:
            sesion.invalidar_token()
            continue
        if r.status_code != 200:
            raise ErpError(f"ERP: HTTP {r.status_code} buscant {params}")
        try:
            rows = r.json()["data"]["piezas"]["rows"]
        except (ValueError, KeyError, TypeError) as e:
            raise ErpError(f"ERP: resposta inesperada: {r.text[:200]!r}") from e
        return [_pieza(x) for x in rows]
    raise ErpError("ERP: token rebutjat")


def buscar_por_id(sesion: vc.SesionVO, cli: httpx.Client, id_plataforma: str) -> PiezaErp | None:
    """La peça amb aquest id de plataforma exacte (la cerca és per text)."""
    for p in _get(sesion, cli, {"page": 1, "search": str(id_plataforma)}):
        if p.id_referencia_plataforma == str(id_plataforma):
            return p
    return None


def alternativas_almacenadas(sesion: vc.SesionVO, cli: httpx.Client, referencia: str,
                             excluir: str = "") -> list[PiezaErp]:
    """Peces ALMACENADA amb la mateixa referència (primera pàgina; amb una
    n'hi ha prou: l'usuari tria «una qualsevol»)."""
    if not referencia.strip():
        return []
    filas = _get(sesion, cli, {"page": 1, "ref": referencia.strip(),
                               "status": ESTADO_ALMACENADA})
    return [p for p in filas if p.almacenada and p.id_referencia_plataforma != str(excluir)]
