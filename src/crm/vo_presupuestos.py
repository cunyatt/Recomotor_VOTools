"""Presupuestos de VO de un cliente (por teléfono) y sus acciones.

Capturado de verdad el 07/11/2026 (VO del usuario, con sus propios presupuestos):

- Buscar: ``GET /presupuestos?page=1&search=<teléfono>&responsable=-1`` →
  ``{data: {presupuestos: [...], total_items}}``. Cada uno trae ``id, numero
  (PVO-…), fecha, total, total_envio, total_iva, expirado, fecha_expirado,
  aceptado, es_venta, checkout_id, cliente{nombre, telefono}, piezas[{nombre,
  tipo_garantia_id, …}]``.
- PDF: ``GET /presupuestos/generate_pdf/{id}`` → el PDF directamente.
- Reactivar: ``GET /presupuestos/{id}/enable`` (GET que cambia datos: alarga
  ``fecha_expirado``).
- Abrir: web ``/presupuesto/{id}``. Checkout: ``…/checkout/{checkout_id}``.
- Factura (comprobado 07/11/2026): el presupuesto no trae la venta; se busca con
  ``/ventas?search=<PVO-...>`` y se coge la venta con ``presupuesto_id`` = su id ->
  ``factura_id`` -> ``/facturas/generate_pdf/{id}`` (URL S3 firmada, acaba en
  ``VO-....pdf``, caduca en 300 s) -> se envía esa URL tal cual.
- Mensaje predefinido: lo arma la web de VO sin llamar a nada (al pulsar el
  número del presupuesto); aquí se reproduce igual (texto real + su código).
"""

from __future__ import annotations

import re

import httpx

import src.crm.vo_client as vc

WEB = "https://ventaonline.recomotor.com"
CHECKOUT = "https://checkout.ventaonline.recomotor.com/checkout/{}"
_TIMEOUT = 60.0
SIN_GARANTIA = ("En el caso de las centralitas y piezas con componentes eléctricos no podemos "
                "ofrecer garantía, ya que una vez las vendemos, solo con montarlas en el "
                "vehículo pueden quedar inservibles, ya sea por una programación fallida o "
                "cortocircuito en el vehículo del cliente.")


class PresupuestosError(RuntimeError):
    pass


def _pedir(sesion: vc.SesionVO, cli: httpx.Client, ruta: str, **kwargs) -> httpx.Response:
    try:
        r = cli.get(f"{vc.VO_BASE}{ruta}", headers=vc._headers(sesion, cli), timeout=_TIMEOUT,
                    **kwargs)
    except httpx.HTTPError as e:
        raise PresupuestosError(f"VO: error de red: {e}") from None
    if r.status_code >= 400:
        raise PresupuestosError(f"VO: HTTP {r.status_code} en {ruta.split('?')[0]}")
    return r


def buscar_por_telefono(sesion: vc.SesionVO, cli: httpx.Client, telefono: str) -> list[dict]:
    datos = _pedir(sesion, cli, "/presupuestos", params={
        "page": "1", "search": telefono, "responsable": "-1"}).json()
    presupuestos = ((datos or {}).get("data") or {}).get("presupuestos") or []
    return sorted(presupuestos, key=lambda p: str(p.get("fecha") or ""), reverse=True)


RE_PEDIDO_ECOOPARTS = re.compile(r"^EP\d{6,}$")


def buscar_por_pedido(sesion: vc.SesionVO, cli: httpx.Client, codigo: str) -> list[dict]:
    """Pedido de Ecooparts («EP…», usuario 07/11/2026). El buscador de presupuestos
    no lo encuentra; el de ventas sí (``codigo_pedido`` exacto) y la venta trae
    ``presupuesto_id``: se lee ese presupuesto (mismos campos que la lista)."""
    try:
        ventas = vc.lista_desde_respuesta(vc.buscar_ventas_por_pedido(sesion, cli, codigo))
    except httpx.HTTPError as e:
        raise PresupuestosError(f"VO: no se ha podido buscar el pedido: {e}") from None
    salida = []
    for v in ventas:
        if str(v.get("codigo_pedido") or "").strip() != codigo or not v.get("presupuesto_id"):
            continue
        datos = _pedir(sesion, cli, f"/presupuestos/{v['presupuesto_id']}").json() or {}
        p = datos.get("data") if isinstance(datos.get("data"), dict) else datos
        if p:
            salida.append({**p, "_venta": v})
    return sorted(salida, key=lambda p: str(p.get("fecha") or ""), reverse=True)


def buscar(sesion: vc.SesionVO, cli: httpx.Client, texto: str) -> list[dict]:
    """Teléfono (WhatsApp) o código de pedido de Ecooparts."""
    texto = (texto or "").strip()
    if RE_PEDIDO_ECOOPARTS.match(texto):
        return buscar_por_pedido(sesion, cli, texto)
    return buscar_por_telefono(sesion, cli, texto)


