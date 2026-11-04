"""Crear pedidos de Neryus: de PRO «pendiente» a venta en VO (ver
``src/flujos/pedidos_neryus.py``). Sin interfaz.

- ``clasificar_pedidos``: solo LECTURA (PRO + ERP + VO). De paso decide con
  qué usuario de VO se crearán las ventas (``usuario_vo``).
- ``procesar_pedidos``: ESCRIBE en VO y PRO. Exige ``confirmado=True``.

Usuario de VO (``created_by``): cada compañero crea las ventas con el suyo.
Se busca el usuario de VO cuyo nombre es el nombre de pila del login
(Marc → «marc», Adonis → «adonis»). Si no hay exactamente uno, la pantalla
pide elegirlo de la lista y la elección se guarda en este PC.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

import httpx
from PySide6.QtCore import QSettings

import src.crm.vo_client as vc
import src.crm.vo_pedidos as vp
import src.flujos.pedidos_neryus as pn
import src.marketplaces.pro.client as pro
from vo_tools import APP_NOMBRE
from vo_tools.lote import (
    ESTADO_ERROR,
    ESTADO_NO_VERIFICADO,
    ESTADO_OK,
    ESTADO_SIMULADO,
    Progreso,
    Resultado,
    exigir_confirmacion,
)
from vo_tools.lote import avisar as _avisar

PlanNeryus = pn.PlanNeryus
MODOS_PROCESABLES = pn.MODOS_VENTA + (pn.MODO_NO_DISPONIBLE,)
_CLAVE_USUARIO = "neryus/vo_usuario_id"


class UsuarioVOError(RuntimeError):
    """No se sabe con qué usuario de VO crear las ventas."""


@dataclass
class EstadoUsuario:
    usuario: dict | None = None                 # {"id", "username"}
    opciones: list[dict] = field(default_factory=list)


usuario_vo = EstadoUsuario()


def _ajustes() -> QSettings:
    return QSettings("RecomotorAHK", APP_NOMBRE)


def guardar_usuario(usuario: dict) -> None:
    _ajustes().setValue(_CLAVE_USUARIO, int(usuario["id"]))
    usuario_vo.usuario = usuario


def _resolver_usuario(sesion: vc.SesionVO, cli: httpx.Client, listas: dict) -> EstadoUsuario:
    opciones = vp.usuarios_vo(listas)
    guardado = _ajustes().value(_CLAVE_USUARIO, None)
    elegido = next((u for u in opciones if guardado is not None and u["id"] == int(guardado)),
                   None)
    if elegido is None:
        cand = vp.candidatos_usuario(listas, vp.nombre_de_pila(sesion.token(cli)))
        elegido = cand[0] if len(cand) == 1 else None
    return EstadoUsuario(elegido, opciones)


def clasificar_pedidos(progreso: Progreso = None) -> list[PlanNeryus]:
    token = pro.cargar_credenciales_pro()
    sesion = vc.SesionVO()
    with httpx.Client(timeout=60.0) as cli_vo, pro.make_client() as cli_pro:
        _avisar(progreso, "Obteniendo pedidos «pendiente» en PRO…")
        filas = [f for f in pro.listar_pendientes_verificar(token, cli_pro) if f.es_neryus]
        listas = vp.listas(sesion, cli_vo)
        nuevo = _resolver_usuario(sesion, cli_vo, listas)
        usuario_vo.usuario, usuario_vo.opciones = nuevo.usuario, nuevo.opciones
        planes = []
        for i, fila in enumerate(filas, 1):
            _avisar(progreso, f"Comprobando {i}/{len(filas)} — {fila.pid} en ERP y VO")
            planes.append(pn.clasificar(sesion, cli_vo, token, cli_pro, fila))
    return planes


def pedido_procesable(p: PlanNeryus) -> bool:
    return p.modo in MODOS_PROCESABLES


def procesar_pedidos(planes: Sequence[PlanNeryus], *, confirmado: bool = False,
                     dry_run: bool = False, progreso: Progreso = None) -> list[Resultado]:
    exigir_confirmacion("VO y PRO", confirmado=confirmado, dry_run=dry_run)
    seleccion = [p for p in planes if pedido_procesable(p)]
    if dry_run:
        return [Resultado(p.pid, ESTADO_SIMULADO, _simulacion(p)) for p in seleccion]
    necesita_usuario = any(p.modo in pn.MODOS_VENTA for p in seleccion)
    if necesita_usuario and usuario_vo.usuario is None:
        raise UsuarioVOError("Elige con qué usuario de VO se crean las ventas.")

    token = pro.cargar_credenciales_pro()
    sesion = vc.SesionVO()
    resultados: list[Resultado] = []
    with httpx.Client(timeout=60.0) as cli_vo, pro.make_client() as cli_pro:
        listas = vp.listas(sesion, cli_vo) if necesita_usuario else {}
        for i, p in enumerate(seleccion, 1):
            _avisar(progreso, f"Procesando {i}/{len(seleccion)} — {p.pid}")
            if p.modo == pn.MODO_NO_DISPONIBLE:
                r = pn.marcar_no_disponible(token, cli_pro, p)
            else:
                r = pn.crear_venta(sesion, cli_vo, token, cli_pro, p, listas=listas,
                                   created_by=usuario_vo.usuario["id"])
            estado = (ESTADO_ERROR if not r.ok
                      else ESTADO_OK if r.verificado else ESTADO_NO_VERIFICADO)
            resultados.append(Resultado(p.pid, estado, r.detalle))
    return resultados


def _simulacion(p: PlanNeryus) -> str:
    if p.modo == pn.MODO_NO_DISPONIBLE:
        return "Simulación: se marcaría «Pieza no disponible» en PRO."
    return (f"Simulación: venta de {p.id_usar} a {p.precio_neto:.2f} € "
            f"({vp.total_con_iva(p.precio_neto):.2f} € con IVA) y «Disponible» en PRO.")
