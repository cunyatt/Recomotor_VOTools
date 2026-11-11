"""Crear pressupost i venda a VO a partir d'una peça d'integració.

Tot surt de dues captures reals fetes amb l'usuari el 04/11/2026 (pedidos
Neryus 296187 → PVO-2637597 / VO-2631066 i 296149 → PVO-2637621 /
VO-2631084). Res d'aquí és endevinat:

1. GET  /integracion/stock?id_original=<id>&page=1   → data.piezas[0]
2. POST /piezas/ (JSON)                              → data (peça + servicio_envio)
3. POST /presupuestos (multipart)                    → data (id, numero PVO-…)
   = capçalera + ``piezas[0][…]`` que és la resposta de (2) aplanada a
   l'estil PHP (mateix ordre; sense nuls ni llistes buides) + unidades=1.
   Comparat camp per camp amb la crida real: 0 diferències.
4. POST /ventas (JSON) {presupuesto_id, tipo_pago_id, plataforma_id,
   codigo_pedido} → "Venta generada correctamente." (no torna la venda).

Les marques/models/tipus de peça/països venen de GET /dashboard/read-only.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from typing import Any

import httpx

import src.crm.vo_client as vc

# Venda de Neryus (fixos, confirmats per l'usuari).
NERYUS_ENTITY_ID = 31798
NERYUS_DIRECCION_ID = 36529       # sempre la mateixa: NERYUS S.R.L., Ferrara
NERYUS_PLATAFORMA_ID = 22
TIPO_PAGO_VENTA_ONLINE = 5
# Destinació de la 36529 tal com l'envia la web al servicio_envio.
NERYUS_DESTINO = {"codigo_postal": "44124", "poblacion": "Ferrara",
                  "provincia": "Provincia di Ferrara", "area": "Emilia-Romagna",
                  "pais_id": 7, "pais": "IT"}
# Enviament "Proveedor Envío" (transportista Proveedor, servei PROVENV), 0 €.
TRANSPORTISTA_PROVEEDOR = 1
SERVICIO_PROVEEDOR_ENVIO = 1
IVA = 21
# La web envia aquest valor (captura real dels dos pedidos); es copia tal qual.
URL_PIEZA_INTEGRACION = "integracion-desguace-undefined"


class VOPedidoError(RuntimeError):
    pass


# --- Llistes i usuari -------------------------------------------------------

def listas(sesion: vc.SesionVO, cli: httpx.Client) -> dict:
    return _get(sesion, cli, "/dashboard/read-only")


def nombre_de_pila(token: str) -> str:
    """given_name del JWT de Keycloak (sense validar: només per triar l'usuari)."""
    try:
        cuerpo = token.split(".")[1]
        datos = json.loads(base64.urlsafe_b64decode(cuerpo + "=" * (-len(cuerpo) % 4)))
    except (IndexError, ValueError):
        return ""
    return str(datos.get("given_name") or "").strip()


_LISTAS_USUARIOS = ("recambistas", "comerciales", "finanzas", "atencion_cliente")


def usuarios_vo(datos: dict) -> list[dict]:
    vistos: dict[int, dict] = {}
    for lista in _LISTAS_USUARIOS:
        for u in datos.get(lista) or []:
            if u.get("active", True):
                vistos.setdefault(int(u["id"]), {"id": int(u["id"]), "username": u["username"]})
    return sorted(vistos.values(), key=lambda u: u["username"].lower())


def candidatos_usuario(datos: dict, nombre: str) -> list[dict]:
    """Usuaris de VO amb username = nom de pila (marc → 59, adonis → 5)."""
    n = nombre.strip().lower()
    return [u for u in usuarios_vo(datos) if n and u["username"].lower() == n]


# --- Peticions --------------------------------------------------------------

def _peticion(sesion: vc.SesionVO, cli: httpx.Client, metodo: str, ruta: str,
              **kwargs) -> Any:
    for intento in range(2):
        try:
            r = cli.request(metodo, vc.VO_BASE + ruta, headers=vc._headers(sesion, cli), **kwargs)
        except httpx.HTTPError as e:
            raise VOPedidoError(f"VO: error de xarxa a {ruta}: {e}") from e
        if r.status_code == 401 and intento == 0:
            sesion.invalidar_token()
            continue
        try:
            cuerpo = r.json()
        except ValueError:
            cuerpo = {}
        if not isinstance(cuerpo, dict):
            cuerpo = {"data": cuerpo}
        if r.status_code >= 400 or cuerpo.get("success") is False:
            raise VOPedidoError(f"VO {ruta}: HTTP {r.status_code} "
                                f"{cuerpo.get('message') or r.text[:200]!r}")
        return cuerpo.get("data", cuerpo)
    raise VOPedidoError(f"VO {ruta}: token rebutjat")


def _get(sesion, cli, ruta, **params) -> Any:
    return _peticion(sesion, cli, "GET", ruta, params=params or None)


def stock_integracion(sesion: vc.SesionVO, cli: httpx.Client, id_original: str) -> dict | None:
    datos = _get(sesion, cli, "/integracion/stock", id_original=str(id_original), page=1)
    for p in (datos or {}).get("piezas") or []:
        if str(p.get("id_original")) == str(id_original):
            return p
    return None


# --- Peça -------------------------------------------------------------------

@dataclass(frozen=True)
class MarcaModelo:
    marca_id: int | None
    modelo_id: int | None
    marca: str = ""
    modelo: str = ""


def elegir_marca_modelo(datos: dict, marca: str, modelo: str) -> MarcaModelo:
    """Marca per nom exacte; model = el de VO de nom més llarg contingut al de
    la integració («GRAND CHEROKEE (WL)» → «Grand Cherokee», no «Cherokee»)."""
    m = next((x for x in datos.get("marcas") or []
              if x["nombre"].strip().lower() == marca.strip().lower()), None)
    if m is None:
        return MarcaModelo(None, None)
    txt = modelo.lower()
    cand = [x for x in datos.get("modelos") or []
            if x["marca_id"] == m["id"] and x["nombre"].strip().lower() in txt]
    mod = max(cand, key=lambda x: len(x["nombre"])) if cand else None
    return MarcaModelo(m["id"], mod and mod["id"], m["nombre"], mod["nombre"] if mod else "")


def _provincia_area(area: str) -> tuple[str, str]:
    """«Lleida, Cataluña» → («Lleida», «Cataluña»), com fa la web a l'origen."""
    partes = [p.strip() for p in str(area or "").split(",", 1)]
    return (partes[0], partes[1]) if len(partes) == 2 else ("", partes[0] if partes else "")


def cuerpo_pieza(pi: dict, precio_venta: float, datos: dict, *,
                 destino: dict = NERYUS_DESTINO) -> dict:
    """Cos de POST /piezas/ en l'ordre de la captura real (296149)."""
    tp = next((t for t in datos.get("tipo_piezas") or [] if t["id"] == pi["tipo_pieza_id"]), None)
    if tp is None:
        raise VOPedidoError(f"Tipus de peça {pi.get('tipo_pieza_id')} no existeix a VO")
    mm = elegir_marca_modelo(datos, str(pi.get("marca") or ""), str(pi.get("modelo") or ""))
    if mm.marca_id is None or mm.modelo_id is None:
        raise VOPedidoError(f"No es troba marca/model a VO per «{pi.get('marca')} "
                            f"{pi.get('modelo')}»")
    prov = pi.get("proveedor") or {}
    provincia, area = _provincia_area(prov.get("area", ""))
    peso = tp["peso"]
    return {
        "modelo_id": mm.modelo_id,
        "marca_id": mm.marca_id,
        "tipo_garantia_id": pi["tipo_garantia_id"],
        "tipo_pieza_id": pi["tipo_pieza_id"],
        "precio_transporte": 0,
        "precio_venta": precio_venta,
        "precio_compra": pi["precio_compra"],
        "precio_original": pi["precio_original"],
        "referencia_pieza": pi.get("referencia") or "",
        "nombre": f"{pi['nombre']} {pi['marca']} {pi['modelo']}",
        "id_referencia_plataforma": str(pi["id_original"]),
        "url": URL_PIEZA_INTEGRACION,
        "casco": 0,
        "observaciones": "",
        "proveedor": prov,
        "con_descuento": False,
        "disponible": 1,
        "integracion": True,
        "pieza_integracion_id": pi["id"],
        "unidades": 1,
        "integracion_json": json.dumps(pi, ensure_ascii=False, separators=(",", ":")),
        "familia_tipo_pieza_id": tp["familia_tipo_pieza_id"],
        "descuento": 0,
        "tarifa_valor": 0,
        "tarifa_tipo": "",
        "id": "",
        "integraciones": "0",
        "proveedor_id": pi["proveedor_id"],
        "km_motor": "0",
        "servicio_envio": {
            "proveedor_id": pi["proveedor_id"], "peso_total": peso, "pieza_id": "",
            "precio_transporte": 0, "precio_tarifa": 0,
            "transportista_id": TRANSPORTISTA_PROVEEDOR,
            "servicio_envio_id": SERVICIO_PROVEEDOR_ENVIO,
            "seguro": False, "porcentaje_seguro": 0, "valor_asegurado": 0,
            "observaciones": "", "piezas": "",
            "pais_origen_id": prov.get("pais_id"), "pais_destino_id": destino["pais_id"],
            "origen": {"codigo_postal": prov.get("codigo_postal", ""),
                       "poblacion": prov.get("poblacion", ""), "provincia": provincia,
                       "area": area, "pais_id": prov.get("pais_id"),
                       "pais": (prov.get("pais") or {}).get("codigo", "")},
            "destino": dict(destino),
        },
        "peso": peso,
        "medidas": f"{tp['largo']}x{tp['ancho']}x{tp['alto']}",
    }


def crear_pieza(sesion: vc.SesionVO, cli: httpx.Client, cuerpo: dict) -> dict:
    datos = _peticion(sesion, cli, "POST", "/piezas/", json=cuerpo)
    if not isinstance(datos, dict) or not datos.get("id"):
        raise VOPedidoError(f"VO /piezas/: resposta sense id: {str(datos)[:200]!r}")
    return datos


# --- Pressupost -------------------------------------------------------------

def _js(valor: Any) -> str:
    """Com String(valor) a JavaScript (el que fa FormData a la web)."""
    if isinstance(valor, bool):
        return "true" if valor else "false"
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return str(valor)


def aplanar(valor: Any, prefijo: str) -> list[tuple[str, str]]:
    """{"a": {"b": 1}, "c": [2]} → [("p[a][b]", "1"), ("p[c][0]", "2")].
    Com la web: els nuls i les llistes buides no s'envien."""
    if valor is None:
        return []
    if isinstance(valor, dict):
        return [c for k, v in valor.items() for c in aplanar(v, f"{prefijo}[{k}]")]
    if isinstance(valor, list):
        return [c for i, v in enumerate(valor) for c in aplanar(v, f"{prefijo}[{i}]")]
    return [(prefijo, _js(valor))]


def total_con_iva(total: float) -> float:
    return round(total * (1 + IVA / 100) + 1e-9, 2)


def campos_presupuesto(pieza: dict, *, total: float, created_by: int,
                       entity_id: int = NERYUS_ENTITY_ID,
                       direccion_envio_id: int = NERYUS_DIRECCION_ID) -> list[tuple[str, str]]:
    """FormData de POST /presupuestos (ordre i format de la captura real)."""
    campos = [
        ("bastidor", "No facilita"), ("validado", "true"),
        ("total", _js(total)), ("total_envio", "0.00"), ("iva", str(IVA)),
        ("total_iva", _js(total_con_iva(total))), ("entity_id", str(entity_id)),
        ("created_by", str(created_by)), ("direccion_envio_id", str(direccion_envio_id)),
    ]
    return campos + aplanar(pieza, "piezas[0]") + [("piezas[0][unidades]", "1")]


def crear_presupuesto(sesion: vc.SesionVO, cli: httpx.Client,
                      campos: list[tuple[str, str]]) -> dict:
    # files=(None, valor) → multipart/form-data sense fitxers, com FormData.
    datos = _peticion(sesion, cli, "POST", "/presupuestos",
                      files=[(k, (None, v)) for k, v in campos])
    if not isinstance(datos, dict) or not datos.get("id"):
        raise VOPedidoError(f"VO /presupuestos: resposta sense id: {str(datos)[:200]!r}")
    return datos


# --- Venda ------------------------------------------------------------------

def crear_venta(sesion: vc.SesionVO, cli: httpx.Client, presupuesto_id: int,
                codigo_pedido: str, *, plataforma_id: int = NERYUS_PLATAFORMA_ID,
                tipo_pago_id: int = TIPO_PAGO_VENTA_ONLINE) -> None:
    _peticion(sesion, cli, "POST", "/ventas", json={
        "presupuesto_id": presupuesto_id, "tipo_pago_id": tipo_pago_id,
        "plataforma_id": plataforma_id, "codigo_pedido": str(codigo_pedido)})


# --- Anular una venta: devolución TOTAL (captura real 04/11/2026, VO-2631145) ---
#   POST /devoluciones {concepto, total, total_envio, total_casco,
#     total_envio_devolucion, venta_id, tipo_devolucion_id: 2 (total; 1 parcial),
#     piezas: [{pieza_id, envio: true, cancelar_envio: true, importe, importe_envio,
#               unidades, casco: false, importe_casco, envio_devolucion: false,
#               importe_envio_devolucion: "0"}]}
#   -> data {id, total: -28.59, venta_id, tipo_devolucion_id: 2, …}
# Con envío (captura real 11/11/2026, Ovoko 10202090 / VO-2631781 -> 200, id 9806):
#   mismo cuerpo con total_envio = total_envio de la venta (84.36) e
#   importe_envio = envío de la pieza (84.36), cancelar_envio true.
# Con varias piezas el envío se reparte por su precio_transporte (si no cuadra
# con el total, a mano). Casco: a mano (no capturado).

TIPO_DEVOLUCION_TOTAL = 2


def _importe(valor: Any) -> float:
    try:
        return round(float(valor or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _envios_por_pieza(venta: dict, piezas: list[dict]) -> list[float]:
    """Envío a devolver de cada pieza; su suma es el total_envio de la venta."""
    total_envio = _importe(venta.get("total_envio"))
    if not total_envio:
        return [0.0] * len(piezas)
    if len(piezas) == 1:
        return [total_envio]
    envios = [_importe(p.get("precio_transporte")) for p in piezas]
    if abs(round(sum(envios), 2) - total_envio) > 0.01:
        raise VOPedidoError(f"VO {venta.get('numero')}: no se puede repartir el envío "
                            f"({total_envio}) entre las piezas; anúlala a mano.")
    return envios


def cuerpo_devolucion_total(venta: dict) -> dict:
    if _importe(venta.get("total_casco")):
        raise VOPedidoError(f"VO {venta.get('numero')}: tiene casco; anúlala a mano.")
    origen = venta.get("piezas") or []
    if not origen:
        raise VOPedidoError(f"VO {venta.get('numero')}: la venta no tiene piezas.")
    if any(_importe(p.get("casco")) for p in origen):
        raise VOPedidoError(f"VO {venta.get('numero')}: una pieza tiene casco; "
                            "anúlala a mano.")
    piezas = []
    for p, envio in zip(origen, _envios_por_pieza(venta, origen)):
        unidades = int((p.get("venta_relationship") or {}).get("unidades") or 1)
        piezas.append({"pieza_id": p["id"], "envio": True, "cancelar_envio": True,
                       "importe": round(_importe(p.get("precio_venta")) * unidades, 2),
                       "importe_envio": envio, "unidades": unidades, "casco": False,
                       "importe_casco": 0, "envio_devolucion": False,
                       "importe_envio_devolucion": "0"})
    return {"concepto": "", "total": _importe(venta.get("total")),
            "total_envio": _importe(venta.get("total_envio")),
            "total_casco": 0, "total_envio_devolucion": 0, "venta_id": venta["id"],
            "tipo_devolucion_id": TIPO_DEVOLUCION_TOTAL, "piezas": piezas}


def anular_venta(sesion: vc.SesionVO, cli: httpx.Client, venta: dict) -> dict:
    """Devolución total de la venta (lo que hace «anular» en la web)."""
    datos = _peticion(sesion, cli, "POST", "/devoluciones", json=cuerpo_devolucion_total(venta))
    if not isinstance(datos, dict) or not datos.get("id"):
        raise VOPedidoError(f"VO {venta.get('numero')}: la devolución no ha devuelto id.")
    return datos


# --- Generar el envío de una venta (captura real 04/11/2026, VO-2631159) --------
#   POST /envios/regenerar/pendiente {"presupuesto_id": 90137, "servicio_envio_id": 99596}
#   servicio_envio_id = id de la fila presupuesto.servicios_envio[] (NO el tipo 56)
#   -> data {numero_seguimiento, codigo_envio}, "Envios de venta generados correctamente."
# Reserva la recogida real con el transportista.

def generar_envio(sesion: vc.SesionVO, cli: httpx.Client, presupuesto_id: int,
                  fila_servicio_id: int) -> str:
    datos = _peticion(sesion, cli, "POST", "/envios/regenerar/pendiente", json={
        "presupuesto_id": int(presupuesto_id), "servicio_envio_id": int(fila_servicio_id)})
    seguimiento = str((datos or {}).get("numero_seguimiento") or "").strip()
    if not seguimiento:
        raise VOPedidoError(f"VO: el envío del presupuesto {presupuesto_id} no ha devuelto "
                            "número de seguimiento.")
    return seguimiento


def venta_del_pedido(sesion: vc.SesionVO, cli: httpx.Client, codigo_pedido: str) -> dict | None:
    """La venda amb aquest codi de pedido exacte (o None)."""
    ventas = vc.lista_desde_respuesta(vc.buscar_ventas_por_pedido(sesion, cli, codigo_pedido))
    return next((v for v in ventas if str(v.get("codigo_pedido")) == str(codigo_pedido)), None)
