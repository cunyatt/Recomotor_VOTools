"""Borrador de respuesta con Claude (fase 2, usuario 08/11/2026).

1. Las instrucciones (``agente/instrucciones.md``) van como sistema.
2. Se buscan respuestas reales del equipo a casos parecidos (``buscar``) y van como
   ejemplos.
3. Datos del ERP: la pieza del anuncio (si la plataforma da su ID) y las piezas
   ALMACENADAS con las referencias OEM que escribe el cliente, con el precio para
   ESTE cliente (``precios``: depende de la plataforma y de si es profesional o
   particular). Sin ubicaciones.
4. La conversación va ANONIMIZADA (como los ejemplos): a la API no le llegan
   nombres, teléfonos ni direcciones. El nombre del cliente se vuelve a poner aquí.
5. La API devuelve JSON: el texto, si lo tiene que llevar una persona y por qué.

Nada se envía al cliente: el texto va a la caja de respuesta y una persona decide.
Cada borrador se guarda (anonimizado) en ``sugerencias``, y al enviar se guarda qué
se mandó al final: así se mide si el asistente acierta.

Modelo y clave: los del admin (``agente_config``). API oficial de Anthropic (SDK
``anthropic``) con ``fallbacks="default"``: si el modelo rechaza la petición por sus
filtros, la API la reintenta sola con otro modelo.
"""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

import httpx

from recomotor_conectors.chats.modelo import COMENTARIO, ENTRANTE, SALIENTE, Conversacion, Mensaje
from src.ia import agente_config, almacen as alm_mod, buscar, ejemplos, precios
from recomotor_conectors.anonimizar import CLIENTE, anonimizar

BETAS = ["server-side-fallback-2026-07-01"]
MAX_MENSAJES = 12
MAX_EJEMPLOS = 4            # ejemplos parecidos en el prompt (lo que más tokens gasta)
TURNOS_EJEMPLO = 4          # de cada ejemplo, solo los últimos mensajes antes de la respuesta
MAX_REFERENCIAS = 3
NOMBRES_PLATAFORMA = {"respondio": "WhatsApp", "ebay": "eBay", "ecooparts": "Ecooparts",
                      "ovoko": "Ovoko", "recambiofacil": "RecambioFácil", "opisto": "Opisto",
                      "francecasse": "FranceCasse"}
ESQUEMA = {
    "type": "object",
    "properties": {
        "respuesta": {"type": "string"},
        "pasar_a_persona": {"type": "boolean"},
        "motivo": {"type": "string"},
    },
    "required": ["respuesta", "pasar_a_persona", "motivo"],
    "additionalProperties": False,
}
FORMATO = """

## Qué devuelves
respuesta: el mensaje listo para enviar. pasar_a_persona: true si lo tiene que llevar una persona. motivo: por qué, en pocas palabras (vacío si no).
"""


class SugerirError(RuntimeError):
    pass


@dataclass
class Sugerencia:
    id: str
    texto: str                 # para la caja de respuesta (con el nombre del cliente)
    texto_anonimo: str         # tal como lo devolvió el modelo
    pasar_a_persona: bool
    motivo: str
    modelo: str
    ejemplos: int


# --- Preparar los datos ---------------------------------------------------------------

def _es_bot(m: Mensaje) -> bool:
    return m.texto.lstrip().startswith("🤖") or (m.traduccion or "").lstrip().startswith("🤖")


def _nombres(conv: Conversacion, mensajes: list[Mensaje]) -> tuple[list[str], list[str]]:
    clientes = [conv.cliente] + ([conv.referencia] if conv.plataforma == "respondio" else [])
    agentes = sorted({m.autor for m in mensajes if m.direccion in (SALIENTE, COMENTARIO)
                      and m.autor and m.autor not in ("VOTools", conv.cliente, "API",
                                                      *ejemplos.AUTORES_AUTOMATICOS)})
    return clientes, agentes


_CP_SUELTO = re.compile(r"(?<!\d)\d{5}(?!\d)")


def _linea(m: Mensaje, clientes: list[str], agentes: list[str]) -> str:
    texto = anonimizar((m.traduccion or m.texto).strip(), clientes, agentes)
    if m.direccion == ENTRANTE:
        return f"Cliente: {texto}"
    if m.direccion == COMENTARIO:
        # Notas internas: las de los agentes IA de respond.io («IA · Recepción · Tipo ·
        # Nombre · CP · CIF · Ficha · Motivo…») resumen la ficha y la consulta.
        return f"Nota interna (no la ve el cliente): {_CP_SUELTO.sub('[CP]', texto)}"
    if ejemplos.es_automatico(m):
        return f"{m.autor} de respond.io: {texto}"
    return f"Nosotros: {texto}"


