"""Pedidos cancelados por correo (Ovoko, B-Parts y RecambioFácil). Sin interfaz.

``clasificar_cancelaciones`` solo LEE: Gmail (correos sin leer de cada
etiqueta), VO (venta y piezas), Almacén (estado) y ERP (ubicación).

``procesar_cancelaciones`` ESCRIBE (exige ``confirmado=True``), según el
estado del pedido en Almacén (reglas del usuario 04/11/2026):

- «Pendiente de descarga» → Almacén «Cancelar pedido» (estado 7) y
  «Eliminar pedido» (estado 6); la pieza aún no se ha tocado.
- Descargado / Asignado / Completado → Almacén «Cancelar pedido» (estado 7)
  y mensaje al grupo de Telegram del almacén para que aparten la pieza.
- Ya «Pendiente de cancelación» o «Cancelado» en Almacén → solo lo demás.
  Si el mensaje a Telegram falló después de cancelar, queda apuntado en este PC
  (``avisos_pendientes``) y se envía al volver a procesar el pedido.
- «Recogido» → no se puede anular: a B-Parts se le contesta que ya ha salido
  (Ovoko y RF: revisar a mano).
- Después, en todos: anular la venta en VO (devolución total), contestar a
  B-Parts en el hilo y marcar el correo como leído.

Capturas reales (04/11/2026, RF 5054436 / VO-2631145 / Almacén 72424) en
``src/marketplaces/almacen/client.py`` y ``src/crm/vo_pedidos.py``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import httpx

import src.crm.vo_client as vc
import src.crm.vo_pedidos as vp
import src.marketplaces.almacen.client as al
import src.marketplaces.erp.client as erp
import src.mensajeria.telegram as tg
from src.correo import cancelaciones as cx
from recomotor_conectors import credencials
from recomotor_conectors.correo import gmail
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

# Acción prevista
MODO_CANCELAR = "cancelar"                     # cancelar en Almacén + Telegram
MODO_PENDIENTE_DESCARGA = "pendiente_descarga"  # cancelar + eliminar en Almacén
MODO_EN_CANCELACION = "en_cancelacion"         # Almacén ya «pendiente de cancelación»
MODO_YA_CANCELADO = "ya_cancelado"
MODO_YA_RECOGIDO = "recogido"                  # no se puede: contestar
MODO_REVISAR = "revisar"
MODO_FALLO = "fallo"

PLATAFORMA_VO = {cx.OVOKO: 13, cx.BPARTS: 20, cx.RF: 3}
ESTADO_RECOGIDO = 5

_ESTADO_ALMACEN_MODO = {
    al.ESTADO_PENDIENTE_DESCARGA: MODO_PENDIENTE_DESCARGA,
    ESTADO_RECOGIDO: MODO_YA_RECOGIDO,
    al.ESTADO_CANCELADO: MODO_YA_CANCELADO,
    al.ESTADO_PENDIENTE_CANCELACION: MODO_EN_CANCELACION,
}


@dataclass
class ClasifCancelacion:
    correo: cx.CorreoCancelacion
    mode: str = MODO_REVISAR
    venta: str = ""                 # VO-…
    venta_cancelada: bool = False   # ya tiene devolución en VO
    venta_raw: dict | None = None
    piezas: list[tuple[str, str]] = field(default_factory=list)  # (id plataforma, nombre)
    piezas_erp: list[erp.PiezaErp] = field(default_factory=list)  # con ubicación (Telegram)
    almacen_id: int = 0
    almacen_estado: str = ""
    falta_telegram: bool = False    # cancelado antes, pero el aviso a Telegram falló
    ya_contestado: bool = False     # en el hilo ya hay una respuesta nuestra posterior
    aviso: str = ""
    error: str = ""

    @property
    def clave(self) -> str:
        return f"{self.correo.plataforma}:{self.correo.pedido or self.correo.gmail_id}"


# --- Avisos a Telegram que faltan -----------------------------------------------
# Al cancelar en Almacén el pedido pasa a «pendiente de cancelación». Si Telegram
# falla justo después, en el siguiente intento ya no se sabría que falta avisar.

_FICHERO_AVISOS = "votools_avisos_almacen_pendientes.json"


def avisos_pendientes() -> set[int]:
    """IDs de Almacén cancelados desde aquí sin avisar aún por Telegram."""
    try:
        datos = json.loads((credencials.appdata_dir() / _FICHERO_AVISOS)
                           .read_text(encoding="utf-8"))
        return {int(i) for i in datos}
    except (OSError, ValueError, TypeError):
        return set()


def _apuntar_aviso(almacen_id: int, *, pendiente: bool) -> None:
    """Si no se puede escribir no se para la cancelación."""
    ids = avisos_pendientes()
    nuevos = ids | {almacen_id} if pendiente else ids - {almacen_id}
    if nuevos == ids:
        return
    try:
        (credencials.appdata_dir() / _FICHERO_AVISOS).write_text(
            json.dumps(sorted(nuevos)), encoding="utf-8")
    except OSError:
        pass


def ya_contestado(sg: gmail.SesionGmail, cli: httpx.Client, c: cx.CorreoCancelacion) -> bool:
    """True si en el hilo hay un mensaje nuestro posterior al correo: no se
    vuelve a contestar (puede que se contestara a mano, incluso mal)."""
    if not c.thread_id:
        return False
    return any(remitente == cx.NUESTRA_CUENTA and fecha > c.fecha_interna
               for remitente, fecha in sg.remitentes_hilo(cli, c.thread_id))


def _ventas(sesion, cli, c: cx.CorreoCancelacion) -> list[dict]:
    ventas = vc.lista_desde_respuesta(vc.buscar_ventas_por_pedido(sesion, cli, c.pedido))
    ventas = [v for v in ventas if str(v.get("codigo_pedido") or "") == c.pedido]
    plataforma = PLATAFORMA_VO.get(c.plataforma)
    return [v for v in ventas if v.get("plataforma_id") == plataforma] or ventas


def piezas_erp(sesion, cli, venta: dict) -> list[erp.PiezaErp]:
    """Piezas de la venta de VO con su ubicación del ERP (para el almacén)."""
    salida = []
    for p in venta.get("piezas") or []:
        idp = str(p.get("id_referencia_plataforma") or "")
        pieza = erp.buscar_por_id(sesion, cli, idp) if idp else None
        salida.append(pieza or erp.PiezaErp(0, idp, 0, "", str(p.get("nombre") or "")))
    return salida


def avisa_telegram(c: ClasifCancelacion) -> bool:
    return c.mode == MODO_CANCELAR or c.falta_telegram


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
        r.venta, r.venta_raw = str(v.get("numero") or ""), v
        r.venta_cancelada = vc.es_venta_cancelada(v)
        r.piezas = [(str(p.get("id_referencia_plataforma") or ""), str(p.get("nombre") or ""))
                    for p in v.get("piezas") or []]
        if not r.venta_cancelada:
            try:
                vp.cuerpo_devolucion_total(v)
            except vp.VOPedidoError as e:
                r.aviso = str(e)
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
    r.falta_telegram = r.mode == MODO_EN_CANCELACION and r.almacen_id in avisos_pendientes()
    if avisa_telegram(r) and r.venta_raw:
        r.piezas_erp = piezas_erp(sesion, cli, r.venta_raw)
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
            c.fecha_interna = int(meta.get("internalDate") or 0)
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
                r = _clasificar_uno(sesion, cli, c)
                if c.plataforma == cx.BPARTS:
                    r.ya_contestado = ya_contestado(sg, cli, c)
                salida.append(r)
            except (vc.AuthVOError, vc.SinCredencialesVOError):
                raise
            except Exception as e:  # noqa: BLE001 — un fallo no tapa los demás
                salida.append(ClasifCancelacion(c, mode=MODO_FALLO, error=str(e)))
    return salida


# --- Proceso ------------------------------------------------------------------

_MODOS_CON_VENTA = (MODO_CANCELAR, MODO_PENDIENTE_DESCARGA, MODO_EN_CANCELACION,
                    MODO_YA_CANCELADO)


def es_procesable(c: ClasifCancelacion) -> bool:
    if c.mode in _MODOS_CON_VENTA:
        return c.venta_raw is not None
    # Recogido: a B-Parts se le contesta; a Ovoko/RF se les escribe a su contacto.
    return c.mode == MODO_YA_RECOGIDO and (c.correo.plataforma == cx.BPARTS
                                           or c.correo.plataforma in cx.CONTACTO)


def ya_informado(sg: gmail.SesionGmail, cli: httpx.Client, c: cx.CorreoCancelacion) -> bool:
    """¿Ya se envió el correo «Información sobre el pedido N»?"""
    asunto = cx.asunto_informacion(c.pedido)
    return sg.hay_mensajes(cli, f'in:sent subject:"{asunto}"')


def pasos(c: ClasifCancelacion) -> list[str]:
    """Lo que se hará con el pedido, en orden."""
    salida = []
    if c.mode == MODO_PENDIENTE_DESCARGA:
        salida += ["Almacén: cancelar", "Almacén: eliminar"]
    elif c.mode == MODO_CANCELAR:
        salida.append("Almacén: cancelar")
    if avisa_telegram(c):
        salida.append("Telegram: apartar la pieza")
    if c.mode in _MODOS_CON_VENTA and not c.venta_cancelada:
        salida.append(f"VO: anular {c.venta}")
    if c.correo.plataforma == cx.BPARTS:
        salida.append("ya contestado antes: no se repite" if c.ya_contestado
                      else "contestar a B-Parts")
    elif c.mode == MODO_YA_RECOGIDO and c.correo.plataforma in cx.CONTACTO:
        salida.append(f"informar a {cx.CONTACTO[c.correo.plataforma]} de que ya se recogió")
    salida.append("marcar el correo como leído")
    return salida


def texto_telegram(c: ClasifCancelacion) -> str:
    plataforma = c.correo.nombre_plataforma
    cabecera = (f"PEDIDO CANCELADO ({plataforma} {c.correo.pedido}, {c.venta}): "
                f"apartar la pieza.")
    if not c.piezas_erp:
        return cabecera
    consulta = f"Pedido cancelado por {plataforma}: apartar la pieza."
    return cabecera + "\n\n" + "\n\n".join(texto_mensaje(p, consulta) for p in c.piezas_erp)


def _procesar_uno(sesion, sg, cli, c: ClasifCancelacion, firma: str,
                  telegram: tuple[str, str] | None, hecho: list[str]) -> None:
    if c.mode in (MODO_PENDIENTE_DESCARGA, MODO_CANCELAR):
        if c.mode == MODO_CANCELAR:
            _apuntar_aviso(c.almacen_id, pendiente=True)
        al.cancelar_pedido(sesion, cli, c.almacen_id)
        hecho.append("Almacén cancelado")
        if c.mode == MODO_PENDIENTE_DESCARGA:
            al.eliminar_pendiente_cancelacion(sesion, cli, c.almacen_id)
            hecho.append("Almacén eliminado")
    if avisa_telegram(c):
        tg.enviar_mensaje(cli, *telegram, texto_telegram(c))
        _apuntar_aviso(c.almacen_id, pendiente=False)
        hecho.append("avisado el almacén")
    if c.mode in _MODOS_CON_VENTA and not c.venta_cancelada:
        devolucion = vp.anular_venta(sesion, cli, c.venta_raw)
        hecho.append(f"VO anulada (devolución {devolucion.get('id')})")
    if c.correo.plataforma == cx.BPARTS:
        # Se vuelve a mirar justo antes: alguien puede haber contestado a mano.
        if c.ya_contestado or ya_contestado(sg, cli, c.correo):
            hecho.append("ya estaba contestado (no se repite)")
        else:
            texto = cx.TEXTO_YA_RECOGIDO if c.mode == MODO_YA_RECOGIDO else cx.TEXTO_CANCELADO
            sg.enviar(cli, cx.respuesta(c.correo, texto, firma), c.correo.thread_id)
            hecho.append("contestado")
    elif c.mode == MODO_YA_RECOGIDO and c.correo.plataforma in cx.CONTACTO:
        destino = cx.CONTACTO[c.correo.plataforma]
        if ya_informado(sg, cli, c.correo):
            hecho.append("ya estaba informado (no se repite)")
        else:
            sg.enviar(cli, cx.mensaje_nuevo(destino, cx.asunto_informacion(c.correo.pedido),
                                            cx.texto_informacion_recogido(c.correo.pedido),
                                            firma))
            hecho.append(f"informado {destino}")
    sg.marcar_leido(cli, c.correo.gmail_id)
    hecho.append("correo leído")


def procesar_cancelaciones(elegidos, *, confirmado: bool, dry_run: bool,
                           progreso: Progreso = None) -> list[Resultado]:
    exigir_confirmacion("Almacén, VO y Gmail", confirmado=confirmado, dry_run=dry_run)
    elegidos = [c for c in elegidos if es_procesable(c)]
    if dry_run:
        return [Resultado(c.clave, ESTADO_SIMULADO, "Se haría: " + ", ".join(pasos(c)) + ".")
                for c in elegidos]
    resultados = []
    sesion = vc.SesionVO()
    sg = gmail.SesionGmail()
    telegram = (tg.cargar_credenciales() if any(avisa_telegram(c) for c in elegidos)
                else None)
    with httpx.Client(timeout=60.0) as cli:
        envia = any(c.correo.plataforma == cx.BPARTS or c.mode == MODO_YA_RECOGIDO
                    for c in elegidos)
        firma = sg.firma(cli) if envia else ""
        for i, c in enumerate(elegidos, 1):
            _avisar(progreso, f"{c.correo.nombre_plataforma} {c.correo.pedido} "
                              f"({i}/{len(elegidos)})…")
            hecho: list[str] = []
            try:
                _procesar_uno(sesion, sg, cli, c, firma, telegram, hecho)
                resultados.append(Resultado(c.clave, ESTADO_OK, ", ".join(hecho).capitalize()))
            except Exception as e:  # noqa: BLE001 — se informa de lo que ya se hizo
                ya = f" (ya hecho: {', '.join(hecho)})" if hecho else ""
                resultados.append(Resultado(c.clave, ESTADO_ERROR, f"{e}{ya}"))
    return resultados
