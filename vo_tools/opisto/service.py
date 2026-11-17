"""Lógica del módulo Opisto. Sin interfaz; la pantalla lo lanza en un hilo.

Facturas
- ``clasificar_facturas``: solo LECTURA, los pedidos con Statut=Commande.
- ``subir_facturas``: por pedido, ``_subir_factura_pedido`` de la consola
  (PDF de VO → AddCommandeInvoice → AlterCommande → relectura).

Envíos
- ``clasificar_envios``: solo LECTURA, ``_clasificar_envio_opisto`` de la
  consola para cada pedido no enviado (enviar / cancelar / sin seguimiento).
- ``procesar_envios``: ``_actualizar_estado_opisto`` (estado 3 o 5).

Para preparar
- ``clasificar_para_preparar``: solo LECTURA, pestaña «Para preparar» + venta en VO.
- ``procesar_para_preparar``: AlterCommande a Preparado (con email) o Cancelado
  (subiendo antes la factura si falta).

Todo lo que escribe exige ``confirmado=True`` salvo en simulación. Igual que
en consola, Opisto no tiene log de auditoría propio.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import httpx

import src.crm.vo_client as vc
import src.flujos.marcar_enviado as me
import src.flujos.subir_factura as sf
import recomotor_conectors.marketplaces.opisto.client as oc
import recomotor_conectors.marketplaces.opisto.reembolso as rb
from src.flujos.marcar_enviado import _ClasifOpisto as ClasifEnvioOpisto
from vo_tools.lote import (
    ESTADO_ERROR,
    ESTADO_NO_VERIFICADO,
    ESTADO_OK,
    ESTADO_SIMULADO,
    Progreso,
    Resultado,
    avisar,
    exigir_confirmacion,
)

__all__ = ["ClasifEnvioOpisto", "clasificar_envios", "clasificar_facturas",
           "procesar_envios", "subir_facturas", "MODOS_ENVIO", "factura_procesable",
           "envio_procesable", "ClasifParaPreparar", "clasificar_para_preparar",
           "procesar_para_preparar", "para_preparar_procesable"]

MODOS_ENVIO = ("enviar", "cancelar")

# resultado de _subir_factura_pedido → estado de la app. «omitido» es que ya
# estaba tramitado (Statut≠Commande): no es un fallo, no se ha tocado nada.
_ESTADO_FACTURA = {
    "ok": ESTADO_OK,
    "omitido": ESTADO_OK,
    "simulado": ESTADO_SIMULADO,
    "no_verificado": ESTADO_NO_VERIFICADO,
    "fallo": ESTADO_ERROR,
}


def _casse_id(sesion_op: oc.SesionOpisto) -> int:
    return int(sesion_op.casse_id)


# --- Facturas ----------------------------------------------------------------

def factura_procesable(p: oc.PedidoLigero) -> bool:
    """Todo pedido con Statut=Commande se puede subir (cuenta como pendiente)."""
    return True


def envio_procesable(c: ClasifEnvioOpisto) -> bool:
    """Lo que la pantalla deja marcar (y cuenta como pendiente en el Inicio)."""
    return c.modo in MODOS_ENVIO


def clasificar_facturas(progreso: Progreso = None) -> list[oc.PedidoLigero]:
    sesion_op = oc.SesionOpisto()
    with httpx.Client(timeout=60.0) as cli:
        avisar(progreso, "Obteniendo pedidos con factura pendiente en Opisto…")
        return oc.listar_pedidos_pendientes(sesion_op, cli, _casse_id(sesion_op))


def subir_facturas(pedidos: Sequence[oc.PedidoLigero], *, confirmado: bool = False,
                   dry_run: bool = False, progreso: Progreso = None) -> list[Resultado]:
    exigir_confirmacion("Opisto", confirmado=confirmado, dry_run=dry_run)
    sesion_op = oc.SesionOpisto()
    casse_id = _casse_id(sesion_op)
    resultados: list[Resultado] = []
    with httpx.Client(timeout=60.0) as cli:
        for i, p in enumerate(pedidos, 1):
            avisar(progreso, f"Subiendo factura {i}/{len(pedidos)} — pedido {p.id}")
            resultado, detalle = sf._subir_factura_pedido(
                sesion_op, cli, casse_id, p.id, dry_run=dry_run, log=lambda _texto: None)
            if resultado == "omitido":
                detalle = f"Ya estaba tramitado, no se ha tocado. {detalle}"
            resultados.append(Resultado(p.id, _ESTADO_FACTURA.get(resultado, ESTADO_ERROR),
                                        detalle))
    return resultados


# --- Envíos ------------------------------------------------------------------

def clasificar_envios(progreso: Progreso = None) -> list[ClasifEnvioOpisto]:
    sesion_op = oc.SesionOpisto()
    sesion_vo = vc.SesionVO()
    casse_id = _casse_id(sesion_op)
    with httpx.Client(timeout=60.0) as cli:
        avisar(progreso, "Obteniendo pedidos de Opisto…")
        candidatos = [p for p in oc.listar_pedidos(sesion_op, cli, casse_id)
                      if p.statut_livraison != "Send"]
        resultado: list[ClasifEnvioOpisto] = []
        for i, p in enumerate(candidatos, 1):
            avisar(progreso, f"Clasificando {i}/{len(candidatos)} — pedido {p.id}")
            resultado.append(me._clasificar_envio_opisto(sesion_op, sesion_vo, cli,
                                                         casse_id, p))
    return resultado


def procesar_envios(clasifs: Sequence[ClasifEnvioOpisto], *, confirmado: bool = False,
                    dry_run: bool = False, progreso: Progreso = None) -> list[Resultado]:
    exigir_confirmacion("Opisto", confirmado=confirmado, dry_run=dry_run)
    seleccion = [c for c in clasifs if c.modo in MODOS_ENVIO]
    if dry_run:
        return [Resultado(c.pedido.id, ESTADO_SIMULADO,
                          "Simulación: se marcaría como "
                          + ("CANCELADO (5)." if c.modo == "cancelar" else "ENVIADO (3)."))
                for c in seleccion]
    resultados: list[Resultado] = []
    with httpx.Client(timeout=60.0) as cli:
        avisar(progreso, "Autenticando en la API de Opisto (opisto.pro)…")
        token = oc.auth_opisto_pro(cli)
        for i, c in enumerate(seleccion, 1):
            avisar(progreso, f"Actualizando {i}/{len(seleccion)} — pedido {c.pedido.id}")
            try:
                me._actualizar_estado_opisto(cli, token, c)
            except Exception as e:  # noqa: BLE001 — se informa y se sigue
                resultados.append(Resultado(c.pedido.id, ESTADO_ERROR, str(e)))
                continue
            resultados.append(Resultado(
                c.pedido.id, ESTADO_OK,
                "Marcado como cancelado." if c.modo == "cancelar"
                else "Marcado como enviado."))
    return resultados


# --- Para preparar → Preparado / Cancelado -----------------------------------
#
# Pestaña «Para preparar» de Opisto Connect (EtatPreparation=1). Reglas del
# usuario (04/11/2026): venta cancelada en VO → Cancelado, subiendo antes la
# factura de la venta si el pedido aún no la tiene; el resto → Preparado, con
# el email «su pedido está preparado» al cliente. Cómo se escribe: ver
# «Para preparar» en src/marketplaces/opisto/client.py (captura real).

MODO_PREPARAR = "preparar"
MODO_CANCELAR_PP = "cancelar"
MODO_REVISAR_PP = "revisar"
MODO_FALLO_PP = "fallo"
MODOS_PARA_PREPARAR = (MODO_PREPARAR, MODO_CANCELAR_PP)


@dataclass
class ClasifParaPreparar:
    pedido: oc.PedidoLigero
    modo: str
    venta: str = ""                 # VO-… de la venta del pedido
    factura_pendiente: bool = False  # Statut=Commande: hay que subir la factura
    reembolso: float | None = None   # lo cobrado, que se devuelve al cancelar
    aviso: str = ""
    error: str = ""


def para_preparar_procesable(c: ClasifParaPreparar) -> bool:
    return c.modo in MODOS_PARA_PREPARAR


def _venta_vo(sesion_vo: vc.SesionVO, cli: httpx.Client, pedido_id: str) -> dict | None:
    ventas = vc.lista_desde_respuesta(vc.buscar_ventas_por_pedido(sesion_vo, cli, pedido_id))
    return next((v for v in ventas if str(v.get("codigo_pedido")) == str(pedido_id)), None)


def clasificar_para_preparar(progreso: Progreso = None) -> list[ClasifParaPreparar]:
    """Solo LECTURA: lista «Para preparar» de Opisto y la venta de cada uno en VO."""
    sesion_op = oc.SesionOpisto()
    sesion_vo = vc.SesionVO()
    casse_id = _casse_id(sesion_op)
    with httpx.Client(timeout=60.0) as cli:
        avisar(progreso, "Obteniendo pedidos «Para preparar» de Opisto…")
        pedidos = oc.listar_para_preparar(sesion_op, cli, casse_id)
        resultado: list[ClasifParaPreparar] = []
        for i, p in enumerate(pedidos, 1):
            avisar(progreso, f"Comprobando {i}/{len(pedidos)} — pedido {p.id} en VO")
            try:
                venta = _venta_vo(sesion_vo, cli, p.id)
            except Exception as e:  # noqa: BLE001 — un pedido roto no para el resto
                resultado.append(ClasifParaPreparar(p, MODO_FALLO_PP, error=f"VO: {e}"))
                continue
            if venta is None:
                resultado.append(ClasifParaPreparar(p, MODO_REVISAR_PP,
                                                    aviso="Sin venta en VO con este pedido"))
                continue
            numero = str(venta.get("numero") or "")
            if vc.es_venta_cancelada(venta):
                pendiente = p.statut == "Commande"
                importe = _importe_a_reembolsar(sesion_op, cli, casse_id, p.id)
                aviso = ("Venta cancelada: se sube la factura y se cancela" if pendiente
                         else "Venta cancelada (factura ya subida)")
                aviso += (f"; reembolso {importe:.2f} €" if importe is not None
                          else "; reembolso: importe desconocido (a mano)")
                resultado.append(ClasifParaPreparar(p, MODO_CANCELAR_PP, numero, pendiente,
                                                    importe, aviso=aviso))
            else:
                resultado.append(ClasifParaPreparar(p, MODO_PREPARAR, numero))
    return resultado


def _importe_a_reembolsar(sesion_op: oc.SesionOpisto, cli: httpx.Client, casse_id: int,
                          pedido_id: str) -> float | None:
    """Solo lectura: lo cobrado al cliente (lo que se le devolverá al cancelar)."""
    try:
        return rb.importe_cobrado(oc.get_commande(sesion_op, cli, int(pedido_id), casse_id))
    except Exception:  # noqa: BLE001 — sin importe se avisa y se hace a mano
        return None
    finally:
        oc.liberar_commande_silencioso(sesion_op, cli, int(pedido_id))


def procesar_para_preparar(clasifs: Sequence[ClasifParaPreparar], *, confirmado: bool = False,
                           dry_run: bool = False,
                           progreso: Progreso = None) -> list[Resultado]:
    exigir_confirmacion("Opisto", confirmado=confirmado, dry_run=dry_run)
    seleccion = [c for c in clasifs if para_preparar_procesable(c)]
    if dry_run:
        return [Resultado(c.pedido.id, ESTADO_SIMULADO, _simulacion_pp(c)) for c in seleccion]
    sesion_op = oc.SesionOpisto()
    casse_id = _casse_id(sesion_op)
    resultados: list[Resultado] = []
    with httpx.Client(timeout=60.0) as cli:
        for i, c in enumerate(seleccion, 1):
            avisar(progreso, f"Actualizando {i}/{len(seleccion)} — pedido {c.pedido.id}")
            resultados.append(_procesar_uno_pp(sesion_op, cli, casse_id, c, progreso))
    return resultados


def _simulacion_pp(c: ClasifParaPreparar) -> str:
    if c.modo == MODO_CANCELAR_PP:
        reembolso = (f" y se reembolsarían {c.reembolso:.2f} € al cliente"
                     if c.reembolso is not None else "")
        return (f"Simulación: se subiría la factura, se marcaría CANCELADO{reembolso}."
                if c.factura_pendiente else f"Simulación: se marcaría CANCELADO{reembolso}.")
    return "Simulación: se marcaría PREPARADO y se avisaría al cliente por email."


def _reembolsar(sesion_op: oc.SesionOpisto, cli: httpx.Client, casse_id: int,
                c: ClasifParaPreparar, notas: list[str], progreso: Progreso) -> Resultado:
    """Pedido ya Cancelado: reembolso total «Pieza faltante» (abono + MangoPay),
    como Opisto Connect. Nunca se reintenta solo."""
    order_id = int(c.pedido.id)
    avisar(progreso, f"Reembolsando el pedido {c.pedido.id}…")
    try:
        r = rb.reembolsar_pieza_faltante(
            sesion_op, cli, order_id, casse_id,
            log=lambda paso: avisar(progreso, f"{c.pedido.id}: {paso}"))
    except rb.ReembolsoIncompletoError as e:
        hecho = ", ".join(e.hecho) or "nada"
        return Resultado(c.pedido.id, ESTADO_ERROR, "; ".join(notas + [
            f"Cancelado, pero el reembolso quedó A MEDIAS (hecho: {hecho}). Falló: {e}. "
            "Termínalo a mano en Opisto Connect; no lo repitas desde VOTools."]))
    except Exception as e:  # noqa: BLE001 — falló antes de escribir nada del reembolso
        return Resultado(c.pedido.id, ESTADO_NO_VERIFICADO, "; ".join(notas + [
            f"Cancelado. Reembolso NO hecho: {e} Hazlo a mano en Opisto Connect."]))
    finally:
        oc.liberar_commande_silencioso(sesion_op, cli, order_id)
    notas.append(f"reembolsados {r['importe']:.2f} € (abono {r['abono']})")
    return Resultado(c.pedido.id, ESTADO_OK, "Cancelado (" + ", ".join(notas) + ")")


def _procesar_uno_pp(sesion_op: oc.SesionOpisto, cli: httpx.Client, casse_id: int,
                     c: ClasifParaPreparar, progreso: Progreso) -> Resultado:
    order_id = int(c.pedido.id)
    objetivo = oc.ESTADO_CANCELADO if c.modo == MODO_CANCELAR_PP else oc.ESTADO_PREPARADO
    notas: list[str] = []
    if c.modo == MODO_CANCELAR_PP and c.factura_pendiente:
        avisar(progreso, f"Subiendo la factura de {c.pedido.id}…")
        estado, detalle = sf._subir_factura_pedido(sesion_op, cli, casse_id, c.pedido.id,
                                                   log=lambda _t: None)
        if estado not in ("ok", "omitido"):
            return Resultado(c.pedido.id, ESTADO_ERROR,
                             f"Factura: {detalle} No se ha cancelado.")
        notas.append("factura subida" if estado == "ok" else "factura ya estaba")
    try:
        commande = oc.get_commande(sesion_op, cli, order_id, casse_id)
        mutado = oc.mutar_commande_estado_preparacion(
            commande, objetivo,
            frais_contre_remb=oc.get_frais_contre_remboursement(sesion_op, cli))
        oc.alter_commande(sesion_op, cli, mutado)
        final = oc.statut_livraison(oc.get_commande(sesion_op, cli, order_id, casse_id))
    except Exception as e:  # noqa: BLE001 — se informa y se sigue con el siguiente
        return Resultado(c.pedido.id, ESTADO_ERROR, "; ".join(notas + [str(e)]))
    finally:
        oc.liberar_commande_silencioso(sesion_op, cli, order_id)
    if final != objetivo:
        return Resultado(c.pedido.id, ESTADO_NO_VERIFICADO,
                         f"Opisto devuelve StatutLivraison={final!r}: revisar a mano.")
    if objetivo == oc.ESTADO_CANCELADO:
        return _reembolsar(sesion_op, cli, casse_id, c, notas, progreso)
    if objetivo == oc.ESTADO_PREPARADO:
        try:
            oc.enviar_email_preparado(sesion_op, cli, commande, order_id)
            notas.append("email enviado")
        except ValueError as e:
            notas.append(f"sin email ({e})")
        except Exception as e:  # noqa: BLE001 — el estado ya está bien
            notas.append(f"email falló: {e}")
    texto = "Preparado" if objetivo == oc.ESTADO_PREPARADO else "Cancelado"
    return Resultado(c.pedido.id, ESTADO_OK, texto + (f" ({', '.join(notas)})" if notas else ""))