def conversacion(conv: Conversacion, mensajes: list[Mensaje]) -> tuple[list[str], str, list[str]]:
    """(líneas «Cliente: …» / «Nosotros: …» / notas internas, anonimizadas; texto del
    cliente por contestar —para buscar parecidos—; textos originales del cliente
    —para el ERP—)."""
    clientes, agentes = _nombres(conv, mensajes)
    hablados = [m for m in mensajes if m.direccion in (ENTRANTE, SALIENTE, COMENTARIO)
                and not _es_bot(m) and (m.traduccion or m.texto).strip()][-MAX_MENSAJES:]
    lineas = [_linea(m, clientes, agentes) for m in hablados]
    hablados = [m for m in hablados if m.direccion != COMENTARIO]
    ultimo_nuestro = max((i for i, m in enumerate(hablados) if m.direccion == SALIENTE),
                         default=-1)
    por_contestar = [m for m in hablados[ultimo_nuestro + 1:] if m.direccion == ENTRANTE] or \
        [m for m in hablados if m.direccion == ENTRANTE][-3:]
    consulta = " ".join(anonimizar((m.traduccion or m.texto), clientes, agentes)
                        for m in por_contestar)
    originales = [m.texto for m in hablados if m.direccion == ENTRANTE]
    return lineas, consulta, originales


_CANDIDATA = re.compile(r"(?<![\w-])[A-Za-z0-9][A-Za-z0-9.\-/]{4,20}[A-Za-z0-9](?![\w-])")


def referencias_oem(textos: list[str]) -> list[str]:
    """Referencias OEM que escribe el cliente (p. ej. 03L198119, 1S7G-9430, 0281002):
    letras y cifras mezcladas, o 7-8 / 10-13 cifras. Fuera años, teléfonos y precios."""
    salida: list[str] = []
    for texto in textos:
        for m in _CANDIDATA.finditer(texto or ""):
            ref = m.group(0).upper().strip(".-/")
            limpia = re.sub(r"[.\-/]", "", ref)
            letras = sum(c.isalpha() for c in limpia)
            cifras = sum(c.isdigit() for c in limpia)
            if cifras == 0:
                continue
            if letras == 0 and not (7 <= len(limpia) <= 8 or 10 <= len(limpia) <= 13):
                continue
            if letras == 0 and len(limpia) == 9 and limpia[0] in "6789":
                continue                                        # móvil
            if letras > 0 and cifras < 2:
                continue                                        # palabra con una cifra
            if ref not in salida:
                salida.append(ref)
    return salida[:MAX_REFERENCIAS]


def contexto_erp(conv: Conversacion, textos_cliente: list[str]) -> str:
    """Lo que dice el ERP de la pieza del anuncio y de las referencias del cliente, y
    el precio que se le puede dar a ESTE cliente (``precios``). Sin ubicaciones. Si
    el ERP falla, se dice: el asistente contestará que lo comprueba."""
    import src.crm.vo_client as vc
    import src.marketplaces.erp.client as erp
    tipo = precios.tipo_cliente(conv)
    lineas = []

    def con_precio(precio_venta) -> str:
        precio = precios.precio_para(precio_venta, tipo)
        return f"; precio para este cliente: {precio}" if precio else ""

    try:
        with httpx.Client(timeout=30.0) as cli:
            sesion = vc.SesionVO()
            id_pieza = ejemplos._id_pieza(conv)
            if id_pieza:
                ficha = erp.pieza_completa(sesion, cli, id_pieza)
                if ficha:
                    v = ficha.get("vehiculo") or {}
                    estado = erp.NOMBRES_ESTADO.get(ficha.get("estado_id"), "desconocido")
                    refs = " / ".join(str(x) for x in (ficha.get("referencia"), ficha.get("referencia2"),
                                                       ficha.get("referencia3")) if x)
                    vehiculo = " ".join(str(x) for x in (v.get("marca_string"), v.get("modelo_string"),
                                                         v.get("version")) if x)
                    lineas.append(f"Pieza del anuncio (ID {id_pieza}): {ficha.get('nombre') or '—'}; "
                                  f"estado {estado.upper()}"
                                  + (f"; referencias {refs}" if refs else "")
                                  + (f"; vehículo {vehiculo}" if vehiculo else "")
                                  + (f"; {v.get('km')} km" if v.get("km") else "")
                                  + con_precio(ficha.get("precio_venta")) + ".")
                else:
                    lineas.append(f"La pieza del anuncio (ID {id_pieza}) no está en el ERP.")
            for ref in referencias_oem(textos_cliente):
                piezas = erp.alternativas_almacenadas(sesion, cli, ref)
                if piezas:
                    detalle = ", ".join(f"ID {p.id_referencia_plataforma}{con_precio(p.precio_venta)}"
                                        for p in piezas[:5])
                    lineas.append(f"Referencia {ref}: {len(piezas)} pieza(s) ALMACENADA(S) en el ERP "
                                  f"({detalle}).")
                else:
                    lineas.append(f"Referencia {ref}: ninguna pieza ALMACENADA en el ERP.")
    except Exception as e:  # noqa: BLE001 — sin ERP también se puede redactar
        lineas.append(f"No se ha podido consultar el ERP ({type(e).__name__}): no confirmes stock.")
    if tipo == precios.DESCONOCIDO:
        # En WhatsApp la ficha (particular o empresa, nombre, CP, CIF) la piden los agentes
        # IA de respond.io (usuario 08/11/2026): el asistente no la vuelve a pedir.
        lineas.append("La ficha del cliente no dice si es profesional o particular: no des "
                      "precio y no le pidas los datos de la ficha; lo resuelve una persona.")
    elif tipo is None:
        lineas.append("En esta plataforma el precio es el del anuncio: no des ningún precio.")
    else:
        lineas.append(f"Cliente {tipo}: si pide precio, da solo el «precio para este cliente» "
                      "tal como viene (con el IVA como esté indicado).")
    return "\n".join(lineas)


