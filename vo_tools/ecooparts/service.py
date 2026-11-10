"""Lógica del módulo Ecooparts. Sin interfaz; la pantalla lo lanza en un hilo.

Envíos y roturas (pedidos Pagado)
- ``clasificar_envios``: solo LECTURA, ``_clasificar_ec`` de la consola.
- ``procesar_envios``: ``_ejecutar_envio_ec`` (en los normales, PRIMERO la
  factura de VO y DESPUÉS el seguimiento) y ``_ejecutar_rotura_total_ec``
  (IRREVERSIBLE). Auditan en ``ecooparts_audit.jsonl`` con ``origen=app``.

Facturas de pedidos Enviado
- ``clasificar_facturas``: solo LECTURA; los Enviado sin factura y, para
  cada uno, la factura de VO y el envío actual (para poder restaurarlo).
- ``subir_facturas``: ``_pujar_i_restaurar`` de la consola (subir la
  factura devuelve el pedido a Pagado y se vuelve a marcar Enviado). Mismas
  paradas que la consola: si un pedido no se puede restaurar, o hay 3
  errores seguidos, el resto del lote queda «No procesado».

Todo lo que escribe exige ``confirmado=True`` salvo en simulación.
"""

from __future__ import annotations

from typing import Sequence

import httpx

import src.crm.vo_client as vc
import src.flujos.marcar_enviado as me
import src.flujos.subir_factura_ecooparts as sfe
import recomotor_conectors.marketplaces.ecooparts.client as ec
from src.flujos.marcar_enviado import _Clasif as ClasifEnvioEc
from src.flujos.subir_factura_ecooparts import _ClasifFactura as ClasifFacturaEc
from vo_tools.lote import (
    ESTADO_ERROR,
    ESTADO_NO_VERIFICADO,
    ESTADO_OK,
    ESTADO_OMITIDO,
    ESTADO_SIMULADO,
    Progreso,
    Resultado,
    avisar,
    exigir_confirmacion,
)

__all__ = ["ClasifEnvioEc", "ClasifFacturaEc", "MODOS_ENVIO", "MODO_ROTURA",
           "LIMITES_FACTURAS", "clasificar_envios", "procesar_envios",
           "clasificar_facturas", "subir_facturas", "envio_procesable",
           "factura_procesable"]

MODOS_ENVIO = ("enviado_normal", "rotura_parcial")
MODO_ROTURA = "rotura_total"
# Cuántos pedidos Enviado (los más recientes) revisar; 0 = todos (como --limite 0).
LIMITES_FACTURAS = (20, 100, 0)


# --- Envíos y roturas ---------------------------------------------------------

def envio_procesable(c: ClasifEnvioEc) -> bool:
    """Envíos y roturas totales: lo que la pantalla deja procesar."""
    return c.mode in MODOS_ENVIO or c.mode == MODO_ROTURA


def factura_procesable(c: ClasifFacturaEc) -> bool:
    return c.mode == "a_pujar"


def clasificar_envios(progreso: Progreso = None) -> list[ClasifEnvioEc]:
    sesion_vo = vc.SesionVO()
    sesion_ec = ec.SesionEcooparts()
    with httpx.Client(timeout=60.0) as cli_vo, ec.make_client(timeout=60.0) as cli_ec:
        avisar(progreso, "Obteniendo pedidos Pagado en Ecooparts…")
        pendientes = ec.listar_pedidos_pagados(sesion_ec, cli_ec)
        resultado: list[ClasifEnvioEc] = []
        for i, ped in enumerate(pendientes, 1):
            avisar(progreso, f"Clasificando {i}/{len(pendientes)} — {ped.codigo_pedido}")
            resultado.append(me._clasificar_ec(sesion_vo, cli_vo, sesion_ec, cli_ec, ped))
    return resultado


def procesar_envios(clasifs: Sequence[ClasifEnvioEc], *, confirmado: bool = False,
                    dry_run: bool = False, progreso: Progreso = None) -> list[Resultado]:
    exigir_confirmacion("Ecooparts", confirmado=confirmado, dry_run=dry_run)
    seleccion = [c for c in clasifs if c.mode in MODOS_ENVIO + (MODO_ROTURA,)]
    resultados: list[Resultado] = []
    sesion_vo = vc.SesionVO()
    sesion_ec = ec.SesionEcooparts()
    with httpx.Client(timeout=60.0) as cli_vo, ec.make_client(timeout=60.0) as cli_ec:
        for i, c in enumerate(seleccion, 1):
            clave = c.codigo_pedido
            avisar(progreso, f"Procesando {i}/{len(seleccion)} — {clave}")
            if dry_run:
                me._dry_run_ec(sesion_ec, cli_ec, c)
                resultados.append(Resultado(clave, ESTADO_SIMULADO,
                                            "Simulación: no se ha escrito nada."))
                continue
            if c.mode == MODO_ROTURA:
                resultados.append(_rotura(sesion_ec, cli_ec, c))
            else:
                resultados.append(_envio(sesion_ec, cli_ec, sesion_vo, cli_vo, c))
    return resultados


def _envio(sesion_ec, cli_ec, sesion_vo, cli_vo, c: ClasifEnvioEc) -> Resultado:
    try:
        msg_factura, avis = me._ejecutar_envio_ec(sesion_ec, cli_ec, sesion_vo, cli_vo, c,
                                                  origen="app")
    except Exception as e:  # noqa: BLE001 — ya auditado; se informa y se sigue
        return Resultado(c.codigo_pedido, ESTADO_ERROR, str(e))
    detalle = "Marcado como enviado."
    if c.mode == "rotura_parcial":
        detalle = f"Piezas canceladas ({', '.join(c.codis_cancelats)}) y marcado como enviado."
    if msg_factura:
        detalle += f" Factura: {msg_factura}."
    if avis:
        return Resultado(c.codigo_pedido, ESTADO_NO_VERIFICADO, f"{detalle} {avis}")
    return Resultado(c.codigo_pedido, ESTADO_OK, detalle)