def pdf(sesion: vc.SesionVO, cli: httpx.Client, presupuesto_id: int | str) -> bytes:
    r = _pedir(sesion, cli, f"/presupuestos/generate_pdf/{presupuesto_id}")
    if not r.content.lstrip().startswith(b"%PDF"):
        raise PresupuestosError("VO no ha devuelto un PDF.")
    return cabecera_al_principio(r.content)


def cabecera_al_principio(contenido: bytes) -> bytes:
    """VO genera el PDF del presupuesto con un salto de línea ANTES de ``%PDF``
    (visto 07/11/2026). respond.io/WhatsApp reconocen el tipo por los primeros
    bytes y así lo descartan sin avisar. Se pasa ese hueco a detrás de la línea de
    cabecera: misma longitud, así las posiciones de la tabla xref siguen valiendo."""
    hueco = len(contenido) - len(contenido.lstrip())
    if not hueco:
        return contenido
    fin = contenido.find(b"\n", hueco) + 1 or len(contenido)
    return contenido[hueco:fin] + contenido[:hueco] + contenido[fin:]


def reactivar(sesion: vc.SesionVO, cli: httpx.Client, presupuesto_id: int | str) -> None:
    _pedir(sesion, cli, f"/presupuestos/{presupuesto_id}/enable")


def venta_de(sesion: vc.SesionVO, cli: httpx.Client, p: dict) -> dict | None:
    """La venta de VO que salió de este presupuesto (None si no se vendió)."""
    if not p.get("es_venta"):
        return None
    if p.get("_venta"):                        # ya viene de buscar_por_pedido
        return p["_venta"]
    try:
        ventas = vc.lista_desde_respuesta(vc.buscar_ventas_por_pedido(sesion, cli, p.get("numero")))
    except httpx.HTTPError as e:
        raise PresupuestosError(f"VO: no se ha podido buscar la venta: {e}") from None
    return next((v for v in ventas if str(v.get("presupuesto_id")) == str(p.get("id"))), None)


def url_factura(sesion: vc.SesionVO, cli: httpx.Client, p: dict) -> tuple[str, str]:
    """(código «VO-…», URL S3 firmada del PDF) de la factura de la venta del
    presupuesto. La URL acaba en «VO-….pdf» y caduca a los 5 minutos (de sobra:
    respond.io la descarga al momento). respond.io pone al archivo el nombre del
    final de la URL, así que la factura llega con su número."""
    venta = venta_de(sesion, cli, p)
    if not venta or not venta.get("factura_id"):
        raise PresupuestosError(f"{p.get('numero')} no tiene factura en VO.")
    try:
        url = vc.extraer_url_pdf(vc.generar_pdf_factura(sesion, cli, venta["factura_id"]))
    except httpx.HTTPError as e:
        raise PresupuestosError(f"VO: no se ha podido generar la factura: {e}") from None
    return vc.extraer_codigo_factura(venta) or f"factura {venta['factura_id']}", url


def texto_pdf_presupuesto(p: dict) -> str:
    """Va antes del PDF: WhatsApp lo muestra como «download.pdf» (usuario 07/11/2026:
    se deja así y se avisa con un mensaje)."""
    return f"Le pasamos el PDF del presupuesto *{p.get('numero')}*."


def pdf_factura(sesion: vc.SesionVO, cli: httpx.Client, p: dict) -> tuple[str, bytes]:
    """(«VO-….pdf», PDF) de la factura: para las plataformas a las que hay que
    subir el archivo (Ecooparts)."""
    codigo, url = url_factura(sesion, cli, p)
    try:
        contenido = vc.descargar_pdf(url)
    except httpx.HTTPError as e:
        raise PresupuestosError(f"VO: no se ha podido descargar la factura: {e}") from None
    if not contenido.lstrip().startswith(b"%PDF"):
        raise PresupuestosError("VO no ha devuelto un PDF de la factura.")
    return f"{codigo}.pdf", cabecera_al_principio(contenido)


# --- Datos para la pantalla ---------------------------------------------------------

def url_presupuesto(p: dict) -> str:
    return f"{WEB}/presupuesto/{p.get('id')}"


def url_checkout(p: dict) -> str:
    return CHECKOUT.format(p.get("checkout_id") or "") if p.get("checkout_id") else ""


def estado(p: dict) -> str:
    if p.get("es_venta"):
        return "Venta"
    if p.get("expirado"):
        return "Caducado"
    return "Activo"


def numero_js(valor) -> str:
    """Como pinta un número JavaScript: 85.2 → «85.2», 85.0 → «85»."""
    try:
        n = float(valor)
    except (TypeError, ValueError):
        return str(valor or "0")
    return str(int(n)) if n == int(n) else repr(n)