_QUIEN = {"cliente": "Cliente", "agente_ia": "Agente IA de respond.io",
          "automatico": "Mensaje automático", "nosotros": "Nosotros"}


def prompt(instrucciones: str, parecidos: list[dict[str, Any]], erp_texto: str,
           conv: Conversacion, lineas: list[str], idioma: str) -> tuple[str, str]:
    """(sistema, mensaje del usuario)."""
    trozos = []
    if parecidos:
        trozos.append("## Respuestas reales del equipo a casos parecidos\n")
        for e in parecidos:
            caso = "\n".join(f"{_QUIEN.get(f['rol'], 'Nosotros')}: {f['texto']}"
                             for f in (e.get("conversacion") or [])[-TURNOS_EJEMPLO:])
            plataforma = NOMBRES_PLATAFORMA.get(e.get("plataforma"), e.get("plataforma"))
            trozos.append(f'<ejemplo plataforma="{plataforma}">\n'
                          f"{caso}\nRespuesta del equipo: {e['respuesta']['texto']}\n</ejemplo>\n")
    trozos.append("## Datos del ERP\n")
    trozos.append((erp_texto or "No hay datos del ERP para esta conversación.") + "\n")
    cabecera = f"Plataforma: {NOMBRES_PLATAFORMA.get(conv.plataforma, conv.plataforma)}"
    if idioma and idioma != "ES":
        cabecera += f" · el cliente escribe en {idioma} (aquí va traducido; contestas en castellano)"
    trozos.append("## Conversación que hay que contestar\n")
    trozos.append(cabecera + "\n\n" + "\n".join(lineas) + "\n\nRedacta nuestra siguiente respuesta.")
    return instrucciones.rstrip() + FORMATO, "\n".join(trozos)


def personalizar(texto: str, conv: Conversacion) -> str:
    """Vuelve a poner el nombre del cliente donde el modelo ha escrito [CLIENTE]."""
    nombre = (conv.cliente or "").strip().split(" ")[0]
    if not nombre.isalpha() or nombre.lower() == "cliente" or len(nombre) < 2:
        nombre = ""
    if nombre:
        texto = texto.replace(CLIENTE, nombre.capitalize() if nombre.isupper() else nombre)
    else:
        texto = re.sub(r",?\s*\[CLIENTE\]", "", texto)
    return re.sub(r"[ \t]{2,}", " ", texto).strip()


# --- Llamar a Claude --------------------------------------------------------------------

def _cliente_api(cfg: agente_config.Config):
    import anthropic
    return anthropic.Anthropic(api_key=cfg.clave, timeout=60.0, max_retries=2)


def _llamar(cliente, cfg: agente_config.Config, sistema: str, usuario: str) -> tuple[dict, str]:
    import anthropic
    try:
        resp = cliente.beta.messages.create(
            model=cfg.modelo,
            max_tokens=4000,
            system=[{"type": "text", "text": sistema, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": usuario}],
            output_config={"effort": "low",
                           "format": {"type": "json_schema", "schema": ESQUEMA}},
            betas=BETAS,
            fallbacks="default",
        )
    except anthropic.AuthenticationError:
        raise SugerirError("La clave de la API de Claude no es válida: avisa a quien la gestiona.") from None
    except anthropic.PermissionDeniedError:
        raise SugerirError("La clave de la API de Claude no tiene permiso para este modelo.") from None
    except anthropic.NotFoundError:
        raise SugerirError(f"El modelo «{cfg.modelo}» no existe en la API de Claude.") from None
    except anthropic.RateLimitError:
        raise SugerirError("La API de Claude está saturada o se ha llegado al límite de gasto. "
                           "Prueba en un momento.") from None
    except anthropic.APIStatusError as e:
        raise SugerirError(f"La API de Claude ha fallado (HTTP {e.status_code}).") from None
    except anthropic.APIConnectionError:
        raise SugerirError("Sin conexión con la API de Claude.") from None
    if resp.stop_reason == "refusal":
        raise SugerirError("El asistente no ha querido redactar esta respuesta: escríbela tú.")
    if resp.stop_reason == "max_tokens":
        raise SugerirError("El asistente se ha quedado a medias: pide otra sugerencia.")
    texto = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), "")
    try:
        datos = json.loads(texto)
    except ValueError:
        raise SugerirError("El asistente ha devuelto algo que no se entiende: pide otra.") from None
    return datos, str(getattr(resp, "model", "") or cfg.modelo)


