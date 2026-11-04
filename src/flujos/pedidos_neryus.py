"""Pedidos nous de Neryus (PRO «pendiente») → venda a VO + verificat a PRO.

Procés acordat amb l'usuari el 04/11/2026 i capturat de dos pedidos reals
(296187 i 296149):

1. PRO: llista «pendiente» i, de cada pedido, el preu net (fila Descuento).
2. ERP: la peça (id jgrmp) ha d'estar ALMACENADA. Si no, alternativa
   ALMACENADA amb la mateixa referència (una qualsevol); el pedido de PRO
   no es toca. Sense alternativa → PRO «Pieza no disponible».
3. VO: peça d'integració → POST /piezas/ → POST /presupuestos (Neryus,
   adreça 36529, Proveedor Envío 0 €) → POST /ventas (plataforma 22).
4. PRO: verificar com a «Disponible».

``clasificar`` NOMÉS LLEGEIX. ``crear_venta`` i ``marcar_no_disponible``
escriuen i només s'han de cridar després de la confirmació de l'usuari.
Si un pas falla a mig camí, el detall diu què s'ha creat ja (no es reintenta
sol: podria duplicar el pressupost).
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

import src.crm.vo_client as vc
import src.crm.vo_pedidos as vp
import src.marketplaces.erp.client as erp
import src.marketplaces.pro.client as pro
from src.flujos.marcar_enviado_pro import _audit_log

MODO_CREAR = "crear"              # peça ALMACENADA: es crea la venda
MODO_ALTERNATIVA = "alternativa"  # no disponible, però hi ha una ALMACENADA igual
MODO_NO_DISPONIBLE = "no_disponible"
MODO_YA_EXISTE = "ya_existe"      # ja hi ha venda a VO amb aquest pedido
MODO_REVISAR = "revisar"
MODO_FALLO = "fallo"
MODOS_VENTA = (MODO_CREAR, MODO_ALTERNATIVA)


@dataclass
class PlanNeryus:
    pid: str
    jgrmp: str
    pieza: str = ""
    vehiculo: str = ""
    modo: str = ""
    precio_neto: float | None = None
    total_pro: float | None = None
    id_usar: str = ""            # id de plataforma de la peça que es vendrà
    estado_erp: str = ""
    referencia: str = ""
    venta: str = ""              # VO-… si ja existeix
    aviso: str = ""
    error: str = ""


def clasificar(sesion_vo: vc.SesionVO, cli_vo: httpx.Client, token_pro: str,
               cli_pro: httpx.Client, fila: pro.PedidoProNuevo) -> PlanNeryus:
    plan = PlanNeryus(fila.pid, fila.jgrmp, fila.pieza, fila.vehiculo)
    try:
        plan.precio_neto, plan.total_pro = pro.precios_pedido(
            pro.obtener_pagina_pedido(token_pro, cli_pro, fila.pid))
        if plan.precio_neto is None:
            plan.modo, plan.aviso = MODO_REVISAR, "PRO sin fila «Descuento»: precio desconocido"
            return plan

        ja = vp.venta_del_pedido(sesion_vo, cli_vo, fila.pid)
        if ja is not None:
            plan.modo, plan.venta = MODO_YA_EXISTE, str(ja.get("numero") or "")
            plan.aviso = f"Ya existe la venta {plan.venta} en VO"
            return plan

        if not fila.jgrmp:
            plan.modo, plan.aviso = MODO_REVISAR, "PRO sin id de pieza (jgrmp)"
            return plan
        pieza = erp.buscar_por_id(sesion_vo, cli_vo, fila.jgrmp)
        if pieza is None:
            plan.modo, plan.aviso = MODO_REVISAR, f"La pieza {fila.jgrmp} no existe en el ERP"
            return plan
        plan.estado_erp, plan.referencia = pieza.estado, pieza.referencia
        plan.id_usar = fila.jgrmp
        if not pieza.almacenada:
            alternativas = erp.alternativas_almacenadas(sesion_vo, cli_vo, pieza.referencia,
                                                        excluir=fila.jgrmp)
            if not alternativas:
                plan.modo = MODO_NO_DISPONIBLE
                plan.aviso = f"{pieza.estado} y sin alternativa para {pieza.referencia or '—'}"
                return plan
            plan.id_usar = alternativas[0].id_referencia_plataforma
            plan.modo = MODO_ALTERNATIVA
            plan.aviso = (f"{fila.jgrmp} {pieza.estado.lower()} → alternativa {plan.id_usar} "
                          f"(ref {alternativas[0].referencia})")
        else:
            plan.modo = MODO_CREAR

        if vp.stock_integracion(sesion_vo, cli_vo, plan.id_usar) is None:
            plan.modo = MODO_REVISAR
            plan.aviso = f"La pieza {plan.id_usar} no sale en la integración de VO"
        return plan
    except (pro.ProError, erp.ErpError, vp.VOPedidoError, vc.AuthVOError,
            httpx.HTTPError) as e:
        plan.modo, plan.error = MODO_FALLO, str(e)
        return plan


@dataclass
class ResultadoNeryus:
    ok: bool
    verificado: bool = False
    detalle: str = ""
    presupuesto: str = ""
    venta: str = ""


def crear_venta(sesion_vo: vc.SesionVO, cli_vo: httpx.Client, token_pro: str,
                cli_pro: httpx.Client, plan: PlanNeryus, *, listas: dict,
                created_by: int) -> ResultadoNeryus:
    """ESCRIU a VO i PRO. Torna a comprovar-ho tot just abans d'escriure."""
    hecho: list[str] = []
    auditoria = {"accio": "crear_venta_neryus", "pid": plan.pid, "pieza": plan.id_usar,
                 "origen": "app"}

    def fallo(paso: str, e: Exception) -> ResultadoNeryus:
        ya = f" Ya creado: {', '.join(hecho)}." if hecho else " No se ha creado nada."
        _audit_log({**auditoria, "resultat": "ERROR", "pas": paso, "error": str(e),
                    "creat": hecho})
        return ResultadoNeryus(False, detalle=f"{paso}: {e}.{ya} Revisar a mano.",
                               presupuesto=next((h for h in hecho if h.startswith("PVO")), ""))

    try:
        ja = vp.venta_del_pedido(sesion_vo, cli_vo, plan.pid)
        if ja is not None:
            return ResultadoNeryus(False, detalle=f"Ya existe la venta {ja.get('numero')}: "
                                                  "no se ha creado nada.")
        pieza_erp = erp.buscar_por_id(sesion_vo, cli_vo, plan.id_usar)
        if pieza_erp is None or not pieza_erp.almacenada:
            estat = pieza_erp.estado if pieza_erp else "no encontrada"
            return ResultadoNeryus(False, detalle=f"La pieza {plan.id_usar} ahora está «{estat}» "
                                                  "en el ERP: no se ha creado nada.")
        pi = vp.stock_integracion(sesion_vo, cli_vo, plan.id_usar)
        if pi is None:
            return ResultadoNeryus(False, detalle=f"La pieza {plan.id_usar} ya no sale en la "
                                                  "integración: no se ha creado nada.")
        cuerpo = vp.cuerpo_pieza(pi, plan.precio_neto, listas)
    except Exception as e:  # noqa: BLE001 — encara no s'ha escrit res
        return fallo("Comprobación", e)

    try:
        pieza = vp.crear_pieza(sesion_vo, cli_vo, cuerpo)
        hecho.append(f"pieza {pieza['id']}")
    except Exception as e:  # noqa: BLE001
        return fallo("Crear pieza", e)
    try:
        presupuesto = vp.crear_presupuesto(sesion_vo, cli_vo, vp.campos_presupuesto(
            pieza, total=plan.precio_neto, created_by=created_by))
        hecho.append(str(presupuesto.get("numero") or presupuesto["id"]))
    except Exception as e:  # noqa: BLE001
        return fallo("Crear presupuesto", e)
    try:
        vp.crear_venta(sesion_vo, cli_vo, presupuesto["id"], plan.pid)
        venta = vp.venta_del_pedido(sesion_vo, cli_vo, plan.pid)
        if venta is None:
            raise vp.VOPedidoError("VO dice que la ha creado pero no aparece")
        hecho.append(str(venta.get("numero")))
    except Exception as e:  # noqa: BLE001
        return fallo("Crear venta", e)

    numero_pvo, numero_vo = hecho[1], hecho[2]
    try:
        pro.verificar_pedido(token_pro, cli_pro, plan.pid, pro.MOTIVO_DISPONIBLE)
        verificado = pro.esta_verificado(pro.obtener_pagina_pedido(token_pro, cli_pro, plan.pid),
                                         plan.pid)
    except pro.ProError as e:
        _audit_log({**auditoria, "resultat": "VENDA_OK_PRO_ERROR", "error": str(e), "creat": hecho})
        return ResultadoNeryus(True, False, f"{numero_pvo} → {numero_vo}. PRO: {e} — verificar "
                                            "a mano.", numero_pvo, numero_vo)
    _audit_log({**auditoria, "resultat": "OK" if verificado else "NO_VERIFICAT", "creat": hecho})
    detalle = f"{numero_pvo} → {numero_vo}" + ("" if verificado
                                               else ". PRO no confirma «verificado»: revisar.")
    return ResultadoNeryus(True, verificado, detalle, numero_pvo, numero_vo)


def marcar_no_disponible(token_pro: str, cli_pro: httpx.Client,
                         plan: PlanNeryus) -> ResultadoNeryus:
    """ESCRIU a PRO: verificar amb motivo «Pieza no disponible»."""
    auditoria = {"accio": "pro_no_disponible", "pid": plan.pid, "origen": "app"}
    try:
        pro.verificar_pedido(token_pro, cli_pro, plan.pid, pro.MOTIVO_NO_DISPONIBLE)
    except pro.ProError as e:
        _audit_log({**auditoria, "resultat": "ERROR", "error": str(e)})
        return ResultadoNeryus(False, detalle=str(e))
    _audit_log({**auditoria, "resultat": "ENVIAT"})
    # Encara no s'ha vist com queda a PRO un «no disponible»: no es dona per verificat.
    return ResultadoNeryus(True, False, "Enviado a PRO «Pieza no disponible» (comprobar en PRO).")