def texto_garantia(piezas: list[dict]) -> str:
    """Igual que la web de VO: solo cuentan las piezas con garantía 3 (1 año) o 4
    (2 años)."""
    con = [p for p in piezas if p.get("tipo_garantia_id") in (3, 4)]
    if not con:
        return SIN_GARANTIA
    tipos = {p.get("tipo_garantia_id") for p in con}
    texto = "La pieza " if len(con) == 1 else "Las piezas "
    texto += "".join(f"{p.get('nombre') or ''}, " for p in con)
    texto += "tiene una garantía de " if len(con) == 1 else "tienen una garantía de "
    if 3 in tipos:
        texto += "1" + (" y 2 años." if 4 in tipos else " año")
    else:
        texto += "2 años."
    return texto


def mensaje_predefinido(p: dict, atendido_por: str) -> str:
    """El texto que copia VO al pulsar el número del presupuesto (capturado de
    verdad 07/11/2026). ``atendido_por`` = usuario de VO de quien lo envía."""
    nombre = (atendido_por or "").strip()
    nombre = nombre[:1].upper() + nombre[1:]
    try:
        envio = f"{float(p.get('total_envio') or 0):.2f}"
    except (TypeError, ValueError):
        envio = "0.00"
    return (f"El presupuesto *{p.get('numero')}*, tiene un precio de {numero_js(p.get('total'))}€ "
            f" + {envio}€ de transporte + IVA = *{numero_js(p.get('total_iva'))}€ en TOTAL*. "
            f"Para ver los detalles del presupuesto *y para realizar el pedido*, entra en el "
            f"siguiente enlace: {url_checkout(p)}. Por favor, no olvides revisar las "
            f"condiciones antes de hacer la compra. {texto_garantia(p.get('piezas') or [])} "
            f"Le ha atendido *{nombre}*.")


# --- Envío al cliente (pedido 07/11/2026): 1) disponible + km + garantía, 2) fotos del
# ERP, 3) el mensaje predefinido. Texto 1 propuesto (pendiente de que el usuario lo fije).
# Piezas mecánicas = 2 años o 40.000 km. Tipos de pieza de la tabla del usuario (07/11/2026):
# caja de cambios, cajas transfer, diferenciales y motores (los eléctricos solo existen en
# el ERP). Se mira el tipo de VO (pieza.tipo_pieza_id) y el del ERP (ficha.tipo_pieza_id).
GARANTIA_MECANICA = "2 años o 40.000 km"
TIPOS_MECANICOS_VO = frozenset({
    55,                    # CAJA CAMBIOS
    56, 205, 230, 1764,    # CAJA TRANSFER
    58, 59, 60, 1320,      # DIFERENCIAL CENTRAL / DELANTERO / TRASERO
    406,                   # MOTOR COMPLETO
})
TIPOS_MECANICOS_ERP = frozenset({
    97,                    # CAJA CAMBIOS
    104,                   # CAJA TRANSFER
    167, 168, 169,         # DIFERENCIAL CENTRAL / DELANTERO / TRASERO
    297,                   # MOTOR COMPLETO
    298, 299, 308,         # MOTOR ELECTRICO DELANTERO / TRASERO, MOTOR TRACCION
})


def _entero(valor) -> int | None:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


def es_mecanica(pieza: dict, ficha: dict | None = None) -> bool:
    """``ficha`` = la del ERP (``erp.ficha_por_id``), con su ``tipo_pieza_id``."""
    return (_entero(pieza.get("tipo_pieza_id")) in TIPOS_MECANICOS_VO
            or _entero((ficha or {}).get("tipo_pieza_id")) in TIPOS_MECANICOS_ERP)


def garantia_pieza(pieza: dict, ficha: dict | None = None) -> str:
    if es_mecanica(pieza, ficha):
        return GARANTIA_MECANICA
    return {3: "1 año", 4: "2 años"}.get(pieza.get("tipo_garantia_id"), "")


def texto_disponible(p: dict, fichas: dict | None = None) -> str:
    """``fichas`` = {id_referencia_plataforma: ficha del ERP}; el kilometraje
    (``km`` de la ficha) solo se dice en las piezas mecánicas."""
    partes = []
    for pz in p.get("piezas") or []:
        ficha = (fichas or {}).get(str(pz.get("id_referencia_plataforma"))) or {}
        frase = f"tenemos disponible la pieza *{pz.get('nombre') or ''}*."
        km = _entero(ficha.get("km"))
        if es_mecanica(pz, ficha) and km:
            frase += f" Kilometraje: {km:,} km.".replace(",", ".")
        garantia = garantia_pieza(pz, ficha)
        if garantia:
            frase += f" Garantía: {garantia}."
        partes.append(frase)
    return ("Hola, " + " ".join(partes)) if partes else ""
