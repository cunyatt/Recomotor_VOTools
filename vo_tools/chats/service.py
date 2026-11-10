"""Bandeja de chats: lógica sin interfaz.

- ``actualizar``: pide a cada plataforma configurada lo nuevo desde la última
  consulta y lo une a la caché local (sin duplicados). Solo LEE.
- ``cargar_hilo``: mensajes de una conversación (de la plataforma + caché).
- ``enviar``: ESCRIBE al cliente. Solo tras pulsar «Enviar» y confirmar
  (``confirmado=True``). Antes vuelve a leer el hilo: si otro compañero ha
  contestado desde que se abrió, se para y avisa (sin servidor no hay otra
  forma de saberlo).

Una plataforma que falla no tumba las demás: su error vuelve aparte.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import re

import httpx

from recomotor_conectors.chats import drive, medios, traduccion
from recomotor_conectors.chats.cache import CacheChats
from recomotor_conectors.chats.errores import SinCredencialesChatError
from recomotor_conectors.chats.modelo import (
    COMENTARIO,
    ENTRANTE,
    SALIENTE,
    ConectorChat,
    Conversacion,
    Mensaje,
    ordenar,
)

INTERVALO_MINUTOS = 5          # decisión del usuario 07/11/2026
_PRIMERA_CONSULTA = timedelta(days=14)   # sin caché: lo de las dos últimas semanas
_SOLAPE = timedelta(minutes=10)          # margen por relojes / mensajes que tardan en salir
_TIMEOUT = 40.0


class ChatsError(RuntimeError):
    pass


class YaRespondidaError(ChatsError):
    """Alguien ha respondido en el hilo desde que se abrió."""


@dataclass
class ResultadoActualizacion:
    conversaciones: list[Conversacion]
    errores: dict[str, str] = field(default_factory=dict)   # nombre plataforma → texto
    sin_configurar: list[str] = field(default_factory=list)

    @property
    def pendientes(self) -> int:
        return sum(1 for c in self.conversaciones if c.pendiente)


def _fabricas() -> list[tuple[str, Callable[[], ConectorChat]]]:
    """(nombre, crear) de cada plataforma. ``crear`` lanza si faltan credenciales."""
    from recomotor_conectors.chats import ebay, ecooparts, francecasse, opisto, ovoko, recambiofacil, respondio
    return [("WhatsApp (respond.io)", respondio.ConectorRespondio),
            ("eBay", ebay.ConectorEbay),
            ("Ecooparts", ecooparts.ConectorEcooparts),
            ("Ovoko", ovoko.ConectorOvoko),
            ("Recambiofacil", recambiofacil.ConectorRecambiofacil),
            ("Opisto", opisto.ConectorOpisto),
            ("FranceCasse", francecasse.ConectorFranceCasse)]


def conectores() -> tuple[list[ConectorChat], list[str]]:
    """Conectores listos y nombres de los que no tienen credenciales."""
    listos, faltan = [], []
    for nombre, crear in _fabricas():
        try:
            listos.append(crear())
        except SinCredencialesChatError:
            faltan.append(nombre)
    return listos, faltan


def actualizar(cache: CacheChats | None = None, *, ahora: datetime | None = None,
               lista: list[ConectorChat] | None = None,
               faltan: list[str] | None = None) -> ResultadoActualizacion:
    cache = cache or CacheChats()
    ahora = ahora or datetime.now(timezone.utc)
    if lista is None:
        lista, faltan = conectores()
    errores: dict[str, str] = {}
    with httpx.Client(timeout=_TIMEOUT) as cli:
        for con in lista:
            previa = cache.ultima_consulta.get(con.clave)
            desde = (previa - _SOLAPE) if previa else ahora - _PRIMERA_CONSULTA
            if hasattr(con, "conocidas"):   # p. ej. eBay: para no duplicar y elegir ventana
                con.conocidas = [c for c in cache.conversaciones if c.plataforma == con.clave]
            try:
                nuevas = con.conversaciones(cli, desde)
            except Exception as e:  # noqa: BLE001 — una plataforma no tumba las demás
                errores[con.nombre] = str(e) or e.__class__.__name__
                continue
            if getattr(con, "instantanea", False):
                cache.reemplazar_plataforma(con.clave, nuevas)
            else:
                cache.poner_conversaciones(nuevas)
            cache.ultima_consulta[con.clave] = ahora
    cache.guardar(ahora)
    medios.purgar()
    _limpiar_drive()
    return ResultadoActualizacion(ordenar(cache.conversaciones), errores, list(faltan or []))


def _limpiar_drive() -> None:
    """Borra de Google Drive los archivos enviados hace más de un día. Un fallo aquí
    no importa: se reintenta en la siguiente actualización."""
    if not drive.disponible():
        return
    try:
        with httpx.Client(timeout=_TIMEOUT) as cli:
            drive.DriveTemporal().limpiar(cli)
    except Exception:  # noqa: BLE001
        pass


def _conector(plataforma: str, lista: list[ConectorChat] | None) -> ConectorChat:
    if lista is None:
        lista, _ = conectores()
    for con in lista:
        if con.clave == plataforma:
            return con
    raise ChatsError("Esta plataforma no está configurada en este PC (Contraseñas…).")


def _conversacion(cache: CacheChats, clave: str) -> Conversacion:
    conv = cache.conversacion(clave)
    if conv is None:
        raise ChatsError("La conversación ya no está en la bandeja. Pulsa «Actualizar».")
    return conv


def cargar_hilo(clave: str, cache: CacheChats | None = None,
                lista: list[ConectorChat] | None = None) -> tuple[Conversacion, list[Mensaje]]:
    cache = cache or CacheChats()
    conv = _conversacion(cache, clave)
    con = _conector(conv.plataforma, lista)
    with httpx.Client(timeout=_TIMEOUT) as cli:
        mensajes = cache.poner_mensajes(clave, con.mensajes(cli, conv))
        medios.descargar_imagenes(cli, mensajes)   # miniaturas para pintarlas en el hilo
        traducir_hilo(cli, conv, mensajes)
    _resumir(conv, mensajes)
    cache.guardar()
    recopilar_ejemplos(conv, mensajes)
    return conv, mensajes


def recopilar_ejemplos(conv: Conversacion, mensajes: list[Mensaje]) -> int:
    """Guarda (anonimizadas) nuestras respuestas de este hilo como ejemplos para
    entrenar al agente de IA (usuario 08/11/2026). Las ya guardadas se saltan; nunca
    rompe la carga del hilo."""
    try:
        from src.ia import almacen, ejemplos
        if almacen.desactivado():
            return 0
        return almacen.almacen().anadir(almacen.EJEMPLOS, ejemplos.construir(conv, mensajes))
    except Exception:  # noqa: BLE001 — los ejemplos nunca frenan el chat
        return 0


# --- Traducciones (DeepL) --------------------------------------------------------

MAX_TRADUCIR_POR_HILO = 5        # coste de DeepL (decisión del usuario 07/11/2026)
MIN_CARACTERES_IDIOMA = 15       # más corto no decide el idioma de la conversación


def a_traducir(mensajes: list[Mensaje]) -> list[Mensaje]:
    """Solo lo que hay que leer: los mensajes del cliente posteriores a nuestra
    última respuesta (como mucho ``MAX_TRADUCIR_POR_HILO``). Si ya está respondida,
    solo el último del cliente (para saber su idioma). Lo ya traducido no cuenta."""
    ultimo_nuestro = max((i for i, m in enumerate(mensajes) if m.direccion != ENTRANTE),
                         default=-1)
    del_cliente = [m for m in mensajes if m.direccion == ENTRANTE and m.texto.strip()]
    sin_responder = [m for m in mensajes[ultimo_nuestro + 1:]
                     if m.direccion == ENTRANTE and m.texto.strip()]
    elegidos = sin_responder[-MAX_TRADUCIR_POR_HILO:] or del_cliente[-1:]
    return [m for m in elegidos if not m.idioma]


def traducir_hilo(cli: httpx.Client, conv: Conversacion, mensajes: list[Mensaje],
                  traductor: traduccion.Traductor | None = None) -> None:
    """Traduce al castellano los mensajes del cliente que hay que leer
    (``a_traducir``) y deja en ``conv.extra["idioma"]`` el idioma del cliente (el
    de su último mensaje). Si DeepL no está configurado o falla, el hilo se ve
    igual."""
    conv.extra.pop("error_traduccion", None)
    pendientes = a_traducir(mensajes)
    if pendientes:
        try:
            traductor = traductor or traduccion.Traductor()
            hechos = traductor.traducir(cli, [m.texto for m in pendientes],
                                        traduccion.CASTELLANO)
        except SinCredencialesChatError:
            hechos = []
        except Exception as e:  # noqa: BLE001 — sin traducción, pero el hilo se ve
            conv.extra["error_traduccion"] = str(e)
            hechos = []
        for m, (texto, idioma) in zip(pendientes, hechos):
            # Idiomas raros = detección mala (visto de verdad 07/11/2026: «Eiii» → OM,
            # oromo): ni traducción ni idioma.
            if idioma not in traduccion.NOMBRES:
                m.idioma, m.traduccion = "?", ""
                continue
            m.idioma = idioma
            m.traduccion = "" if idioma == traduccion.CASTELLANO else texto
    # Idioma del cliente: el de su último mensaje con texto suficiente (los cortos,
    # «ok», «Eiii»…, engañan a DeepL); si no hay, el de cualquiera.
    del_cliente = [m for m in mensajes if m.direccion == ENTRANTE
                   and m.idioma in traduccion.NOMBRES]   # también los ya guardados
    largos = [m for m in del_cliente if len(m.texto.strip()) >= MIN_CARACTERES_IDIOMA]
    if largos or del_cliente:
        conv.extra["idioma"] = (largos or del_cliente)[-1].idioma


def hay_que_traducir(conv: Conversacion | None) -> bool:
    """Cliente con idioma conocido distinto del castellano y DeepL configurado."""
    idioma = (conv.extra.get("idioma") if conv else "") or ""
    return bool(idioma in traduccion.NOMBRES and idioma != traduccion.CASTELLANO
                and traduccion.disponible())


def traducir_salida(texto: str, idioma: str,
                    traductor: traduccion.Traductor | None = None) -> str:
    """Nuestro texto (castellano) → idioma del cliente."""
    with httpx.Client(timeout=_TIMEOUT) as cli:
        traductor = traductor or traduccion.Traductor()
        ((traducido, _),) = traductor.traducir(cli, [texto], idioma,
                                               origen=traduccion.CASTELLANO)
    return traducido


def _resumir(conv: Conversacion, mensajes: list[Mensaje]) -> None:
    """El último mensaje del hilo manda sobre el resumen de la lista. Los
    comentarios internos no cuentan (no responden al cliente)."""
    mensajes = [m for m in mensajes if m.direccion != COMENTARIO]
    if not mensajes:
        return
    ultimo = mensajes[-1]
    if conv.fecha_ultimo is None or ultimo.fecha >= conv.fecha_ultimo:
        conv.fecha_ultimo = ultimo.fecha
        conv.ultimo_texto = ultimo.texto
        conv.ultima_direccion = ultimo.direccion
    # eBay: una oferta activa sigue pendiente aunque después le hayamos escrito.
    if conv.plataforma == "ebay" and any(m.original.get("negotiation_id") for m in mensajes):
        conv.ultima_direccion = ENTRANTE
    # Opisto y FranceCasse ponen el estado ellos mismos: al responder, que no siga
    # diciendo «Sin leer» / «Sin responder» hasta la próxima actualización.
    if conv.plataforma in ("opisto", "francecasse"):
        conv.estado_plataforma = ("Sin responder" if conv.ultima_direccion == ENTRANTE
                                  else "Respondida")


def ultimo_id(mensajes: list[Mensaje]) -> str:
    return mensajes[-1].id_externo if mensajes else ""


def respuestas_nuevas(mensajes: list[Mensaje], visto_hasta: str) -> list[Mensaje]:
    """Mensajes NUESTROS llegados después de ``visto_hasta``."""
    ids = [m.id_externo for m in mensajes]
    if visto_hasta in ids:
        nuevos = mensajes[ids.index(visto_hasta) + 1:]
    else:
        nuevos = mensajes if visto_hasta else []
    return [m for m in nuevos if m.direccion == SALIENTE]


# --- Gestión (asignar / cerrar): solo plataformas que lo permiten (respond.io) ----

def gestionable(conv: Conversacion | None) -> bool:
    return bool(conv and conv.plataforma == "respondio")


def archivable(conv: Conversacion | None) -> bool:
    """Ecooparts: «Archivar» (sale de la bandeja; usuario 07/11/2026). Opisto:
    «Cerrar consulta» (como en Opisto Connect, 08/11/2026). FranceCasse: «Archiver»
    de su web (08/11/2026)."""
    return bool(conv and conv.plataforma in ("ecooparts", "opisto", "francecasse"))


def agentes(plataforma: str = "respondio",
            lista: list[ConectorChat] | None = None) -> list[tuple[str, str, str]]:
    con = _conector(plataforma, lista)
    if not hasattr(con, "agentes"):
        raise ChatsError(f"{con.nombre} no tiene agentes que asignar.")
    with httpx.Client(timeout=_TIMEOUT) as cli:
        return con.agentes(cli)


def asignar(clave: str, agente: tuple[str, str, str] | None, *, confirmado: bool,
            cache: CacheChats | None = None,
            lista: list[ConectorChat] | None = None) -> Conversacion:
    """``agente`` = (id, nombre, equipo); None = quitar el asignado."""
    if not confirmado:
        raise ChatsError("Falta confirmar.")
    cache = cache or CacheChats()
    conv = _conversacion(cache, clave)
    con = _conector(conv.plataforma, lista)
    if not hasattr(con, "asignar"):
        raise ChatsError(f"{con.nombre} no permite asignar desde aquí.")
    with httpx.Client(timeout=_TIMEOUT) as cli:
        con.asignar(cli, conv, agente[0] if agente else None)
    conv.extra.pop("asignado", None)
    conv.extra.pop("equipo", None)
    if agente:
        conv.extra["asignado"] = agente[1]
        if agente[2]:
            conv.extra["equipo"] = agente[2]
    cache.guardar()
    return conv


def comentar(clave: str, texto: str, *, cache: CacheChats | None = None,
             lista: list[ConectorChat] | None = None) -> Mensaje:
    """Comentario interno en respond.io (``texto`` ya con ``{{@user.ID}}`` para las
    menciones). No cambia «pendiente / respondida»."""
    cache = cache or CacheChats()
    conv = _conversacion(cache, clave)
    con = _conector(conv.plataforma, lista)
    if not hasattr(con, "comentar"):
        raise ChatsError(f"{con.nombre} no tiene comentarios internos.")
    with httpx.Client(timeout=_TIMEOUT) as cli:
        nuevo = con.comentar(cli, conv, texto)
    cache.poner_mensajes(clave, [nuevo])
    cache.guardar()
    return nuevo


def cerrar(clave: str, *, confirmado: bool, cache: CacheChats | None = None,
           lista: list[ConectorChat] | None = None) -> None:
    if not confirmado:
        raise ChatsError("Falta confirmar.")
    cache = cache or CacheChats()
    conv = _conversacion(cache, clave)
    con = _conector(conv.plataforma, lista)
    if not hasattr(con, "cerrar"):
        raise ChatsError(f"{con.nombre} no permite cerrar desde aquí.")
    with httpx.Client(timeout=_TIMEOUT) as cli:
        con.cerrar(cli, conv)
    # Cerrada = fuera de la bandeja (con sus mensajes).
    cache.conversaciones = [c for c in cache.conversaciones if c.clave != clave]
    cache.mensajes.pop(clave, None)
    cache.guardar()


# Tipos que se pueden ENVIAR por plataforma (lo mismo que ``Capacidades.adjuntos`` de
# cada conector; aquí para que la pantalla lo sepa sin crear conectores).
ADJUNTOS_ENVIABLES = {"ebay": ("imagen",),
                      "respondio": ("imagen", "video", "audio", "archivo"),
                      "ecooparts": ("imagen", "archivo"),
                      "ovoko": ("imagen", "archivo"),
                      "recambiofacil": ("imagen", "archivo"),
                      "francecasse": ("imagen", "archivo")}
# FranceCasse: su formulario tiene un solo «Fichier joint» (visto 08/11/2026).
MAX_ADJUNTOS = {"ecooparts": 10, "ovoko": 10, "francecasse": 1}   # el resto, 5
FILTRO_ARCHIVOS = {
    "ecooparts": "Imágenes y PDF (*.jpg *.jpeg *.png *.gif *.webp *.pdf)",
    "ovoko": "Imágenes y PDF (*.jpg *.jpeg *.png *.gif *.webp *.pdf)",
    "recambiofacil": "Imágenes y PDF (*.jpg *.jpeg *.png *.gif *.webp *.pdf)",
    "francecasse": "Imágenes y PDF (*.jpg *.jpeg *.png *.gif *.webp *.pdf)",
    "ebay": "Imágenes (*.jpg *.jpeg *.png *.gif *.webp)",
    "respondio": "Imágenes, vídeos, audios y PDF (*.jpg *.jpeg *.png *.webp *.mp4 *.3gp "
                 "*.mp3 *.ogg *.opus *.m4a *.aac *.amr *.pdf)",
}


def ventana_cerrada(conv: Conversacion | None, ahora: datetime | None = None) -> bool:
    """WhatsApp: más de 24 h desde el último mensaje del cliente → solo plantilla
    (pedido 09/11/2026). El conector relee la hora al abrir el chat y al enviar."""
    if not conv or conv.plataforma != "respondio":
        return False
    from recomotor_conectors.chats import respondio
    from recomotor_conectors.chats.modelo import fecha_iso
    return respondio.ventana_cerrada(fecha_iso(conv.extra.get("ultimo_entrante")), ahora)


def admite_adjuntos(conv: Conversacion | None) -> bool:
    if not conv or not ADJUNTOS_ENVIABLES.get(conv.plataforma):
        return False
    if ventana_cerrada(conv):   # WhatsApp con la ventana de 24 h cerrada: solo plantilla
        return False
    if conv.plataforma == "respondio":   # necesita el enlace temporal de Google Drive
        return drive.disponible()
    return True


def enviar(clave: str, texto: str, *, confirmado: bool, visto_hasta: str,
           forzar: bool = False, adjuntos: list[str] | None = None, original: str = "",
           cache: CacheChats | None = None,
           lista: list[ConectorChat] | None = None) -> Mensaje:
    """``visto_hasta`` = id del último mensaje que tenía la pantalla al escribir;
    ``adjuntos`` = rutas de ficheros del PC; ``original`` = lo escrito en castellano
    cuando ``texto`` es su traducción al idioma del cliente."""
    if not confirmado:
        raise ChatsError("Falta confirmar el envío.")
    texto = (texto or "").strip()
    if not texto and not adjuntos:
        raise ChatsError("El mensaje está vacío.")
    cache = cache or CacheChats()
    conv = _conversacion(cache, clave)
    con = _conector(conv.plataforma, lista)
    if not con.capacidades.responder:
        raise ChatsError(f"{con.nombre} no permite responder desde aquí: ábrelo en su web.")
    rutas = [Path(a) for a in adjuntos or []]
    if rutas and not con.capacidades.adjuntos:
        raise ChatsError(f"{con.nombre}: enviar archivos todavía no está disponible.")
    with httpx.Client(timeout=_TIMEOUT) as cli:
        mensajes = cache.poner_mensajes(clave, con.mensajes(cli, conv))
        otros = [] if forzar else respuestas_nuevas(mensajes, visto_hasta)
        if otros:
            quien = otros[-1].autor or "Otra persona"
            raise YaRespondidaError(f"{quien} ya ha respondido en este chat: "
                                    f"«{otros[-1].texto[:120]}». Revisa antes de enviar.")
        enviado = (con.responder(cli, conv, texto, rutas) if rutas
                   else con.responder(cli, conv, texto))
    if original and original.strip() != texto:
        enviado.traduccion = original.strip()
        enviado.idioma = str(conv.extra.get("idioma") or "")
    mensajes = cache.poner_mensajes(clave, [enviado])
    _resumir(conv, mensajes)
    cache.guardar()
    return enviado


# --- Enviar el presupuesto al cliente (pedido 07/11/2026) ---------------------------
def enviar_pdf(clave: str, nombre: str, contenido: bytes, texto: str = "", *,
               cache: CacheChats | None = None,
               lista: list[ConectorChat] | None = None) -> str:
    """Envía un PDF (presupuesto o factura de VO) al cliente como archivo. Va por
    el enlace temporal de Google Drive (como los adjuntos); el fichero local se
    borra al terminar. respond.io lo nombra «download.pdf» (toma el final de la
    URL de Drive), por eso ``texto`` (si hay) va antes diciendo qué es."""
    import shutil
    import tempfile
    cache = cache or CacheChats()
    conv = _conversacion(cache, clave)
    if not admite_adjuntos(conv):
        raise ChatsError("Para enviar PDF a WhatsApp hace falta el permiso de Google Drive."
                         if conv.plataforma == "respondio"
                         else "Esta conversación no admite archivos.")
    con = _conector(conv.plataforma, lista)
    carpeta = Path(tempfile.mkdtemp(prefix="votools_pdf_"))
    try:
        ruta = carpeta / nombre
        ruta.write_bytes(contenido)
        with httpx.Client(timeout=_TIMEOUT) as cli:
            enviado = con.responder(cli, conv, texto, [ruta])
    finally:
        shutil.rmtree(carpeta, ignore_errors=True)
    for a in enviado.adjuntos:
        a.local = ""
    mensajes = cache.poner_mensajes(clave, [enviado])
    _resumir(conv, mensajes)
    cache.guardar()
    return f"{nombre} enviado al cliente."


def enviar_contraoferta(clave: str, precio_eur: float, *, confirmado: bool,
                        negotiation_id: str = "",
                        cache: CacheChats | None = None,
                        lista: list[ConectorChat] | None = None) -> str:
    if not confirmado:
        raise ChatsError("Falta confirmar.")
    cache = cache or CacheChats()
    conv = _conversacion(cache, clave)
    con = _conector(conv.plataforma, lista)
    if conv.plataforma == "ebay":
        return _oferta_ebay(con, conv, negotiation_id, "counter", precio_eur)
    if not hasattr(con, "contraoferta"):
        raise ChatsError(f"{con.nombre} no tiene contraoferta de precio.")
    part_sku = conv.extra.get("id_pieza_ovoko") or ""
    buyer_id = conv.extra.get("buyer_id") or ""
    if not (part_sku and buyer_id):
        raise ChatsError("Faltan datos de la pieza o del comprador para hacer contraoferta.")
    currencies = list(conv.extra.get("currencies") or ["EUR"])
    con.contraoferta(part_sku, buyer_id, precio_eur, currencies)
    return f"Contraoferta de {precio_eur:.2f} € enviada."


def oferta_activa(conv: Conversacion | None, mensajes: list[Mensaje]) -> str:
    """negotiation_id de l'oferta activa (STARTED) del hilo, o '' si no n'hi ha.
    eBay: solo llegan las ofertas activas (BestOfferID)."""
    if not conv or conv.plataforma not in ("ovoko", "ebay"):
        return ""
    for m in reversed(mensajes):
        if m.original.get("oferta_cerrada"):
            return ""
        nid = m.original.get("negotiation_id")
        if nid and m.direccion == ENTRANTE:
            return str(nid)
    return ""


def responder_oferta(clave: str, negotiation_id: str, accion: str, *,
                     confirmado: bool,
                     cache: CacheChats | None = None,
                     lista: list[ConectorChat] | None = None) -> str:
    """Acepta o rechaza una oferta de precio de Ovoko.

    ``accion`` = ``"accept"`` | ``"reject"``.
    """
    if not confirmado:
        raise ChatsError("Falta confirmar.")
    if accion not in ("accept", "reject"):
        raise ChatsError("Acción no válida.")
    cache = cache or CacheChats()
    conv = _conversacion(cache, clave)
    con = _conector(conv.plataforma, lista)
    if conv.plataforma == "ebay":
        return _oferta_ebay(con, conv, negotiation_id, accion)
    if not hasattr(con, "aceptar_oferta"):
        raise ChatsError(f"{con.nombre} no tiene ofertas de precio.")
    part_sku = conv.extra.get("id_pieza_ovoko") or ""
    if not part_sku:
        raise ChatsError("Falta el SKU de la pieza (actualiza la bandeja).")
    if accion == "accept":
        con.aceptar_oferta(negotiation_id, part_sku)
        return "Oferta aceptada."
    con.rechazar_oferta(negotiation_id, part_sku)
    return "Oferta rechazada."


def moneda_oferta(mensajes: list[Mensaje], negotiation_id: str) -> str:
    """Moneda de la oferta (eBay UK = GBP); € por defecto."""
    m = next((m for m in mensajes if m.original.get("negotiation_id") == negotiation_id), None)
    return str((m.original.get("oferta_moneda") if m else "") or "EUR")


def _oferta_ebay(con, conv: Conversacion, oferta_id: str, accion: str,
                 precio: float | None = None) -> str:
    """eBay ``RespondToBestOffer``. La moneda y la cantidad salen de la oferta."""
    if not oferta_id:
        raise ChatsError("No hay ninguna oferta activa en esta conversación.")
    with httpx.Client(timeout=_TIMEOUT) as cli:
        if accion == "counter":
            msgs = con.mensajes(cli, conv)
            m = next((m for m in msgs if m.original.get("negotiation_id") == oferta_id), None)
            if m is None:
                raise ChatsError("Esta oferta ya no está activa en eBay.")
            moneda = str(m.original.get("oferta_moneda") or "EUR")
            con.responder_oferta(cli, conv, oferta_id, "counter", precio=precio, moneda=moneda,
                                 cantidad=int(m.original.get("oferta_cantidad") or 1))
            return f"Contraoferta de {precio:.2f} {moneda} enviada."
        con.responder_oferta(cli, conv, oferta_id, accion)
    return "Oferta aceptada." if accion == "accept" else "Oferta rechazada."


# --- eBay: factura por correo (08/11/2026) ----------------------------------------
# Hay compradores que piden la factura por el chat y dan un correo (visto de verdad:
# «rechnung@trave-kontor .de», con un espacio). Se busca la venta en VO por el
# número de pedido de eBay y se manda el PDF desde ventaonline@recomotor.com.

PREFIJO_PEDIDO_EBAY = "pedido-ebay:"     # búsqueda en VO por el pedido de la conversación
RE_CORREO = re.compile(r"[\w.+-]+\s?@\s?[\w-]+(?:\s?\.[A-Za-z0-9-]+)+")
RE_CORREO_VALIDO = re.compile(r"^[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}$")


def correo_en_mensajes(mensajes: list[Mensaje]) -> str:
    """El último correo que escribió el cliente en el hilo ('' si ninguno)."""
    for m in reversed(mensajes):
        if m.direccion == ENTRANTE:
            hallados = RE_CORREO.findall(m.texto or "")
            if hallados:
                return re.sub(r"\s", "", hallados[-1]).strip(".")
    return ""


def pedido_ebay(clave: str, cache: CacheChats | None = None,
                lista: list[ConectorChat] | None = None) -> str:
    cache = cache or CacheChats()
    conv = _conversacion(cache, clave)
    if conv.plataforma != "ebay":
        raise ChatsError("Solo para conversaciones de eBay.")
    con = _conector("ebay", lista)
    with httpx.Client(timeout=_TIMEOUT) as cli:
        pedido = con.pedido(cli, conv)
    cache.guardar()
    return pedido


def max_adjuntos(conv: Conversacion | None) -> int:
    return MAX_ADJUNTOS.get(conv.plataforma if conv else "", 5)


def id_pieza_erp(conv: Conversacion | None) -> str:
    """Id de la pieza (``id_referencia_plataforma``) si la conversación es de un
    anuncio de Ecooparts; si no, vacío."""
    if not conv or conv.plataforma != "ecooparts":
        return ""
    from recomotor_conectors.chats import ecooparts
    return ecooparts.id_pieza(conv)


def fotos_erp(id_pieza: str, carpeta: Path | None = None) -> list[str]:
    """Descarga las fotos de la pieza del ERP (la principal primero) para
    adjuntarlas a la respuesta; quien atiende las revisa y pulsa «Enviar»."""
    import src.crm.vo_client as vc
    from src.marketplaces.erp import client as erp
    carpeta = carpeta or (medios.appdata_dir() / "chats_erp" / id_pieza)
    carpeta.mkdir(parents=True, exist_ok=True)
    rutas = []
    with httpx.Client(timeout=_TIMEOUT) as cli:
        ficha = erp.ficha_por_id(vc.SesionVO(), cli, id_pieza)
        if not ficha["imagenes"]:
            raise ChatsError(f"El ERP no tiene fotos de la pieza {id_pieza}.")
        for i, url in enumerate(ficha["imagenes"], 1):
            sufijo = Path(url.split("?")[0]).suffix or ".jpg"
            destino = carpeta / f"{id_pieza}_{i}{sufijo}"
            if not destino.exists():
                r = cli.get(url)
                if r.status_code != 200:
                    raise ChatsError(f"ERP: no se ha podido bajar la foto {i} "
                                     f"(HTTP {r.status_code}).")
                destino.write_bytes(r.content)
            rutas.append(str(destino))
    return rutas


def enviar_archivo_url(clave: str, url: str, nombre: str, *,
                       cache: CacheChats | None = None,
                       lista: list[ConectorChat] | None = None) -> str:
    """Envía al cliente un archivo que ya está en una URL pública (factura de VO)."""
    cache = cache or CacheChats()
    conv = _conversacion(cache, clave)
    con = _conector(conv.plataforma, lista)
    if not hasattr(con, "enviar_archivo_url"):
        raise ChatsError(f"{con.nombre}: enviar archivos todavía no está disponible.")
    with httpx.Client(timeout=_TIMEOUT) as cli:
        enviado = con.enviar_archivo_url(cli, conv, url, nombre)
    mensajes = cache.poner_mensajes(clave, [enviado])
    _resumir(conv, mensajes)
    cache.guardar()
    return f"{nombre} enviado al cliente."


def enviar_presupuesto(clave: str, presupuesto: dict, atendido_por: str, *,
                       cache: CacheChats | None = None,
                       lista: list[ConectorChat] | None = None) -> str:
    """Por orden: 1) disponible + km + garantía, 2) fotos de cada pieza (ERP, por
    id_referencia_plataforma), 3) el mensaje predefinido de VO. Solo WhatsApp."""
    import src.crm.vo_client as vc
    from src.crm import vo_presupuestos as vp
    from src.marketplaces.erp import client as erp
    cache = cache or CacheChats()
    conv = _conversacion(cache, clave)
    con = _conector(conv.plataforma, lista)
    if not hasattr(con, "enviar_imagenes_url"):
        raise ChatsError("Enviar presupuestos solo está disponible en WhatsApp.")
    with httpx.Client(timeout=_TIMEOUT) as cli:
        if hasattr(con, "exigir_ventana"):   # ventana de 24 h cerrada: nada a medias
            con.exigir_ventana(cli, conv)
        sesion = vc.SesionVO()
        urls, fichas = [], {}
        for pz in presupuesto.get("piezas") or []:
            ref = pz.get("id_referencia_plataforma")
            if ref:
                ficha = erp.ficha_por_id(sesion, cli, ref)
                urls += ficha["imagenes"]
                fichas[str(ref)] = ficha
        enviados = []
        primero = vp.texto_disponible(presupuesto, fichas)
        if primero:
            enviados.append(con.responder(cli, conv, primero))
        con.enviar_imagenes_url(cli, conv, urls)
        enviados.append(con.responder(cli, conv, vp.mensaje_predefinido(presupuesto,
                                                                          atendido_por)))
    mensajes = cache.poner_mensajes(clave, enviados)
    _resumir(conv, mensajes)
    cache.guardar()
    return f"{presupuesto.get('numero')} enviado: {len(enviados)} mensaje(s) y {len(urls)} foto(s)."


def consultar_disponibilidad_rf(clave: str, *,
                                cache: CacheChats | None = None,
                                lista: list[ConectorChat] | None = None) -> dict:
    """Consulta la disponibilitat de la peça d'una conversa de RF a l'ERP.

    Retorna ``{disponible, estado, nombre, texto, imagenes}``.
    ``texto`` és buit si la peça no és ALMACENADA (estado_id=4).
    """
    import src.crm.vo_client as vc
    from src.crm.vo_presupuestos import _entero, es_mecanica, garantia_pieza
    from src.marketplaces.erp import client as erp
    cache = cache or CacheChats()
    conv = _conversacion(cache, clave)
    codigo = str(conv.extra.get("codigo_interno") or "").strip()
    if not codigo:
        raise ChatsError("Esta conversación no tiene código interno de ERP "
                         "(el asunto debe contener «codigo interno: XXXXXX»).")
    with httpx.Client(timeout=60) as cli:
        sesion = vc.SesionVO()
        pieza = erp.buscar_por_id(sesion, cli, codigo)
        if pieza is None:
            raise ChatsError(f"ERP: no se ha encontrado la pieza con ID {codigo}.")
        ficha = erp.ficha_por_id(sesion, cli, codigo)
    disponible = pieza.almacenada
    pz_dict = {"nombre": pieza.nombre, "tipo_pieza_id": ficha.get("tipo_pieza_id")}
    texto = ""
    if disponible:
        frase = f"Hola, le confirmamos que tenemos disponible la pieza *{pieza.nombre}*."
        km = _entero(ficha.get("km"))
        if es_mecanica(pz_dict, ficha) and km:
            frase += f" Kilometraje: {km:,} km.".replace(",", ".")
        garantia = garantia_pieza(pz_dict, ficha)
        if garantia:
            frase += f" Garantía: {garantia}."
        texto = frase
    return {"disponible": disponible, "estado": pieza.estado,
            "nombre": pieza.nombre, "texto": texto,
            "imagenes": ficha.get("imagenes", [])}
