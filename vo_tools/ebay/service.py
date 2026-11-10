"""eBay: generar el envío en VO y subir el seguimiento a eBay. Sin interfaz.

A diferencia de las otras plataformas, en eBay el envío lo generamos
nosotros en VO (decisión del usuario 04/11/2026: en cuanto hay venta) y luego
el seguimiento se sube a eBay por su API.

``clasificar_pendientes`` solo LEE (eBay + VO). ``procesar_pendientes``
ESCRIBE (exige ``confirmado=True``):

- Sin envío en VO → ``POST /envios/regenerar/pendiente`` (reserva la recogida
  real) y, si es DHL, se sube el seguimiento a eBay en la misma vuelta.
- Con envío DHL (Parcel 22 o Express 39) → se sube su seguimiento.
- DB Schenker / DSV (28): el seguimiento que guarda VO es la referencia de la
  reserva (p. ej. 261104-032960), NO vale para eBay. El bueno es el STT
  (p. ej. ESLLE264719628) que da la web de seguimiento de DSV ~30 min
  después: el usuario lo pega en la pantalla (semimanual) y entonces se sube.

Nombre del transportista en eBay (el mismo que se elige en su web, visto en
los 302 envíos anteriores): DHL → «DHL Express Spain / Italy / France /
Germany» según el país del comprador y «DHL Express International» para el
resto; Schenker/DSV → «DB Schenker».
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote

import httpx

import src.crm.vo_client as vc
import src.crm.vo_pedidos as vp
import recomotor_conectors.marketplaces.ebay.client as eb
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

PLATAFORMA_EBAY = 4
TRANSPORTISTA_DHL_PARCEL = 22
TRANSPORTISTA_DHL_EXPRESS = 39
TRANSPORTISTA_SCHENKER = 28
_DHL = (TRANSPORTISTA_DHL_PARCEL, TRANSPORTISTA_DHL_EXPRESS)
_DHL_POR_PAIS = {"ES": "DHL Express Spain", "IT": "DHL Express Italy",
                 "FR": "DHL Express France", "DE": "DHL Express Germany"}
DHL_INTERNACIONAL = "DHL Express International"
NOMBRE_SCHENKER = "DB Schenker"
URL_DSV = "https://www.dsv.com/mydsv/tracking-public/?language_region=es-ES_ES&refNumber="

MODO_SUBIR = "subir"                  # envío DHL ya generado: subir seguimiento
MODO_GENERAR = "generar"              # sin envío (DHL): generar en VO + subir
MODO_GENERAR_DSV = "generar_dsv"      # sin envío (Schenker): generar; el STT después
MODO_DSV = "dsv"                      # envío Schenker generado: falta el STT de DSV
MODO_SIN_VENTA = "sin_venta"          # aún no hay venta en VO
MODO_REVISAR = "revisar"
MODO_FALLO = "fallo"

_RE_STT = re.compile(r"^[A-Z]{4,6}\d{6,12}$")


@dataclass
class ClasifEbay:
    pedido: dict
    mode: str = MODO_REVISAR
    venta: str = ""                  # VO-…
    presupuesto_id: int = 0
    fila_servicio_id: int = 0        # id de presupuesto.servicios_envio[]
    transportista_id: int = 0
    seguimiento: str = ""            # el de VO (DHL) o la referencia de reserva (DSV)
    stt: str = ""                    # DSV: el que se sube a eBay (lo pega el usuario)
    aviso: str = ""
    error: str = ""

    @property
    def order_id(self) -> str:
        return str(self.pedido.get("orderId") or "")

    @property
    def pais(self) -> str:
        return eb.pais_comprador(self.pedido)

    @property
    def es_dsv(self) -> bool:
        return self.transportista_id == TRANSPORTISTA_SCHENKER


def nombre_transportista(transportista_id: int, pais: str) -> str:
    if transportista_id in _DHL:
        return _DHL_POR_PAIS.get(pais.upper(), DHL_INTERNACIONAL)
    if transportista_id == TRANSPORTISTA_SCHENKER:
        return NOMBRE_SCHENKER
    return ""


def url_dsv(referencia: str) -> str:
    return URL_DSV + quote(referencia.strip())


def normalizar_stt(texto: str) -> str:
    stt = "".join(str(texto or "").split()).upper()
    if not _RE_STT.match(stt):
        raise ValueError("Eso no parece un STT de DSV (p. ej. ESLLE264719628).")
    return stt


def _venta(sesion, cli, order_id: str) -> list[dict]:
    ventas = vc.lista_desde_respuesta(vc.buscar_ventas_por_pedido(sesion, cli, order_id))
    # El buscador mezcla números de venta y de presupuesto: se filtra por pedido.
    return [v for v in ventas if str(v.get("codigo_pedido") or "") == order_id
            and v.get("plataforma_id") == PLATAFORMA_EBAY]


def clasificar_uno(sesion, cli, pedido: dict) -> ClasifEbay:
    c = ClasifEbay(pedido)
    if eb.cancelacion_pedida(pedido):
        c.aviso = "El comprador ha pedido cancelar en eBay."
        return c
    ventas = _venta(sesion, cli, c.order_id)
    if not ventas:
        c.mode = MODO_SIN_VENTA
        c.aviso = "Aún no hay venta en VO."
        return c
    if len(ventas) > 1:
        c.aviso = f"Hay {len(ventas)} ventas en VO con este pedido."
        return c
    v = ventas[0]
    c.venta = str(v.get("numero") or "")
    if v.get("es_devolucion"):
        c.aviso = f"La venta {c.venta} tiene devolución en VO."
        return c
    envios = [e for e in v.get("envios") or [] if not e.get("cancelado")]
    if len(envios) > 1:
        c.aviso = f"La venta {c.venta} tiene {len(envios)} envíos."
        return c
    if envios:
        e = envios[0]
        c.transportista_id = int(e.get("transportista_id") or 0)
        c.seguimiento = str(e.get("numero_seguimiento") or "").strip()
        if not c.seguimiento:
            c.aviso = "El envío de VO no tiene seguimiento."
        elif c.transportista_id in _DHL:
            c.mode = MODO_SUBIR
        elif c.es_dsv:
            c.mode = MODO_DSV
        else:
            c.aviso = f"Transportista de VO {c.transportista_id}: subirlo a mano."
        return c
    presupuesto = v.get("presupuesto") or {}
    filas = presupuesto.get("servicios_envio") or []
    if len(filas) != 1:
        c.aviso = "El presupuesto no tiene un único servicio de envío."
        return c
    c.presupuesto_id = int(presupuesto.get("id") or v.get("presupuesto_id") or 0)
    c.fila_servicio_id = int(filas[0].get("id") or 0)
    c.transportista_id = int(filas[0].get("transportista_id") or 0)
    if not c.presupuesto_id or not c.fila_servicio_id:
        c.aviso = "Falta el presupuesto o el servicio de envío."
    elif c.transportista_id in _DHL:
        c.mode = MODO_GENERAR
    elif c.es_dsv:
        c.mode = MODO_GENERAR_DSV
    else:
        c.aviso = f"Servicio de envío {c.transportista_id} (p. ej. «Proveedor»): a mano."
    return c


def clasificar_pendientes(progreso: Progreso = None) -> list[ClasifEbay]:
    se = eb.SesionEbay()
    sesion = vc.SesionVO()
    with httpx.Client(timeout=60.0) as cli:
        _avisar(progreso, "Leyendo los pedidos sin enviar de eBay…")
        pedidos = se.pedidos_sin_enviar(cli)
        salida = []
        for i, p in enumerate(pedidos, 1):
            _avisar(progreso, f"Comprobando {p.get('orderId')} en VO ({i}/{len(pedidos)})…")
            try:
                salida.append(clasificar_uno(sesion, cli, p))
            except (vc.AuthVOError, vc.SinCredencialesVOError):
                raise
            except Exception as e:  # noqa: BLE001 — un fallo no tapa los demás
                salida.append(ClasifEbay(p, mode=MODO_FALLO, error=str(e)))
    return salida


def es_procesable(c: ClasifEbay) -> bool:
    if c.mode in (MODO_SUBIR, MODO_GENERAR, MODO_GENERAR_DSV):
        return True
    return c.mode == MODO_DSV and bool(c.stt)


def lote_de(c: ClasifEbay) -> str:
    return "GENERAR ENVÍO EN VO" if c.mode in (MODO_GENERAR, MODO_GENERAR_DSV) \
        else "SUBIR SEGUIMIENTO A EBAY"


def pasos(c: ClasifEbay) -> list[str]:
    salida = []
    if c.mode in (MODO_GENERAR, MODO_GENERAR_DSV):
        salida.append("generar el envío en VO (reserva la recogida)")
    if c.mode in (MODO_SUBIR, MODO_GENERAR):
        salida.append(f"subir a eBay como «{nombre_transportista(c.transportista_id, c.pais)}»")
    elif c.mode == MODO_DSV and c.stt:
        salida.append(f"subir a eBay el STT {c.stt} como «{NOMBRE_SCHENKER}»")
    elif c.mode in (MODO_DSV, MODO_GENERAR_DSV):
        salida.append("pegar el STT de DSV (unos 30 min después) y subirlo")
    return salida


def _subir(se: eb.SesionEbay, cli, c: ClasifEbay, seguimiento: str) -> tuple[str, str]:
    """Vuelve a mirar el pedido en eBay, sube y comprueba. (estado, detalle)."""
    pedido = se.pedido(cli, c.order_id)
    if eb.cancelacion_pedida(pedido):
        return ESTADO_ERROR, "El comprador ha pedido cancelar en eBay: no se sube."
    if pedido.get("orderFulfillmentStatus") == "FULFILLED":
        return ESTADO_OK, "Ya estaba enviado en eBay."
    transportista = nombre_transportista(c.transportista_id, eb.pais_comprador(pedido))
    se.subir_seguimiento(cli, pedido, transportista, seguimiento)
    estado = se.pedido(cli, c.order_id).get("orderFulfillmentStatus")
    detalle = f"Subido a eBay: {transportista} {seguimiento}"
    return (ESTADO_OK, detalle) if estado == "FULFILLED" else \
        (ESTADO_NO_VERIFICADO, f"{detalle} (eBay dice {estado})")


def procesar_pendientes(elegidos, *, confirmado: bool, dry_run: bool,
                        progreso: Progreso = None) -> list[Resultado]:
    exigir_confirmacion("VO y eBay", confirmado=confirmado, dry_run=dry_run)
    elegidos = [c for c in elegidos if es_procesable(c)]
    if dry_run:
        return [Resultado(c.order_id, ESTADO_SIMULADO, "Se haría: " + ", ".join(pasos(c)) + ".")
                for c in elegidos]
    resultados = []
    se = eb.SesionEbay()
    sesion = vc.SesionVO()
    with httpx.Client(timeout=60.0) as cli:
        for i, c in enumerate(elegidos, 1):
            _avisar(progreso, f"eBay {c.order_id} ({i}/{len(elegidos)})…")
            generado = ""
            try:
                if c.mode in (MODO_GENERAR, MODO_GENERAR_DSV):
                    generado = c.seguimiento = vp.generar_envio(
                        sesion, cli, c.presupuesto_id, c.fila_servicio_id)
                    if c.mode == MODO_GENERAR_DSV:
                        c.mode = MODO_DSV
                        resultados.append(Resultado(
                            c.order_id, ESTADO_OK,
                            f"Envío generado en VO (reserva {c.seguimiento}). Pega el STT de "
                            "DSV cuando salga (unos 30 min) para subirlo a eBay."))
                        continue
                    c.mode = MODO_SUBIR
                seguimiento = c.stt if c.mode == MODO_DSV else c.seguimiento
                estado, detalle = _subir(se, cli, c, seguimiento)
                resultados.append(Resultado(c.order_id, estado, detalle))
            except Exception as e:  # noqa: BLE001 — se informa por pedido
                hecho = f" (envío ya generado en VO: {generado})" if generado else ""
                resultados.append(Resultado(c.order_id, ESTADO_ERROR, f"{e}{hecho}"))
    return resultados
