"""Presupuesto de VO de cada pedido, para enseñarlo y abrirlo en el navegador.

Solo lectura: ``/ventas?search=<pedido>`` (la misma búsqueda que usan los
flujos) y de la venta se coge ``presupuesto.numero`` (``PVO-…``) y su id.
La web lo abre en ``ventaonline.recomotor.com/presupuesto/<id>`` (enlace
real del usuario, 04/11/2026: pedido EP14957173237 → presupuesto 89939).

Se guarda en memoria lo ya encontrado para no repetir la búsqueda cada vez
que se repinta una tabla.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

import httpx

import src.crm.vo_client as vc

URL_WEB = "https://ventaonline.recomotor.com/presupuesto/{id}"


@dataclass(frozen=True)
class PresupuestoVO:
    id: int
    numero: str

    @property
    def url(self) -> str:
        return URL_WEB.format(id=self.id)


# codigo de pedido -> presupuesto (None = buscado y sin venta/presupuesto en VO)
_cache: dict[str, PresupuestoVO | None] = {}


def de_venta(venta: dict) -> PresupuestoVO | None:
    presupuesto = venta.get("presupuesto") or {}
    pid = presupuesto.get("id") or venta.get("presupuesto_id")
    numero = str(presupuesto.get("numero") or "").strip()
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    return PresupuestoVO(pid, numero or f"#{pid}")


def elegir_venta(ventas: list[dict], codigo: str) -> dict | None:
    """La búsqueda de VO es por texto: primero la venta con ese código de
    pedido exacto; si ninguna lo tiene, la primera (como hacen los flujos)."""
    for v in ventas:
        if str(v.get("codigo_pedido") or "").strip() == codigo:
            return v
    return ventas[0] if ventas else None


def conocido(codigo: str) -> tuple[bool, PresupuestoVO | None]:
    """(ya buscado, presupuesto). Para pintar sin red."""
    codigo = str(codigo).strip()
    return codigo in _cache, _cache.get(codigo)


def buscar(codigos: Iterable[str], *, sesion: vc.SesionVO | None = None,
           cli: httpx.Client | None = None,
           progreso: Callable[[str], None] | None = None) -> dict[str, PresupuestoVO | None]:
    """Busca los que falten. ``progreso`` recibe cada código según se resuelve.
    Un fallo de red en un código no para los demás (se reintentará otro día)."""
    codigos = [c for c in dict.fromkeys(str(x).strip() for x in codigos) if c]
    pendientes = [c for c in codigos if c not in _cache]
    if pendientes:
        sesion = sesion or vc.SesionVO()
        propio = cli is None
        cli = cli or httpx.Client(timeout=30)
        try:
            for codigo in pendientes:
                try:
                    venta = elegir_venta(vc.lista_desde_respuesta(
                        vc.buscar_ventas_por_pedido(sesion, cli, codigo)), codigo)
                except Exception:  # noqa: BLE001 — sin presupuesto la fila sigue igual
                    continue
                _cache[codigo] = de_venta(venta) if venta else None
                if progreso is not None:
                    progreso(codigo)
        finally:
            if propio:
                cli.close()
    return {c: _cache.get(c) for c in codigos}


def olvidar() -> None:
    _cache.clear()