def sugerir(conv: Conversacion, mensajes: list[Mensaje], *, cliente=None,
            alm: alm_mod.Almacen | None = None,
            erp: Callable[[Conversacion, list[str]], str] | None = None) -> Sugerencia:
    cfg = agente_config.leer(alm)
    if not (cfg.activo and cfg.clave):
        raise SugerirError("El asistente de respuestas no está activado.")
    lineas, consulta, originales = conversacion(conv, mensajes)
    if not lineas:
        raise SugerirError("No hay mensajes del cliente que contestar.")
    idioma = next((m.idioma for m in reversed(mensajes) if m.direccion == ENTRANTE and m.idioma), "")
    # Solo respuestas de personas: las de los agentes IA de respond.io no se imitan.
    de_personas = [e for e in buscar.todos_los_ejemplos(alm)
                   if e.get("origen") != ejemplos.ORIGEN_AGENTE_IA]
    parecidos = buscar.semblantes(consulta, de_personas, conv.plataforma,
                                  MAX_EJEMPLOS, excluir=f"{conv.clave}:")
    erp_texto = (erp or contexto_erp)(conv, originales)
    sistema, usuario = prompt(agente_config.instrucciones(alm), parecidos, erp_texto, conv,
                              lineas, idioma)
    datos, modelo = _llamar(cliente or _cliente_api(cfg), cfg, sistema, usuario)
    anonimo = str(datos.get("respuesta") or "").strip()
    if not anonimo:
        raise SugerirError("El asistente no ha propuesto nada: pide otra sugerencia.")
    ahora = datetime.now(timezone.utc).astimezone()
    sug = Sugerencia(id=f"{conv.clave}:{ahora.strftime('%Y%m%d%H%M%S')}",
                     texto=personalizar(anonimo, conv), texto_anonimo=anonimo,
                     pasar_a_persona=bool(datos.get("pasar_a_persona")),
                     motivo=str(datos.get("motivo") or ""), modelo=modelo,
                     ejemplos=len(parecidos))
    _guardar(alm, {"id": sug.id, "evento": "sugerida", "fecha": ahora.isoformat(timespec="seconds"),
                   "plataforma": conv.plataforma, "modelo": modelo, "ejemplos": sug.ejemplos,
                   "sugerencia": anonimo, "pasar_a_persona": sug.pasar_a_persona,
                   "motivo": sug.motivo})
    return sug


def registrar_envio(sug: Sugerencia, conv: Conversacion, mensajes: list[Mensaje],
                    enviado: str, alm: alm_mod.Almacen | None = None) -> float:
    """Tras enviar: qué se mandó de verdad y cuánto se parece al borrador (0-1)."""
    parecido = difflib.SequenceMatcher(None, sug.texto.strip(), enviado.strip()).ratio()
    clientes, agentes = _nombres(conv, mensajes)
    _guardar(alm, {"id": sug.id, "evento": "enviada",
                   "fecha": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                   "plataforma": conv.plataforma, "parecido": round(parecido, 2),
                   "final": anonimizar(enviado.strip(), clientes, agentes)})
    return parecido


def _guardar(alm: alm_mod.Almacen | None, registro: dict) -> None:
    if alm_mod.desactivado():
        return
    try:
        (alm or alm_mod.almacen()).anadir(alm_mod.SUGERENCIAS, [registro])
    except Exception:  # noqa: BLE001 — guardar la medida nunca rompe la sugerencia
        pass


def probar(cfg: agente_config.Config, cliente=None) -> str:
    """Para el admin: comprueba la clave y el modelo con una petición mínima."""
    if not cfg.clave:
        raise SugerirError("Falta la clave de la API.")
    datos, modelo = _llamar(cliente or _cliente_api(cfg), cfg,
                            "Contesta en castellano." + FORMATO,
                            "Prueba de conexión: responde solo «Conectado».")
    return f"{modelo}: {datos.get('respuesta', '')}"
