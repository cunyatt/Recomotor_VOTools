"""Preguntas de B-Parts «¿está listo para ser recogido el pedido?». Sin interfaz.

Reglas del usuario (04/11/2026), según el estado del pedido en Almacén:

- Recogido → «ya ha sido recogido y el manifiesto está subido».
- Cancelado → no se contesta nada.
- Cualquier otro (también Completado) → «pendiente de recogida; subiremos el
  manifiesto cuando lo recojan».
- Pendiente de descarga o Descargado → además, mensaje al grupo de Telegram
  del almacén para que lo preparen lo antes posible.

``clasificar_recogidas`` solo LEE (Gmail, Almacén, VO, ERP).
``procesar_recogidas`` ENVÍA (Telegram, respuesta en el hilo, marcar como
leído) y exige ``confirmado=True``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx

import src.crm.vo_client as vc
import src.marketplaces.almacen.client as al
import src.marketplaces.erp.client as erp
import src.mensajeria.telegram as tg
from src.correo import cancelaciones as cx
from recomotor_conectors.correo import gmail
from vo_tools.cancelaciones import service as cancel
from vo_tools.consultas_almacen.service import texto_mensaje
from vo_tools.lote import (
    ESTADO_ERROR,
    ESTADO_OK,
    ESTADO_SIMULADO,
    Progreso,
    Resultado,
    exigir_confirmacion,
)
from vo_tools.lote import avisar as _avisar

MODO_PENDIENTE = "pendiente"        # contestar «pendiente de recogida»
MODO_PREPARAR = "preparar"          # lo mismo + Telegram «preparar cuanto antes»
MODO_RECOGIDO = "recogido"          # contestar «ya recogido»
MODO_NO_CONTESTAR = "no_contestar"  # cancelado
MODO_REVISAR = "revisar"
MODO_FALLO = "fallo"

MODOS_PROCESABLES = (MODO_PENDIENTE, MODO_PREPARAR, MODO_RECOGIDO)
_ESTADOS_PREPARAR = (al.ESTADO_PENDIENTE_DESCARGA, al.ESTADO_DESCARGADO)


@dataclass
class ClasifRecogida:
    correo: cx.CorreoCancelacion
    mode: str = MODO_REVISAR
    almacen_estado: str = ""
    piezas: list[erp.PiezaErp] = field(default_factory=list)
    aviso: str = ""
    error: str = ""

    @property
    def clave(self) -> str:
        return f"recogida:{self.correo.pedido or self.correo.gmail_id}"


def modo_por_estado(estado_id: int) -> str:
    if estado_id == cancel.ESTADO_RECOGIDO:
        return MODO_RECOGIDO
    if estado_id == al.ESTADO_CANCELADO:
        return MODO_NO_CONTESTAR
    if estado_id in _ESTADOS_PREPARAR:
        return MODO_PREPARAR
    return MODO_PENDIENTE


def _piezas(sesion, cli, c: cx.CorreoCancelacion) -> list[erp.PiezaErp]:
    """Piezas de la venta de VO, con su ubicación del ERP (para el almacén)."""
    ventas = cancel._ventas(sesion, cli, c)
    return cancel.piezas_erp(sesion, cli, ventas[0]) if len(ventas) == 1 else []


def _clasificar_uno(sesion, cli, c: cx.CorreoCancelacion) -> ClasifRecogida:
    r = ClasifRecogida(c)
    if not c.pedido:
        r.aviso = "No se ha encontrado el número de pedido en el correo."
        return r
    estados = al.buscar_estados_almacen(sesion, cli, c.pedido)
    if not estados:
        r.aviso = "No está en Almacén."
        return r
    e = max(estados, key=lambda x: x.updated_at)
    r.almacen_estado = e.estado_nombre
    r.mode = modo_por_estado(e.estado_id)
    if r.mode == MODO_PREPARAR:
        r.piezas = _piezas(sesion, cli, c)
    return r


def clasificar_recogidas(progreso: Progreso = None) -> list[ClasifRecogida]:
    sg = gmail.SesionGmail()
    sesion = vc.SesionVO()
    with httpx.Client(timeout=60.0) as cli:
        correos = cancel.leer_correos(sg, cli, progreso, recogidas=True)
        salida = []
        for i, c in enumerate(correos, 1):
            _avisar(progreso, f"Comprobando B-Parts {c.pedido} ({i}/{len(correos)})…")
            try:
                salida.append(_clasificar_uno(sesion, cli, c))
            except (vc.AuthVOError, vc.SinCredencialesVOError):
                raise
            except Exception as e:  # noqa: BLE001 — un fallo no tapa los demás
                salida.append(ClasifRecogida(c, mode=MODO_FALLO, error=str(e)))
    return salida


def es_procesable(c: ClasifRecogida) -> bool:
    return c.mode in MODOS_PROCESABLES


def texto_respuesta(c: ClasifRecogida) -> str:
    if c.mode == MODO_RECOGIDO:
        return cx.TEXTO_RECOGIDO
    if c.mode == MODO_PREPARAR:  # aún sin descargar/preparar en Almacén
        return cx.TEXTO_PREPARANDO
    return cx.TEXTO_PENDIENTE_RECOGIDA


def texto_telegram(c: ClasifRecogida) -> str:
    cabecera = (f"PREPARAR LO ANTES POSIBLE: B-Parts pregunta por el pedido "
                f"{c.correo.pedido}.")
    if not c.piezas:
        return cabecera
    consulta = "Preparar lo antes posible (B-Parts pregunta si está listo)."
    return cabecera + "\n\n" + "\n\n".join(texto_mensaje(p, consulta) for p in c.piezas)


def _acciones(c: ClasifRecogida) -> str:
    contestar = {MODO_RECOGIDO: "contestar «ya recogido»",
                 MODO_PREPARAR: "contestar «estamos preparando el pedido»"}
    pasos = ["avisar al almacén por Telegram"] if c.mode == MODO_PREPARAR else []
    pasos += [contestar.get(c.mode, "contestar «pendiente de recogida»"),
              "marcar el correo como leído"]
    return ", ".join(pasos)


def procesar_recogidas(elegidos, *, confirmado: bool, dry_run: bool,
                       progreso: Progreso = None) -> list[Resultado]:
    exigir_confirmacion("Gmail", confirmado=confirmado, dry_run=dry_run)
    elegidos = [c for c in elegidos if es_procesable(c)]
    if dry_run:
        return [Resultado(c.clave, ESTADO_SIMULADO, f"Se haría: {_acciones(c)}.")
                for c in elegidos]
    resultados = []
    sg = gmail.SesionGmail()
    telegram = (tg.cargar_credenciales() if any(c.mode == MODO_PREPARAR for c in elegidos)
                else None)
    with httpx.Client(timeout=60.0) as cli:
        firma = sg.firma(cli)
        for i, c in enumerate(elegidos, 1):
            _avisar(progreso, f"B-Parts {c.correo.pedido} ({i}/{len(elegidos)})…")
            hecho: list[str] = []
            try:
                if cancel.ya_contestado(sg, cli, c.correo):
                    # Contestado antes (a mano o en otra vuelta): no se repite nada.
                    sg.marcar_leido(cli, c.correo.gmail_id)
                    resultados.append(Resultado(
                        c.clave, ESTADO_OK, "Ya estaba contestado: solo marcado como leído"))
                    continue
                if c.mode == MODO_PREPARAR:
                    tg.enviar_mensaje(cli, *telegram, texto_telegram(c))
                    hecho.append("avisado el almacén")
                sg.enviar(cli, cx.respuesta(c.correo, texto_respuesta(c), firma),
                          c.correo.thread_id)
                hecho.append("contestado")
                sg.marcar_leido(cli, c.correo.gmail_id)
                hecho.append("marcado como leído")
                resultados.append(Resultado(c.clave, ESTADO_OK, ", ".join(hecho).capitalize()))
            except Exception as e:  # noqa: BLE001 — se informa de lo que ya se hizo
                ya = f" (ya hecho: {', '.join(hecho)})" if hecho else ""
                resultados.append(Resultado(c.clave, ESTADO_ERROR, f"{e}{ya}"))
    return resultados
