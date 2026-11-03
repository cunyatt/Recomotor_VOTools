"""Escriptura al CRM VentaOnline per al flux de correcció de ventes RF.

Totes les rutes i cossos vénen de captures reals (20/10/2026):

  GET  /presupuestos?page=1&search=<id_referencia_plataforma>&responsable=-1
       -> data.presupuestos[] (cerca AMPLIA: filtrar pel resultat)
  GET  /presupuestos/{id}/duplicate          (GET amb efectes!) -> data:true
  PUT  /presupuestos/{id}  {"direccion_envio_id": N}  -> data = pressupost
  POST /piezas/{id}        (objecte peça sencer)       -> data = pressupost
  POST /ventas  {presupuesto_id, tipo_pago_id, plataforma_id, codigo_pedido}
                                                       -> data:true (sense id)
  POST /devoluciones  (rectificativa)                  -> data = devolució
"""
from __future__ import annotations

import httpx

import src.crm.vo_client as vc


class VOEscrituraError(RuntimeError):
    """Error HTTP o `success` fals en una crida al CRM."""


def _llamar(sesion: vc.SesionVO, cli: httpx.Client, metodo: str, ruta: str, *,
            params: dict | None = None, cuerpo: dict | None = None) -> dict:
    url = f"{vc.VO_BASE}{ruta}"
    r = None
    for intento in range(2):
        r = cli.request(metodo, url, params=params, json=cuerpo,
                        headers=vc._headers(sesion, cli))
        if r.status_code == 401 and intento == 0:
            sesion.invalidar_token()  # 401 = no s'ha executat; reintent segur
            continue
        break
    assert r is not None
    if r.status_code >= 400:
        raise VOEscrituraError(f"{metodo} {ruta}: HTTP {r.status_code} {r.text[:500]}")
    try:
        data = r.json()
    except ValueError as e:
        raise VOEscrituraError(f"{metodo} {ruta}: resposta no JSON: {r.text[:300]}") from e
    if not (isinstance(data, dict) and data.get("success")):
        raise VOEscrituraError(f"{metodo} {ruta}: success fals: {str(data)[:500]}")
    return data


def buscar_presupuestos(sesion: vc.SesionVO, cli: httpx.Client, search: str) -> list[dict]:
    data = _llamar(sesion, cli, "GET", "/presupuestos",
                   params={"page": 1, "search": search, "responsable": -1})
    return (data.get("data") or {}).get("presupuestos") or []


def duplicar_presupuesto(sesion: vc.SesionVO, cli: httpx.Client, presupuesto_id: int) -> None:
    _llamar(sesion, cli, "GET", f"/presupuestos/{presupuesto_id}/duplicate")


def asignar_direccion(sesion: vc.SesionVO, cli: httpx.Client,
                      presupuesto_id: int, direccion_envio_id: int) -> dict:
    return _llamar(sesion, cli, "PUT", f"/presupuestos/{presupuesto_id}",
                   cuerpo={"direccion_envio_id": direccion_envio_id})["data"]


def actualizar_pieza(sesion: vc.SesionVO, cli: httpx.Client,
                     pieza_id: int, cuerpo: dict) -> dict:
    return _llamar(sesion, cli, "POST", f"/piezas/{pieza_id}", cuerpo=cuerpo)["data"]


def crear_venta(sesion: vc.SesionVO, cli: httpx.Client, presupuesto_id: int,
                codigo_pedido: str, *, plataforma_id: int = 3, tipo_pago_id: int = 5) -> None:
    _llamar(sesion, cli, "POST", "/ventas",
            cuerpo={"presupuesto_id": presupuesto_id, "tipo_pago_id": tipo_pago_id,
                    "plataforma_id": plataforma_id, "codigo_pedido": codigo_pedido})


def crear_devolucion(sesion: vc.SesionVO, cli: httpx.Client, cuerpo: dict) -> dict:
    return _llamar(sesion, cli, "POST", "/devoluciones", cuerpo=cuerpo)["data"]