def _rotura(sesion_ec, cli_ec, c: ClasifEnvioEc) -> Resultado:
    try:
        peces_err = me._ejecutar_rotura_total_ec(sesion_ec, cli_ec, c, origen="app")
    except Exception as e:  # noqa: BLE001 — ya auditado; se informa y se sigue
        return Resultado(c.codigo_pedido, ESTADO_ERROR, str(e))
    if peces_err:
        return Resultado(c.codigo_pedido, ESTADO_ERROR,
                         "Piezas con error: " + "; ".join(f"{codi}: {m}" for codi, m in peces_err)
                         + " — el pedido NO se ha dejado sin transporte.")
    return Resultado(c.codigo_pedido, ESTADO_OK,
                     f"Rotura procesada ({', '.join(c.codis_cancelats)}), sin transporte.")


# --- Facturas de pedidos Enviado -------------------------------------------------

def clasificar_facturas(limite: int = 20, progreso: Progreso = None) -> list[ClasifFacturaEc]:
    max_rows = sfe._LIMITE_MAXIM if limite == 0 else limite
    sesion_vo = vc.SesionVO()
    sesion_ec = ec.SesionEcooparts()
    with httpx.Client(timeout=60.0) as cli_vo, ec.make_client(timeout=60.0) as cli_ec:
        avisar(progreso, f"Obteniendo pedidos Enviado en Ecooparts (hasta {max_rows})…")
        enviados = ec.listar_pedidos_por_estado(sesion_ec, cli_ec, ec.ESTAT_ENVIADO,
                                                max_rows=max_rows)
        resultado: list[ClasifFacturaEc] = []
        sin_factura = []
        for i, p in enumerate(enviados, 1):
            avisar(progreso, f"Comprobando factura {i}/{len(enviados)} — {p.codigo_pedido}")
            try:
                if not ec.tiene_factura(sesion_ec, cli_ec, p.idpedido):
                    sin_factura.append(p)
            except ec.EcoopartsError as e:
                resultado.append(ClasifFacturaEc(p.codigo_pedido, p.idpedido,
                                                 error=f"Ecooparts: {e}"))
        for i, p in enumerate(sin_factura, 1):
            avisar(progreso, f"Clasificando {i}/{len(sin_factura)} — {p.codigo_pedido}")
            # Sin login de VO se corta (SinCredencialesVOError), como en consola.
            resultado.append(sfe._clasificar(sesion_ec, cli_ec, sesion_vo, cli_vo,
                                             p.codigo_pedido, p.idpedido))
    return resultado


def subir_facturas(clasifs: Sequence[ClasifFacturaEc], *, confirmado: bool = False,
                   dry_run: bool = False, progreso: Progreso = None) -> list[Resultado]:
    exigir_confirmacion("Ecooparts", confirmado=confirmado, dry_run=dry_run)
    seleccion = [c for c in clasifs if c.mode == "a_pujar"]
    resultados: list[Resultado] = []
    sesion_vo = vc.SesionVO()
    sesion_ec = ec.SesionEcooparts()
    with httpx.Client(timeout=60.0) as cli_vo, ec.make_client(timeout=60.0) as cli_ec:
        detenido = ""
        seguidos = 0
        for i, c in enumerate(seleccion, 1):
            if detenido:
                resultados.append(Resultado(c.codigo, ESTADO_OMITIDO, detenido))
                continue
            avisar(progreso, f"Subiendo factura {i}/{len(seleccion)} — {c.codigo}")
            if dry_run:
                sfe._dry_run(sesion_ec, cli_ec, c)
                resultados.append(Resultado(c.codigo, ESTADO_SIMULADO,
                                            "Simulación: no se ha subido ni restaurado nada."))
                continue
            try:
                octets = sfe._pujar_i_restaurar(sesion_ec, cli_ec, sesion_vo, cli_vo, c)
            except sfe.PostPujadaError as e:
                sfe._audit_log({"accio": "subir_factura_ecooparts", "pedido": c.codigo,
                                "resultat": "ERROR_SENSE_RESTAURAR", "error": str(e),
                                "origen": "app"})
                resultados.append(Resultado(c.codigo, ESTADO_ERROR,
                                            f"LOTE DETENIDO — restaurar a mano. {e}"))
                detenido = "Lote detenido: un pedido anterior no se pudo restaurar."
                continue
            except Exception as e:  # noqa: BLE001 — el envío está restaurado (o no se tocó)
                sfe._audit_log({"accio": "subir_factura_ecooparts", "pedido": c.codigo,
                                "resultat": "ERROR", "error": str(e), "origen": "app"})
                resultados.append(Resultado(c.codigo, ESTADO_ERROR, str(e)))
                seguidos += 1
                if seguidos >= sfe._FALLOS_SEGUITS_MAX:
                    detenido = f"Lote detenido: {seguidos} pedidos seguidos con error."
                continue
            seguidos = 0
            sfe._audit_log({"accio": "subir_factura_ecooparts", "pedido": c.codigo,
                            "factura": c.nombre_pdf, "bytes": octets, "resultat": "OK",
                            "origen": "app"})
            resultados.append(Resultado(c.codigo, ESTADO_OK,
                                        f"{c.nombre_pdf} subida; envío restaurado."))
    return resultados
