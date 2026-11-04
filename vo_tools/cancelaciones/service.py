"""Pedidos cancelados por correo (Ovoko, B-Parts y RecambioFácil). Sin interfaz.

Fase 1 (04/11/2026), solo LECTURA: Gmail (correos sin leer de cada
etiqueta) + VO (venta y pieza del pedido) + Almacén (estado del pedido).
Decide qué habrá que hacer con cada uno, según el usuario:

- Almacén «Pendiente de descarga» → cancelar el pedido y, cuando quede
  «pendiente cancelación», eliminarlo.
- Almacén «Recogido» → no se puede anular: a B-Parts se le contesta que ya
  ha salido de nuestras instalaciones.
- Resto → confirmar la cancelación en Almacén y avisar al almacén por
  Telegram para que aparten la pieza.
- Después: contestar a B-Parts, marcar el correo como leído y anular la
  venta en VO.

Las escrituras (Almacén, VO) aún no están: faltan las capturas reales.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx

import src.crm.vo_client as vc
import src.marketplaces.almacen.client as al
from src.correo import cancelaciones as cx
from src.correo import gmail
from vo_tools.lote import Progreso
from vo_tools.lote import avisar as _avisar

# Acción prevista
MODO_CANCELAR = "cancelar"                     # confirmar en Almacén + Telegram
MODO_PENDIENTE_DESCARGA = "pendiente_descarga"  # cancelar + eliminar en Almacén
MODO_YA_RECOGIDO = "recogido"                  # no se puede: contestar
MODO_YA_CANCELADO = "ya_cancelado"
MODO_REVISAR = "revisar"
MODO_FALLO = "fallo"

PLATAFORMA_VO = {cx.OVOKO: 13, cx.BPARTS: 20, cx.RF: 3}
ESTADO_RECOGIDO = 5

_ESTADO_ALMACEN_MODO = {
    al.ESTADO_PENDIENTE_DESCARGA: MODO_PENDIENTE_DESCARGA,
    ESTADO_RECOGIDO: MODO_YA_RECOGIDO,
    al.ESTADO_CANCELADO: MODO_YA_CANCELADO,
}


@dataclass
class ClasifCancelacion:
    correo: cx.CorreoCancelacion
    mode: str = MODO_REVISAR
    venta: str = ""                 # VO-…
    venta_cancelada: bool = False
    piezas: list[tuple[str, str]] = field(default_factory=list)  # (id plataforma, nombre)
    almacen_id: int = 0
    almacen_estado: str = ""
    aviso: str = ""
    error: str = ""

    @property
    def clave(self) -> str:
        return f"{self.correo.plataforma}:{self.correo.pedido or self.correo.gmail_id}"


def _ventas(sesion, cli, c: cx.CorreoCancelacion) -> list[dict]:
    ventas = vc.lista_desde_respuesta(vc.buscar_ventas_por_pedido(sesion, cli, c.pedido))
    ventas = [v for v in ventas if str(v.get("codigo_pedido") or "") == c.pedido]
    plataforma = PLATAFORMA_VO.get(c.plataforma)
    return [v for v in ventas if v.get("plataforma_id") == plataforma] or ventas


def _clasificar_uno(sesion, cli, c: cx.CorreoCancelacion) -> ClasifCancelacion:
    r = ClasifCancelacion(c)
    if not c.pedido:
        r.aviso = "No se ha encontrado el número de pedido en el correo."
        return r
    ventas = _ventas(sesion, cli, c)
    if not ventas:
        r.aviso = "No hay ninguna venta en VO con este pedido."
    elif len(ventas) > 1:
        r.aviso = f"Hay {len(ventas)} ventas en VO con este pedido: revisar a mano."
    else:
        v = ventas[0]
        r.venta = str(v.get("numero") or "")
        r.venta_cancelada = vc.es_venta_cancelada(v)
        r.piezas = [(str(p.get("id_referencia_plataforma") or ""), str(p.get("nombre") or ""))
                    for p in v.get("piezas") or []]
    estados = al.buscar_estados_almacen(sesion, cli, c.pedido)
    if not estados:
        r.aviso = r.aviso or "No está en Almacén."
        return r
    if len(estados) > 1:
        r.aviso = r.aviso or f"Hay {len(estados)} pedidos en Almacén con este número."
    e = max(estados, key=lambda x: x.updated_at)
    r.almacen_id, r.almacen_estado = e.almacen_id, e.estado_nombre
    if not r.aviso:
        r.mode = _ESTADO_ALMACEN_MODO.get(e.estado_id, MODO_CANCELAR)
    return r


def leer_correos(sg: gmail.SesionGmail, cli: httpx.Client, progreso: Progreso = None, *,
                 recogidas: bool = False) -> list[cx.CorreoCancelacion]:
    """Correos SIN LEER de las etiquetas que son cancelaciones (o, con
    ``recogidas``, las preguntas de recogida de B-Parts)."""
    etiquetas = sg.etiquetas(cli)
    correos: list[cx.CorreoCancelacion] = []
    plataformas = {cx.BPARTS: cx.ETIQUETAS[cx.BPARTS]} if recogidas else cx.ETIQUETAS
    for plataforma, nombre in plataformas.items():
        etiqueta = gmail.buscar_etiqueta(etiquetas, nombre)
        if etiqueta is None:
            raise gmail.GmailError(f"No existe la etiqueta «{nombre}» en Gmail.")
        _avisar(progreso, f"Leyendo correos de {cx.NOMBRES[plataforma]}…")
        for m in sg.ids_mensajes(cli, etiqueta["id"]):
            raw, meta = sg.mensaje_raw(cli, m["id"])
            c = cx.analizar(plataforma, raw, gmail_id=m["id"],
                            thread_id=meta.get("threadId") or "")
            if (c.es_consulta_recogida if recogidas else c.es_cancelacion):
                correos.append(c)
    return correos


def clasificar_cancelaciones(progreso: Progreso = None) -> list[ClasifCancelacion]:
    sg = gmail.SesionGmail()
    sesion = vc.SesionVO()
    with httpx.Client(timeout=60.0) as cli:
        correos = leer_correos(sg, cli, progreso)
        salida = []
        for i, c in enumerate(correos, 1):
            _avisar(progreso,
                    f"Comprobando {c.nombre_plataforma} {c.pedido} ({i}/{len(correos)})…")
            try:
                salida.append(_clasificar_uno(sesion, cli, c))
            except (vc.AuthVOError, vc.SinCredencialesVOError):
                raise
            except Exception as e:  # noqa: BLE001 — un fallo no tapa los demás
                salida.append(ClasifCancelacion(c, mode=MODO_FALLO, error=str(e)))
    return salida


def es_procesable(c: ClasifCancelacion) -> bool:
    return False  # fase 1: aún no se escribe en ningún sitio


def procesar_cancelaciones(elegidos, *, confirmado: bool, dry_run: bool, progreso=None):
    raise NotImplementedError("Falta capturar las acciones de Almacén y VO.")
